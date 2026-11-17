"""Workflow policies declare the host resources an Agent must never see."""

import pytest

from openlibr import Config
from openlibr.agent import AgentConfig, HarnessConfig
from openlibr.agent.harness.entry import OpenCodeHarness
from openlibr.assembly.protection import WorkflowPolicyAssembler
from openlibr.assembly.target import WorkflowTarget
from openlibr.pipeline import validateWorkflowResources


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def agentHome(monkeypatch, tmp_path):
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(tmp_path / "agent"))


def writeAgentConfig(tmp_path):
    directory = AgentConfig.adapterDirectory()
    AgentConfig(HarnessConfig(OpenCodeHarness)).saveTo(directory)
    return directory


def configured(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"library": "library"}})
    config.save()
    writeAgentConfig(tmp_path)
    return config


def splitHostResources(tmp_path):
    config = Config.load(tmp_path / "host" / "config.json")
    config.update({
        "paths": {
            "library": "../knowledge",
            "state": "../state.json",
            "logs": "../logs",
        },
    })
    config.save()
    writeAgentConfig(tmp_path)
    return config


def test_workflow_policy_marks_host_resources_as_protected_execution_roots(tmp_path):
    config = configured(tmp_path)
    agentConfig = AgentConfig.loadFrom(
        AgentConfig.adapterDirectory(), impl=OpenCodeHarness,
    )
    policy = WorkflowPolicyAssembler(
        configFile=config.configFile,
        statePath=config.getPath("state"),
        logsPath=config.getPath("logs"),
        artifactPath=config.getPath("artifacts"),
        agentConfig=agentConfig,
        agentDirectory=AgentConfig.adapterDirectory(),
    ).assemble(WorkflowTarget(libraryRoot=config.getPath("library")))
    assert {
        config.getPath("library").resolve(),
        config.configFile.resolve(),
        config.getPath("state").resolve(),
        config.getPath("logs").resolve(),
        config.getPath("artifacts").resolve(),
        AgentConfig.adapterDirectory(),
    } <= set(policy.protected_roots)


@pytest.mark.parametrize("resource", ["state", "logs", "config", "agent"])
def test_material_and_mounts_cannot_cover_non_material_host_resources(tmp_path, resource):
    config = splitHostResources(tmp_path)
    material = tmp_path / "material"
    material.mkdir()
    if resource == "state":
        config.update({"paths": {"state": str(material / "state.json")}})
    elif resource == "logs":
        config.update({"paths": {"logs": str(material / "logs")}})
    elif resource == "agent":
        material = AgentConfig.adapterDirectory()
    else:
        material = config.configFile.parent
    with pytest.raises(ValueError, match="protected resource"):
        validateWorkflowResources(
            config, [material], config.getPath("library"),
        )
