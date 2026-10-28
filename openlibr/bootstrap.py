"""Ordinary construction, not a factory hierarchy or a running service."""

from copy import deepcopy
from pathlib import Path

from .agent.context import ContextAssembler
from .agent.executor import AgentExecutor
from .config import Config
from .harness.registry import HarnessRegistry
from .harness.exec.environment import EnvironmentPolicy


def createExecutor(
    config: Config, name: str | None = None, *, projectDirectory: Path | None = None,
    overrides: dict | None = None, registry: HarnessRegistry | None = None,
    assembler: ContextAssembler | None = None, environmentPolicy: EnvironmentPolicy | None = None,
) -> AgentExecutor:
    if registry is None:
        from .harness.entry import registry
    settings = Config(config.configFile, config.toDict())
    descriptor = registry.get(name if name is not None else settings.defaultHarness)
    options = deepcopy(overrides or {})
    descriptor.validateOptions(options)

    def buildRuntime():
        return descriptor.build(settings, projectDirectory, deepcopy(options), environmentPolicy)

    return AgentExecutor(assembler if assembler is not None else ContextAssembler(), buildRuntime)
