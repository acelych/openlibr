"""Actual namespaces and ownership checks; no model is involved."""

from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig

import pytest

from openlibr.agent.exec.environment import (
    EnvironmentPolicy, EnvironmentRequirements, ExecutionEnvironment, EnvironmentUnavailable, PathBinding,
)
from openlibr.agent.exec.process import ProcessRunner
from openlibr.agent.utils import AgentConfig, HarnessConfig, PathConfig


pytestmark = pytest.mark.integration


def policy(tmp_path, **kwargs):
    return EnvironmentPolicy(tempRoot=tmp_path / "temporary", artifactDirectory=tmp_path / "artifacts", **kwargs)


def config(tmp_path, **kwargs):
    return AgentConfig(
        PathConfig(tmp_path, tmp_path),
        {},
        policy(tmp_path, **kwargs),
        "opencode",
        {"opencode": HarnessConfig("opencode")},
    )


def pythonResources():
    """Declare the interpreter and stdlib a sandboxed Python needs.

    System paths such as /usr are bound by default, but a conda or other
    non-system prefix must be declared explicitly, as downstreams do.
    """
    executable = Path(sys.executable)
    candidates = [executable, executable.resolve()]
    for name in ("stdlib", "platstdlib"):
        value = sysconfig.get_path(name)
        if value:
            path = Path(value)
            if path.exists():
                candidates.append(path)
                dynamic = path / "lib-dynload"
                if dynamic.exists():
                    candidates.append(dynamic)
    libdir = sysconfig.get_config_var("LIBDIR")
    if libdir:
        directory = Path(libdir)
        for name in ("LDLIBRARY", "INSTSONAME", "LIBRARY", "PY3LIBRARY"):
            value = sysconfig.get_config_var(name)
            if value:
                library = directory / value
                if library.exists():
                    candidates.extend((library, library.resolve()))
    unique = []
    seen = set()
    for path in candidates:
        lexical = path if path.is_absolute() else path.absolute()
        if not lexical.exists() or lexical in seen:
            continue
        seen.add(lexical)
        unique.append(lexical)
    return tuple(unique)


def isolated(tmp_path, requirements=None, **kwargs):
    if requirements is not None and requirements.executable == sys.executable:
        requirements = replace(
            requirements,
            readOnlyPaths=tuple(dict.fromkeys(
                (*requirements.readOnlyPaths, *pythonResources())
            )),
        )
    try:
        return ExecutionEnvironment(config(tmp_path, **kwargs), requirements)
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


@pytest.mark.unit
def test_inherit_home_requires_host_mode_and_boolean():
    with pytest.raises(ValueError, match="inheritHome"):
        EnvironmentPolicy(inheritHome=True)
    with pytest.raises(ValueError, match="booleans"):
        EnvironmentPolicy(mode="host", inheritHome="yes")


@pytest.mark.unit
def test_host_inherit_home_uses_ambient_home_and_keeps_scoped_temp(
    tmp_path, monkeypatch,
):
    hostHome = tmp_path / "host-home"
    hostHome.mkdir()
    monkeypatch.setenv("HOME", str(hostHome))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(hostHome / "config"))
    for name in (
        "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
    ):
        monkeypatch.delenv(name, raising=False)

    manager = ExecutionEnvironment(
        config(tmp_path, mode="host", inheritHome=True),
    )
    with manager.open("inherit-home") as scope:
        values = scope.environment()
        assert values["HOME"] == str(hostHome)
        assert values["XDG_CONFIG_HOME"] == str(hostHome / "config")
        assert values["XDG_DATA_HOME"] == str(hostHome / ".local/share")
        assert values["XDG_STATE_HOME"] == str(hostHome / ".local/state")
        assert values["XDG_CACHE_HOME"] == str(hostHome / ".cache")
        assert values["TMPDIR"] == str(scope.tmp)
        assert values["TMP"] == str(scope.tmp)
        assert values["TEMP"] == str(scope.tmp)
        assert values["PWD"] == str(scope.workDirectory)
        execution = ProcessRunner().run(
            [
                sys.executable, "-c",
                'import json,os,pathlib; print(json.dumps({'
                '"home":os.environ.get("HOME"),'
                '"pathHome":str(pathlib.Path.home())}))',
            ],
            cwd=scope.workDirectory, environment=scope.environment(),
            input="", timeout=10, runEnvironment=scope,
        )
        assert execution.status == "exited" and execution.returncode == 0, (
            execution.stderr
        )
        observed = json.loads(execution.stdout)
        assert observed == {
            "home": str(hostHome), "pathHome": str(hostHome),
        }

    private = ExecutionEnvironment(config(tmp_path, mode="host"))
    with private.open("private-home") as scope:
        values = scope.environment()
        assert values["HOME"] == str(scope.home)
        assert values["XDG_CONFIG_HOME"] == str(scope.home / ".config")
        assert values["XDG_DATA_HOME"] == str(scope.home / ".local/share")


