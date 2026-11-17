"""Load the Agent-owned configuration and prepare one adapter for use."""

from __future__ import annotations

from copy import deepcopy

from openlibr.agent import (
    AgentConfig,
    AgentConfigBuilder,
    Harness,
    ModelSpec,
)
from openlibr.agent.harness import HarnessProducts


__all__ = [
    "HarnessAssembler",
    "HarnessOverrides",
    "HarnessProducts",
]


class HarnessOverrides:
    """Validated explicit overrides for one Agent configuration."""

    _allowed = frozenset({"model", "environment", "workDirectory"})

    def __init__(self, value: dict | None = None) -> None:
        options = deepcopy(value or {})
        if not isinstance(options, dict):
            raise TypeError("Harness overrides must be a mapping")
        unknown = set(options) - self._allowed
        if unknown:
            raise ValueError(
                f"Unsupported Agent overrides: {sorted(unknown)}"
            )
        environment = options.get("environment", {})
        if environment is None:
            environment = {}
        if not isinstance(environment, dict):
            raise TypeError("environment overrides must be a mapping")
        self._options = options
        self._environment = environment

    @property
    def options(self) -> dict:
        return self._options

    @property
    def environment(self) -> dict:
        return self._environment

    def __contains__(self, key: str) -> bool:
        return key in self._options


class HarnessAssembler:
    """Apply explicit adapter overrides to a caller-owned builder.

    Only runtime inputs (model, environment and workspace) are consumed here;
    provider configuration is read from the Agent-owned document.
    """

    def __init__(self, config: AgentConfig) -> None:
        self._config = config

    def model(self, selector: object) -> ModelSpec:
        """Resolve one downstream model selector through the bound adapter."""
        group = self._config.harness
        if group is None or group.impl is None:
            raise ValueError(
                "Agent configuration must contain one harness implementation"
            )
        return group.impl.parseModel(selector)

    def apply(
        self, builder: AgentConfigBuilder,
        overrides: HarnessOverrides | None = None,
    ) -> AgentConfigBuilder:
        """Write explicit runtime overrides into the given builder."""
        overrides = (
            overrides if isinstance(overrides, HarnessOverrides)
            else HarnessOverrides(overrides)
        )
        if overrides.environment:
            builder.environment.update(overrides.environment)
        return builder
