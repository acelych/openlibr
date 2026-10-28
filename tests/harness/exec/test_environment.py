"""Actual namespaces and ownership checks; no model is involved."""

import json
import os
from pathlib import Path
import sys

import pytest

from openlibr.harness.exec.environment import (
    EnvironmentPolicy, EnvironmentRequirements, ExecutionEnvironment, EnvironmentUnavailable, PathBinding,
)
from openlibr.harness.exec.process import ProcessRunner


def policy(tmp_path, **kwargs):
    return EnvironmentPolicy(tempRoot=tmp_path / "temporary", artifactDirectory=tmp_path / "artifacts", **kwargs)


def isolated(tmp_path, requirements=None, **kwargs):
    try:
        return ExecutionEnvironment(policy(tmp_path, **kwargs), requirements)
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))


def test_real_sandbox_blocks_external_reads_and_readonly_writes(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    allowed = work / "allowed.txt"
    allowed.write_text("allowed")
    secret = tmp_path / "outside.txt"
    secret.write_text("must not be visible")
    output = tmp_path / "output"
    output.mkdir()
    manager = isolated(tmp_path, EnvironmentRequirements(workDirectory=work, executable=sys.executable), writablePaths=(output,))
    with manager.open("test") as scope:
        root = scope.root
        code = f'''
import json, pathlib
allowed=pathlib.Path({str(allowed)!r})
secret=pathlib.Path({str(secret)!r})
result={{"allowed":allowed.read_text(), "outsideExists":secret.exists()}}
try:
    allowed.write_text("forbidden")
    result["readonly"] = False
except OSError:
    result["readonly"] = True
pathlib.Path({str(output / "result.txt")!r}).write_text("written")
print(json.dumps(result))
'''
        execution = ProcessRunner().run(
            [sys.executable, "-c", code], cwd=scope.workDirectory,
            environment=scope.environment(), input="", timeout=10, runEnvironment=scope,
        )
        assert execution.status == "exited" and execution.returncode == 0, execution.stderr
        assert json.loads(execution.stdout) == {"allowed": "allowed", "outsideExists": False, "readonly": True}
    assert not root.exists()
    assert secret.read_text() == "must not be visible"
    assert allowed.read_text() == "allowed"
    assert (output / "result.txt").read_text() == "written"


def test_environment_is_allowlisted_and_home_is_per_run(tmp_path, monkeypatch):
    monkeypatch.setenv("HOST_VALUE_MUST_NOT_LEAK", "secret")
    manager = isolated(tmp_path, EnvironmentRequirements(executable=sys.executable))
    homes = []
    for _ in range(2):
        with manager.open("same-id") as scope:
            homes.append(scope.home)
            execution = ProcessRunner().run(
                [sys.executable, "-c", 'import os,json; print(json.dumps({"secret":os.getenv("HOST_VALUE_MUST_NOT_LEAK"),"explicit":os.getenv("EXPLICIT"),"home":os.getenv("HOME")}))'],
                cwd=scope.workDirectory, environment=scope.environment({"EXPLICIT": "configured"}),
                input="", timeout=10, runEnvironment=scope,
            )
            assert execution.status == "exited" and execution.returncode == 0, execution.stderr
            values = json.loads(execution.stdout)
            assert values == {"secret": None, "explicit": "configured", "home": str(scope.home)}
    assert homes[0] != homes[1]
    assert all(not home.exists() for home in homes)


def test_state_persists_but_ephemeral_state_is_not_exported(tmp_path):
    state = tmp_path / "persistent" / "session.db"
    requirements = EnvironmentRequirements(statePaths={"session": state})
    manager = ExecutionEnvironment(policy(tmp_path, mode="host"), requirements)
    with manager.open("first") as scope:
        scope.statePath("session").write_text("saved")
        root = scope.root
        assert scope.finish({"session": state}, success=True) == {"session": state}
    assert not root.exists()
    with manager.open("second") as scope:
        assert scope.statePath("session").read_text() == "saved"
    ephemeral = ExecutionEnvironment(policy(tmp_path, mode="host", persistSessions=False), requirements)
    with ephemeral.open("third") as scope:
        temporary_state = scope.statePath("session")
        temporary_state.write_text("temporary")
        assert scope.finish({"session": temporary_state}, success=True) == {}
    assert not temporary_state.exists()
    assert state.read_text() == "saved"


def test_owned_files_are_cleaned_on_exception_and_declared_artifacts_survive(tmp_path):
    manager = ExecutionEnvironment(policy(tmp_path, mode="host"))
    with pytest.raises(ValueError):
        with manager.open("failure") as scope:
            root = scope.root
            raise ValueError("failure")
    assert not root.exists()
    with manager.open("success") as scope:
        file = scope.tmp / "result.txt"
        file.write_text("result")
        exported = scope.finish({"result": file}, success=True)
    assert not file.exists()
    assert exported["result"].read_text() == "result"


def test_retained_failure_diagnostics_do_not_export_private_home(tmp_path):
    manager = ExecutionEnvironment(policy(tmp_path, mode="host", retainOnFailure=True))
    with manager.open("failure") as scope:
        (scope.home / "credential.txt").write_text("must not be retained")
        (scope.contextDirectory / "AGENTS.md").write_text("context")
        retained = scope.finish({}, success=False)["runEnvironment"]
    assert (retained / "context" / "AGENTS.md").read_text() == "context"
    assert not (retained / "home").exists()
    assert not list(retained.rglob("credential.txt"))


def test_explicit_resource_projection_does_not_copy_or_delete_source(tmp_path):
    source = tmp_path / "authentication.txt"
    source.write_text("fixture credential")
    manager = isolated(tmp_path, EnvironmentRequirements(executable=sys.executable), bindings=(PathBinding(source, "${HOME}/auth.txt"),))
    with manager.open("projection") as scope:
        execution = ProcessRunner().run(
            [sys.executable, "-c", 'import os,pathlib; print((pathlib.Path(os.environ["HOME"])/"auth.txt").read_text())'],
            cwd=scope.workDirectory, environment=scope.environment(), input="", timeout=10, runEnvironment=scope,
        )
        assert execution.status == "exited" and execution.returncode == 0, execution.stderr
        assert execution.stdout.strip() == "fixture credential"
    assert source.read_text() == "fixture credential"


def test_unavailable_backend_never_falls_back_and_closed_scope_is_unusable(tmp_path):
    with pytest.raises(EnvironmentUnavailable):
        ExecutionEnvironment(policy(tmp_path, backendExecutable="nonexistent-openlibr-bwrap"))
    manager = ExecutionEnvironment(policy(tmp_path, mode="host"))
    with manager.open("closed") as scope:
        root = scope.root
    with pytest.raises(RuntimeError, match="not active"):
        scope.environment()
    assert not root.exists()
