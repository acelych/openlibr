"""Workflow client paths declare the whitelist and protected static paths."""

import os
from pathlib import Path

import pytest

from openlibr import Config
from openlibr.agent import AgentConfigBuilder
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness
from openlibr.workflows.client import ClientResources
from openlibr.pipeline import validateWorkflowResources


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def agentHome(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENLIBR_AGENT_DIR", str(tmp_path / "agent"))


def agentDirectory() -> Path:
    return Path(os.environ["OPENLIBR_AGENT_DIR"])


def writeAgentConfig():
    AgentConfigBuilder.createFrom(agentDirectory(), {"provider_config": {}}, impl=OpenCodeHarness)
    return agentDirectory()


def configured(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"library": str(tmp_path / "library")}})
    config.save()
    writeAgentConfig()
    return config


def splitHostResources(tmp_path):
    config = Config.load(tmp_path / "host" / "config.json")
    config.update({
        "paths": {
            "library": str(tmp_path / "knowledge"),
            "state": str(tmp_path / "state.json"),
            "logs": str(tmp_path / "logs"),
            "artifacts": str(tmp_path / "artifacts"),
        },
    })
    config.save()
    writeAgentConfig()
    return config


def test_client_runtime_declares_only_interpreter_libraries_and_packages(tmp_path):
    config = configured(tmp_path)
    material = tmp_path / "material"
    material.mkdir()
    workspace = tmp_path / "work"
    workspace.mkdir()
    task = tmp_path / "task"
    task.mkdir()
    entries = ClientResources().runtimePaths(NativeHarness, {})
    declared = {path for path, _ in entries}
    for name in ("openlibr", "openlibr.agent", "yaml"):
        module = __import__(name, fromlist=["__file__"])
        assert Path(module.__file__).resolve().parent in declared
    assert material not in declared and task not in declared
    assert material.parent not in declared
    assert workspace not in declared
    for protected in (
        config.getPath("library"), config.configFile, config.getPath("state"),
        config.getPath("logs"), config.getPath("artifacts"), agentDirectory(),
    ):
        assert protected not in declared


@pytest.mark.parametrize("resource", ["state", "logs", "artifacts", "config", "agent"])
def test_material_cannot_cover_non_material_host_resources(tmp_path, resource):
    config = splitHostResources(tmp_path)
    material = tmp_path / "material"
    material.mkdir()
    if resource == "state":
        config.update({"paths": {"state": str(material / "state.json")}})
    elif resource == "logs":
        config.update({"paths": {"logs": str(material / "logs")}})
    elif resource == "artifacts":
        config.update({"paths": {"artifacts": str(material / "artifacts")}})
    elif resource == "agent":
        material = agentDirectory()
    else:
        material = config.configFile.parent
    with pytest.raises(ValueError, match="protected resource"):
        validateWorkflowResources(
            config, [material], config.getPath("library"),
        )
