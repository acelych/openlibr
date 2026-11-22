"""Configuration value contracts and the Agent-owned persistence boundary.

Construction-time builders live in :mod:`openlibr.agent.utils.configbuilder`;
this module owns the frozen value snapshots they compose and the ``AgentConfig``
directory layout, ``config.json`` revisions and the discovered-model cache.
JSON documents are internal to ``AgentConfig`` load/save; the model cache state
and its ``models.json`` document are owned by :class:`ModelConfig`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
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

    class DiscoveryError(RuntimeError):
        """The harness could not be constructed or discover models."""

    class CloseError(RuntimeError):
        """Resources used for model discovery could not be released."""

    class PublicationError(OSError):
        """The discovered-model cache could not be published."""

    def __init__(
        self, specs: Iterable[ModelSpec] = (), discoveredAt: str | None = None,
        stale: bool = False, harness: str | None = None,
        sourceRevision: int | None = None,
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
        if sourceRevision is not None and (
            type(sourceRevision) is not int or sourceRevision < 0
        ):
            raise ValueError("ModelConfig sourceRevision must be a nonnegative integer or None")
        self._discovered_at = discoveredAt
        self._stale = stale
        self._harness = harness
        self._source_revision = sourceRevision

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
    def sourceRevision(self) -> int | None:
        return self._source_revision

    @property
    def discovered(self) -> bool:
        return self._discovered_at is not None

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ModelConfig):
            return NotImplemented
        return (
            self._specs, self._discovered_at, self._stale, self._harness, self._source_revision,
        ) == (
            other._specs, other._discovered_at, other._stale, other._harness, other._source_revision,
        )

    def __hash__(self) -> int:
        return hash((self._specs, self._discovered_at, self._stale, self._harness, self._source_revision))

    def __repr__(self) -> str:
        return (
            f"ModelConfig(specs={self._specs!r}, "
            f"discoveredAt={self._discovered_at!r}, stale={self._stale!r}, "
            f"harness={self._harness!r}, sourceRevision={self._source_revision!r})"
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
        target = cls._path(path)
        try:
            document = json.loads(target.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"Agent model cache is invalid: {target}") from error
        return cls.fromDocument(document)

    def save(self, path: str | Path) -> Path:
        self._requireDiscovered()
        target = self._path(path)
        with self._lock(target):
            self._write(target)
        return target

    @staticmethod
    def _path(path: str | Path) -> Path:
        if not isinstance(path, (str, Path)):
            raise TypeError("Agent model cache path must be a path")
        if isinstance(path, str) and not path.strip():
            raise ValueError("Agent model cache path must not be empty")
        return Path(path)

    @staticmethod
    def _lock(target: Path):
        from contextlib import contextmanager
        import fcntl

        @contextmanager
        def locked():
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(target.parent, 0o700)
            descriptor = os.open(target.parent / (target.name + ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
            try:
                os.fchmod(descriptor, 0o600)
                fcntl.flock(descriptor, fcntl.LOCK_EX)
                yield
            finally:
                os.close(descriptor)

        return locked()

    @classmethod
    def invalidate(
        cls, path: str | Path, *, harness: str | None = None,
    ) -> "ModelConfig | None":
        """Mark the cache stale, repairing a corrupt file by atomic replacement."""
        target = cls._path(path)
        with cls._lock(target):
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
                snapshot.discoveredAt if snapshot is not None else cls.timestamp(),
                True,
                snapshot.harness if snapshot is not None else harness,
                snapshot.sourceRevision if snapshot is not None else None,
            )
            invalidated._write(target)
        return invalidated

    @classmethod
    def requireFresh(cls, path: str | Path, *, sourceRevision: int, harness: str) -> "ModelConfig":
        if type(sourceRevision) is not int or sourceRevision < 0:
            raise ValueError("sourceRevision must be a nonnegative integer")
        if not isinstance(harness, str) or not harness:
            raise ValueError("harness must be nonempty text")
        target = cls._path(path)
        snapshot = cls.load(target)
        if snapshot is None:
            raise FileNotFoundError(
                f"Agent model cache not found: {target}"
            )
        if (not snapshot.discovered or snapshot.stale
                or snapshot.sourceRevision != sourceRevision or snapshot.harness != harness):
            raise ValueError(f"Agent model cache is stale or has a different source: {target}")
        return snapshot

    @classmethod
    def refresh(cls, path: str | Path, builder: "AgentConfigBuilder") -> "ModelConfig":
        from .configbuilder import AgentConfigBuilder

        if not isinstance(builder, AgentConfigBuilder):
            raise TypeError("Model discovery requires an AgentConfigBuilder")
        target = cls._path(path)
        directory = builder.directory()
        if target != directory / "models.json":
            raise ValueError("Model cache must be models.json in the builder directory")
        revision = builder.revision
        if type(revision) is not int or revision < 0:
            raise ValueError("Model discovery requires a published revision")
        impl = builder.harness.impl()
        if not isinstance(impl, type):
            raise ValueError("Model discovery requires a harness implementation")
        if builder.model() is not None:
            raise ValueError("Model discovery requires an unset model")
        seed = AgentConfigBuilder(builder)
        provider = seed.provider_config
        published = AgentConfigBuilder.loadFrom(directory, impl=impl)
        if published.revision != revision or published.provider_config != provider:
            raise AgentConfigConflict("Agent model discovery source is stale or modified")
        try:
            cfg = seed.build()
        except Exception as error:
            raise cls.DiscoveryError("Model discovery failed") from error
        harness = None
        failure = None
        try:
            harness = impl(cfg)
            specs = tuple(harness.listModels())
            result = cls(specs, cls.timestamp(), False, harness.name, revision)
        except BaseException as error:
            failure = error
        errors = []
        if harness is not None:
            try:
                harness.close()
            except BaseException as error:
                errors.append(error)
        try:
            cfg._releaseResources()
        except BaseException as error:
            errors.append(error)
        if failure is not None:
            for error in errors:
                failure.add_note(f"Agent model discovery cleanup failed: {error!r}")
            if isinstance(failure, Exception):
                raise cls.DiscoveryError("Model discovery failed") from failure
            raise failure
        if errors:
            if isinstance(errors[0], Exception):
                raise cls.CloseError("Model discovery cleanup failed") from errors[0]
            raise errors[0]
        try:
            result.save(target)
        except OSError as error:
            raise cls.PublicationError("Model cache publication failed") from error
        published = AgentConfigBuilder.loadFrom(directory, impl=impl)
        if published.revision != revision or published.provider_config != provider:
            raise AgentConfigConflict("Agent model discovery source changed; refresh again")
        return result

    def toDocument(self) -> dict[str, object]:
        self._requireDiscovered()
        return {
            "schemaVersion": self.SCHEMA_VERSION,
            "harness": self._harness,
            "sourceRevision": self._source_revision,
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
        allowed = {"schemaVersion", "models", "discoveredAt", "stale", "harness", "sourceRevision"}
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
        return cls(specs, discoveredAt, stale, harness, document.get("sourceRevision"))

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
    """Frozen runtime inputs and their owned execution resources."""

    _adapter_home: Path
    _harness: HarnessConfig | None
    _provider_config: ProviderConfig
    _model: ModelSpec | None
    _env: EnvConfig

    def __init__(self, *args: object, **kwargs: object) -> None:
        raise TypeError("AgentConfig cannot be constructed directly; use AgentConfigBuilder")

    @classmethod
    def _create(
        cls, adapter_home: str | Path, *, harness: HarnessConfig | None,
        provider_config: ProviderConfig | None, env: EnvConfig | None,
        model: ModelSpec | None,
    ) -> "AgentConfig":
        if not isinstance(adapter_home, (str, Path)):
            raise TypeError("Agent directory root must be a path")
        if isinstance(adapter_home, str) and not adapter_home.strip():
            raise ValueError("Agent directory root must not be empty")
        if harness is not None and not isinstance(harness, HarnessConfig):
            raise ValueError("AgentConfig harness must be a HarnessConfig or None")
        if provider_config is not None and not isinstance(provider_config, ProviderConfig):
            raise ValueError("AgentConfig provider_config must be a ProviderConfig")
        if env is not None and not isinstance(env, EnvConfig):
            raise ValueError("AgentConfig env must be an EnvConfig")
        if model is not None and not isinstance(model, ModelSpec):
            raise ValueError("AgentConfig model must be a ModelSpec or None")
        instance = object.__new__(cls)
        instance._adapter_home = Path(adapter_home)
        instance._harness = harness
        instance._provider_config = ProviderConfig() if provider_config is None else provider_config
        instance._env = EnvConfig() if env is None else env
        instance._model = model
        return instance

    @property
    def adapter_home(self) -> Path:
        """Return the construction directory retained for builder derivation."""
        return self._adapter_home

    def contextDirectory(self) -> Path:
        return self._adapter_home / "contexts"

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
    def env(self) -> EnvConfig:
        return self._env

    def model(self) -> ModelSpec | None:
        return self._model

    def _releaseResources(self) -> None:
        """Release resources owned by this runtime configuration."""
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