def test_state_persists_but_ephemeral_state_is_not_exported(tmp_path):
    state = tmp_path / "persistent" / "session.db"
    requirements = EnvironmentRequirements(statePaths={"session": state})
    manager = ExecutionEnvironment(config(tmp_path, mode="host"), requirements)
    with manager.open("first") as scope:
        scope.statePath("session").write_text("saved")
        root = scope.root
        assert scope.finish({"session": state}, success=True) == {"session": state}
    assert not root.exists()
    with manager.open("second") as scope:
        assert scope.statePath("session").read_text() == "saved"
    ephemeral = ExecutionEnvironment(config(tmp_path, mode="host", persistSessions=False), requirements)
    with ephemeral.open("third") as scope:
        temporary_state = scope.statePath("session")
        temporary_state.write_text("temporary")
        assert scope.finish({"session": temporary_state}, success=True) == {}
    assert not temporary_state.exists()
    assert state.read_text() == "saved"


def test_owned_files_are_cleaned_on_exception_and_declared_artifacts_survive(tmp_path):
    manager = ExecutionEnvironment(config(tmp_path, mode="host"))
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
    manager = ExecutionEnvironment(config(tmp_path, mode="host", retainOnFailure=True))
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
        ExecutionEnvironment(config(tmp_path, backendExecutable="nonexistent-openlibr-bwrap"))
    manager = ExecutionEnvironment(config(tmp_path, mode="host"))
    with manager.open("closed") as scope:
        root = scope.root
    with pytest.raises(RuntimeError, match="not active"):
        scope.environment()
    assert not root.exists()


def test_protected_state_parent_supports_single_sqlite_database_and_wal(tmp_path):
    protected = tmp_path / "config.json"
    protected.write_text("{}", encoding="utf-8")
    sessions = tmp_path / "sessions"
    database = sessions / "opencode.db"

    def manager():
        return isolated(
            tmp_path,
            EnvironmentRequirements(
                executable=sys.executable,
                statePaths={"database": database},
            ),
            protectedRoots=(protected,), workspaceAccess="read-only",
        )

    write = (
        "import sqlite3,sys,pathlib;"
        "c=sqlite3.connect(pathlib.Path(sys.argv[1]));"
        "c.execute('pragma journal_mode=wal');"
        "c.execute('create table if not exists t(v)');"
        "c.execute('insert into t values(1)');c.commit();c.close()"
    )
    with manager().open("first-wal") as scope:
        execution = ProcessRunner().run(
            [sys.executable, "-c", write, str(scope.statePath("database"))],
            cwd=scope.workDirectory, environment=scope.environment(),
            input="", timeout=10, runEnvironment=scope,
        )
    assert execution.status == "exited" and execution.returncode == 0, execution.stderr
    assert {path.name for path in sessions.iterdir()} <= {
        "opencode.db", "opencode.db-wal", "opencode.db-shm", "opencode.db-journal",
    }
    assert database.is_file()

    read = (
        "import sqlite3,sys,pathlib;"
        "c=sqlite3.connect(pathlib.Path(sys.argv[1]));"
        "print(c.execute('select count(*) from t').fetchone()[0])"
    )
    with manager().open("second-wal") as scope:
        execution = ProcessRunner().run(
            [sys.executable, "-c", read, str(scope.statePath("database"))],
            cwd=scope.workDirectory, environment=scope.environment(),
            input="", timeout=10, runEnvironment=scope,
        )
    assert execution.status == "exited" and execution.returncode == 0, execution.stderr
    assert execution.stdout.strip() == "1"


