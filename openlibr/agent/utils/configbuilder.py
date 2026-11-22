"""Construction-time builders for AgentConfig snapshots.

The builders own their mutable setup state. Frozen value snapshots remain in
:mod:`openlibr.agent.utils.config`, so composing a configuration never
requires importing a concrete harness product at module import time.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import tempfile
from types import MappingProxyType

from ..harness.base import Harness
from .config import (
    AgentConfig,
    AgentConfigConflict,
    AgentConfigRequestError,
    EnvConfig,
    HarnessConfig,
    ModelConfig,
    ModelEntry,
    ModelSpec,
    ProviderConfig,
    ProviderEntry,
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

    @dataclass(frozen=True, slots=True)
    class _StaticEnvironment:
        workspace: Path | None
        paths: tuple[tuple[Path, bool], ...]
        env_vals: Mapping[str, str]
        mode: str

        @classmethod
        def fromBuilder(cls, builder: "AgentConfigBuilder") -> "AgentConfigBuilder._StaticEnvironment":
            return cls(
                None if builder._workspace is None else EnvConfig._path(builder._workspace, "workspace"),
                EnvConfig._normalizePaths(builder._paths),
                MappingProxyType(EnvConfig._normalizeEnvVals(builder._env_vals)),
                EnvConfig._modeValue(builder._mode),
            )

    @dataclass(frozen=True, slots=True)
    class _StaticInputs:
        harness: HarnessConfig
        env: "AgentConfigBuilder._StaticEnvironment"
        provider_config: ProviderConfig
        _model: ModelSpec | None

        def model(self) -> ModelSpec | None:
            return self._model

    CONFIG_FILENAME = "config.json"
    MODELS_FILENAME = "models.json"
    CONTEXTS_DIRECTORY = "contexts"

    @staticmethod
    def adapterDirectory(root: str | Path | None = None) -> Path:
        if root is None:
            return Path.home() / ".agents" / "adapter"
        if not isinstance(root, (str, Path)):
            raise TypeError("Agent directory root must be a path")
        if isinstance(root, str) and not root.strip():
            raise ValueError("Agent directory root must not be empty")
        return Path(root)

    def __init__(
        self, source: "AgentConfigBuilder | AgentConfig | None" = None,
    ) -> None:
        if source is None:
            from ..harness.native import NativeHarness

            self._adapter_home = self.adapterDirectory()
            self._workspace: Path | None = None
            self._paths: tuple[tuple[Path, bool], ...] = ()
            self._env_vals: dict[str, str] = {}
            self._mode = "host"
            self._harness_impl: type | None = NativeHarness
            self._options: dict[str, object] = {}
            self._provider_config: ProviderConfig = ProviderConfig()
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
        self._revision: int | None = None

    @property
    def provider_config(self) -> ProviderConfig:
        return self._provider_config

    @property
    def revision(self) -> int | None:
        return self._revision

    def directory(self) -> Path:
        return self._adapter_home

    def contextDirectory(self) -> Path:
        return self._adapter_home / self.CONTEXTS_DIRECTORY

    @classmethod
    def loadFrom(
        cls, root: str | Path | None = None, *, impl: type | None = None,
    ) -> "AgentConfigBuilder":
        directory = cls.adapterDirectory(root)
        if impl is not None and not isinstance(impl, type):
            raise ValueError("Configuration harness impl must be a type")
        path = directory / cls.CONFIG_FILENAME
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            raise FileNotFoundError(f"Agent configuration not found: {path}") from None
        try:
            document = json.loads(raw.decode("utf-8"), object_pairs_hook=cls._objectPairs,
                                  parse_constant=cls._invalidConstant)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"Agent configuration is invalid: {path}") from error
        if not isinstance(document, dict) or set(document) != {"provider_config", "revision"}:
            raise ValueError("Configuration requires only provider_config and revision")
        revision = document["revision"]
        if type(revision) is not int or revision < 0:
            raise ValueError("Configuration revision must be a nonnegative integer")
        providers = cls._parseProviders(document["provider_config"])
        builder = cls.__new__(cls)
        builder._adapter_home = directory
        builder._workspace = None
        builder._paths = ()
        builder._env_vals = {}
        builder._mode = "host"
        builder._harness_impl = impl
        builder._options = {}
        builder._provider_config = providers
        builder._model = None
        builder._revision = revision
        builder._env_view = EnvConfigBuilder(builder)
        builder._harness_view = HarnessConfigBuilder(builder)
        return builder

    @staticmethod
    def _objectPairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate configuration key: {key}")
            result[key] = value
        return result

    @staticmethod
    def _invalidConstant(value: str) -> None:
        raise ValueError(f"Invalid JSON constant: {value}")

    @staticmethod
    def _providerDocument(provider_config: ProviderConfig) -> dict[str, object]:
        if not isinstance(provider_config, ProviderConfig):
            raise ValueError("provider_config must be a ProviderConfig")
        result = {}
        for name, provider in provider_config.providers.items():
            models = []
            for model in provider.models:
                entry = {"name": model.name}
                for key in ("reasoning", "context_window", "max_tokens"):
                    value = getattr(model, key)
                    if value is not None:
                        entry[key] = value
                models.append(entry)
            result[name] = {"gateway": provider.gateway, "api_key": provider.api_key, "models": models}
        return result

    @staticmethod
    def _parseProviders(mapping: object) -> ProviderConfig:
        if not isinstance(mapping, Mapping):
            raise ValueError("Configuration provider_config must be a mapping")
        providers = {}
        for name, value in mapping.items():
            ProviderConfig.validateName(name)
            if not isinstance(value, Mapping):
                raise ValueError(f"Provider {name!r} must be a mapping")
            missing = {"gateway", "api_key"} - value.keys()
            if missing:
                raise ValueError(f"Provider {name!r} missing required fields: {', '.join(sorted(missing))}")
            unknown = set(value) - {"gateway", "api_key", "models"}
            if unknown:
                raise ValueError(f"Provider {name!r} has unknown fields: {', '.join(sorted(unknown))}")
            models = value.get("models", [])
            if not isinstance(models, list):
                raise ValueError(f"Provider {name!r} models must be a list")
            entries = []
            for model in models:
                if not isinstance(model, Mapping) or "name" not in model or set(model) - {"name", "reasoning", "context_window", "max_tokens"}:
                    raise ValueError(f"Invalid model entry for provider {name!r}")
                entries.append(ModelEntry(model["name"], model.get("reasoning"), model.get("context_window"), model.get("max_tokens")))
            providers[name] = ProviderEntry(value["gateway"], value["api_key"], tuple(entries))
        return ProviderConfig(providers)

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

    def validate(self, config: AgentConfig | _StaticInputs | None = None) -> None:
        config = self._staticInputs() if config is None else config
        self._requireHarness(config)
        Harness.validate(config)

    def build(self) -> AgentConfig:
        config = self._compose()
        self.validate(config)
        return config

    def _requireHarness(self, config: AgentConfig | _StaticInputs) -> None:
        harness = config.harness
        if harness is None or harness.impl is None:
            raise ValueError("Harness impl type must be selected before build")

    def _staticInputs(self) -> _StaticInputs:
        model = self._model
        return self._StaticInputs(
            HarnessConfig(self._harness_impl, self._options),
            self._StaticEnvironment.fromBuilder(self),
            self._parseProviders(self._providerDocument(self._provider_config)),
            None if model is None else ModelSpec(model.provider, model.name, model.reasoning),
        )

    def _validateCandidate(self) -> None:
        self.validate()

    def _compose(self) -> AgentConfig:
        return AgentConfig._create(
            self._adapter_home,
            harness=HarnessConfig(self._harness_impl, self._options),
            provider_config=self._provider_config,
            env=EnvConfig(
                self._workspace, self._paths, self._env_vals, self._mode,
            ),
            model=self._model,
        )

    @classmethod
    def createFrom(cls, root, sections, *, impl, validateCandidate=None):
        directory = cls.adapterDirectory(root)
        if not isinstance(sections, Mapping) or set(sections) != {"provider_config"}:
            raise ValueError("sections must contain only provider_config")
        candidate = cls()
        candidate._adapter_home = directory
        candidate._harness_impl = impl
        candidate._provider_config = cls._parseProviders(sections["provider_config"])
        candidate._checkPublicationCandidate(validateCandidate)
        with cls._publicationLock(directory):
            if (directory / cls.CONFIG_FILENAME).exists():
                raise AgentConfigConflict("Configuration already exists")
            candidate._publishDocument(0)
        candidate._invalidateModels()
        return candidate

    @classmethod
    def updateFrom(cls, root, patch, *, expectedRevision, impl, validateCandidate=None):
        directory = cls.adapterDirectory(root)
        cls._checkExpectedRevision(expectedRevision, required=True)
        if not isinstance(patch, Mapping) or set(patch) != {"provider_config"}:
            raise AgentConfigRequestError("Unsupported patch: must contain only provider_config")
        changes = patch["provider_config"]
        if not isinstance(changes, Mapping):
            raise ValueError("provider_config patch must be a mapping")
        with cls._publicationLock(directory):
            current = cls.loadFrom(directory, impl=impl)
            if current.revision != expectedRevision:
                raise AgentConfigConflict("Configuration revision conflict")
            candidate = cls(current)
            candidate._revision = current.revision
            providers = deepcopy(cls._providerDocument(current.provider_config))
            for name, value in changes.items():
                if value is None:
                    if name not in providers:
                        raise ValueError(f"Provider does not exist: {name}")
                    del providers[name]
                else:
                    providers[name] = deepcopy(value)
            candidate._provider_config = cls._parseProviders(providers)
            candidate._checkPublicationCandidate(validateCandidate)
            candidate._publishDocument(current.revision + 1)
        candidate._invalidateModels()
        return candidate

    def saveTo(self, root=None, *, expectedRevision=None):
        self._checkExpectedRevision(expectedRevision)
        directory = self.directory() if root is None else self.adapterDirectory(root)
        candidate = type(self)(self)
        candidate._adapter_home = directory
        candidate._checkPublicationCandidate(None)
        with self._publicationLock(directory):
            target = directory / self.CONFIG_FILENAME
            if target.exists():
                current = type(self).loadFrom(directory, impl=candidate._harness_impl)
                if expectedRevision is not None and current.revision != expectedRevision:
                    raise AgentConfigConflict("Configuration revision conflict")
                revision = current.revision + 1
            else:
                if expectedRevision is not None:
                    raise AgentConfigConflict("Configuration revision conflict")
                revision = 0
            candidate._publishDocument(revision)
        candidate._invalidateModels()
        return candidate

    @staticmethod
    def _checkExpectedRevision(value, *, required=False):
        if value is None and not required:
            return
        if type(value) is not int or value < 0:
            raise ValueError("expectedRevision must be a non-negative integer")

    @classmethod
    @contextmanager
    def _publicationLock(cls, directory):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
        descriptor = os.open(directory / ".config.lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            os.fchmod(descriptor, 0o600)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise AgentConfigConflict("Configuration locked by another writer") from exc
            yield
        finally:
            os.close(descriptor)

    def _checkPublicationCandidate(self, callback):
        self._validateCandidate()
        if callback is None:
            return
        if not callable(callback):
            raise TypeError("validateCandidate must be callable")
        candidate = type(self)(self)
        candidate._revision = self._revision
        candidate._provider_config = self._parseProviders(self._providerDocument(self._provider_config))
        if self._model is not None:
            candidate._model = ModelSpec(self._model.provider, self._model.name, self._model.reasoning)
        def snapshot():
            model = candidate._model
            return (candidate._adapter_home, candidate._revision, candidate._workspace,
                    candidate._paths, dict(candidate._env_vals), candidate._mode,
                    candidate._harness_impl, deepcopy(candidate._options),
                    self._providerDocument(candidate._provider_config),
                    None if model is None else (model.provider, model.name, model.reasoning))
        before = snapshot()
        callback(candidate)
        after = snapshot()
        if before != after:
            raise ValueError("validateCandidate must not modify the candidate")

    def _publishDocument(self, revision):
        document = {"provider_config": self._providerDocument(self._provider_config),
                    "revision": revision}
        data = json.dumps(document, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        descriptor, temporary = tempfile.mkstemp(prefix=".config-", dir=self._adapter_home)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._adapter_home / self.CONFIG_FILENAME)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        self._revision = revision

    def _invalidateModels(self):
        try:
            ModelConfig.invalidate(self._adapter_home / self.MODELS_FILENAME)
        except Exception:
            pass
