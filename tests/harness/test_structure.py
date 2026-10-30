"""Dependency and lifecycle boundaries are executable architecture constraints."""

import ast
from inspect import isabstract
from pathlib import Path

import pytest

from openlibr.harness import HarnessRuntime
from openlibr.harness.entry.opencode import OpenCodeRuntime


pytestmark = pytest.mark.unit


def test_single_abstract_runtime_and_shared_lifecycle():
    assert isabstract(HarnessRuntime)
    assert HarnessRuntime.__abstractmethods__ == {"_executeNative"}
    assert not isabstract(OpenCodeRuntime)
    assert OpenCodeRuntime.run is HarnessRuntime.run
    with pytest.raises(TypeError, match="Override _executeNative"):
        class Bypass(HarnessRuntime):
            def run(self):
                pass


def imports(path):
    return [node for node in ast.walk(ast.parse(path.read_text())) if isinstance(node, ast.ImportFrom)]


def test_agent_has_exactly_one_harness_type_and_harness_never_imports_agent():
    package = Path(__file__).resolve().parents[2] / "openlibr"
    dependencies = []
    for file in (package / "agent").glob("*.py"):
        for node in imports(file):
            if node.module and "harness" in node.module.split("."):
                dependencies.extend(alias.name for alias in node.names)
    assert dependencies == ["HarnessRuntime"]
    for file in (package / "harness").rglob("*.py"):
        assert all(not node.module or "agent" not in node.module.split(".") for node in imports(file)), file


def test_execution_facilities_do_not_import_entries_or_runtime():
    package = Path(__file__).resolve().parents[2] / "openlibr" / "harness"
    assert (package / "entry" / "opencode.py").is_file()
    for file in (package / "exec").glob("*.py"):
        assert all(not node.module or not {"entry", "runtime", "agent"}.intersection(node.module.split("."))
                   for node in imports(file)), file


def test_cli_leaves_execution_policy_assembly_to_bootstrap():
    package = Path(__file__).resolve().parents[2] / "openlibr"
    nodes = imports(package / "cli" / "workflows.py")
    assert all(not node.module or "harness" not in node.module.split(".") for node in nodes)
    assert any(node.module == "bootstrap" for node in nodes)


def test_workflow_controller_does_not_import_terminal_rendering():
    package = Path(__file__).resolve().parents[2] / "openlibr"
    tree = ast.parse((package / "workflows" / "controller.py").read_text())
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.extend(node.module.split("."))
    assert not {"yaml", "cli", "channel", "output"}.intersection(modules)
