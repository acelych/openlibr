"""Public application assembly entries from Config to Agent."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from openlibr.agent import (
    Agent,
    AgentConfig,
    EnvironmentPolicy,
    HarnessConfig,
    ModelConfig,
)

from .assembly.agent import AgentConfiguration
from .assembly.client import ClientResources
from .assembly.execution import ExecutionPolicyAssembler
from .assembly.harness import HarnessAssembler
from .assembly.snapshot import ConfigSnapshot
from .assembly.workflow import WorkflowAssembly
from .config import Config


__all__ = [
    "agentConfigFromConfig",
    "assembleHarnessConfig",
    "clientPythonPath",
    "createAgent",
    "createWorkflowAgent",
    "environmentPolicyFromConfig",
    "gatewayValue",
    "listHarnessModels",
    "validateWorkflowResources",
]


def createAgent(
    config: Config, name: str | None = None, *, projectDirectory: Path | None = None,
    overrides: dict | None = None, environmentPolicy: EnvironmentPolicy | None = None,
) -> Agent:
    """Bootstrap one Agent from the application Config."""
    return AgentConfiguration(ConfigSnapshot(config)).create(
        name,
        projectDirectory=projectDirectory,
        overrides=overrides,
        environmentPolicy=environmentPolicy,
    )


def assembleHarnessConfig(
    config: Config, name: str | None = None,
) -> HarnessConfig:
    """Prepare one adapter through the shared installation contract."""
    return HarnessAssembler(ConfigSnapshot(config)).assemble(name).config


def agentConfigFromConfig(
    config: Config, name: str | None = None,
) -> AgentConfig:
    """Return the complete static configuration for one adapter.

    The result is prepared for installation inspection but is not Agent-ready:
    it carries no discovered model catalog and opens no execution resources.
    """
    return AgentConfiguration(ConfigSnapshot(config)).builder(name).build()


def listHarnessModels(
    config: Config, name: str | None = None,
) -> list[ModelConfig]:
    """Discover one harness catalog through the same static configuration."""
    return AgentConfiguration(ConfigSnapshot(config)).discover(name)


def environmentPolicyFromConfig(config: Config) -> EnvironmentPolicy:
    """Convert OpenLibr execution settings into an upstream build-time policy."""
    return ExecutionPolicyAssembler(ConfigSnapshot(config)).assemble()


def clientPythonPath() -> str:
    """Return the package parents needed to run ``python -m openlibr``."""
    return ClientResources().pythonPath()


def gatewayValue(value):
    """Accept a configured gateway object or a bare base URL string."""
    return HarnessAssembler.parseGateway(value)


def validateWorkflowResources(
    config: Config,
    materialPaths: Iterable[Path] = (),
    libraryRoot: Path | None = None,
) -> None:
    """Preflight one workflow invocation before opening its run resources."""
    WorkflowAssembly(config).prepare(
        materialPaths=materialPaths, libraryRoot=libraryRoot,
    )


def createWorkflowAgent(
    config: Config,
    workDirectory: Path,
    materialPaths: Iterable[Path] = (),
    taskDirectory: Path | None = None,
    libraryRoot: Path | None = None,
) -> Agent:
    """Create one Agent with the protected workflow environment."""
    return WorkflowAssembly(config).create(
        workDirectory=workDirectory,
        materialPaths=materialPaths,
        taskDirectory=taskDirectory,
        libraryRoot=libraryRoot,
    )
