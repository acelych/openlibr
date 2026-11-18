"""Prepare the protected environment of one workflow invocation."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Iterable

from openlibr.agent import Agent, AgentConfig, EnvironmentPolicy

from ..config import Config
from .harness import HarnessAssembler
from .isolation import WorkflowIsolation
from .protection import WorkflowPolicyAssembler
from .target import WorkflowTarget


class WorkflowAssembly:
    """Own the explicit OpenLibr values of one workflow invocation."""

    def __init__(
        self, config: Config, agentConfig: AgentConfig, *,
        agentDirectory: str | Path | None = None,
        environment: Mapping[str, str] | None = None,
    ) -> None:
        paths = {
            name: (
                None if value is None else config.resolvePath(value)
            )
            for name, value in config.toDict()["paths"].items()
        }
        self._paths = paths
        self._model = config.model
        self._agent_config = agentConfig
        self._agent_directory = AgentConfig.adapterDirectory(agentDirectory)
        self._environment = {} if environment is None else dict(environment)
        self._harness = HarnessAssembler(agentConfig)
        self._policies = WorkflowPolicyAssembler(
            configFile=config.configFile,
            statePath=paths.get("state"),
            logsPath=paths.get("logs"),
            artifactPath=paths.get("artifacts"),
            agentConfig=agentConfig,
            agentDirectory=self._agent_directory,
            environment=self._environment,
        )
        self._isolation = WorkflowIsolation(resourcePaths=paths)

    def prepare(
        self, workDirectory: Path | None = None,
        materialPaths: Iterable[Path] = (),
        taskDirectory: Path | None = None,
        libraryRoot: Path | None = None,
    ) -> tuple[WorkflowTarget, EnvironmentPolicy]:
        target = WorkflowTarget(
            libraryRoot=(
                libraryRoot if libraryRoot is not None
                else self._paths.get("library")
            ),
            workDirectory=workDirectory,
            materialPaths=materialPaths,
            taskDirectory=taskDirectory,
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
        builder = self._agent_config.toBuilder()
        builder.paths.adapter(self._agent_directory)
        builder.paths.workspace(target.workDirectory)
        if self._environment:
            builder.environment.update(self._environment)
        builder.exec.policy(policy)
        if self._model is not None:
            builder.model(self._harness.model(self._model))
        return Agent(builder)
