"""Public application assembly entries from Config to Agent."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from openlibr.agent import (
    Agent,
    AgentConfigBuilder,
    ModelConfig,
    ModelSpec,
)

from .config import Config
from .workflows.client import ClientResources
from .workflows.invocation import createWorkflowAgent, validateWorkflowResources


__all__ = [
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
    builder = AgentConfigBuilder.loadFrom(Config.agentDirectory(), impl=impl)
    builder.env.workspace(projectDirectory if projectDirectory is not None else workspace)
    if environment:
        builder.env.env_vals.update(environment)
    if options:
        builder.harness.options(options)
    if selector is not None:
        builder.model(impl.parseModel(selector))
    return Agent(builder)


def listHarnessModels(
    config: Config,
    *,
    implementations: Mapping[str, type] | None = None,
) -> list[ModelSpec]:
    """Validate the business model and refresh the management catalog."""
    impl = config.harnessImplementation(implementations)
    builder = AgentConfigBuilder.loadFrom(Config.agentDirectory(), impl=impl)
    candidate = AgentConfigBuilder(builder)
    if config.model is not None:
        candidate.model(impl.parseModel(config.model))
    candidate.validate()
    return list(ModelConfig.refresh(builder.directory() / "models.json", builder).specs)


def clientPythonPath() -> str:
    """Return the package parents needed to run ``python -m openlibr``."""
    return ClientResources().pythonPath()
