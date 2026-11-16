"""Select, translate and assemble one adapter from Config settings."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from openlibr.agent import (
    AgentConfigBuilder,
    EnvironmentPolicy,
    GatewayConfig,
    Harness,
    HarnessConfig,
    ModelConfig,
)
from openlibr.agent.harness.entry import NativeHarness, OpenCodeHarness

from .execution import ExecutionPolicyAssembler
from .snapshot import ConfigSnapshot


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


class HarnessOverrides:
    """Validated explicit overrides for one harness assembly."""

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


class AssembledHarness:
    """One adapter installation assembled from the application settings."""

    def __init__(
        self, config: HarnessConfig, modelSelector: object = None,
        environment: dict[str, str] | None = None,
    ) -> None:
        self._config = config
        self._modelSelector = modelSelector
        self._environment = dict(environment or {})

    @property
    def config(self) -> HarnessConfig:
        return self._config

    @property
    def environment(self) -> dict[str, str]:
        """Return the complete environment used to assemble this adapter."""
        return dict(self._environment)

    @property
    def model(self) -> ModelConfig | None:
        """Resolve the configured selector through the bound adapter type."""
        if self._modelSelector is None:
            return None
        impl = self._config.impl
        if impl is None:
            raise ValueError("Harness implementation is not configured")
        return impl.parseModel(self._modelSelector)


class HarnessAssembler:
    """Translate the selected harness group and prepare its installation."""

    _fixed = frozenset({
        "model", "environment", "workDirectory",
        "executable", "config_file", "gateway",
    })

    def __init__(self, snapshot: ConfigSnapshot) -> None:
        self._snapshot = snapshot

    def select(self, name: str | None = None) -> str:
        selected = name if name is not None else self._snapshot.defaultHarness()
        if selected not in self._snapshot.harnessNames():
            raise ValueError(f"Unknown harness: {selected}")
        return selected

    def assemble(
        self, name: str | None = None, overrides: HarnessOverrides | None = None,
        *, environmentPolicy: EnvironmentPolicy | None = None,
    ) -> AssembledHarness:
        selected = self.select(name)
        impl = HarnessProducts.resolve(selected)
        overrides = (
            overrides if isinstance(overrides, HarnessOverrides)
            else HarnessOverrides(overrides)
        )
        document = self._snapshot.document()
        environments = document["environment"]
        settings = deepcopy(document["harnesses"][selected])
        environment = {
            **environments.get(selected, {}),
            **overrides.environment,
        }
        model = settings.get("model")
        executable = settings.get("executable")
        configFile = self._configPath(settings.get("config_file"))
        gateway = self.parseGateway(settings.get("gateway"))
        if "environment" in settings or "workDirectory" in settings:
            raise ValueError(
                "environment/workDirectory must use their dedicated mappings"
            )
        options = {
            key: value for key, value in settings.items()
            if key not in self._fixed
        }
        if "config_file" in overrides:
            raise ValueError("config_file is not a supported override")
        if "model" in overrides:
            model = overrides.options["model"]
        if "executable" in overrides:
            executable = overrides.options["executable"]
        if "gateway" in overrides:
            gateway = self.parseGateway(overrides.options["gateway"])
        for key, value in overrides.options.items():
            if key in self._fixed:
                continue
            options[key] = value

        builder = AgentConfigBuilder()
        builder.exec.policy(
            environmentPolicy if environmentPolicy is not None
            else ExecutionPolicyAssembler(self._snapshot).assemble()
        )
        builder.environment.update(environments.get("common", {}))
        builder.harness(HarnessConfig(
            impl,
            {key: self._optionValue(value) for key, value in options.items()},
            executable=executable,
            gateway=gateway,
            config_file=configFile,
            environment=environment,
        ))
        cfg = Harness.prepare(
            builder,
            paths=document["paths"],
            configDirectory=self._snapshot.directory,
            settings={**settings, **overrides.options},
        )
        return AssembledHarness(
            cfg.harness, model, {**cfg.environment, **cfg.harness.environment},
        )

    def _configPath(self, value):
        if value is None:
            return None
        return self._snapshot.resolvePath(value)

    @staticmethod
    def parseGateway(value):
        """Accept a configured gateway object or a bare base URL string."""
        if value is None:
            return None
        if isinstance(value, GatewayConfig):
            return value
        if isinstance(value, str):
            return GatewayConfig(value)
        if not isinstance(value, dict):
            raise ValueError("gateway must be an object or URL string")
        allowed = {"base_url", "api_key_env"}
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(f"Unknown gateway keys: {sorted(unknown)}")
        baseUrl = value.get("base_url")
        if baseUrl is None:
            raise ValueError("gateway.base_url is required")
        return GatewayConfig(baseUrl, value.get("api_key_env"))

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


class HarnessModelCatalog:
    """Discover the catalog of one already prepared harness."""

    def discover(self, builder: AgentConfigBuilder) -> list[ModelConfig]:
        cfg = Harness.prepare(builder)
        harness = cfg.harness
        if harness is None or harness.impl is None:
            raise ValueError("Harness implementation is not configured")
        return harness.impl(cfg).listModels()
