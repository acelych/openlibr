"""Protect host resources and derive the read-only workflow policy."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from openlibr.agent import EnvironmentPolicy, Harness

from .client import ClientResources
from .execution import ExecutionPolicyAssembler
from .harness import HarnessAssembler
from .snapshot import ConfigSnapshot
from .target import WorkflowTarget


class ProtectedResources:
    """Collect host resources a workflow Agent must never see through a mount."""

    def __init__(self, snapshot: ConfigSnapshot) -> None:
        self._snapshot = snapshot

    def roots(self, libraryRoot: Path) -> tuple[Path, ...]:
        harnesses = HarnessAssembler(self._snapshot)
        roots = [
            libraryRoot,
            self._snapshot.configFile,
            self._snapshot.directory / "agent",
            self._snapshot.getPath("state"),
            self._snapshot.getPath("logs"),
            self._snapshot.getPath("artifacts"),
        ]
        for name in self._snapshot.harnessNames():
            assembled = harnesses.assemble(name)
            roots.extend(Harness.resolve(name).protectedPaths(
                assembled.config, environment=assembled.environment,
            ))
        unique = []
        for root in roots:
            if root is None:
                continue
            resolved = Path(root).expanduser().resolve()
            if resolved not in unique:
                unique.append(resolved)
        return tuple(unique)


class WorkflowPolicyAssembler:
    """Derive the read-only, protected execution policy of a workflow."""

    def __init__(self, snapshot: ConfigSnapshot) -> None:
        self._policies = ExecutionPolicyAssembler(snapshot)
        self._protected = ProtectedResources(snapshot)
        self._client = ClientResources()

    def assemble(self, target: WorkflowTarget) -> EnvironmentPolicy:
        policy = self._policies.assemble()
        writablePaths = policy.writable_paths
        if target.taskDirectory is not None:
            writablePaths = (*writablePaths, target.taskDirectory)
        return replace(
            policy,
            protected_roots=self._protected.roots(target.libraryRoot),
            workspace_access="read-only",
            read_only_paths=(
                *policy.read_only_paths,
                *target.materials,
                *self._client.readOnlyPaths(),
            ),
            writable_paths=writablePaths,
        )
