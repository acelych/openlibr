"""Construction-time builders for AgentConfig snapshots.

The builders own their mutable setup state. Frozen value snapshots remain in
:mod:`openlibr.agent.utils.config`, so composing a configuration never
requires importing a concrete harness product at module import time.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path

from ..harness.base import Harness
from .config import (
    AgentConfig,
    EnvConfig,
    HarnessConfig,
    ModelSpec,
    ProviderConfig,
)


_UNSET = object()


class EnvValsBuilder:
    """Open-key map scope for one root builder's explicit environment values."""

    def __init__(self, root: "AgentConfigBuilder") -> None:
        self._root = root

    def __call__(self) -> dict[str, str]:
        return dict(self._root._env_vals)

    def get(self, name: str) -> str:
        return self._root._env_vals[name]

    def set(self, name: str, value: str) -> "AgentConfigBuilder":
        EnvConfig._envName(name)
        EnvConfig._envValue(value)
        self._root._env_vals = {
            **self._root._env_vals,
            name: value,
        }
        return self._root

    def update(self, mapping: Mapping[str, str]) -> "AgentConfigBuilder":
        if not isinstance(mapping, Mapping):
            raise ValueError("Environment must be a mapping")
        result = dict(self._root._env_vals)
        for name, value in mapping.items():
            result[EnvConfig._envName(name)] = EnvConfig._envValue(value)
        self._root._env_vals = result
        return self._root


class EnvConfigBuilder:
    """Construction-time view over one root builder's execution inputs."""

    def __init__(self, root: "AgentConfigBuilder") -> None:
        self._root = root
        self._env_vals = EnvValsBuilder(root)

    def workspace(
        self, value: Path | str | None | object = _UNSET,
    ) -> Path | None | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._workspace
        self._root._workspace = (
            None if value is None else EnvConfig._path(value, "workspace")
        )
        return self._root

    def paths(
        self,
        value: "tuple[tuple[Path | str, bool], ...] | object" = _UNSET,
    ) -> "tuple[tuple[Path, bool], ...] | AgentConfigBuilder":
        if value is _UNSET:
            return self._root._paths
        self._root._paths = EnvConfig._normalizePaths(value)
        return self._root

    def mode(
        self, value: str | "AgentConfigBuilder" | object = _UNSET,
    ) -> str | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._mode
        resolved = (
            value._mode if isinstance(value, AgentConfigBuilder) else value
        )
        self._root._mode = EnvConfig._modeValue(resolved)
        return self._root

    @property
    def env_vals(self) -> EnvValsBuilder:
        return self._env_vals


class HarnessConfigBuilder:
    """Construction-time view over one root builder's single harness."""

    def __init__(self, root: "AgentConfigBuilder") -> None:
        self._root = root

    def __call__(
        self,
        value: type | HarnessConfig | "AgentConfigBuilder"
        | "HarnessConfigBuilder" | object = _UNSET,
    ) -> "AgentConfigBuilder":
        if value is _UNSET:
            from ..harness.native import NativeHarness

            self._root._harness_impl = NativeHarness
            return self._root
        if isinstance(value, type):
            self._root._harness_impl = value
            return self._root
        if isinstance(value, HarnessConfig):
            self._root._harness_impl = value.impl
            self._root._options = HarnessConfig._plainOptions(value.options)
            return self._root
        if isinstance(value, AgentConfigBuilder):
            self._root._harness_impl = value._harness_impl
            self._root._options = deepcopy(value._options)
            return self._root
        if isinstance(value, HarnessConfigBuilder):
            self._root._harness_impl = value._root._harness_impl
            self._root._options = deepcopy(value._root._options)
            return self._root
        raise TypeError(
            "Harness value must be a type, HarnessConfig or builder"
        )

    def impl(
        self, value: type | None | object = _UNSET,
    ) -> type | None | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._harness_impl
        if value is not None and not isinstance(value, type):
            raise ValueError("Harness impl must be a type or None")
        self._root._harness_impl = value
        return self._root

    def options(
        self, value: Mapping[str, object] | object = _UNSET,
    ) -> Mapping[str, object] | "AgentConfigBuilder":
        if value is _UNSET:
            return deepcopy(self._root._options)
        self._root._options = HarnessConfig._plainOptions(value)
        return self._root

    def default(self) -> "AgentConfigBuilder":
        impl = self._root._harness_impl
        if impl is None:
            raise ValueError(
                "Harness impl type must be selected before default"
            )
        impl.default(self._root)
        return self._root


