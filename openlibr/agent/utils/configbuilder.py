"""Construction-time builders for AgentConfig snapshots.

The builders own their mutable setup state. Frozen value snapshots remain in
:mod:`openlibr.agent.utils.config`, so composing a configuration never
requires importing a concrete harness product at module import time.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from ..harness.base import Harness
from .config import (
    AgentConfig,
    EnvironmentPolicy,
    GatewayConfig,
    HarnessConfig,
    ModelSpec,
    PathBinding,
    PathConfig,
)
from .values import JsonValue


_UNSET = object()


class PathConfigBuilder:
    """Construction-time view over one root builder's paths."""

    def __init__(self, root: "AgentConfigBuilder") -> None:
        self._root = root

    def workspace(
        self, value: Path | str | "AgentConfigBuilder" | object = _UNSET,
    ) -> Path | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._workspace
        resolved = (
            value._workspace
            if isinstance(value, AgentConfigBuilder)
            else value
        )
        self._root._workspace = AgentConfigBuilder._path(resolved, "workspace")
        return self._root

    def adapter(
        self, value: Path | str | "AgentConfigBuilder" | object = _UNSET,
    ) -> Path | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._adapter
        resolved = (
            value._adapter
            if isinstance(value, AgentConfigBuilder)
            else value
        )
        self._root._adapter = AgentConfigBuilder._path(resolved, "adapter")
        return self._root


class EnvironmentConfigBuilder:
    """Open-key map scope shared by the root and one harness."""

    def __init__(
        self,
        root: "AgentConfigBuilder",
        reader: "Callable[[], Mapping[str, str]]",
        writer: "Callable[[dict[str, str]], None]",
        validateName: "Callable[[object], None]",
    ) -> None:
        self._root = root
        self._reader = reader
        self._writer = writer
        self._validateName = validateName

    def __call__(self) -> dict[str, str]:
        return dict(self._reader())

    def get(self, name: str) -> str:
        return self._reader()[name]

    def set(self, name: str, value: str) -> "AgentConfigBuilder":
        self._validateName(name)
        if not isinstance(value, str):
            raise ValueError("Environment values must be strings")
        mapping = dict(self._reader())
        mapping[name] = value
        self._writer(mapping)
        return self._root

    def update(self, mapping: Mapping[str, str]) -> "AgentConfigBuilder":
        if not isinstance(mapping, Mapping):
            raise ValueError("Environment must be a mapping")
        result = dict(self._reader())
        for name, value in mapping.items():
            self._validateName(name)
            if not isinstance(value, str):
                raise ValueError("Environment values must be strings")
            result[name] = value
        self._writer(result)
        return self._root


