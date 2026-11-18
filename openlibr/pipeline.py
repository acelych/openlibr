"""Public application assembly entries from Config to Agent."""

from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
from typing import Iterable

from openlibr.agent import (
    Agent,
    AgentConfig,
    AgentRuntime,
    EnvironmentPolicy,
    HarnessConfig,
    ModelSpec,
)

from .assembly.client import ClientResources
from .assembly.harness import HarnessAssembler, HarnessOverrides
from .assembly.workflow import WorkflowAssembly
from .config import Config


__all__ = [
    "agentConfigFromConfig",
    "assembleHarnessConfig",
    "clientPythonPath",
    "createAgent",
    "createWorkflowAgent",
    "listHarnessModels",
    "validateWorkflowResources",
]


def createAgent(
    config: Config, *, projectDirectory: Path | None = None,
    overrides: dict | None = None, environmentPolicy: EnvironmentPolicy | None = None,
    agentDirectory: Path | str | None = None,
    implementations: Mapping[str, type] | None = None,
) -> Agent:
    """Bootstrap one standalone Agent from the Agent-owned configuration."""
    overrides = HarnessOverrides(overrides)
    selected = config.harness
    if selected is None:
        raise ValueError("OpenLibr harness is not configured")
    impl = (
        config.implementations if implementations is None else implementations
    ).get(selected)
    if not isinstance(impl, type):
        raise ValueError(f"Unknown OpenLibr harness: {selected}")
    agentConfig = AgentConfig.open(agentDirectory, impl=impl)
    builder = agentConfig.toBuilder()
    builder.paths.adapter(AgentConfig.adapterDirectory(agentDirectory))
    workspace = (
        projectDirectory if projectDirectory is not None
        else overrides.options.get("workDirectory")
        if "workDirectory" in overrides
        else config.getPath("workDirectory")
    )
    if workspace is not None:
        builder.paths.workspace(workspace)
    if environmentPolicy is not None:
        builder.exec.policy(environmentPolicy)
    harness = HarnessAssembler(agentConfig)
    harness.apply(builder, overrides)
    selector = (
        overrides.options["model"] if "model" in overrides else config.model
    )
    if selector is not None:
        builder.model(harness.model(selector))
    return Agent(builder)


def assembleHarnessConfig(
    config: Config, *, agentDirectory: Path | str | None = None,
    implementations: Mapping[str, type] | None = None,
) -> HarnessConfig:
    """Return the single adapter loaded from the Agent configuration."""
    selected = config.harness
    if selected is None:
        raise ValueError("OpenLibr harness is not configured")
    impl = (
        config.implementations if implementations is None else implementations
    ).get(selected)
    if not isinstance(impl, type):
        raise ValueError(f"Unknown OpenLibr harness: {selected}")
    group = AgentConfig.open(agentDirectory, impl=impl).harness
    if group is None:
        raise ValueError(
            "Agent configuration must contain one harness implementation"
        )
    return group


def agentConfigFromConfig(
    config: Config, *, agentDirectory: Path | str | None = None,
    implementations: Mapping[str, type] | None = None,
) -> AgentConfig:
    """Return the Agent-owned static configuration.

    The result carries no discovered model catalog and opens no execution
    resources.  OpenLibr's default model selection is not written back.
    """
    selected = config.harness
    if selected is None:
        raise ValueError("OpenLibr harness is not configured")
    impl = (
        config.implementations if implementations is None else implementations
    ).get(selected)
    if not isinstance(impl, type):
        raise ValueError(f"Unknown OpenLibr harness: {selected}")
    return AgentConfig.open(agentDirectory, impl=impl)


def listHarnessModels(
    config: Config, *, agentDirectory: Path | str | None = None,
    implementations: Mapping[str, type] | None = None,
    runtime: AgentRuntime | None = None,
) -> list[ModelSpec]:
    """Discover the Agent configuration catalog and refresh its cache."""
    selected = config.harness
    if selected is None:
        raise ValueError("OpenLibr harness is not configured")
    impl = (
        config.implementations if implementations is None else implementations
    ).get(selected)
    if not isinstance(impl, type):
        raise ValueError(f"Unknown OpenLibr harness: {selected}")
    return list(
        AgentConfig.open(agentDirectory, impl=impl)
        .refreshModels(agentDirectory, runtime=runtime)
        .specs
    )


def clientPythonPath() -> str:
    """Return the package parents needed to run ``python -m openlibr``."""
    return ClientResources().pythonPath()


def validateWorkflowResources(
    config: Config,
    materialPaths: Iterable[Path] = (),
    libraryRoot: Path | None = None,
    *,
    agentDirectory: Path | str | None = None,
    implementations: Mapping[str, type] | None = None,
    environment: Mapping[str, str] | None = None,
) -> None:
    """Preflight one workflow invocation before opening its run resources."""
    environment = dict(os.environ) if environment is None else environment
    selected = config.harness
    if selected is None:
        raise ValueError("OpenLibr harness is not configured")
    impl = (
        config.implementations if implementations is None else implementations
    ).get(selected)
    if not isinstance(impl, type):
        raise ValueError(f"Unknown OpenLibr harness: {selected}")
    WorkflowAssembly(
        config,
        AgentConfig.open(agentDirectory, impl=impl),
        agentDirectory=agentDirectory,
        environment=environment,
    ).prepare(
        materialPaths=materialPaths, libraryRoot=libraryRoot,
    )


def createWorkflowAgent(
    config: Config,
    workDirectory: Path,
    materialPaths: Iterable[Path] = (),
    taskDirectory: Path | None = None,
    libraryRoot: Path | None = None,
    *,
    agentDirectory: Path | str | None = None,
    implementations: Mapping[str, type] | None = None,
    environment: Mapping[str, str] | None = None,
) -> Agent:
    """Create one Agent with the protected workflow environment."""
    environment = dict(os.environ) if environment is None else environment
    selected = config.harness
    if selected is None:
        raise ValueError("OpenLibr harness is not configured")
    impl = (
        config.implementations if implementations is None else implementations
    ).get(selected)
    if not isinstance(impl, type):
        raise ValueError(f"Unknown OpenLibr harness: {selected}")
    return WorkflowAssembly(
        config,
        AgentConfig.open(agentDirectory, impl=impl),
        agentDirectory=agentDirectory,
        environment=environment,
    ).create(
        workDirectory=workDirectory,
        materialPaths=materialPaths,
        taskDirectory=taskDirectory,
        libraryRoot=libraryRoot,
    )
