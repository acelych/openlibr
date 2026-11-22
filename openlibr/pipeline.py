"""Public application assembly entries from Config to Agent."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from openlibr.agent import (
    Agent,
    AgentConfig,
    EnvConfig,
    HarnessConfig,
    ModelSpec,
)

from .config import Config
from .workflows.client import ClientResources
from .workflows.invocation import createWorkflowAgent, validateWorkflowResources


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
    config: Config, *, projectDirectory: str | Path | None = None,
    overrides: dict | None = None,
    implementations: Mapping[str, type] | None = None,
) -> Agent:
    """Bootstrap one standalone Agent from the Agent-owned configuration."""
    if overrides is not None and not isinstance(overrides, dict):
        raise TypeError("Harness overrides must be a mapping")
    options = dict(overrides or {})
    workspace = options.pop("workspace", config.getPath("workspace"))
    selector = options.pop("model", config.model)
    environment = options.pop("environment", None)
    if environment is not None and not isinstance(environment, dict):
        raise TypeError("environment overrides must be a mapping")

    impl = config.harnessImplementation(implementations)
    builder = AgentConfig.open(impl=impl).toBuilder()
    builder.env.workspace(projectDirectory if projectDirectory is not None else workspace)
    if environment:
        builder.env.env_vals.update(environment)
    if options:
        builder.harness.options(options)
    if selector is not None:
        builder.model(impl.parseModel(selector))
    return Agent(builder)


def assembleHarnessConfig(
    config: Config,
    implementations: Mapping[str, type] | None = None,
) -> HarnessConfig:
    """Return the single adapter loaded from the Agent configuration."""
    group = agentConfigFromConfig(config, implementations).harness
    if group is None:
        raise ValueError(
            "Agent configuration must contain one harness implementation"
        )
    return group


def agentConfigFromConfig(
    config: Config,
    implementations: Mapping[str, type] | None = None,
) -> AgentConfig:
    """Return the Agent-owned static configuration.

    The result carries no discovered model catalog and opens no execution
    resources.  OpenLibr's default model selection is not written back.
    """
    return AgentConfig.open(impl=config.harnessImplementation(implementations))


def listHarnessModels(
    config: Config,
    *,
    implementations: Mapping[str, type] | None = None,
    environment: EnvConfig | None = None,
) -> list[ModelSpec]:
    """Discover the Agent configuration catalog and refresh its cache.

    ``environment`` is the complete explicit EnvConfig used for discovery;
    omitting it keeps the configuration's own environment. OpenLibr's default
    model selection is not written back.
    """
    settings = agentConfigFromConfig(config, implementations)
    return list(settings.refreshModels(environment).specs)


def clientPythonPath() -> str:
    """Return the package parents needed to run ``python -m openlibr``."""
    return ClientResources().pythonPath()
