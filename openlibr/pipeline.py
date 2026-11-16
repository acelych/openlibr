"""Public application assembly entries from Config to Agent."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Iterable

from openlibr.agent import (
    Agent,
    AgentConfig,
    EnvironmentPolicy,
    HarnessConfig,
    ModelSpec,
)

from .assembly.client import ClientResources
from .assembly.harness import (
    AgentProvider, HarnessAssembler, HarnessOverrides, HarnessProducts,
)
from .assembly.workflow import WorkflowAssembly
from .config import Config


__all__ = [
    "agentConfigFromConfig",
    "assembleHarnessConfig",
    "clientPythonPath",
    "createAgent",
    "createWorkflowAgent",
    "environmentPolicyFromConfig",
    "listHarnessModels",
    "providerValue",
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
    agentConfig = AgentConfig.open(
        agentDirectory,
        implementations=(
            HarnessProducts.mapping()
            if implementations is None else implementations
        ),
    )
    builder = agentConfig.toBuilder()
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
    group = AgentConfig.open(
        agentDirectory,
        implementations=(
            HarnessProducts.mapping()
            if implementations is None else implementations
        ),
    ).harness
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
    return AgentConfig.open(
        agentDirectory,
        implementations=(
            HarnessProducts.mapping()
            if implementations is None else implementations
        ),
    )


def listHarnessModels(
    config: Config, *, agentDirectory: Path | str | None = None,
    implementations: Mapping[str, type] | None = None,
) -> list[ModelSpec]:
    """Discover the Agent configuration catalog and refresh its cache."""
    return list(AgentConfig.open(
        agentDirectory,
        implementations=(
            HarnessProducts.mapping()
            if implementations is None else implementations
        ),
    ).refreshModels().specs)


def environmentPolicyFromConfig(
    config: Config, *, agentDirectory: Path | str | None = None,
    implementations: Mapping[str, type] | None = None,
) -> EnvironmentPolicy:
    """Return the Agent-owned execution policy."""
    return AgentConfig.open(
        agentDirectory,
        implementations=(
            HarnessProducts.mapping()
            if implementations is None else implementations
        ),
    ).exec


def clientPythonPath() -> str:
    """Return the package parents needed to run ``python -m openlibr``."""
    return ClientResources().pythonPath()


def providerValue(value):
    """Accept one configured provider object with an explicit provider id."""
    return AgentProvider.parse(value)


def validateWorkflowResources(
    config: Config,
    materialPaths: Iterable[Path] = (),
    libraryRoot: Path | None = None,
    *,
    agentDirectory: Path | str | None = None,
    implementations: Mapping[str, type] | None = None,
) -> None:
    """Preflight one workflow invocation before opening its run resources."""
    WorkflowAssembly(
        config,
        AgentConfig.open(
            agentDirectory,
            implementations=(
                HarnessProducts.mapping()
                if implementations is None else implementations
            ),
        ),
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
) -> Agent:
    """Create one Agent with the protected workflow environment."""
    return WorkflowAssembly(
        config,
        AgentConfig.open(
            agentDirectory,
            implementations=(
                HarnessProducts.mapping()
                if implementations is None else implementations
            ),
        ),
    ).create(
        workDirectory=workDirectory,
        materialPaths=materialPaths,
        taskDirectory=taskDirectory,
        libraryRoot=libraryRoot,
    )
