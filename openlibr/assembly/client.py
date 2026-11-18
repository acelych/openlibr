"""Declare the interpreter, package and dependency resources a client needs."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys

from openlibr import agent as agentPackage


class ClientResources:
    """Own the resources the OpenLibr client process needs at run time."""

    def __init__(self) -> None:
        self._package = Path(__file__).resolve().parents[1]
        self._agent_package = Path(agentPackage.__file__).resolve().parent

    def pythonPath(self) -> str:
        """Return the package parents needed to run ``python -m openlibr``."""
        roots: list[Path] = []
        packages = (self._package, *self._dependencyPackages())
        for package in packages:
            parent = package.parent
            if parent not in roots:
                roots.append(parent)
        return os.pathsep.join(str(root) for root in roots)

    def readOnlyPaths(self) -> tuple[Path, ...]:
        """Declare the interpreter, its libraries and package resources."""
        candidates = (
            Path(sys.executable),
            Path(sys.executable).resolve(),
            Path(sys.base_prefix) / "lib",
            Path(sys.prefix) / "lib",
            self._package,
            self._agent_package,
            *self._dependencyPackages(),
        )
        paths: list[Path] = []
        for path in candidates:
            if path.exists() and path not in paths:
                paths.append(path)
        return tuple(paths)

    def _dependencyPackages(self) -> tuple[Path, ...]:
        """Return the installed PyYAML package and optional backend resources."""
        import yaml

        paths: list[Path] = []
        for value in getattr(yaml, "__path__", ()):
            path = Path(value).resolve()
            if path.exists() and path not in paths:
                paths.append(path)
        for moduleName in ("yaml._yaml", "_yaml"):
            try:
                spec = importlib.util.find_spec(moduleName)
            except (ImportError, ValueError):
                spec = None
            if spec is None or spec.origin is None:
                continue
            path = Path(spec.origin).resolve()
            if path.name == "__init__.py":
                path = path.parent
            if path.exists() and path not in paths:
                paths.append(path)
        return tuple(paths)
