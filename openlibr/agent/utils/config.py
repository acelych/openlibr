"""Configuration value contracts and the Agent-owned persistence boundary.

Construction-time builders live in :mod:`openlibr.agent.utils.configbuilder`;
this module owns the frozen value snapshots they compose and the ``AgentConfig``
directory layout, ``config.json`` revisions and the discovered-model cache.
JSON documents are internal to ``AgentConfig`` load/save; the model cache state
and its ``models.json`` document are owned by :class:`ModelConfig`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
from types import MappingProxyType
from urllib.parse import urlsplit
import warnings


_EXPECTED_REVISION_UNSET = object()


class AgentConfigConflict(ValueError):
    """The requested Agent configuration change conflicts with current state."""


class AgentConfigRequestError(ValueError):
    """An Agent configuration request has an invalid shape or placeholder value."""


class EnvConfig:
    """Execution inputs owned by one Agent configuration.

    ``workspace`` is the actual working directory for the Agent.  An
    unspecified workspace is materialized lazily as an Agent-owned temporary
    directory, kept across runs, and removed by :meth:`close`.  ``paths`` is
    the tuple of extra sandbox grants, each ``(Path, writable)``; ``mode`` is
    ``host`` or ``sandbox`` and ``env_vals`` holds explicit environment values.
    """

    MODES = frozenset({"host", "sandbox"})

    def __init__(
        self, workspace: Path | str | None = None,
        paths: Iterable[tuple[Path | str, bool]] = (),
        env_vals: Mapping[str, str] | None = None,
        mode: str = "host",
    ) -> None:
        self._requested_workspace = (
            None if workspace is None else self._path(workspace, "workspace")
        )
        self._workspace: Path | None = self._requested_workspace
        self._owns_workspace = False
        self._closed = False
        self._paths = self._normalizePaths(paths)
        self._env_vals = MappingProxyType(self._normalizeEnvVals(env_vals))
        self._mode = self._modeValue(mode)

    @staticmethod
    def _path(value: object, name: str) -> Path:
        if not isinstance(value, (str, Path)):
            raise TypeError(f"EnvConfig {name} must be a path")
        if isinstance(value, str) and not value.strip():
            raise ValueError(f"EnvConfig {name} must not be empty")
        return Path(value)

    @classmethod
    def _normalizePaths(
        cls, values: Iterable[tuple[Path | str, bool]] | None,
    ) -> tuple[tuple[Path, bool], ...]:
        if values is None:
            return ()
        result: list[tuple[Path, bool]] = []
        for entry in values:
            if (
                not isinstance(entry, (tuple, list))
                or len(entry) != 2
            ):
                raise ValueError(
                    "EnvConfig paths entries must be (Path, writable) pairs"
                )
            source, writable = entry
            if not isinstance(writable, bool):
                raise ValueError(
                    "EnvConfig paths writable flag must be a boolean"
                )
            result.append((cls._path(source, "paths entry"), writable))
        return tuple(result)

    @staticmethod
    def _envName(value: object) -> str:
        if (
            not isinstance(value, str) or not value
            or "=" in value or "\x00" in value
        ):
            raise ValueError(
                "Environment names must be nonempty and contain no '=' or NUL"
            )
        return value

    @staticmethod
    def _envValue(value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("Environment values must be strings")
        return value

    @classmethod
    def _normalizeEnvVals(
        cls, values: Mapping[str, str] | None,
    ) -> dict[str, str]:
        if values is None:
            return {}
        if not isinstance(values, Mapping):
            raise ValueError("Environment must be a mapping")
        result: dict[str, str] = {}
        for name, value in values.items():
            result[cls._envName(name)] = cls._envValue(value)
        return result

    @classmethod
    def _modeValue(cls, value: object) -> str:
        if not isinstance(value, str) or value not in cls.MODES:
            raise ValueError("EnvConfig mode must be host or sandbox")
        return value

    @property
    def workspace(self) -> Path:
        """Return the actual workspace, materializing the owned one on demand."""
        if self._closed:
            raise RuntimeError("EnvConfig is closed")
        if self._workspace is None:
            self._workspace = Path(
                tempfile.mkdtemp(prefix="agent-workspace-"),
            )
            self._owns_workspace = True
        return self._workspace

    @property
    def requested_workspace(self) -> Path | None:
        """Return the explicit workspace, or None when the Agent allocates one."""
        return self._requested_workspace

    @property
    def owns_workspace(self) -> bool:
        return self._owns_workspace

    @property
    def paths(self) -> tuple[tuple[Path, bool], ...]:
        return self._paths

    @property
    def env_vals(self) -> Mapping[str, str]:
        return self._env_vals

    @property
    def mode(self) -> str:
        return self._mode

    def _releaseResources(self) -> None:
        """Release the Agent-owned temporary workspace, if any.

        Explicit caller workspaces are never removed.  A failing removal is
        raised and leaves this value owning the directory so the failure is not
        silently lost; :meth:`__del__` reports it as a ``ResourceWarning``.
        """
        if not self._owns_workspace or self._workspace is None:
            self._owns_workspace = False
            return
        if self._closed:
            return
        workspace = self._workspace
        shutil.rmtree(workspace)
        self._workspace = None
        self._owns_workspace = False
        self._closed = True

    def _copySeed(self) -> "EnvConfig":
        """Copy only the static expectations, never a live owned workspace."""
        clone = object.__new__(EnvConfig)
        clone._requested_workspace = self._requested_workspace
        clone._workspace = self._requested_workspace
        clone._owns_workspace = False
        clone._closed = False
        clone._paths = self._paths
        clone._env_vals = self._env_vals
        clone._mode = self._mode
        return clone

    def __copy__(self) -> "EnvConfig":
        return self._copySeed()

    def __deepcopy__(self, memo: dict[int, object]) -> "EnvConfig":
        clone = self._copySeed()
        memo[id(self)] = clone
        return clone

    def __del__(self) -> None:
        if not getattr(self, "_owns_workspace", False):
            return
        workspace = getattr(self, "_workspace", None)
        try:
            self._releaseResources()
        except Exception as error:
            try:
                warnings.warn(
                    f"Failed to release Agent workspace {workspace!r}: {error}",
                    ResourceWarning,
                    stacklevel=2,
                )
            except Exception:
                pass

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, EnvConfig):
            return NotImplemented
        return (
            self._requested_workspace, self._workspace, self._paths,
            self._env_vals, self._mode,
        ) == (
            other._requested_workspace, other._workspace, other._paths,
            other._env_vals, other._mode,
        )

    def __repr__(self) -> str:
        return (
            f"EnvConfig(workspace={self._requested_workspace!r}, "
            f"paths={self._paths!r}, env_vals={dict(self._env_vals)!r}, "
            f"mode={self._mode!r})"
        )


@dataclass(frozen=True)
class ModelEntry:
    """One user-configured model inside a provider entry."""

    name: str
    reasoning: str | None = None
    context_window: int | None = None
    max_tokens: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Model name must be a nonempty string")
        if self.reasoning is not None and (
            not isinstance(self.reasoning, str) or not self.reasoning.strip()
        ):
            raise ValueError("Model reasoning must be a nonempty string or None")
        for label, value in (
            ("context_window", self.context_window),
            ("max_tokens", self.max_tokens),
        ):
            if value is None:
                continue
            if type(value) is not int or value <= 0:
                raise ValueError(f"Model {label} must be a positive integer or None")


@dataclass(frozen=True)
class ProviderEntry:
    """One provider gateway, credential and its configured models."""

    gateway: str
    api_key: str
    models: tuple[ModelEntry, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "gateway", ProviderConfig.validateGateway(self.gateway))
        if not isinstance(self.api_key, str) or not self.api_key.strip():
            raise ValueError("Provider api_key must be a nonempty string")
        models = tuple(self.models)
        if not all(isinstance(model, ModelEntry) for model in models):
            raise ValueError("Provider models must contain ModelEntry values")
        names: set[str] = set()
        for model in models:
            if model.name in names:
                raise ValueError(f"Duplicate model name: {model.name}")
            names.add(model.name)
        object.__setattr__(self, "models", models)


class ProviderConfig:
    """Immutable provider map keyed by provider name/id.

    Provider configuration is constructed from the persisted JSON document or
    directly from value objects; no provider builder or mutation entry exists.
    """

    def __init__(
        self,
        providers: Mapping[str, ProviderEntry] | None = None,
    ) -> None:
        if providers is None:
            providers = {}
        if not isinstance(providers, Mapping):
            raise ValueError("ProviderConfig providers must be a mapping")
        values: dict[str, ProviderEntry] = {}
        for name, entry in providers.items():
            validated = self.validateName(name)
            if not isinstance(entry, ProviderEntry):
                raise ValueError(
                    f"Provider {validated!r} must be a ProviderEntry"
                )
            values[validated] = entry
        self._providers = values

    @staticmethod
    def validateName(value: object) -> str:
        if not isinstance(value, str) or not value:
            raise ValueError("Provider name is required and must be a nonempty string")
        if any(
            character.isspace() or ord(character) < 32 or ord(character) == 127
            for character in value
        ):
            raise ValueError(
                "Provider name must not contain whitespace or control characters"
            )
        return value

    @staticmethod
    def validateGateway(value: object) -> str:
        if not isinstance(value, str) or not value:
            raise ValueError("Provider gateway must be a nonempty HTTP or HTTPS URL")
        if any(
            character.isspace() or ord(character) < 32 or ord(character) == 127
            for character in value
        ):
            raise ValueError(
                "Provider gateway must not contain whitespace or control characters"
            )
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.netloc or not parts.hostname:
            raise ValueError("Provider gateway must be an absolute HTTP or HTTPS URL")
        if parts.username is not None or parts.password is not None:
            raise ValueError("Provider gateway must not contain user information")
        if "?" in value or "#" in value or parts.query or parts.fragment:
            raise ValueError("Provider gateway must not contain a query or fragment")
        try:
            port = parts.port
        except ValueError as error:
            raise ValueError("Provider gateway has an invalid port") from error
        if port is not None and not 0 < port < 65536:
            raise ValueError("Provider gateway has an invalid port")
        return value

    @property
    def providers(self) -> Mapping[str, ProviderEntry]:
        return MappingProxyType(dict(self._providers))

    def get(self, name: str) -> ProviderEntry | None:
        return self._providers.get(name)

    def require(self, name: str) -> ProviderEntry:
        try:
            return self._providers[name]
        except KeyError:
            raise KeyError(f"Provider is not configured: {name}") from None

    def names(self) -> tuple[str, ...]:
        return tuple(self._providers)

    def __contains__(self, name: object) -> bool:
        return name in self._providers

    def __iter__(self):
        return iter(self._providers)

    def __len__(self) -> int:
        return len(self._providers)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ProviderConfig):
            return NotImplemented
        return self._providers == other._providers

    def __repr__(self) -> str:
        return f"ProviderConfig(providers={self._providers!r})"


class ModelSpec:
    """Immutable provider/model identity with an optional reasoning variant."""

    def __init__(
        self, provider: str, name: str, reasoning: str | None = None,
    ) -> None:
        if not isinstance(provider, str) or not provider.strip():
            raise ValueError("Model provider must be a nonempty string")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Model name must be a nonempty string")
        if reasoning is not None and (
            not isinstance(reasoning, str) or not reasoning.strip()
        ):
            raise ValueError("Model reasoning must be a nonempty string or None")
        self._provider = provider
        self._name = name
        self._reasoning = reasoning

    @property
    def provider(self) -> str:
        return self._provider

    @property
    def name(self) -> str:
        return self._name

    @property
    def reasoning(self) -> str | None:
        return self._reasoning

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ModelSpec):
            return NotImplemented
        return (
            self._provider, self._name, self._reasoning,
        ) == (
            other._provider, other._name, other._reasoning,
        )

    def __hash__(self) -> int:
        return hash((self._provider, self._name, self._reasoning))

    def __repr__(self) -> str:
        return (
            f"ModelSpec(provider={self._provider!r}, name={self._name!r}, "
            f"reasoning={self._reasoning!r})"
        )


class HarnessConfig:
    """The single harness implementation and its free-JSON options."""

    def __init__(
        self, impl: type | None = None,
        options: Mapping[str, object] | None = None,
    ) -> None:
        if impl is not None and not isinstance(impl, type):
            raise ValueError("Harness impl must be a type or None")
        self._impl = impl
        self._options = self._freezeOptions({} if options is None else options)

    @property
    def impl(self) -> type | None:
        return self._impl

    @property
    def options(self) -> Mapping[str, object]:
        return self._options

    @classmethod
    def _plainOptions(cls, value: object) -> dict[str, object]:
        """Validate a JSON object and return an independent mutable copy."""
        if not isinstance(value, Mapping):
            raise ValueError("Harness options must be a JSON object")
        cls._checkJson(value)
        return cls._thawJson(value)

    @classmethod
    def _thawJson(cls, value: object) -> object:
        if isinstance(value, Mapping):
            return {
                key: cls._thawJson(item) for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [cls._thawJson(item) for item in value]
        return value

    @classmethod
    def _freezeOptions(cls, value: object) -> Mapping[str, object]:
        plain = cls._plainOptions(value)
        return cls._freezeJson(plain)

    @classmethod
    def _checkJson(cls, value: object) -> None:
        if value is None or isinstance(value, (bool, str)):
            return
        if isinstance(value, int) and not isinstance(value, bool):
            return
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError("Harness options must contain finite JSON numbers")
            return
        if isinstance(value, Mapping):
            for key, item in value.items():
                if not isinstance(key, str):
                    raise ValueError("Harness option keys must be strings")
                cls._checkJson(item)
            return
        if isinstance(value, (list, tuple)):
            for item in value:
                cls._checkJson(item)
            return
        raise ValueError(
            "Harness options must be JSON values, "
            f"not {type(value).__name__}"
        )

    @classmethod
    def _freezeJson(cls, value: object) -> object:
        if isinstance(value, Mapping):
            return MappingProxyType({
                key: cls._freezeJson(item) for key, item in value.items()
            })
        if isinstance(value, (list, tuple)):
            return tuple(cls._freezeJson(item) for item in value)
        return value

    def __deepcopy__(self, memo: dict[int, object]) -> "HarnessConfig":
        clone = HarnessConfig(self._impl, self._options)
        memo[id(self)] = clone
        return clone

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, HarnessConfig):
            return NotImplemented
        return (
            self._impl, self._options,
        ) == (
            other._impl, other._options,
        )

    def __repr__(self) -> str:
        return (
            f"HarnessConfig(impl={self._impl!r}, "
            f"options={dict(self._options)!r})"
        )


class ModelConfig:
    """The discovered-model cache owned by one Agent directory.

    The value holds the discovered model specifications, their discovery
    timestamp, staleness and the harness that produced them.  It also owns the
    ``models.json`` document contract and the atomic cache-file lifecycle; no
    separate cache aggregate or codec exists.
    """

    SCHEMA_VERSION = 1

    def __init__(
        self, specs: Iterable[ModelSpec] = (), discoveredAt: str | None = None,
        stale: bool = False, harness: str | None = None,
    ) -> None:
        self._specs = tuple(specs)
        if not all(isinstance(spec, ModelSpec) for spec in self._specs):
            raise ValueError("ModelConfig specs must contain ModelSpec values")
        if discoveredAt is not None and (
            not isinstance(discoveredAt, str) or not discoveredAt
        ):
            raise ValueError(
                "ModelConfig discoveredAt must be nonempty text or None"
            )
        if not isinstance(stale, bool):
            raise ValueError("ModelConfig stale flag must be a boolean")
        if harness is not None and (
            not isinstance(harness, str) or not harness
        ):
            raise ValueError("ModelConfig harness must be text or None")
        self._discovered_at = discoveredAt
        self._stale = stale
        self._harness = harness

    @property
    def specs(self) -> tuple[ModelSpec, ...]:
        return self._specs

    @property
    def discoveredAt(self) -> str | None:
        return self._discovered_at

    @property
    def stale(self) -> bool:
        return self._stale

    @property
    def harness(self) -> str | None:
        return self._harness

    @property
    def discovered(self) -> bool:
        return self._discovered_at is not None

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ModelConfig):
            return NotImplemented
        return (
            self._specs, self._discovered_at, self._stale, self._harness,
        ) == (
            other._specs, other._discovered_at, other._stale, other._harness,
        )

    def __hash__(self) -> int:
        return hash((self._specs, self._discovered_at, self._stale, self._harness))

    def __repr__(self) -> str:
        return (
            f"ModelConfig(specs={self._specs!r}, "
            f"discoveredAt={self._discovered_at!r}, stale={self._stale!r}, "
            f"harness={self._harness!r})"
        )

    @staticmethod
    def timestamp() -> str:
        return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    def _requireDiscovered(self) -> None:
        if self._discovered_at is None:
            raise ValueError(
                "Agent model cache requires a discovery timestamp before it "
                "can be serialized"
            )

    @classmethod
    def load(cls, path: str | Path) -> "ModelConfig | None":
        target = Path(path)
        if not target.exists():
            return None
        try:
            document = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"Agent model cache is invalid: {target}") from error
        return cls.fromDocument(document)

    def save(self, path: str | Path) -> Path:
        self._requireDiscovered()
        target = Path(path)
        directory = target.parent
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
        self._write(target)
        return target

    @classmethod
    def invalidate(
        cls, path: str | Path, *, harness: str | None = None,
    ) -> "ModelConfig | None":
        """Mark the cache stale, repairing a corrupt file by atomic replacement."""
        target = Path(path)
        try:
            snapshot = cls.load(target)
        except ValueError:
            snapshot = None
            corrupt = True
        else:
            corrupt = False
        if snapshot is None and not corrupt:
            return None
        invalidated = cls(
            snapshot.specs if snapshot is not None else (),
            (
                snapshot.discoveredAt
                if snapshot is not None else cls.timestamp()
            ),
            True,
            snapshot.harness if snapshot is not None else harness,
        )
        invalidated.save(target)
        return invalidated

    @classmethod
    def requireFresh(cls, path: str | Path) -> "ModelConfig":
        target = Path(path)
        snapshot = cls.load(target)
        if snapshot is None:
            raise FileNotFoundError(
                f"Agent model cache not found: {target}"
            )
        if snapshot.stale:
            raise ValueError(f"Agent model cache is stale: {target}")
        return snapshot

    def toDocument(self) -> dict[str, object]:
        self._requireDiscovered()
        return {
            "schemaVersion": self.SCHEMA_VERSION,
            "harness": self._harness,
            "discoveredAt": self._discovered_at,
            "stale": self._stale,
            "models": [
                {
                    "provider": spec.provider,
                    "name": spec.name,
                    "reasoning": spec.reasoning,
                }
                for spec in self._specs
            ],
        }

    @classmethod
    def fromDocument(cls, document: object) -> "ModelConfig":
        if not isinstance(document, Mapping):
            raise ValueError("Agent model cache must be a JSON object")
        allowed = {"schemaVersion", "models", "discoveredAt", "stale", "harness"}
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown agent model cache keys: {sorted(unknown)}")
        if document.get("schemaVersion") != cls.SCHEMA_VERSION:
            raise ValueError(
                f"Agent model cache schemaVersion must be {cls.SCHEMA_VERSION}"
            )
        rawModels = document.get("models")
        if not isinstance(rawModels, list):
            raise ValueError("Agent model cache models must be a list")
        specs = [cls._spec(item) for item in rawModels]
        discoveredAt = document.get("discoveredAt")
        if not isinstance(discoveredAt, str) or not discoveredAt:
            raise ValueError(
                "Agent model cache requires a discovery timestamp"
            )
        stale = document.get("stale", False)
        if not isinstance(stale, bool):
            raise ValueError("Agent model cache stale flag must be a boolean")
        harness = document.get("harness")
        if harness is not None and not isinstance(harness, str):
            raise ValueError("Agent model cache harness must be text or null")
        return cls(specs, discoveredAt, stale, harness)

    @staticmethod
    def _spec(value: object) -> ModelSpec:
        if not isinstance(value, Mapping):
            raise ValueError("Agent model cache entries must be objects")
        unknown = set(value) - {"provider", "name", "reasoning"}
        if unknown:
            raise ValueError(f"Unknown agent model cache entry keys: {sorted(unknown)}")
        provider = value.get("provider")
        name = value.get("name")
        reasoning = value.get("reasoning")
        if not isinstance(provider, str) or not isinstance(name, str):
            raise ValueError("Agent model cache entries require provider and name")
        if reasoning is not None and not isinstance(reasoning, str):
            raise ValueError("Agent model reasoning must be text or null")
        return ModelSpec(provider, name, reasoning)

    def _write(self, target: Path) -> None:
        payload = json.dumps(
            self.toDocument(), ensure_ascii=False, indent=2, allow_nan=False,
        ) + "\n"
        descriptor, temporary = tempfile.mkstemp(
            prefix=".models-", suffix=".tmp", dir=target.parent,
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                os.chmod(temporary, 0o600)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
            os.chmod(target, 0o600)
            directoryDescriptor = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(directoryDescriptor)
            finally:
                os.close(directoryDescriptor)
        except BaseException:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise


class AgentConfig:
    """Static Agent configuration plus its fixed Agent-owned directory.

    This object owns the ``~/.agents/adapter`` layout: the read-only
    ``adapter_home`` identity, ``config.json`` with optimistic revisions, the
    discovered-model snapshot in ``models.json`` and the ``contexts/`` location.
    ``EnvConfig`` is composed here but never written to the persisted document.
    """

    ENVIRONMENT = "OPENLIBR_AGENT_DIR"
    DEFAULT_ADAPTER = Path(".agents") / "adapter"
    CONFIG_FILENAME = "config.json"
    MODELS_FILENAME = "models.json"
    CONTEXTS_DIRECTORY = "contexts"
    TOP_LEVEL = frozenset({"provider_config", "revision"})
    PROVIDER_KEYS = frozenset({"gateway", "api_key", "models"})
    MODEL_KEYS = frozenset({"name", "reasoning", "context_window", "max_tokens"})

    _adapter_home: Path
    _harness: HarnessConfig | None
    _provider_config: ProviderConfig
    _revision: int
    _model: ModelSpec | None
    _env: EnvConfig

    def __init__(self, *args: object, **kwargs: object) -> None:
        raise TypeError(
            "AgentConfig cannot be constructed directly; use "
            "Agent(AgentConfigBuilder()) or the "
            "AgentConfig.createFrom/updateFrom/load/open management entry"
        )

    @classmethod
    def _create(
        cls, adapter_home: str | Path, *,
        harness: HarnessConfig | None,
        provider_config: ProviderConfig | None,
        env: EnvConfig | None,
        revision: int,
        model: ModelSpec | None,
    ) -> "AgentConfig":
        """Build the sole runtime snapshot, binding ``adapter_home`` once."""
        instance = object.__new__(cls)
        instance._adapter_home = cls.adapterDirectory(adapter_home)
        instance._harness = harness
        instance._provider_config = (
            ProviderConfig() if provider_config is None else provider_config
        )
        instance._revision = revision
        instance._model = model
        instance._env = EnvConfig() if env is None else env
        instance.validateStatic()
        return instance

    @classmethod
    def builder(cls):
        from .configbuilder import AgentConfigBuilder

        return AgentConfigBuilder()

    @classmethod
    def adapterDirectory(cls, root: str | Path | None = None) -> Path:
        """Resolve the Agent-owned directory from an explicit root or the environment."""
        if root is None:
            configured = os.environ.get(cls.ENVIRONMENT)
            if configured:
                return Path(configured)
            return Path.home() / cls.DEFAULT_ADAPTER
        if not isinstance(root, (str, Path)):
            raise TypeError("Agent directory root must be a path")
        if isinstance(root, str) and not root.strip():
            raise ValueError("Agent directory root must not be empty")
        return Path(root)

    @property
    def adapter_home(self) -> Path:
        return self._adapter_home

    def configPath(self) -> Path:
        return self._adapter_home / self.CONFIG_FILENAME

    def modelsPath(self) -> Path:
        return self._adapter_home / self.MODELS_FILENAME

    def contextDirectory(self) -> Path:
        return self._adapter_home / self.CONTEXTS_DIRECTORY

    def ensureDirectory(self) -> Path:
        directory = self._adapter_home
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
        return directory

    def contexts(self) -> list[str]:
        """List the saved context identifiers owned by the Agent directory."""
        directory = self.contextDirectory()
        if not directory.exists():
            return []
        return sorted(
            entry.stem for entry in directory.iterdir()
            if entry.is_file() and not entry.is_symlink()
            and entry.suffix == ".json"
        )

    @classmethod
    def products(
        cls, implementations: Mapping[str, type] | None,
    ) -> list[dict[str, object]]:
        """Project the explicit product mapping for the Agent view."""
        products: list[dict[str, object]] = []
        for name, impl in sorted((implementations or {}).items()):
            description = getattr(impl, "__doc__", None) or name
            products.append({
                "name": name,
                "description": description.strip().splitlines()[0],
                "providerRequired": bool(
                    getattr(impl, "providerRequired", False)
                ),
                "providerId": getattr(impl, "providerId", None),
            })
        return products

    @classmethod
    def modelSelector(
        cls, harness: str | None, model: ModelSpec,
        implementations: Mapping[str, type] | None = None,
    ) -> str:
        """Return the stable selector saved by downstream configuration."""
        impl = None if implementations is None else implementations.get(harness)
        return (
            f"{model.provider}/{model.name}"
            if impl is None else impl.modelSelector(model)
        )

    @classmethod
    def modelLabel(
        cls, harness: str | None, model: ModelSpec,
        implementations: Mapping[str, type] | None = None,
    ) -> str:
        """Render one model through its configured product, if it is known."""
        impl = None if implementations is None else implementations.get(harness)
        return (
            f"{model.provider}/{model.name}"
            if impl is None else impl.formatModel(model)
        )

    @classmethod
    def createFrom(
        cls, root: str | Path, sections: Mapping[str, object], *,
        impl: type,
        validateCandidate: Callable[["AgentConfig"], None] | None = None,
    ) -> "AgentConfig":
        """Validate one creation request and publish it as a new configuration.

        Creation always requires the harness implementation selected at the
        application boundary; a harness-less configuration is never persisted.
        """
        if impl is None:
            raise ValueError("Agent configuration creation requires a harness impl")
        directory = cls.adapterDirectory(root)
        base = cls._create(
            directory,
            harness=HarnessConfig(impl), provider_config=ProviderConfig(),
            env=EnvConfig(), revision=0, model=None,
        )
        candidate = base.withSections(
            sections, impl=impl, requireHarness=True,
        )
        if validateCandidate is not None:
            validateCandidate(candidate)
        candidate.saveTo(expectedRevision=None)
        return cls.loadFrom(directory, impl=impl)

    @classmethod
    def updateFrom(
        cls, root: str | Path, patch: Mapping[str, object], *,
        expectedRevision: int, impl: type,
        validateCandidate: Callable[["AgentConfig"], None] | None = None,
    ) -> "AgentConfig":
        """Validate one update request and publish it against ``expectedRevision``."""
        if impl is None:
            raise ValueError("Agent configuration update requires a harness impl")
        directory = cls.adapterDirectory(root)
        expected = cls._expectedRevision(expectedRevision)
        current = cls.loadFrom(directory, impl=impl)
        if expected is not None and current.revision != expected:
            raise cls._revisionConflict(expected, current.revision)
        candidate = current.withSections(
            patch, impl=impl, requireHarness=True,
        )
        if validateCandidate is not None:
            validateCandidate(candidate)
        candidate.saveTo(expectedRevision=expected)
        return cls.loadFrom(directory, impl=impl)

    def withSections(
        self, sections: Mapping[str, object], *,
        impl: type | None = None,
        requireHarness: bool = False,
    ) -> "AgentConfig":
        """Return a validated candidate carrying the requested section patch."""
        if not isinstance(sections, Mapping):
            raise AgentConfigRequestError("The Agent configuration patch must be a mapping")
        unknown = set(sections) - {"provider_config"}
        if unknown:
            raise AgentConfigRequestError(
                f"Unsupported Agent configuration fields: {sorted(unknown)}"
            )
        providerConfig = self._provider_config
        if "provider_config" in sections:
            providerConfig = self._providerConfigFromDocument(
                sections.get("provider_config"), "provider_config",
            )
        if impl is None and self._harness is not None:
            impl = self._harness.impl
        options = {} if self._harness is None else self._harness.options
        candidate = self._create(
            self._adapter_home,
            harness=HarnessConfig(impl, options),
            provider_config=providerConfig,
            env=self._env._copySeed(),
            revision=self._revision,
            model=self._model,
        )
        if requireHarness or (
            candidate.harness is not None and candidate.harness.impl is not None
        ):
            from ..harness.base import Harness

            Harness.validate(candidate)
        return candidate

    def models(self) -> ModelConfig:
        """Return this configuration's model cache, empty when undiscovered."""
        snapshot = self.loadModels()
        return ModelConfig(stale=True) if snapshot is None else snapshot

    def refreshModels(self, env: EnvConfig | None = None) -> ModelConfig:
        """Discover this configuration's models with an owned temporary config.

        Discovery never runs against this configuration or a caller's
        ``EnvConfig``.  It builds an independent static seed, then releases the
        temporary config and harness it created on construction failure,
        discovery failure and success alike.  The caller's environment is only
        read for its declared seed values and is never closed.
        """
        group = self.harness
        if group is None or group.impl is None:
            raise ValueError(
                "Harness impl must be bound before model discovery"
            )
        if env is not None and not isinstance(env, EnvConfig):
            raise TypeError("Model discovery environment must be an EnvConfig")
        seed = self._env if env is None else env
        discovery = self._create(
            self._adapter_home,
            harness=self._harness,
            provider_config=self._provider_config,
            env=seed._copySeed(),
            revision=0,
            model=self._model,
        )
        harness = None
        failure: BaseException | None = None
        try:
            harness = group.impl(discovery)
            specs = harness.listModels()
            ModelConfig(
                specs, ModelConfig.timestamp(), False, group.impl.name,
            ).save(self.modelsPath())
            result = ModelConfig.requireFresh(self.modelsPath())
        except BaseException as error:
            failure = error
        cleanupErrors = self._releaseDiscovery(harness, discovery)
        if failure is not None:
            for cleanupError in cleanupErrors:
                failure.add_note(
                    f"Agent model discovery cleanup failed: {cleanupError!r}"
                )
            raise failure
        if len(cleanupErrors) == 1:
            raise cleanupErrors[0]
        if cleanupErrors:
            raise ExceptionGroup(
                "Agent model discovery cleanup failed", cleanupErrors,
            )
        return result

    @staticmethod
    def _releaseDiscovery(
        harness: object | None, config: "AgentConfig",
    ) -> list[BaseException]:
        errors: list[BaseException] = []
        if harness is not None:
            try:
                harness.close()
            except BaseException as error:
                errors.append(error)
        try:
            config._releaseResources()
        except BaseException as error:
            errors.append(error)
        return errors

    def toBuilder(self):
        """Return an independent builder seeded with the static inputs."""
        from .configbuilder import AgentConfigBuilder

        return AgentConfigBuilder(self)

    @property
    def harness(self) -> HarnessConfig | None:
        return self._harness

    @property
    def provider_config(self) -> ProviderConfig:
        return self._provider_config

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def env(self) -> EnvConfig:
        return self._env

    def model(self) -> ModelSpec | None:
        return self._model

    def _releaseResources(self) -> None:
        """Release config-owned execution resources.

        Internal to the owning Agent or a temporary-discovery scope; this is
        not a second public shutdown entry beside ``Agent.close()``.
        """
        self._env._releaseResources()

    def __copy__(self) -> "AgentConfig":
        raise TypeError(
            "AgentConfig is owned by its Agent and cannot be copied; "
            "derive an independent builder with AgentConfig.toBuilder()"
        )

    def __deepcopy__(self, memo: dict[int, object]) -> "AgentConfig":
        raise TypeError(
            "AgentConfig is owned by its Agent and cannot be copied; "
            "derive an independent builder with AgentConfig.toBuilder()"
        )

    def validateStatic(self) -> None:
        if self._harness is not None and not isinstance(
            self._harness, HarnessConfig,
        ):
            raise ValueError(
                "AgentConfig harness must be a HarnessConfig or None"
            )
        if not isinstance(self._provider_config, ProviderConfig):
            raise ValueError(
                "AgentConfig provider_config must be a ProviderConfig"
            )
        if type(self._revision) is not int or self._revision < 0:
            raise ValueError("AgentConfig revision must be a nonnegative integer")
        if self._model is not None and not isinstance(self._model, ModelSpec):
            raise ValueError("AgentConfig model must be a ModelSpec or None")
        if not isinstance(self._env, EnvConfig):
            raise ValueError("AgentConfig env must be an EnvConfig")
        group = self._harness
        if group is not None and group.impl is not None and not isinstance(
            group.impl, type,
        ):
            raise ValueError("Harness impl must be a type or None")

    def explain(self, key: str) -> dict[str, object]:
        if not isinstance(key, str) or not key:
            raise KeyError(key)
        parts = key.split(".")
        value: object
        if parts == ["revision"]:
            value = self._revision
        elif parts == ["provider_config"]:
            value = self._provider_config
        elif (
            len(parts) == 3 and parts[0] == "provider_config"
            and parts[1] in self._provider_config
        ):
            entry = self._provider_config.require(parts[1])
            if parts[2] not in {"gateway", "api_key", "models"}:
                raise KeyError(key)
            value = getattr(entry, parts[2])
        elif parts[0] == "harness":
            group = self._harness
            if group is None:
                if len(parts) == 1:
                    value = None
                else:
                    raise KeyError(key)
            elif len(parts) == 1:
                value = group
            elif parts == ["harness", "impl"]:
                value = group.impl
            elif parts == ["harness", "options"]:
                value = group.options
            else:
                raise KeyError(key)
        else:
            raise KeyError(key)
        return {"key": key, "value": value, "source": "current"}

    @staticmethod
    def _expectedRevision(value: object) -> int | None:
        if value is None:
            return None
        if type(value) is not int or value < 0:
            raise ValueError(
                "AgentConfig expectedRevision must be a nonnegative integer "
                "or None"
            )
        return value

    @staticmethod
    def _objectPairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate configuration key: {key}")
            result[key] = value
        return result

    @staticmethod
    def _documentRevision(path: Path) -> int | None:
        """Return the published revision, or None when the file is absent."""
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return None
        try:
            document = json.loads(
                raw.decode("utf-8"), object_pairs_hook=AgentConfig._objectPairs,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            raise ValueError(
                f"Existing Agent configuration is invalid and was not "
                f"overwritten: {path}"
            ) from error
        if not isinstance(document, Mapping):
            raise ValueError(
                f"Existing Agent configuration is invalid and was not "
                f"overwritten: {path}"
            )
        revision = document.get("revision")
        if type(revision) is not int or revision < 0:
            raise ValueError(
                f"Existing Agent configuration is invalid and was not "
                f"overwritten: {path}"
            )
        return revision

    @staticmethod
    def _revisionConflict(expected: int | None, actual: int | None) -> ValueError:
        expectedLabel = "an absent file" if expected is None else expected
        actualLabel = "an absent file" if actual is None else actual
        return AgentConfigConflict(
            "Agent configuration changed since it was read: "
            f"expected revision {expectedLabel}, found {actualLabel}"
        )

    def save(
        self, *,
        expectedRevision: int | None | object = _EXPECTED_REVISION_UNSET,
    ) -> Path:
        """Persist the configuration in its owned directory with atomic replacement.

        Passing ``expectedRevision`` enables optimistic conflict checking:
        ``None`` requires the target to be absent, while a nonnegative integer
        requires the current document revision to match. On success the written
        revision becomes ``expectedRevision + 1`` (or ``1`` on first creation).
        Without ``expectedRevision`` the save is an explicit overwrite that
        keeps the current revision, matching the historical contract.
        """
        self.validateStatic()
        group = self.harness
        if group is None or group.impl is None:
            raise ValueError(
                "Agent configuration cannot be persisted without a harness impl"
            )
        from ..harness.base import Harness

        Harness.validate(self)
        target = self.configPath()
        provided = expectedRevision is not _EXPECTED_REVISION_UNSET
        if provided:
            expected = self._expectedRevision(expectedRevision)
            actual = self._documentRevision(target)
            if actual != expected:
                raise self._revisionConflict(expected, actual)
            revision = 1 if expected is None else expected + 1
        else:
            actual = self._documentRevision(target)
            revision = self._revision if actual is None else actual
        directory = target.parent
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
        payload = json.dumps(
            self._encode(revision), ensure_ascii=False,
            indent=2, allow_nan=False,
        ) + "\n"
        descriptor, temporary = tempfile.mkstemp(
            prefix=".config-", suffix=".tmp", dir=directory,
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                os.chmod(temporary, 0o600)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            if provided:
                current = self._documentRevision(target)
                if current != expected:
                    raise self._revisionConflict(expected, current)
            os.replace(temporary, target)
            os.chmod(target, 0o600)
            directoryDescriptor = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(directoryDescriptor)
            finally:
                os.close(directoryDescriptor)
        except BaseException:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise
        self._revision = revision
        group = self.harness
        harness = None if group is None or group.impl is None else getattr(
            group.impl, "name", None,
        )
        try:
            self.invalidateModels(
                harness=(
                    harness
                    if isinstance(harness, str) and harness else None
                ),
            )
        except Exception:
            pass
        return target

    def saveTo(
        self, *,
        expectedRevision: int | None | object = _EXPECTED_REVISION_UNSET,
    ) -> Path:
        """Persist this configuration in its fixed Agent-owned directory.

        The authoritative configuration is published first; the discovered-model
        cache is derived state and is invalidated by ``save`` on a best-effort
        basis because a stale cache must never roll back a published config.
        """
        return self.save(expectedRevision=expectedRevision)

    @classmethod
    def open(
        cls, directory: str | Path | None = None, *,
        impl: type | None = None,
    ) -> "AgentConfig":
        """Open the configuration owned by one Agent directory.

        The directory is resolved through ``adapterDirectory`` and the caller
        supplies the harness implementation selected at the application
        boundary.
        """
        return cls.loadFrom(directory, impl=impl)

    @classmethod
    def loadFrom(
        cls, root: str | Path | None = None, *, impl: type | None = None,
    ) -> "AgentConfig":
        """Load the configuration owned by the Agent directory ``root``."""
        directory = cls.adapterDirectory(root)
        path = directory / cls.CONFIG_FILENAME
        try:
            return cls.load(path, impl=impl)
        except FileNotFoundError:
            raise FileNotFoundError(
                f"Agent configuration not found: {path}"
            ) from None

    @classmethod
    def revisionOf(cls, root: str | Path | None = None) -> int | None:
        """Return the published revision, or None when no configuration exists.

        Reading the revision never resolves the persisted harness name, so it
        also works before the caller supplies an implementation mapping.
        """
        return cls._documentRevision(
            cls.adapterDirectory(root) / cls.CONFIG_FILENAME,
        )

    def loadModels(self) -> ModelConfig | None:
        """Read the discovered-model cache owned by the Agent directory."""
        return ModelConfig.load(self.modelsPath())

    def saveModels(
        self, specs: Iterable[ModelSpec], *,
        harness: str | None = None, discoveredAt: str | None = None,
        stale: bool = False,
    ) -> Path:
        """Persist one discovered model cache under the Agent directory."""
        snapshot = ModelConfig(
            specs,
            ModelConfig.timestamp() if discoveredAt is None else discoveredAt,
            stale,
            harness,
        )
        return snapshot.save(self.modelsPath())

    def invalidateModels(
        self, *, harness: str | None = None,
    ) -> ModelConfig | None:
        """Mark the cache stale, repairing a corrupt file by atomic replacement."""
        return ModelConfig.invalidate(self.modelsPath(), harness=harness)

    def requireFreshModels(self) -> ModelConfig:
        return ModelConfig.requireFresh(self.modelsPath())

    @classmethod
    def load(
        cls, path: Path | str, *, impl: type | None = None,
    ) -> "AgentConfig":
        target = Path(path)
        try:
            raw = target.read_bytes()
        except FileNotFoundError as error:
            raise FileNotFoundError(path) from error
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError("Configuration file is not UTF-8") from error
        try:
            document = json.loads(
                text, object_pairs_hook=cls._objectPairs,
            )
        except json.JSONDecodeError as error:
            raise ValueError("Configuration file is not valid JSON") from error
        return cls._decode(document, impl=impl, adapter_home=target.parent)

    def _encode(self, revision: int) -> dict[str, object]:
        return {
            "provider_config": self._providerConfigDocument(
                self._provider_config,
            ),
            "revision": revision,
        }

    @classmethod
    def _decode(
        cls, document: Mapping[str, object], *, impl: type | None,
        adapter_home: Path,
    ) -> "AgentConfig":
        if not isinstance(document, Mapping):
            raise ValueError("Configuration document must be a mapping")
        unknown = set(document) - cls.TOP_LEVEL
        if unknown:
            raise ValueError(f"Unknown configuration keys: {sorted(unknown)}")
        missing = cls.TOP_LEVEL - set(document)
        if missing:
            raise ValueError(f"Missing configuration keys: {sorted(missing)}")
        revision = document.get("revision")
        if type(revision) is not int or revision < 0:
            raise ValueError("Configuration revision must be a nonnegative integer")
        if impl is not None and not isinstance(impl, type):
            raise ValueError("Configuration harness impl must be a type")
        harness = None if impl is None else HarnessConfig(impl)
        providerConfig = cls._providerConfigFromDocument(
            document.get("provider_config"), "provider_config",
        )
        return cls._create(
            adapter_home,
            harness=harness, provider_config=providerConfig,
            env=EnvConfig(), revision=revision, model=None,
        )

    @classmethod
    def _providerConfigDocument(
        cls, config: ProviderConfig,
    ) -> dict[str, object]:
        return {
            name: cls._providerDocument(entry)
            for name, entry in config.providers.items()
        }

    @classmethod
    def _providerDocument(cls, entry: ProviderEntry) -> dict[str, object]:
        return {
            "gateway": entry.gateway,
            "api_key": entry.api_key,
            "models": [
                cls._modelDocument(model) for model in entry.models
            ],
        }

    @staticmethod
    def _modelDocument(model: ModelEntry) -> dict[str, object]:
        document: dict[str, object] = {"name": model.name}
        if model.reasoning is not None:
            document["reasoning"] = model.reasoning
        if model.context_window is not None:
            document["context_window"] = model.context_window
        if model.max_tokens is not None:
            document["max_tokens"] = model.max_tokens
        return document

    @classmethod
    def _providerConfigFromDocument(
        cls, value: object, label: str,
    ) -> ProviderConfig:
        if value is None:
            return ProviderConfig()
        document = cls._requireMapping(value, label)
        providers: dict[str, ProviderEntry] = {}
        for name, raw in document.items():
            validatedName = ProviderConfig.validateName(name)
            if validatedName in providers:
                raise ValueError(
                    f"Duplicate provider name in {label}: {validatedName}"
                )
            providers[validatedName] = cls._providerFromDocument(
                raw, f"{label}.{validatedName}",
            )
        return ProviderConfig(providers)

    @classmethod
    def _providerFromDocument(
        cls, value: object, label: str,
    ) -> ProviderEntry:
        document = cls._requireMapping(value, label)
        unknown = set(document) - cls.PROVIDER_KEYS
        if unknown:
            raise ValueError(
                f"Unknown provider keys for {label}: {sorted(unknown)}"
            )
        if "gateway" not in document:
            raise ValueError(f"Configuration {label}.gateway is required")
        if "api_key" not in document:
            raise ValueError(f"Configuration {label}.api_key is required")
        rawModels = document.get("models", [])
        if not isinstance(rawModels, list):
            raise ValueError(f"Configuration {label}.models must be a list")
        models = tuple(
            cls._modelFromDocument(item, f"{label}.models[{index}]")
            for index, item in enumerate(rawModels)
        )
        return ProviderEntry(
            cls._text(document.get("gateway"), f"{label}.gateway"),
            cls._text(document.get("api_key"), f"{label}.api_key"),
            models,
        )

    @classmethod
    def _modelFromDocument(
        cls, value: object, label: str,
    ) -> ModelEntry:
        document = cls._requireMapping(value, label)
        unknown = set(document) - cls.MODEL_KEYS
        if unknown:
            raise ValueError(
                f"Unknown model keys for {label}: {sorted(unknown)}"
            )
        if "name" not in document:
            raise ValueError(f"Configuration {label}.name is required")
        return ModelEntry(
            cls._text(document.get("name"), f"{label}.name"),
            cls._optionalText(document.get("reasoning"), f"{label}.reasoning"),
            cls._optionalInteger(
                document.get("context_window"), f"{label}.context_window",
            ),
            cls._optionalInteger(
                document.get("max_tokens"), f"{label}.max_tokens",
            ),
        )

    @staticmethod
    def _requireMapping(value: object, label: str) -> dict:
        if not isinstance(value, Mapping):
            raise ValueError(f"Configuration {label} must be a mapping")
        return dict(value)

    @staticmethod
    def _text(value: object, label: str) -> str:
        if not isinstance(value, str) or not value:
            raise ValueError(f"Configuration {label} must be a nonempty string")
        return value

    @classmethod
    def _optionalText(cls, value: object, label: str) -> str | None:
        if value is None:
            return None
        return cls._text(value, label)

    @staticmethod
    def _optionalInteger(value: object, label: str) -> int | None:
        if value is None:
            return None
        if type(value) is not int or value <= 0:
            raise ValueError(
                f"Configuration {label} must be a positive integer or null"
            )
        return value
