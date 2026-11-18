"""Protect host resources and derive the read-only workflow policy."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from openlibr.agent import AgentConfig, EnvironmentPolicy

from .client import ClientResources
from .target import WorkflowTarget


class ProtectedResources:
    """Collect host resources a workflow Agent must never see through a mount."""

    def __init__(
        self, *, configFile: Path, statePath: Path | None,
        logsPath: Path | None, artifactPath: Path | None,
        agentConfig: AgentConfig, agentDirectory: Path,
        environment: Mapping[str, str] | None = None,
    ) -> None:
        self._environment = {} if environment is None else dict(environment)
        self._config_file = Path(configFile)
        self._state_path = statePath
        self._logs_path = logsPath
        self._artifact_path = artifactPath
        self._agent_config = agentConfig
        self._agent_directory = Path(agentDirectory)

    def roots(self, libraryRoot: Path) -> tuple[Path, ...]:
        config = self._agent_config
        group = config.harness
        if group is None or group.impl is None:
            raise ValueError(
                "Agent configuration must contain one harness implementation"
            )
        roots = [
            libraryRoot,
            self._config_file,
            self._state_path,
            self._logs_path,
            self._artifact_path,
            self._agent_directory,
        ]
        roots.extend(
            group.impl.protectedPaths(
                group, environment=self._environment,
            )
        )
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

    def __init__(
        self, *, configFile: Path, statePath: Path | None,
        logsPath: Path | None, artifactPath: Path | None,
        agentConfig: AgentConfig, agentDirectory: Path,
        environment: Mapping[str, str] | None = None,
    ) -> None:
        self._agent_config = agentConfig
        self._protected = ProtectedResources(
            configFile=configFile,
            statePath=statePath,
            logsPath=logsPath,
            artifactPath=artifactPath,
            agentConfig=agentConfig,
            agentDirectory=agentDirectory,
            environment=environment,
        )
        self._client = ClientResources()

    def assemble(self, target: WorkflowTarget) -> EnvironmentPolicy:
        policy = EnvironmentPolicy()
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
