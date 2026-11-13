"""Verify that no workflow path overlaps its protected resources."""

from __future__ import annotations

from pathlib import Path

from openlibr.agent import EnvironmentPolicy
from openlibr.agent.exec import BindingTargets

from .snapshot import ConfigSnapshot
from .target import WorkflowTarget


class WorkflowIsolation:
    """Assert the isolation of one workflow target and its execution policy."""

    def __init__(self, snapshot: ConfigSnapshot) -> None:
        self._snapshot = snapshot

    def verify(
        self, target: WorkflowTarget, policy: EnvironmentPolicy,
    ) -> None:
        if policy.mode != "sandbox":
            raise ValueError(
                "Workflow execution requires sandbox mode; "
                "host mode cannot isolate the knowledge library"
            )
        roots = policy.protected_roots or (target.libraryRoot,)
        for name, value in self._snapshot.paths().items():
            if name == "library" or value is None:
                continue
            self._outside(
                "paths." + name,
                self._snapshot.resolvePath(value),
                target.libraryRoot,
            )
        for path in policy.read_only_paths:
            self._outsideRoots(
                "readOnlyPaths entry", path, roots, target.libraryRoot,
            )
        for path in policy.writable_paths:
            self._outsideRoots(
                "writablePaths entry", path, roots, target.libraryRoot,
            )
        for path in policy.runtime_paths:
            self._outsideRoots(
                "runtimePaths entry", path, roots, target.libraryRoot,
            )
        self._outsideRoots(
            "Temporary directory", policy.temp_root, roots, target.libraryRoot,
        )
        bindingTargets = BindingTargets(
            home=policy.temp_root,
            workspace=(
                target.workDirectory
                if target.workDirectory is not None else policy.temp_root
            ),
            run=policy.temp_root,
        )
        for binding in policy.bindings:
            self._outsideRoots(
                "binding source", binding.source, roots, target.libraryRoot,
            )
            bindingTarget = bindingTargets.resolve(binding.target)
            if bindingTarget is not None:
                self._outsideRoots(
                    "binding target", bindingTarget, roots, target.libraryRoot,
                )
        for material in target.materials:
            self._outsideRoots(
                "Material path", material, roots, target.libraryRoot,
            )
            self._notWithin("Temporary directory", policy.temp_root, material)
            self._disjoint(
                "Artifact directory", policy.artifact_directory, material,
            )
            for path in policy.writable_paths:
                self._disjoint("Writable path", path, material)
            for binding in policy.bindings:
                if not binding.writable:
                    continue
                self._disjoint(
                    "Writable binding source", binding.source, material,
                )
                bindingTarget = bindingTargets.resolve(binding.target)
                if bindingTarget is not None:
                    self._disjoint(
                        "Writable binding target", bindingTarget, material,
                    )
            if target.workDirectory is not None:
                self._disjoint(
                    "Workspace", target.workDirectory, material,
                )
            if target.taskDirectory is not None:
                self._disjoint(
                    "Task metadata directory", target.taskDirectory, material,
                )
        if target.workDirectory is not None:
            self._outsideRoots(
                "Workspace", target.workDirectory, roots, target.libraryRoot,
            )
        if target.taskDirectory is not None:
            self._outsideRoots(
                "Task metadata directory", target.taskDirectory, roots,
                target.libraryRoot,
            )

    def _outside(self, label: str, path: Path, libraryRoot: Path) -> None:
        self._outsideRoots(label, path, (libraryRoot,), libraryRoot)

    def _outsideRoots(
        self, label: str, path: Path, roots: tuple[Path, ...],
        libraryRoot: Path,
    ) -> None:
        resolved = self._resolved(path)
        for root in roots:
            if not self._overlaps(resolved, self._resolved(root)):
                continue
            if self._resolved(root) == self._resolved(libraryRoot):
                raise ValueError(
                    f"{label} must not overlap the knowledge library: {resolved}"
                )
            raise ValueError(
                f"{label} must not overlap protected resource {root}: {resolved}"
            )

    def _disjoint(self, label: str, path: Path, material: Path) -> None:
        resolved = self._resolved(path)
        if self._overlaps(resolved, material):
            raise ValueError(
                f"{label} must not overlap material directory: {resolved}"
            )

    def _notWithin(self, label: str, path: Path, material: Path) -> None:
        resolved = self._resolved(path)
        root = self._resolved(material)
        if resolved == root or resolved.is_relative_to(root):
            raise ValueError(
                f"{label} must not be inside material directory: {resolved}"
            )

    @staticmethod
    def _resolved(path: Path) -> Path:
        try:
            return Path(path).expanduser().resolve()
        except OSError:
            return Path(path).expanduser().absolute()

    @staticmethod
    def _overlaps(path: Path, root: Path) -> bool:
        return (
            path == root or path.is_relative_to(root)
            or root.is_relative_to(path)
        )
