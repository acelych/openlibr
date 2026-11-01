"""Downstream explicitly declares resources upstream exec no longer projects."""

import os
from pathlib import Path
import sys

import pytest

from openlibr import Config
from openlibr import bootstrap


pytestmark = pytest.mark.unit


def test_workflow_policy_declares_python_libraries_and_packages_only(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {"library": "library"},
        "executionEnvironment": {"mode": "sandbox"},
    })
    policy = bootstrap._workflowPolicy(
        config, config.getPath("library"), (),
    )
    declared = set(policy.readOnlyPaths)
    for name in ("openlibr", "agent", "yaml"):
        module = __import__(name)
        assert Path(module.__file__).resolve().parent in declared
    assert Path(sys.executable) in declared
    assert Path(sys.executable).resolve() in declared
    assert any(path.name == "lib" for path in declared)
    assert Path(__file__).resolve().parents[2] not in declared


def test_client_python_path_contains_package_and_dependency_parents():
    roots = bootstrap.clientPythonPath().split(os.pathsep)
    for name in ("openlibr", "agent", "yaml"):
        module = __import__(name)
        assert str(Path(module.__file__).resolve().parent.parent) in roots
