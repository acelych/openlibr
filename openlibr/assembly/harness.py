"""Load the Agent-owned configuration and prepare one adapter for use."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from openlibr.agent import (
    AgentConfig,
    AgentConfigBuilder,
    Harness,
    ModelSpec,
    ProviderConfig,
)
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness


class HarnessProducts:
    """The application boundary's explicit product-name mapping."""

    _products: dict[str, type[Harness]] = {
        "native": NativeHarness,
        "opencode": OpenCodeHarness,
    }

    @classmethod
    def resolve(cls, name: str) -> type[Harness]:
        if not isinstance(name, str) or not name:
            raise KeyError(name)
        try:
            return cls._products[name]
        except KeyError:
            raise KeyError(name) from None

    @classmethod
    def entries(cls) -> tuple[tuple[str, type[Harness]], ...]:
        return tuple(sorted(cls._products.items()))

    @classmethod
    def mapping(cls) -> dict[str, type[Harness]]:
        """Expose the explicit product-name mapping for config loading."""
        return dict(cls._products)


class HarnessOverrides:
    """Validated explicit overrides for one Agent configuration."""

    def __init__(self, value: dict | None = None) -> None:
        options = deepcopy(value or {})
        if not isinstance(options, dict):
            raise TypeError("Harness overrides must be a mapping")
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

    This object owns only the adapter-facing part of downstream composition:
    rejecting unsupported overrides, converting their JSON values and writing
    them into the root builder's single harness scope. Workspace, model and
    workflow execution policy belong to the downstream decision points that
    call it, so this is not a second Agent composition facade.
    """

    _fixed = frozenset({
        "model", "environment", "workDirectory",
        "executable", "config_file", "provider",
    })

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
        """Write explicit adapter overrides into the given downstream builder."""
        overrides = (
            overrides if isinstance(overrides, HarnessOverrides)
            else HarnessOverrides(overrides)
        )
        if "config_file" in overrides:
            raise ValueError("config_file is not a supported override")
        if "executable" in overrides:
            builder.harness.executable(overrides.options["executable"])
        if "provider" in overrides:
            builder.harness.provider(
                AgentProvider.parse(overrides.options["provider"]),
            )
        if overrides.environment:
            builder.harness.environment.update(overrides.environment)
        if overrides.options:
            options = builder.harness.options
            for key, value in overrides.options.items():
                if key in self._fixed:
                    continue
                options[key] = self._optionValue(value)
            builder.harness.options = options
        return builder

    @staticmethod
    def _optionValue(value):
        """Convert paths into the JSON values harness options accept."""
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, list):
            return [HarnessAssembler._optionValue(item) for item in value]
        if isinstance(value, dict):
            return {
                key: HarnessAssembler._optionValue(item)
                for key, item in value.items()
            }
        return value


class AgentProvider:
    """Parse one explicit provider object, including its required provider id."""

    @staticmethod
    def parse(value):
        if value is None:
            return None
        if isinstance(value, ProviderConfig):
            return value
        if isinstance(value, str):
            raise ValueError(
                "provider must be an object with provider, base_url and an "
                "optional api_key_env; a bare URL cannot identify a provider"
            )
        if not isinstance(value, dict):
            raise ValueError("provider must be an object")
        allowed = {"provider", "base_url", "api_key_env"}
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(f"Unknown provider keys: {sorted(unknown)}")
        provider = value.get("provider")
        if not isinstance(provider, str) or not provider:
            raise ValueError("provider.provider is required")
        baseUrl = value.get("base_url")
        if baseUrl is None:
            raise ValueError("provider.base_url is required")
        return ProviderConfig(
            baseUrl, value.get("api_key_env"), provider=provider,
        )
