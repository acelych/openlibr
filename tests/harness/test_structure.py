"""Dependency and lifecycle boundaries are executable architecture constraints."""

import ast
from importlib.util import resolve_name
from inspect import isabstract
from pathlib import Path
import subprocess
import sys

import pytest

from agent.harness import HarnessRuntime
from agent.harness.entry.opencode import OpenCodeRuntime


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


def module_imports(path, root):
    relative = path.relative_to(root).with_suffix("")
    package = ".".join(("agent", *relative.parts[:-1]))
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            name = "." * node.level + (node.module or "")
            yield resolve_name(name, package) if node.level else name


def test_upstream_dependencies_and_construction_boundary():
    root = Path(__file__).resolve().parents[2] / "agent"
    for file in root.rglob("*.py"):
        dependencies = set(module_imports(file, root))
        assert not any(name == "openlibr" or name.startswith("openlibr.") for name in dependencies), file
        if file.is_relative_to(root / "harness"):
            forbidden = {"agent", "agent.executor", "agent.context", "agent.submission", "agent.bootstrap", "agent.prompts"}
            assert not dependencies.intersection(forbidden), file
        if file.is_relative_to(root / "exec"):
            assert not any(name == "agent" or name.startswith("agent.") and not name.startswith("agent.exec") for name in dependencies), file
    # Ordinary binding may use registry/exec; execution itself communicates only
    # through HarnessRuntime, not through a concrete entry or environment handle.
    dependencies = set(module_imports(root / "executor.py", root))
    assert "agent.harness" in dependencies
    assert not any(name.startswith(("agent.exec", "agent.harness.entry")) for name in dependencies)


def test_execution_facilities_do_not_import_entries_or_runtime():
    package = Path(__file__).resolve().parents[2] / "agent"
    assert (package / "harness" / "entry" / "opencode.py").is_file()
    for file in (package / "exec").glob("*.py"):
        assert all(not name.startswith("agent.harness") for name in module_imports(file, package)), file


@pytest.mark.integration
def test_public_import_is_independent_of_downstream_and_product_registration(tmp_path):
    root = Path(__file__).resolve().parents[2]
    code = '''
import importlib.abc
import sys
class NoApplication(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "openlibr" or fullname.startswith("openlibr."):
            raise ImportError("Upstream must not load the application")
sys.meta_path.insert(0, NoApplication())
sys.path.insert(0, sys.argv[1])
import agent
for name in agent.__all__:
    getattr(agent, name)
assert "agent.harness.entry" not in sys.modules
assert "openlibr" not in sys.modules
assert "RunEnvironment" not in agent.__all__
'''
    result = subprocess.run(
        [sys.executable, "-I", "-c", code, str(root)], cwd=tmp_path,
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr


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