@pytest.mark.parametrize("stateName", ["database", "alwaysOn"])
@pytest.mark.parametrize("extra", ["file", "directory", "symlink"])
def test_protected_state_parent_rejects_undeclared_entries(tmp_path, stateName, extra):
    protected = tmp_path / "config.json"
    protected.write_text("{}", encoding="utf-8")
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    declared = sessions / ("opencode.db" if stateName == "database" else "AGENTS.md")
    if extra == "file":
        (sessions / "auth.json").write_text("secret", encoding="utf-8")
    elif extra == "directory":
        (sessions / "nested").mkdir()
    else:
        target = tmp_path / "outside.txt"
        target.write_text("outside", encoding="utf-8")
        (sessions / "auth.json").symlink_to(target)
    manager = isolated(
        tmp_path,
        EnvironmentRequirements(
            executable=sys.executable, statePaths={stateName: declared},
        ),
        protectedRoots=(protected,), workspaceAccess="read-only",
    )
    with pytest.raises(ValueError, match="dedicated session directory"):
        with manager.open("undeclared"):
            pass


def test_unprotected_host_state_parent_keeps_explicit_directory_semantics(tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    (sessions / "auth.json").write_text("host side data", encoding="utf-8")
    database = sessions / "opencode.db"
    manager = ExecutionEnvironment(
        config(tmp_path, mode="host"),
        EnvironmentRequirements(statePaths={"database": database}),
    )
    with manager.open("host-explicit") as scope:
        assert scope.statePath("database") == database.resolve()
        scope.statePath("database").write_text("database", encoding="utf-8")
    assert database.read_text() == "database"
    assert (sessions / "auth.json").read_text() == "host side data"


def test_protected_native_config_projection_is_file_only_in_real_sandbox(tmp_path):
    nativeDirectory = tmp_path / "native"
    nativeDirectory.mkdir()
    native = nativeDirectory / "config.jsonc"
    native.write_text("{}", encoding="utf-8")
    sibling = nativeDirectory / "auth.json"
    sibling.write_text("secret", encoding="utf-8")
    manager = isolated(
        tmp_path,
        EnvironmentRequirements(executable=sys.executable, readOnlyPaths=(native,)),
        protectedRoots=(native,), workspaceAccess="read-only",
    )
    code = f'''
import json, pathlib
native = pathlib.Path({str(native)!r})
sibling = pathlib.Path({str(sibling)!r})
print(json.dumps({{"native": native.read_text(), "sibling": sibling.exists()}}))
'''
    with manager.open("native-config") as scope:
        execution = ProcessRunner().run(
            [sys.executable, "-c", code], cwd=scope.workDirectory,
            environment=scope.environment(), input="", timeout=10,
            runEnvironment=scope,
        )
    assert execution.status == "exited" and execution.returncode == 0, execution.stderr
    assert json.loads(execution.stdout) == {"native": "{}", "sibling": False}


def test_protected_state_parent_allows_all_declared_files_and_sqlite_sidecars(tmp_path):
    protected = tmp_path / "config.json"
    protected.write_text("{}", encoding="utf-8")
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    database = sessions / "opencode.db"
    alwaysOn = sessions / "AGENTS.md"
    database.write_text("database", encoding="utf-8")
    alwaysOn.write_text("context", encoding="utf-8")
    (sessions / "opencode.db-wal").write_text("wal", encoding="utf-8")
    (sessions / "opencode.db-shm").write_text("shm", encoding="utf-8")
    (sessions / "opencode.db-journal").write_text("journal", encoding="utf-8")
    manager = ExecutionEnvironment(
        config(
            tmp_path, mode="host", protectedRoots=(protected,),
        ),
        EnvironmentRequirements(statePaths={
            "database": database, "alwaysOn": alwaysOn,
        }),
    )
    with manager.open("declared-siblings") as scope:
        assert scope.statePath("database") == database.resolve()
        assert scope.statePath("alwaysOn") == alwaysOn.resolve()


@pytest.mark.unit
def test_defaults_use_a_neutral_user_cache_and_application_conversion_is_removed():
    located = EnvironmentPolicy()
    cache = Path.home() / ".cache" / "agent"
    assert located.mode == "sandbox"
    assert located.inheritHome is False
    assert located.tempRoot == cache / "tmp"
    assert located.artifactDirectory == cache / "artifacts"
    assert not hasattr(EnvironmentPolicy, "fromConfig")


@pytest.mark.unit
def test_python_and_package_sources_are_not_projected_implicitly(tmp_path):
    import openlibr.agent.exec.environment as environmentModule

    manager = ExecutionEnvironment(config(tmp_path, mode="host"))
    with manager.open("explicit-resources") as scope:
        sources = {source for source, _, _ in scope._bindings}
    packageRoot = Path(environmentModule.__file__).resolve().parents[2]
    assert Path(sys.executable).resolve() not in sources
    assert packageRoot not in sources


@pytest.mark.unit
@pytest.mark.parametrize("declared", ["policy", "requirements"])
def test_readonly_projection_preserves_declared_symlink_target(tmp_path, declared):
    link = tmp_path / "python-link"
    link.symlink_to(sys.executable)
    requirements = (
        EnvironmentRequirements(readOnlyPaths=(link,))
        if declared == "requirements" else None
    )
    settings = {"readOnlyPaths": (link,)} if declared == "policy" else {}
    manager = ExecutionEnvironment(config(tmp_path, mode="host", **settings), requirements)
    with manager.open("projection") as scope:
        resolved = Path(sys.executable).resolve()
        assert (resolved, link.absolute(), False) in scope._bindings
        assert (resolved, resolved, False) not in scope._bindings


@pytest.mark.integration
def test_real_sandbox_runs_symlinked_interpreter_at_declared_path(tmp_path):
    link = tmp_path / "python-link"
    link.symlink_to(sys.executable)
    library = Path(sys.base_prefix).resolve() / "lib"
    if not library.is_dir():
        pytest.skip("Interpreter library directory is unavailable")
    requirements = EnvironmentRequirements(
        executable=sys.executable, readOnlyPaths=(library,),
    )
    try:
        manager = ExecutionEnvironment(config(tmp_path, readOnlyPaths=(link,)), requirements)
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))
    with manager.open("symlink-interpreter") as scope:
        execution = ProcessRunner().run(
            [str(link), "-c", "print('symlink-ok')"], cwd=scope.workDirectory,
            environment=scope.environment(), input="", timeout=10,
            runEnvironment=scope,
        )
    assert execution.status == "exited" and execution.returncode == 0, execution.stderr
    assert execution.stdout.strip() == "symlink-ok"


@pytest.mark.unit
def test_sandbox_probe_timeout_is_an_explicit_environment_error(tmp_path, monkeypatch):
    import openlibr.agent.exec.environment as environmentModule

    monkeypatch.setattr(environmentModule.shutil, "which", lambda *args, **kwargs: "/bin/true")

    def timeout(command, **kwargs):
        assert kwargs.get("timeout") == 5
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(environmentModule.subprocess, "run", timeout)
    with pytest.raises(EnvironmentUnavailable, match="namespace probe timed out after 5 seconds"):
        ExecutionEnvironment(config(tmp_path))
