"""Downstream explicitly declares resources upstream exec no longer projects."""

import inspect
import os
from pathlib import Path
import shutil
import sys
import sysconfig

import pytest

from openlibr import Config
from openlibr import pipeline
from openlibr.agent import AgentConfigBuilder, Harness
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness
from openlibr.workflows.client import ClientResources
from openlibr.workflows.invocation import WorkflowInvocation
from openlibr.pipeline import (
    createWorkflowAgent, validateWorkflowResources,
)


pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def agentHome(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENLIBR_AGENT_DIR", str(tmp_path / "agent"))


def test_client_resources_declare_interpreter_loader_libraries_and_packages():
    resources = ClientResources().readOnlyPaths()
    declared = set(resources)
    for name in ("openlibr", "openlibr.agent", "yaml"):
        module = __import__(name, fromlist=["__file__"])
        assert Path(module.__file__).resolve().parent in declared
    assert Path(sys.executable) in declared
    assert Path(sys.executable).resolve() in declared
    assert Path(sysconfig.get_path("stdlib")) in declared
    assert Path(sysconfig.get_path("purelib")) in declared
    assert Path("/lib64/ld-linux-x86-64.so.2") in declared or any(
        "ld-linux" in path.name for path in declared
    )
    assert Path("/etc/resolv.conf") in declared
    assert Path("/etc/hosts") in declared
    assert Path(__file__).resolve().parents[2] not in declared
    assert Path("/") not in declared
    assert Path("/usr") not in declared
    assert Path.home() not in declared


def test_client_resources_declare_the_prompted_python_alias():
    executable = Path(sys.executable)
    prompted = executable.parent / "python"
    if not prompted.is_file() or prompted.resolve() != executable.resolve():
        pytest.skip("same-install python command is unavailable")
    declared = set(ClientResources().readOnlyPaths())
    assert prompted in declared


def test_client_resources_do_not_guess_product_executables():
    executable = shutil.which(OpenCodeHarness.name)
    declared = ClientResources().readOnlyPaths()
    if executable is not None:
        assert Path(executable) not in declared
    assert Path(shutil.which("sh") or "/bin/sh") not in declared


def test_workflow_entries_expose_no_extra_path_or_option_channels():
    for entry in (validateWorkflowResources, createWorkflowAgent):
        parameters = inspect.signature(entry).parameters
        assert "clientPaths" not in parameters
        assert "harnessOptions" not in parameters


def test_workflow_client_paths_declare_python_libraries_and_packages_only():
    paths = ClientResources().runtimePaths(NativeHarness, {})
    declared = {path for path, _ in paths}
    for name in ("openlibr", "openlibr.agent", "yaml"):
        module = __import__(name, fromlist=["__file__"])
        assert Path(module.__file__).resolve().parent in declared
    assert Path(sys.executable) in declared
    assert Path(sys.executable).resolve() in declared
    assert Path(__file__).resolve().parents[2] not in declared


def test_workflow_preflight_validates_real_paths_and_workspace(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    workspace = tmp_path / "work"
    workspace.mkdir()
    material = tmp_path / "material"
    material.mkdir()
    seen = []

    class _VendorHarness(Harness):
        name = "vendor"

        @classmethod
        def commandOptions(cls):
            return {}

        @classmethod
        def _validateFixedConfig(cls, cfg):
            seen.append({
                "mode": cfg.env.mode,
                "environment": dict(cfg.env.env_vals),
                "workspace": cfg.env.workspace,
                "paths": tuple(cfg.env.paths),
            })

        @classmethod
        def prerequisitePaths(cls, cfg):
            raise AssertionError(
                "workflow must not turn static declarations into access"
            )

        def listModels(self):
            return []

        def execute(self) -> None:
            self.complete("ok")

    implementations = {"vendor": _VendorHarness}
    AgentConfigBuilder.createFrom(
        Config.agentDirectory(), {"provider_config": {}}, impl=_VendorHarness,
    )
    config = Config.load(
        tmp_path / "config.json", implementations=implementations,
    )
    config.update({
        "harness": "vendor",
        "model": "vendor/model",
        "paths": {"library": str(library)},
    })

    seen.clear()
    validateWorkflowResources(
        config, (material,), library,
        workspace=workspace,
        implementations=implementations,
        environment={"TOKEN": "value", "OPENLIBR_AGENT_DIR": os.environ["OPENLIBR_AGENT_DIR"]},
    )

    assert len(seen) == 1
    validated = seen[0]
    assert validated["mode"] == "sandbox"
    assert validated["environment"] == {
        "TOKEN": "value", "OPENLIBR_AGENT_DIR": os.environ["OPENLIBR_AGENT_DIR"],
    }
    assert validated["workspace"] == workspace
    declared = dict(validated["paths"])
    assert declared[material] is False
    assert library not in declared


def test_workflow_preflight_requires_the_agent_configuration(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    config = Config.load(tmp_path / "config.json")

    with pytest.raises(FileNotFoundError, match="Agent configuration not found"):
        validateWorkflowResources(config, (), library)


def test_workflow_rejects_a_harness_without_a_command_tool(tmp_path):
    class NoCommandHarness(Harness):
        name = "no-command"

        def listModels(self):
            return []

        def execute(self):
            self.complete("ok")

    config = Config.load(
        tmp_path / "config.json", implementations={"no-command": NoCommandHarness},
    )
    builder = AgentConfigBuilder().harness(NoCommandHarness)
    with pytest.raises(ValueError, match="does not support the required command tool"):
        WorkflowInvocation._seedFor(config, builder, {})


def test_workflow_preflight_rejects_an_invalid_agent_document(tmp_path):
    directory = Path(os.environ["OPENLIBR_AGENT_DIR"])
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "config.json").write_text("{broken", encoding="utf-8")
    library = tmp_path / "library"
    library.mkdir()
    config = Config.load(tmp_path / "config.json")

    with pytest.raises(ValueError, match="Agent configuration is invalid"):
        validateWorkflowResources(config, (), library)


def _opencodePaths(environment):
    return ClientResources().runtimePaths(OpenCodeHarness, environment)


def _fakeOpenCode(tmp_path):
    executable = tmp_path / "bin" / "opencode"
    executable.parent.mkdir()
    executable.write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = \"--version\" ]; then echo 1.19.4; fi\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    return executable


def test_workflow_declares_the_opencode_executable_from_the_passed_path(
    tmp_path,
):
    executable = _fakeOpenCode(tmp_path)
    declared = dict(_opencodePaths({"PATH": str(executable.parent)}))

    assert declared[executable] is False
    assert Path("/") not in declared
    assert Path.home() not in declared


def test_workflow_fails_when_the_opencode_executable_is_missing(tmp_path):
    executable = _fakeOpenCode(tmp_path)
    missing = tmp_path / "empty"
    missing.mkdir()

    with pytest.raises(FileNotFoundError, match="environment PATH"):
        _opencodePaths({"PATH": str(missing)})
    assert executable.is_file()


def test_workflow_declares_an_explicit_opencode_configuration_file(tmp_path):
    executable = _fakeOpenCode(tmp_path)
    configFile = tmp_path / "native" / "opencode.json"
    configFile.parent.mkdir()
    configFile.write_text("{}", encoding="utf-8")

    declared = dict(_opencodePaths({
        "PATH": str(executable.parent), "OPENCODE_CONFIG": str(configFile),
    }))

    assert declared[configFile] is False
    assert configFile.parent not in declared


def test_workflow_fails_when_the_opencode_configuration_is_missing(tmp_path):
    executable = _fakeOpenCode(tmp_path)
    missing = tmp_path / "native" / "opencode.json"

    with pytest.raises(FileNotFoundError, match="configuration file is missing"):
        _opencodePaths({
            "PATH": str(executable.parent), "OPENCODE_CONFIG": str(missing),
        })


def test_workflow_declares_a_dedicated_opencode_state_directory(tmp_path):
    executable = _fakeOpenCode(tmp_path)
    state = tmp_path / "opencode-state"
    state.mkdir()
    database = state / "conversations.db"
    database.write_text("", encoding="utf-8")
    (state / "conversations.db-wal").write_text("", encoding="utf-8")

    paths = _opencodePaths({
        "PATH": str(executable.parent), "OPENCODE_DB": str(database),
    })

    assert dict(paths)[state] is True


def test_workflow_rejects_an_opencode_state_directory_with_foreign_entries(
    tmp_path,
):
    executable = _fakeOpenCode(tmp_path)
    state = tmp_path / "opencode-state"
    state.mkdir()
    database = state / "conversations.db"
    database.write_text("", encoding="utf-8")
    (state / "notes.txt").write_text("not sqlite", encoding="utf-8")

    with pytest.raises(ValueError, match="undeclared file"):
        _opencodePaths({
            "PATH": str(executable.parent), "OPENCODE_DB": str(database),
        })


def test_workflow_rejects_a_symlinked_opencode_state_directory(tmp_path):
    executable = _fakeOpenCode(tmp_path)
    real = tmp_path / "real-state"
    real.mkdir()
    database = real / "conversations.db"
    database.write_text("", encoding="utf-8")
    state = tmp_path / "opencode-state"
    state.symlink_to(real, target_is_directory=True)

    with pytest.raises(ValueError, match="must not be a symlink"):
        _opencodePaths({
            "PATH": str(executable.parent),
            "OPENCODE_DB": str(state / database.name),
        })


def test_workflow_rejects_a_symlinked_opencode_state_ancestor(tmp_path):
    executable = _fakeOpenCode(tmp_path)
    real = tmp_path / "real-state"
    state = real / "state"
    state.mkdir(parents=True)
    database = state / "conversations.db"
    database.write_text("", encoding="utf-8")
    linked = tmp_path / "linked-state"
    linked.symlink_to(real, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink ancestor"):
        _opencodePaths({
            "PATH": str(executable.parent),
            "OPENCODE_DB": str(linked / "state" / database.name),
        })


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="mkfifo unavailable")
def test_workflow_rejects_a_non_regular_opencode_state_entry(tmp_path):
    executable = _fakeOpenCode(tmp_path)
    state = tmp_path / "opencode-state"
    state.mkdir()
    database = state / "conversations.db"
    database.write_text("", encoding="utf-8")
    os.mkfifo(state / "conversations.db-wal")

    with pytest.raises(ValueError, match="non-regular file"):
        _opencodePaths({
            "PATH": str(executable.parent), "OPENCODE_DB": str(database),
        })


def test_workflow_fails_when_the_opencode_state_directory_is_missing(tmp_path):
    executable = _fakeOpenCode(tmp_path)
    missing = tmp_path / "missing-state" / "conversations.db"

    with pytest.raises(FileNotFoundError, match="state directory is missing"):
        _opencodePaths({
            "PATH": str(executable.parent), "OPENCODE_DB": str(missing),
        })


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap unavailable")
def test_opencode_path_fake_cli_is_usable_inside_the_sandbox(tmp_path):
    executable = tmp_path / "bin" / "opencode"
    executable.parent.mkdir()
    executable.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "if '--version' in sys.argv:\n"
        "    print('1.19.4')\n"
        "elif 'models' in sys.argv:\n"
        "    print('fake/model')\n"
        "else:\n"
        "    sys.stdin.read()\n"
        "    print(json.dumps({'type': 'text', 'sessionID': 'ses_fake', "
        "'part': {'text': 'ok'}}))\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    library = tmp_path / "library"
    library.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    AgentConfigBuilder.createFrom(
        Config.agentDirectory(), {"provider_config": {}}, impl=OpenCodeHarness,
    )
    config = Config.load(tmp_path / "config.json")
    config.update({"model": "fake/model"})
    agent = createWorkflowAgent(
        config, work, libraryRoot=library, environment={
            "PATH": str(executable.parent),
            "OPENLIBR_AGENT_DIR": os.environ["OPENLIBR_AGENT_DIR"],
        },
    )
    try:
        assert (executable, False) in agent.cfg.env.paths
        assert agent.cfg.env.workspace == work
    finally:
        agent.close()


def test_client_python_path_contains_package_and_dependency_parents():
    roots = pipeline.clientPythonPath().split(os.pathsep)
    for name in ("openlibr", "yaml"):
        module = __import__(name, fromlist=["__file__"])
        assert str(Path(module.__file__).resolve().parent.parent) in roots
    agentModule = __import__("openlibr.agent", fromlist=["__file__"])
    assert str(
        Path(agentModule.__file__).resolve().parents[2]
    ) in roots