class ExecConfigBuilder:
    """Construction-time view over one root builder's execution policy."""

    def __init__(self, root: "AgentConfigBuilder") -> None:
        self._root = root

    def _assign(
        self, name: str, value: object,
    ) -> "AgentConfigBuilder":
        resolved = (
            getattr(value._exec, name)
            if isinstance(value, AgentConfigBuilder)
            else value
        )
        if name == "mode" and resolved == "sandbox":
            self._root._exec = replace(
                self._root._exec, mode=resolved, inherit_home=False,
            )
        else:
            self._root._exec = replace(self._root._exec, **{name: resolved})
        return self._root

    def mode(
        self, value: str | "AgentConfigBuilder" | object = _UNSET,
    ) -> str | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.mode
        return self._assign("mode", value)

    def backend_executable(
        self, value: str | "AgentConfigBuilder" | object = _UNSET,
    ) -> str | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.backend_executable
        return self._assign("backend_executable", value)

    def temp_root(
        self, value: Path | "AgentConfigBuilder" | object = _UNSET,
    ) -> Path | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.temp_root
        return self._assign("temp_root", value)

    def artifact_directory(
        self, value: Path | "AgentConfigBuilder" | object = _UNSET,
    ) -> Path | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.artifact_directory
        return self._assign("artifact_directory", value)

    def workspace_access(
        self, value: str | "AgentConfigBuilder" | object = _UNSET,
    ) -> str | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.workspace_access
        return self._assign("workspace_access", value)

    def inherit_environment(
        self,
        value: tuple[str, ...] | "AgentConfigBuilder" | object = _UNSET,
    ) -> tuple[str, ...] | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.inherit_environment
        return self._assign("inherit_environment", value)

    def read_only_paths(
        self,
        value: tuple[Path, ...] | "AgentConfigBuilder" | object = _UNSET,
    ) -> tuple[Path, ...] | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.read_only_paths
        return self._assign("read_only_paths", value)

    def writable_paths(
        self,
        value: tuple[Path, ...] | "AgentConfigBuilder" | object = _UNSET,
    ) -> tuple[Path, ...] | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.writable_paths
        return self._assign("writable_paths", value)

    def bindings(
        self,
        value: tuple[PathBinding, ...] | "AgentConfigBuilder" | object = _UNSET,
    ) -> tuple[PathBinding, ...] | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.bindings
        return self._assign("bindings", value)

    def protected_roots(
        self,
        value: tuple[Path, ...] | "AgentConfigBuilder" | object = _UNSET,
    ) -> tuple[Path, ...] | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.protected_roots
        return self._assign("protected_roots", value)

    def runtime_paths(
        self,
        value: tuple[Path, ...] | "AgentConfigBuilder" | object = _UNSET,
    ) -> tuple[Path, ...] | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.runtime_paths
        return self._assign("runtime_paths", value)

    def network(
        self, value: bool | "AgentConfigBuilder" | object = _UNSET,
    ) -> bool | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.network
        return self._assign("network", value)

    def persist_sessions(
        self, value: bool | "AgentConfigBuilder" | object = _UNSET,
    ) -> bool | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.persist_sessions
        return self._assign("persist_sessions", value)

    def retain_on_failure(
        self, value: bool | "AgentConfigBuilder" | object = _UNSET,
    ) -> bool | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.retain_on_failure
        return self._assign("retain_on_failure", value)

    def inherit_home(
        self, value: bool | "AgentConfigBuilder" | object = _UNSET,
    ) -> bool | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.inherit_home
        return self._assign("inherit_home", value)

    def policy(
        self,
        value: EnvironmentPolicy | "AgentConfigBuilder" | object = _UNSET,
    ) -> EnvironmentPolicy | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec
        if isinstance(value, AgentConfigBuilder):
            resolved = value._exec
        elif isinstance(value, EnvironmentPolicy):
            resolved = value
        else:
            raise ValueError("Execution policy must be an EnvironmentPolicy")
        self._root._exec = resolved
        return self._root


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

            self._root._harnessImpl = NativeHarness
            return self._root
        if isinstance(value, type):
            self._root._harnessImpl = value
            return self._root
        if isinstance(value, HarnessConfig):
            self._assign(value)
            return self._root
        if isinstance(value, AgentConfigBuilder):
            self._root._harnessImpl = value._harnessImpl
            self._root._harnessOptions = deepcopy(value._harnessOptions)
            self._root._harnessExecutable = value._harnessExecutable
            self._root._harnessGateway = deepcopy(value._harnessGateway)
            self._root._harnessConfigFile = value._harnessConfigFile
            self._root._harnessEnvironment = dict(value._harnessEnvironment)
            return self._root
        if isinstance(value, HarnessConfigBuilder):
            self._root._harnessImpl = value._root._harnessImpl
            self._root._harnessOptions = deepcopy(value._root._harnessOptions)
            self._root._harnessExecutable = value._root._harnessExecutable
            self._root._harnessGateway = deepcopy(value._root._harnessGateway)
            self._root._harnessConfigFile = value._root._harnessConfigFile
            self._root._harnessEnvironment = dict(
                value._root._harnessEnvironment,
            )
            return self._root
        raise TypeError(
            "Harness value must be a type, HarnessConfig or builder"
        )

    def _assign(self, group: HarnessConfig) -> None:
        self._root._harnessImpl = group.impl
        self._root._harnessOptions = group.options
        self._root._harnessExecutable = group.executable
        self._root._harnessGateway = deepcopy(group.gateway)
        self._root._harnessConfigFile = group.config_file
        self._root._harnessEnvironment = group.environment

    def impl(
        self, value: type | None | object = _UNSET,
    ) -> type | None | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._harnessImpl
        if value is not None and not isinstance(value, type):
            raise ValueError("Harness impl must be a type or None")
        self._root._harnessImpl = value
        return self._root

    def executable(
        self, value: str | None | "AgentConfigBuilder" | object = _UNSET,
    ) -> str | None | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._harnessExecutable
        if isinstance(value, AgentConfigBuilder):
            resolved = value._harnessExecutable
        else:
            resolved = value
        self._root._harnessExecutable = resolved
        return self._root

    def gateway(
        self,
        value: str | GatewayConfig | None | "AgentConfigBuilder" | object = _UNSET,
    ) -> GatewayConfig | None | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._harnessGateway
        if isinstance(value, AgentConfigBuilder):
            resolved = value._harnessGateway
        elif value is None or isinstance(value, GatewayConfig):
            resolved = value
        elif isinstance(value, str):
            resolved = GatewayConfig(value)
        else:
            raise ValueError(
                "Harness gateway must be a GatewayConfig, URL string or None"
            )
        self._root._harnessGateway = deepcopy(resolved)
        return self._root

    def config_file(
        self,
        value: str | Path | None | "AgentConfigBuilder" | object = _UNSET,
    ) -> Path | None | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._harnessConfigFile
        if isinstance(value, AgentConfigBuilder):
            resolved = value._harnessConfigFile
        else:
            resolved = value
        self._root._harnessConfigFile = HarnessConfig._validateConfigFile(
            resolved, base=self._root._adapter,
        )
        return self._root

    @property
    def environment(self) -> EnvironmentConfigBuilder:
        return EnvironmentConfigBuilder(
            self._root,
            lambda: self._root._harnessEnvironment,
            lambda mapping: setattr(
                self._root, "_harnessEnvironment", dict(mapping),
            ),
            HarnessConfig._validateEnvironmentName,
        )

    @property
    def options(self) -> dict[str, JsonValue]:
        return self._root._harnessOptions

    @options.setter
    def options(self, value: Mapping[str, JsonValue]) -> None:
        self._root._harnessOptions = HarnessConfig._validateOptions(value)

    def default(self) -> "AgentConfigBuilder":
        impl = self._root._harnessImpl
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

            self._workspace = Path.cwd().resolve()
            self._adapter = AgentConfig.adapterDirectory()
            self._environment: dict[str, str] = {}
            self._exec = EnvironmentPolicy(mode="host", inherit_home=True)
            self._harnessImpl: type | None = NativeHarness
            self._harnessOptions: dict[str, JsonValue] = {}
            self._harnessExecutable: str | None = None
            self._harnessGateway: GatewayConfig | None = None
            self._harnessConfigFile: Path | None = None
            self._harnessEnvironment: dict[str, str] = {}
            self._model: ModelSpec | None = None
        elif isinstance(source, AgentConfig):
            self._workspace = source.paths.workspace
            self._adapter = source.paths.adapter
            self._environment = source.environment
            self._exec = deepcopy(source.exec)
            group = source.harness
            self._harnessImpl = None if group is None else group.impl
            self._harnessOptions = {} if group is None else group.options
            self._harnessExecutable = None if group is None else group.executable
            self._harnessGateway = None if group is None else deepcopy(group.gateway)
            self._harnessConfigFile = None if group is None else group.config_file
            self._harnessEnvironment = {} if group is None else group.environment
            self._model = source.model()
        else:
            if not isinstance(source, AgentConfigBuilder):
                raise TypeError("Source must be an AgentConfigBuilder or AgentConfig")
            self._workspace = source._workspace
            self._adapter = source._adapter
            self._environment = dict(source._environment)
            self._exec = deepcopy(source._exec)
            self._harnessImpl = source._harnessImpl
            self._harnessOptions = deepcopy(source._harnessOptions)
            self._harnessExecutable = source._harnessExecutable
            self._harnessGateway = deepcopy(source._harnessGateway)
            self._harnessConfigFile = source._harnessConfigFile
            self._harnessEnvironment = dict(source._harnessEnvironment)
            self._model = source._model
        self._pathView = PathConfigBuilder(self)
        self._environmentView = EnvironmentConfigBuilder(
            self,
            lambda: self._environment,
            lambda mapping: setattr(self, "_environment", dict(mapping)),
            HarnessConfig._validateEnvironmentName,
        )
        self._execView = ExecConfigBuilder(self)
        self._harnessView = HarnessConfigBuilder(self)

    @property
    def paths(self) -> PathConfigBuilder:
        return self._pathView

    @property
    def environment(self) -> EnvironmentConfigBuilder:
        return self._environmentView

    @property
    def exec(self) -> ExecConfigBuilder:
        return self._execView

    @property
    def harness(self) -> HarnessConfigBuilder:
        return self._harnessView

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
        return AgentConfig(
            PathConfig(self._workspace, self._adapter),
            dict(self._environment),
            self._exec,
            HarnessConfig(
                self._harnessImpl,
                self._harnessOptions,
                executable=self._harnessExecutable,
                gateway=self._harnessGateway,
                config_file=self._harnessConfigFile,
                environment=self._harnessEnvironment,
            ),
            0,
            self._model,
        )

    @staticmethod
    def _path(value: Path | str, name: str) -> Path:
        if not isinstance(value, (str, Path)):
            raise TypeError(f"{name} must be a path")
        if isinstance(value, str) and not value.strip():
            raise ValueError(f"{name} must not be empty")
        return Path(value).expanduser().resolve()
