"""Objective design-rule checks for production Python sources.

This test has no production counterpart on purpose.  It scans the source tree
with ``ast`` and compares the current violations with a committed baseline, so
legacy debt stays visible without blocking new work.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = Path(__file__).with_name("design_rules_baseline.json")
SOURCE_ROOTS = ("openlibr", "libview/backend/libview")
EXCLUDED_PARTS = frozenset({"__pycache__", "build", "dist", "tests"})

CLASS_NAME = re.compile(r"^_?[A-Z][A-Za-z0-9]*$")
METHOD_NAME = re.compile(r"^_?[a-z][A-Za-z0-9]*$")
FIELD_NAME = re.compile(r"^_?[a-z][a-z0-9_]*$")
BASELINE_KEYS = frozenset({"file", "scope", "rule", "name"})


def is_dunder(name: str) -> bool:
    return len(name) > 4 and name.startswith("__") and name.endswith("__")


def source_files() -> list[Path]:
    files: set[Path] = set()
    for relative_root in SOURCE_ROOTS:
        for path in (ROOT / relative_root).rglob("*.py"):
            if not EXCLUDED_PARTS.intersection(path.relative_to(ROOT).parts):
                files.add(path)
    return sorted(files)


def relative_name(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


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


def collect_violations() -> set[tuple[str, str, str, str]]:
    violations: set[tuple[str, str, str, str]] = set()
    for path in source_files():
        file_name = relative_name(path)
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
                continue

            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if isinstance(parents.get(node), ast.ClassDef):
                    owner = parents[node].name
                    if is_dunder(node.name) or has_property_decorator(node):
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
    document = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    return {
        (entry["file"], entry["scope"], entry["rule"], entry["name"])
        for entry in document["violations"]
    }


def format_violations(violations: set[tuple[str, str, str, str]]) -> str:
    return "\n".join(
        f"- rule={rule} file={file_name} scope={scope} symbol={name}"
        for file_name, scope, rule, name in sorted(violations)
    )


def test_no_new_design_rule_violations() -> None:
    baseline = baseline_violations()
    current = collect_violations()
    new_violations = current - baseline
    assert not new_violations, (
        "New design-rule violations were introduced:\n"
        f"{format_violations(new_violations)}\n\n"
        f"Scanned {len(source_files())} files against {len(baseline)} baseline entries."
    )


def test_checker_is_deterministic() -> None:
    assert collect_violations() == collect_violations()


def test_baseline_entries_are_structured() -> None:
    document = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    entries = document["violations"]
    assert isinstance(entries, list)
    for entry in entries:
        assert isinstance(entry, dict)
        assert set(entry) == BASELINE_KEYS
        assert all(isinstance(entry[key], str) for key in BASELINE_KEYS)
