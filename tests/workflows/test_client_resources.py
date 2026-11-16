"""Downstream explicitly declares resources upstream exec no longer projects."""

import os
from pathlib import Path
import sys

import pytest

from openlibr import Config
from openlibr import pipeline
from openlibr.agent import (
    AgentConfig,
    EnvironmentPolicy,
    HarnessConfig,
    PathConfig,
)
from openlibr.agent.harness.entry import OpenCodeHarness
from openlibr.assembly.protection import WorkflowPolicyAssembler
from openlibr.assembly.target import WorkflowTarget


pytestmark = pytest.mark.unit


def test_workflow_policy_declares_python_libraries_and_packages_only(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"library": "library"}})
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    AgentConfig(
        PathConfig(tmp_path, directory),
        harness=HarnessConfig(OpenCodeHarness, {}),
        exec=EnvironmentPolicy(mode="sandbox", inherit_home=False),
    ).saveTo(directory)
    policy = WorkflowPolicyAssembler(
        configFile=config.configFile,
        statePath=config.getPath("state"),
        logsPath=config.getPath("logs"),
        artifactPath=config.getPath("artifacts"),
        agentConfig=AgentConfig.loadFrom(
            directory, implementations={OpenCodeHarness.name: OpenCodeHarness},
        ),
    ).assemble(
        WorkflowTarget(
            libraryRoot=config.getPath("library"), materialPaths=(),
        ),
    )
    declared = set(policy.read_only_paths)
    for name in ("openlibr", "openlibr.agent", "yaml"):
        module = __import__(name, fromlist=["__file__"])
        assert Path(module.__file__).resolve().parent in declared
    assert Path(sys.executable) in declared
    assert Path(sys.executable).resolve() in declared
    assert any(path.name == "lib" for path in declared)
    assert Path(__file__).resolve().parents[2] not in declared


def test_client_python_path_contains_package_and_dependency_parents():
    roots = pipeline.clientPythonPath().split(os.pathsep)
    for name in ("openlibr", "yaml"):
        module = __import__(name, fromlist=["__file__"])
        assert str(Path(module.__file__).resolve().parent.parent) in roots
    assert str(Path(__import__("openlibr.agent", fromlist=["__file__"]).__file__).resolve().parents[2]) in roots
