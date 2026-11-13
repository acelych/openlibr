"""Registered harness settings, assembly and model catalog projection."""

from __future__ import annotations

import os
from pathlib import Path

from openlibr.agent import Harness
from openlibr.agent.utils import GatewayConfig, HarnessConfig
from openlibr.config import Config
from openlibr.pipeline import (
    assembleHarnessConfig,
    gatewayValue,
    listHarnessModels,
)

from ..monitor import ApiError
from .binding import ConfigurationState
from .messages import MessageSanitizer


class HarnessSettings:
    """The generic Harness contract as consumed by LibView administration."""

    _STRUCTURED_OPTIONS = frozenset({
        "config_file", "database", "alwaysOnFile", "workDirectory", "environment",
    })
    _FIXED_SETTINGS = frozenset({"executable", "model", "gateway", "config_file"})

    @staticmethod
    def resolve(name: object) -> type[Harness]:
        if not isinstance(name, str) or not name:
            raise KeyError(name)
        return Harness.resolve(name)

    @classmethod
    def views(cls) -> list[dict]:
        return sorted(
            (
                {"name": name, "description": cls.description(cls.resolve(name))}
                for name in Harness.names()
            ),
            key=lambda item: item["name"],
        )

    @staticmethod
    def description(harnessClass: type[Harness]) -> str:
        text = (harnessClass.__doc__ or "").strip()
        return text.splitlines()[0] if text else harnessClass.name

    @classmethod
    def editablePaths(cls) -> set[str]:
        """Editable ``paths`` keys: the library plus adapter-declared mappings."""
        paths = {"library"}
        for name in Harness.names():
            paths.update(Harness.resolve(name).pathSettings())
        return paths

    @classmethod
    def options(cls, harnessClass: type[Harness], settings: dict) -> dict:
        """Residual options accepted through ``harnesses.<name>``."""
        fixed = cls._STRUCTURED_OPTIONS | cls._FIXED_SETTINGS
        return {
            key: value for key, value in settings.items()
            if key in harnessClass.configSchema() and key not in fixed
        }

    @classmethod
    def editableSettings(cls, harnessClass: type[Harness]) -> set[str]:
        return set(cls._FIXED_SETTINGS) | {
            option for option in harnessClass.configSchema()
            if option not in cls._STRUCTURED_OPTIONS
        }

    @staticmethod
    def gateway(settings: dict) -> GatewayConfig | None:
        return gatewayValue(settings.get("gateway"))

    @classmethod
    def missingSettings(
        cls, name: str, harnessClass: type[Harness], settings: dict,
    ) -> list[str]:
        return [
            f"harnesses.{name}.{setting}"
            for setting in harnessClass.requiredSettings()
            if settings.get(setting) is None
        ]

    @staticmethod
    def effectiveEnvironment(
        config: Config, policy: object | None, name: str,
    ) -> dict[str, str]:
        effective = {
            variable: os.environ[variable]
            for variable in getattr(policy, "inherit_environment", ())
            if variable in os.environ
        }
        effective.update(config.getEnvironment(name))
        return effective

    @staticmethod
    def configPath(config: Config, value: object) -> Path | None:
        if value is None:
            return None
        return config.resolvePath(value)

    @classmethod
    def validateValues(
        cls, config: Config, name: str, harnessClass: type[Harness], settings: dict,
        policy: object | None = None,
    ) -> None:
        unsupported = set(settings) - cls.editableSettings(harnessClass)
        if unsupported:
            raise ValueError(
                "unsupported fields: " + ", ".join(sorted(unsupported)),
            )
        model = settings.get("model")
        if model is not None:
            harnessClass.parseModel(model)
        options = cls.options(harnessClass, settings)
        executable = settings.get("executable")
        configFile = cls.configPath(config, settings.get("config_file"))
        HarnessConfig(
            name,
            options,
            executable=executable,
            gateway=cls.gateway(settings),
            config_file=configFile,
        )
        harnessClass.validateConfig(options)
        harnessClass.validateConfigFile(configFile, options)
        if executable is not None:
            harnessClass.validateExecutable(executable)
        if policy is not None:
            harnessClass.validateExecutionPolicy(policy)

    @classmethod
    def assemble(cls, config: Config, name: str) -> HarnessConfig:
        """Assemble one configured adapter through its shared contract.

        Assembly failures are first-class errors: checks render them as an
        unavailable entry and save validation rejects the change. They must
        never become a silent ``None`` that leaves protected resources
        unchecked.
        """
        try:
            return assembleHarnessConfig(config, name)
        except Exception as error:
            raise ApiError(
                422,
                f"Harness {name} assembly failed: "
                f"{MessageSanitizer.sanitize(error)}",
            ) from None

    @classmethod
    def protectedPaths(
        cls, config: Config, name: str, group: HarnessConfig | None = None,
    ) -> tuple[Path, ...]:
        """Resolve one configured adapter's protected roots.

        The adapter receives the complete assembly environment (root common
        plus its scoped values) so it protects the same resources it resolved
        during ``assembleConfig``.
        """
        if group is None:
            group = cls.assemble(config, name)
        try:
            return cls.resolve(name).protectedPaths(
                group, environment=config.getEnvironment(name),
            )
        except Exception as error:
            raise ApiError(
                422,
                f"Harness {name} protected paths failed: "
                f"{MessageSanitizer.sanitize(error)}",
            ) from None

    @classmethod
    def protectedResources(cls, config: Config) -> list[Path | None]:
        resources: list[Path | None] = [
            config.configFile,
            config.getPath("state"),
            config.getPath("logs"),
            config.getPath("temporary"),
            config.getPath("artifacts"),
            config.getPath("workDirectory"),
        ]
        for name in config.toDict()["harnesses"]:
            resources.extend(cls.protectedPaths(config, name))
        return resources


class HarnessCatalog:
    """Project one registered harness model catalog for the settings page."""

    def __init__(
        self, state: ConfigurationState, harnesses: HarnessSettings,
    ) -> None:
        self._state = state
        self._harnesses = harnesses

    def view(self, harness: str | None) -> dict:
        if not harness:
            raise ApiError(400, "harness is required")
        binding = self._state.readBinding()
        registered = {item["name"] for item in self._harnesses.views()}
        if harness not in registered:
            raise ApiError(404, f"Harness is not registered: {harness}")
        config = self._state.safeConfig(binding)
        try:
            discovered = listHarnessModels(config, harness)
        except Exception as error:
            return {
                "harness": harness,
                "available": False,
                "models": [],
                "reason": f"Model discovery failed: {type(error).__name__}",
            }
        harnessClass = self._harnesses.resolve(harness)
        models = [harnessClass.formatModel(model) for model in discovered]
        return {
            "harness": harness,
            "available": bool(models),
            "models": models,
            "reason": None,
        }
