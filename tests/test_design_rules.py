"""Objective design-rule checks for production Python sources.

This test has no production counterpart on purpose.  It scans the source tree
with ``ast`` and compares the current violations with a committed Python
baseline, so legacy debt stays visible without blocking new work.  The baseline
is deliberately a test module rather than JSON: it is code reviewed alongside
the rules, and failures are plain pytest assertion text.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from .design_rules_baseline import BASELINE_VIOLATIONS

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOTS = ("openlibr", "libview/backend/libview")
EXCLUDED_PARTS = frozenset({"__pycache__", "build", "dist", "tests"})
INITIALIZING_METHODS = frozenset({"__init__", "__post_init__"})

# Inherited method names are dictated by standard-library or third-party base
# classes and cannot follow the project's lowerCamel rule.  Keep the allowlist
# explicit and scoped to the owning class so a new internal snake_case method
# is still reported.
EXTERNAL_OVERRIDE_METHODS: dict[str, frozenset[str]] = {
    "Handler": frozenset({"do_GET", "do_POST", "log_message"}),
    "_NoRedirect": frozenset({"redirect_request"}),
    "_Parser": frozenset({"format_help", "print_help"}),
    "_Dumper": frozenset({"represent_str"}),
}

CLASS_NAME = re.compile(r"^_?[A-Z][A-Za-z0-9]*$")
METHOD_NAME = re.compile(r"^_?[a-z][A-Za-z0-9]*$")
FIELD_NAME = re.compile(r"^_?[a-z][a-z0-9_]*$")


def is_dunder(name: str) -> bool:
    return len(name) > 4 and name.startswith("__") and name.endswith("__")


def source_files(root: Path, source_roots: tuple[str, ...]) -> list[Path]:
    files: set[Path] = set()
    for relative_root in source_roots:
        for path in (root / relative_root).rglob("*.py"):
            if not EXCLUDED_PARTS.intersection(path.relative_to(root).parts):
                files.add(path)
    return sorted(files)


def relative_name(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def has_property_decorator(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for decorator in node.decorator_list:
        if isinstance(decorator, ast.Name) and decorator.id == "property":
            return True
        if isinstance(decorator, ast.Attribute) and decorator.attr == "property":
            return True
    return False


def enclosing_scope(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> str:
    function_name = "<module>"
    current = parents.get(node)
    while current is not None:
        if isinstance(current, ast.ClassDef):
            return current.name
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function_name = current.name
        current = parents.get(current)
    return function_name


def field_targets(target: ast.AST) -> list[str]:
    if (
        isinstance(target, ast.Attribute)
        and isinstance(target.value, ast.Name)
        and target.value.id in {"self", "cls"}
    ):
        return [target.attr]
    if isinstance(target, (ast.Tuple, ast.List)):
        names: list[str] = []
        for element in target.elts:
            names.extend(field_targets(element))
        return names
    if isinstance(target, ast.Starred):
        return field_targets(target.value)
    return []


def class_methods(node: ast.ClassDef) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [
        child
        for child in node.body
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]


def is_dataclass(node: ast.ClassDef) -> bool:
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(target, ast.Name) and target.id == "dataclass":
            return True
        if isinstance(target, ast.Attribute) and target.attr == "dataclass":
            return True
    return False


def has_behavior(node: ast.ClassDef) -> bool:
    return bool(class_methods(node))


def assigned_field_names(method: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    names: set[str] = set()
    for child in ast.walk(method):
        if isinstance(child, ast.Assign):
            targets = child.targets
        elif isinstance(child, (ast.AnnAssign, ast.AugAssign)):
            targets = [child.target]
        else:
            continue
        for target in targets:
            names.update(field_targets(target))
    return names


def temporary_fields(node: ast.ClassDef) -> set[str]:
    methods = class_methods(node)
    established = {
        child.target.id
        for child in node.body
        if isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name)
    }
    for method in methods:
        if method.name in INITIALIZING_METHODS:
            established.update(assigned_field_names(method))

    violations: set[str] = set()
    for method in methods:
        if method.name in INITIALIZING_METHODS:
            continue
        for name in assigned_field_names(method):
            if name not in established:
                violations.add(name)
    return violations


def collect_violations(
    root: Path = ROOT, source_roots: tuple[str, ...] = SOURCE_ROOTS
) -> set[tuple[str, str, str, str]]:
    violations: set[tuple[str, str, str, str]] = set()
    for path in source_files(root, source_roots):
        file_name = relative_name(path, root)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=file_name)
        parents: dict[ast.AST, ast.AST] = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[child] = node

        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                if not CLASS_NAME.match(node.name):
                    violations.add(
                        (file_name, enclosing_scope(node, parents), "class-name", node.name)
                    )
                if is_dataclass(node) and not has_behavior(node):
                    violations.add(
                        (file_name, enclosing_scope(node, parents), "bare-dataclass", node.name)
                    )
                for name in temporary_fields(node):
                    violations.add((file_name, node.name, "temp-field", name))
                continue

            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if isinstance(parents.get(node), ast.ClassDef):
                    owner = parents[node].name
                    if is_dunder(node.name) or has_property_decorator(node):
                        continue
                    if node.name in EXTERNAL_OVERRIDE_METHODS.get(owner, frozenset()):
                        continue
                    if owner.endswith("Builder") and FIELD_NAME.match(node.name):
                        continue
                    if not METHOD_NAME.match(node.name):
                        violations.add((file_name, owner, "method-name", node.name))
                elif enclosing_scope(node, parents) == "<module>":
                    if (
                        file_name.startswith("openlibr/cli/")
                        and node.name.startswith("_")
                        and not is_dunder(node.name)
                    ):
                        violations.add(
                            (file_name, "<module>", "cli-private-function", node.name)
                        )
                continue

            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    for name in field_targets(target):
                        if not is_dunder(name) and not FIELD_NAME.match(name):
                            violations.add(
                                (file_name, enclosing_scope(node, parents), "field-name", name)
                            )
    return violations


def baseline_violations() -> set[tuple[str, str, str, str]]:
    return set(BASELINE_VIOLATIONS)


def format_violations(violations: set[tuple[str, str, str, str]]) -> str:
    return "\n".join(
        f"- file={file_name} scope={scope} symbol={name} rule={rule}"
        for file_name, scope, rule, name in sorted(violations)
    )


def test_no_new_design_rule_violations() -> None:
    baseline = baseline_violations()
    current = collect_violations()
    new_violations = current - baseline
    assert not new_violations, (
        "New design-rule violations were introduced:\n"
        f"{format_violations(new_violations)}\n\n"
        f"Scanned {len(source_files(ROOT, SOURCE_ROOTS))} files against "
        f"{len(baseline)} baseline entries."
    )


def test_checker_is_deterministic() -> None:
    assert collect_violations() == collect_violations()


def test_baseline_entries_are_structured() -> None:
    entries = baseline_violations()
    assert entries
    for entry in entries:
        assert isinstance(entry, tuple)
        assert len(entry) == 4
        assert all(isinstance(value, str) for value in entry)


def scan_fixture(tmp_path: Path, source: str) -> set[tuple[str, str, str, str]]:
    path = tmp_path / "src" / "package" / "module.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return collect_violations(tmp_path, ("src",))


def test_new_naming_violation_fails(tmp_path: Path) -> None:
    violations = scan_fixture(
        tmp_path,
        "class bad_name:\n"
        "    pass\n",
    )
    assert ("src/package/module.py", "<module>", "class-name", "bad_name") in violations


def test_new_bare_dataclass_fails(tmp_path: Path) -> None:
    violations = scan_fixture(
        tmp_path,
        "from dataclasses import dataclass\n\n"
        "@dataclass\n"
        "class Record:\n"
        "    value: int\n",
    )
    assert ("src/package/module.py", "<module>", "bare-dataclass", "Record") in violations


def test_dataclass_with_post_init_is_not_bare(tmp_path: Path) -> None:
    violations = scan_fixture(
        tmp_path,
        "from dataclasses import dataclass\n\n"
        "@dataclass\n"
        "class Record:\n"
        "    value: int\n\n"
        "    def __post_init__(self) -> None:\n"
        "        if self.value < 0:\n"
        "            raise ValueError('value must be non-negative')\n",
    )
    assert ("src/package/module.py", "<module>", "bare-dataclass", "Record") not in violations


def test_new_temporary_field_fails(tmp_path: Path) -> None:
    violations = scan_fixture(
        tmp_path,
        "class Worker:\n"
        "    def __init__(self):\n"
        "        self.ready = True\n\n"
        "    def activate(self):\n"
        "        self.pending = True\n",
    )
    assert ("src/package/module.py", "Worker", "temp-field", "pending") in violations
    assert ("src/package/module.py", "Worker", "temp-field", "ready") not in violations


def test_fixture_scan_is_deterministic(tmp_path: Path) -> None:
    source = (
        "class Worker:\n"
        "    def __init__(self):\n"
        "        self.ready = True\n\n"
        "    def activate(self):\n"
        "        self.pending = True\n"
    )
    assert scan_fixture(tmp_path, source) == scan_fixture(tmp_path, source)