class AgentConfigBuilder:
    """Mutable fluent builder for AgentConfig snapshots."""

    def __init__(
        self, source: "AgentConfigBuilder | AgentConfig | None" = None,
    ) -> None:
        if source is None:
            from ..harness.native import NativeHarness

            self._adapter_home = AgentConfig.adapterDirectory()
            self._workspace: Path | None = None
            self._paths: tuple[tuple[Path, bool], ...] = ()
            self._env_vals: dict[str, str] = {}
            self._mode = "host"
            self._harness_impl: type | None = NativeHarness
            self._options: dict[str, object] = {}
            self._provider_config: ProviderConfig | None = None
            self._model: ModelSpec | None = None
        elif isinstance(source, AgentConfig):
            self._adapter_home = source.adapter_home
            self._workspace = source.env.requested_workspace
            self._paths = source.env.paths
            self._env_vals = dict(source.env.env_vals)
            self._mode = source.env.mode
            group = source.harness
            self._harness_impl = None if group is None else group.impl
            self._options = (
                {}
                if group is None
                else HarnessConfig._plainOptions(group.options)
            )
            self._provider_config = source.provider_config
            self._model = source.model()
        else:
            if not isinstance(source, AgentConfigBuilder):
                raise TypeError("Source must be an AgentConfigBuilder or AgentConfig")
            self._adapter_home = source._adapter_home
            self._workspace = source._workspace
            self._paths = source._paths
            self._env_vals = dict(source._env_vals)
            self._mode = source._mode
            self._harness_impl = source._harness_impl
            self._options = deepcopy(source._options)
            self._provider_config = source._provider_config
            self._model = source._model
        self._env_view = EnvConfigBuilder(self)
        self._harness_view = HarnessConfigBuilder(self)

    @property
    def env(self) -> EnvConfigBuilder:
        return self._env_view

    @property
    def harness(self) -> HarnessConfigBuilder:
        return self._harness_view

    def model(
        self, value: ModelSpec | None | object = _UNSET,
    ) -> ModelSpec | None | "AgentConfigBuilder":
        if value is _UNSET:
            return self._model
        if value is not None and not isinstance(value, ModelSpec):
            raise ValueError("Agent model must be a ModelSpec or None")
        self._model = value
        return self

    def validate(self, config: AgentConfig | None = None) -> None:
        config = self._compose() if config is None else config
        self._requireHarness(config)
        Harness.validate(config)

    def build(self) -> AgentConfig:
        config = self._compose()
        self.validate(config)
        return config

    def _requireHarness(self, config: AgentConfig) -> None:
        harness = config.harness
        if harness is None or harness.impl is None:
            raise ValueError("Harness impl type must be selected before build")

    def _compose(self) -> AgentConfig:
        return AgentConfig._create(
            self._adapter_home,
            harness=HarnessConfig(self._harness_impl, self._options),
            provider_config=self._providerConfigFromStore(),
            env=EnvConfig(
                self._workspace, self._paths, self._env_vals, self._mode,
            ),
            revision=0,
            model=self._model,
        )

    def _providerConfigFromStore(self) -> ProviderConfig:
        if self._provider_config is not None:
            return self._provider_config
        try:
            existing = AgentConfig.loadFrom(
                self._adapter_home, impl=self._harness_impl,
            )
        except FileNotFoundError:
            return ProviderConfig()
        self._provider_config = existing.provider_config
        return self._provider_config
