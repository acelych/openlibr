"""Declare the interpreter, libraries, packages and adapter resources a client needs."""

from __future__ import annotations

import importlib.util
from collections.abc import Mapping
import os
from pathlib import Path
import platform
import ssl
import sys
import sysconfig

from openlibr import agent as agentPackage


class ClientResources:
    """Own the exact host resources the OpenLibr client needs at run time.

    The declarations are read-only grants for the sandbox whitelist. They are
    derived from the current interpreter (``sys.executable`` and ``sysconfig``)
    and known system locations; no repository root, ``/``, ``/usr``, host HOME
    or agent-owned directory is granted wholesale.
    """

    _DEPENDENCIES = ("yaml", "pyfiglet")
    _DYNAMIC_LOADERS = {
        "x86_64": "ld-linux-x86-64.so.2",
        "aarch64": "ld-linux-aarch64.so.1",
        "armv7l": "ld-linux-armhf.so.3",
        "armv6l": "ld-linux-armhf.so.3",
        "i386": "ld-linux.so.2",
        "i686": "ld-linux.so.2",
        "ppc64le": "ld64.so.2",
        "s390x": "ld64.so.2",
        "riscv64": "ld-linux-riscv64-lp64d.so.1",
    }

    def __init__(self) -> None:
        self._package = Path(__file__).resolve().parents[1]
        self._agent_package = Path(agentPackage.__file__).resolve().parent

    def runtimePaths(
        self, impl: type, environment: Mapping[str, str],
    ) -> list[tuple[Path, bool]]:
        """Declare the host resources this client needs to run an Agent.

        Workflow-owned inputs (materials and the task directory) are granted by
        the workflow itself; this method only knows the interpreter, libraries,
        packages and the selected product's runtime.
        """
        entries: list[tuple[Path, bool]] = []
        for path in self.readOnlyPaths():
            self._append(entries, Path(path), False)
        for path, writable in impl.runtimePaths(environment):
            self._append(entries, Path(path), writable)
        return entries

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
        """Declare interpreter, loader, libraries, packages and system files.

        Adapter-specific runtime resources are selected explicitly by the
        application assembly, not mechanically converted from static
        declarations.
        """
        candidates = [
            *self._interpreterPaths(),
            *self._libraryPaths(),
            *self._packagePaths(),
            *self._systemExchangeFiles(),
        ]
        return self._existing(candidates)

    def _interpreterPaths(self) -> tuple[Path, ...]:
        executable = Path(sys.executable)
        paths = [executable]
        try:
            resolved = executable.resolve()
        except OSError:
            resolved = None
        if resolved is not None:
            paths.append(resolved)
            prompted = executable.parent / "python"
            if prompted != executable and prompted.is_file():
                try:
                    sameInterpreter = prompted.resolve() == resolved
                except OSError:
                    sameInterpreter = False
                if sameInterpreter:
                    paths.append(prompted)
        return tuple(paths)

    def _libraryPaths(self) -> tuple[Path, ...]:
        paths: list[Path] = []
        for name in ("stdlib", "platstdlib", "purelib", "platlib"):
            value = sysconfig.get_path(name)
            if value:
                paths.append(Path(value))
        for name in ("LIBDIR", "LIBPL"):
            value = sysconfig.get_config_var(name)
            if isinstance(value, str) and value:
                paths.append(Path(value))
        paths.append(Path(sys.base_prefix) / "lib")
        paths.append(Path(sys.prefix) / "lib")
        multiarch = sysconfig.get_config_var("MULTIARCH")
        if isinstance(multiarch, str) and multiarch:
            systemLibraries = Path("/lib") / multiarch
            if systemLibraries.exists():
                paths.append(systemLibraries)
        paths.extend(self._loaderPaths(multiarch))
        return tuple(paths)

    def _loaderPaths(self, multiarch: object) -> tuple[Path, ...]:
        loader = self._DYNAMIC_LOADERS.get(platform.machine())
        if loader is None:
            return ()
        candidates = [
            Path("/lib64") / loader,
            Path("/lib") / loader,
        ]
        if isinstance(multiarch, str) and multiarch:
            candidates.append(Path("/lib") / multiarch / loader)
        return tuple(candidates)

    def _packagePaths(self) -> tuple[Path, ...]:
        return (
            self._package,
            self._agent_package,
            *self._dependencyPackages(),
        )

    def _systemExchangeFiles(self) -> tuple[Path, ...]:
        paths: list[Path] = []
        verify = ssl.get_default_verify_paths()
        for value in (verify.cafile, verify.capath):
            if value:
                paths.append(Path(value))
        for value in (
            "/etc/resolv.conf",
            "/etc/hosts",
            "/etc/nsswitch.conf",
            "/etc/gai.conf",
            "/etc/localtime",
        ):
            paths.append(Path(value))
        return tuple(paths)

    def _dependencyPackages(self) -> tuple[Path, ...]:
        """Return installed dependency package locations."""
        paths: list[Path] = []
        for name in self._DEPENDENCIES:
            try:
                spec = importlib.util.find_spec(name)
            except (ImportError, ValueError):
                spec = None
            if spec is None or spec.origin is None:
                continue
            path = Path(spec.origin).resolve()
            if path.name == "__init__.py":
                path = path.parent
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

    @staticmethod
    def _append(
        entries: list[tuple[Path, bool]], path: Path, writable: bool,
    ) -> None:
        for existing, existingWritable in entries:
            if existing != path:
                continue
            if existingWritable != writable:
                raise ValueError(
                    "Conflicting workflow path authorization: " + str(path)
                )
            return
        entries.append((path, writable))

    @staticmethod
    def _existing(paths) -> tuple[Path, ...]:
        unique: list[Path] = []
        for path in paths:
            candidate = Path(path)
            if not candidate.exists() or candidate in unique:
                continue
            unique.append(candidate)
        return tuple(unique)
