"""Prepare the protected environment of one workflow invocation."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from openlibr.agent import Agent, EnvironmentPolicy

from ..config import Config
from .agent import AgentConfiguration
from .isolation import WorkflowIsolation
from .protection import WorkflowPolicyAssembler
from .snapshot import ConfigSnapshot
from .target import WorkflowTarget


class WorkflowAssembly:
    """Own one frozen Config snapshot for a whole workflow invocation."""

    def __init__(self, config: Config) -> None:
        self._snapshot = ConfigSnapshot(config)
        self._configuration = AgentConfiguration(self._snapshot)
        self._policies = WorkflowPolicyAssembler(self._snapshot)
        self._isolation = WorkflowIsolation(self._snapshot)

    def prepare(
        self, workDirectory: Path | None = None,
        materialPaths: Iterable[Path] = (),
        taskDirectory: Path | None = None,
        libraryRoot: Path | None = None,
    ) -> tuple[WorkflowTarget, EnvironmentPolicy]:
        target = WorkflowTarget(
            self._snapshot,
            workDirectory=workDirectory,
            materialPaths=materialPaths,
            taskDirectory=taskDirectory,
            libraryRoot=libraryRoot,
        )
        policy = self._policies.assemble(target)
        self._isolation.verify(target, policy)
        return target, policy

    def create(
        self, workDirectory: Path,
        materialPaths: Iterable[Path] = (),
        taskDirectory: Path | None = None,
        libraryRoot: Path | None = None,
    ) -> Agent:
        target, policy = self.prepare(
            workDirectory=workDirectory,
            materialPaths=materialPaths,
            taskDirectory=taskDirectory,
            libraryRoot=libraryRoot,
        )
        return self._configuration.create(
            projectDirectory=target.workDirectory,
            environmentPolicy=policy,
        )
