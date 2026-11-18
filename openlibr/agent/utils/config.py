"""Configuration value contracts and the Agent-owned persistence boundary.

Construction-time builders live in :mod:`openlibr.agent.utils.configbuilder`;
this module owns the frozen value snapshots they compose and the ``AgentConfig``
directory layout, ``config.json`` revisions and the discovered-model cache.
Document encoding lives in :mod:`openlibr.agent.utils.configcodec`; the model
cache state and its ``models.json`` codec are owned by :class:`ModelConfig`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
from types import MappingProxyType
import tempfile
from urllib.parse import urlsplit


_EXPECTED_REVISION_UNSET = object()


class AgentConfigConflict(ValueError):
    """The requested Agent configuration change conflicts with current state."""


class AgentConfigRequestError(ValueError):
    """An Agent configuration request has an invalid shape or placeholder value."""


@dataclass(frozen=True)
class PathBinding:
    source: Path
    target: str | None = None
    writable: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.source, Path):
            raise ValueError("PathBinding source must be a Path")
        if self.target is not None and not isinstance(self.target, str):
            raise ValueError("PathBinding target must be text or None")
        if not isinstance(self.writable, bool):
            raise ValueError("PathBinding writable must be a boolean")


@dataclass(frozen=True)
class EnvironmentPolicy:
    mode: str = "sandbox"
    backend_executable: str = "bwrap"
    temp_root: Path = field(
        default_factory=lambda: Path.home() / ".cache" / "agent" / "tmp",
    )
    artifact_directory: Path = field(
        default_factory=lambda: Path.home() / ".cache" / "agent" / "artifacts",
    )
    workspace_access: str = "read-only"
    inherit_environment: tuple[str, ...] = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ")
    read_only_paths: tuple[Path, ...] = ()
    writable_paths: tuple[Path, ...] = ()
    bindings: tuple[PathBinding, ...] = ()
    protected_roots: tuple[Path, ...] = ()
    runtime_paths: tuple[Path, ...] = tuple(Path(path) for path in (
        "/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc/ssl/certs",
        "/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf", "/etc/localtime",
    ))
    network: bool = True
    persist_sessions: bool = True
    retain_on_failure: bool = False
    inherit_home: bool = False

    def __post_init__(self):
        for name in (
            "inherit_environment", "read_only_paths", "writable_paths",
            "bindings", "protected_roots", "runtime_paths",
        ):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        if self.mode not in {"sandbox", "host"}:
            raise ValueError("Environment mode must be sandbox or host")
        if self.workspace_access not in {"none", "read-only", "read-write"}:
            raise ValueError("workspace_access must be none, read-only or read-write")
        if not isinstance(self.temp_root, Path) or not isinstance(self.artifact_directory, Path):
            raise ValueError("Temporary and artifact resource directories must be configured")
        if not isinstance(self.backend_executable, str) or not self.backend_executable:
            raise ValueError("backend_executable must be a nonempty string")
        for value in (
            self.network, self.persist_sessions, self.retain_on_failure,
            self.inherit_home,
        ):
            if not isinstance(value, bool):
                raise ValueError("Environment switches must be booleans")
        if self.inherit_home and self.mode != "host":
            raise ValueError("inherit_home is only valid in host mode")
        if any(not isinstance(name, str) or not name for name in self.inherit_environment):
            raise ValueError("inherit_environment must contain variable names")
        if not all(isinstance(binding, PathBinding) for binding in self.bindings):
            raise ValueError("bindings must contain PathBinding values")
        for paths in (self.read_only_paths, self.writable_paths, self.runtime_paths,
                      self.protected_roots):
            if not all(isinstance(path, Path) for path in paths):
                raise ValueError("environment paths must be Path values")


class PathConfig:
    """Resolved workspace and adapter locations."""

    def __init__(self, workspace: Path | str, adapter: Path | str) -> None:
        self._workspace = self._normalize(workspace, "workspace")
        self._adapter = self._normalize(adapter, "adapter")

    @staticmethod
    def _normalize(value: Path | str, name: str) -> Path:
        if not isinstance(value, (str, Path)):
            raise TypeError(f"PathConfig {name} must be a path")
        if isinstance(value, str) and not value.strip():
            raise ValueError(f"PathConfig {name} must not be empty")
        return Path(value).expanduser().resolve()

    @property
    def workspace(self) -> Path:
        return self._workspace

    @property
    def adapter(self) -> Path:
        return self._adapter


class AgentRuntime:
    """Application-supplied workspace, environment and execution policy.

    Runtime values are deliberately not part of ``AgentConfig`` and are never
    written to ``config.json``.  ``AgentConfigBuilder`` snapshots them for one
    Agent construction so the harness can open its execution environment.
    """

    def __init__(
        self,
        paths: PathConfig,
        environment: Mapping[str, str] | None = None,
        exec: EnvironmentPolicy | None = None,
    ) -> None:
        if not isinstance(paths, PathConfig):
            raise ValueError("AgentRuntime paths must be a PathConfig")
        if environment is None:
            environment = {}
        if not isinstance(environment, Mapping):
            raise ValueError("AgentRuntime environment must be a mapping")
        values: dict[str, str] = {}
        for name, value in environment.items():
            if (
                not isinstance(name, str) or not name
                or "=" in name or "\x00" in name
            ):
                raise ValueError(
                    "Environment names must be nonempty and contain no '=' or NUL"
                )
            if not isinstance(value, str):
                raise ValueError("Environment values must be strings")
            values[name] = value
        if exec is not None and not isinstance(exec, EnvironmentPolicy):
            raise ValueError("AgentRuntime exec must be an EnvironmentPolicy or None")
        self._paths = paths
        self._environment = values
        self._exec = EnvironmentPolicy() if exec is None else exec

    @property
    def paths(self) -> PathConfig:
        return self._paths

    @property
    def environment(self) -> dict[str, str]:
        return dict(self._environment)

    @property
    def exec(self) -> EnvironmentPolicy:
        return self._exec

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, AgentRuntime):
            return NotImplemented
        return (
            self._paths.workspace, self._paths.adapter,
            self._environment, self._exec,
        ) == (
            other._paths.workspace, other._paths.adapter,
            other._environment, other._exec,
        )

    def __repr__(self) -> str:
        return (
            f"AgentRuntime(paths={self._paths!r}, "
            f"environment={self._environment!r}, exec={self._exec!r})"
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
    """The single harness implementation selected by the Agent."""

    def __init__(self, impl: type | None = None) -> None:
        if impl is not None and not isinstance(impl, type):
            raise ValueError("Harness impl must be a type or None")
        self._impl = impl

    @property
    def impl(self) -> type | None:
        return self._impl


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
        target = Path(path).expanduser()
        if not target.exists():
            return None
        try:
            document = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"Agent model cache is invalid: {target}") from error
        return cls.fromDocument(document)

    def save(self, path: str | Path) -> Path:
        self._requireDiscovered()
        target = Path(path).expanduser()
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
        target = Path(path).expanduser()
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
        target = Path(path).expanduser()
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
    """Static Agent configuration plus the Agent-owned directory it persists in.

    This object owns the ``~/.agents/adapter`` layout: directory resolution,
    ``config.json`` with optimistic revisions, the discovered-model snapshot in
    ``models.json`` and the ``contexts/`` location.  Workspace, environment and
    execution policy are application runtime inputs and are not stored here.
    """

    ENVIRONMENT = "OPENLIBR_AGENT_DIR"
    DEFAULT_ADAPTER = Path(".agents") / "adapter"

    def __init__(
        self,
        harness: HarnessConfig | None = None,
        provider_config: ProviderConfig | None = None,
        revision: int = 0,
        model: ModelSpec | None = None,
    ) -> None:
        self._harness = deepcopy(harness) if harness is not None else None
        self._provider_config = (
            ProviderConfig() if provider_config is None else provider_config
        )
        self._revision = revision
        if model is not None and not isinstance(model, ModelSpec):
            raise ValueError("AgentConfig model must be a ModelSpec or None")
        self._model = model
        self.validateStatic()

    @classmethod
    def builder(cls):
        from .configbuilder import AgentConfigBuilder

        return AgentConfigBuilder()

    @classmethod
    def adapterDirectory(cls, root: str | Path | None = None) -> Path:
        """Resolve the Agent-owned directory from an explicit root or the environment."""
        if root is None:
            configured = os.environ.get(cls.ENVIRONMENT)
            root = (
                Path(configured) if configured
                else Path.home() / cls.DEFAULT_ADAPTER
            )
        if not isinstance(root, (str, Path)):
            raise TypeError("Agent directory root must be a path")
        if isinstance(root, str) and not root.strip():
            raise ValueError("Agent directory root must not be empty")
        return Path(root).expanduser().resolve()

    @classmethod
    def configPath(cls, root: str | Path | None = None) -> Path:
        return cls.adapterDirectory(root) / "config.json"

    @classmethod
    def modelsPath(cls, root: str | Path | None = None) -> Path:
        return cls.adapterDirectory(root) / "models.json"

    @classmethod
    def contextDirectory(cls, root: str | Path | None = None) -> Path:
        return cls.adapterDirectory(root) / "contexts"

    @classmethod
    def ensureDirectory(cls, root: str | Path | None = None) -> Path:
        directory = cls.adapterDirectory(root)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
        return directory

    @classmethod
    def contexts(cls, root: str | Path | None = None) -> list[str]:
        """List the saved context identifiers owned by the Agent directory."""
        directory = cls.contextDirectory(root)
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
        environment: Mapping[str, str] | None = None,
    ) -> "AgentConfig":
        """Validate one creation request and publish it as a new configuration.

        Creation always requires the harness implementation selected at the
        application boundary; a harness-less configuration is never persisted.
        """
        if impl is None:
            raise ValueError("Agent configuration creation requires a harness impl")
        directory = cls.adapterDirectory(root)
        base = cls(HarnessConfig(impl))
        candidate = base.withSections(
            sections, impl=impl, requireHarness=True,
            environment=environment,
        )
        if validateCandidate is not None:
            validateCandidate(candidate)
        candidate.saveTo(directory, expectedRevision=None)
        return cls.loadFrom(directory, impl=impl)

    @classmethod
    def updateFrom(
        cls, root: str | Path, patch: Mapping[str, object], *,
        expectedRevision: int, impl: type,
        validateCandidate: Callable[["AgentConfig"], None] | None = None,
        environment: Mapping[str, str] | None = None,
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
            environment=environment,
        )
        if validateCandidate is not None:
            validateCandidate(candidate)
        candidate.saveTo(directory, expectedRevision=expected)
        return cls.loadFrom(directory, impl=impl)

    def withSections(
        self, sections: Mapping[str, object], *,
        impl: type | None = None,
        requireHarness: bool = False,
        environment: Mapping[str, str] | None = None,
    ) -> "AgentConfig":
        """Return a validated candidate carrying the requested section patch."""
        if not isinstance(sections, Mapping):
            raise AgentConfigRequestError("The Agent configuration patch must be a mapping")
        unknown = set(sections) - {"provider_config"}
        if unknown:
            raise AgentConfigRequestError(
                f"Unsupported Agent configuration fields: {sorted(unknown)}"
            )
        document = self.toDocument()
        self._mergeProviderConfig(document, sections.get("provider_config"))
        if impl is None and self._harness is not None:
            impl = self._harness.impl
        candidate = self.fromDocument(document, impl=impl)
        if requireHarness or (
            candidate.harness is not None and candidate.harness.impl is not None
        ):
            candidate.toBuilder().build()
        candidate._validateProtectedPaths(environment)
        return candidate

    def protectedPaths(
        self, *, environment: Mapping[str, str] | None = None,
    ) -> tuple[Path, ...]:
        """Return the adapter-owned resources this configuration protects."""
        group = self.harness
        if group is None or group.impl is None:
            return ()
        return tuple(
            group.impl.protectedPaths(group, environment=environment)
        )

    def models(self, root: str | Path | None = None) -> ModelConfig:
        """Return this configuration's model cache, empty when undiscovered."""
        snapshot = self.loadModels(root)
        return ModelConfig(stale=True) if snapshot is None else snapshot

    def refreshModels(
        self, root: str | Path | None = None, *,
        runtime: AgentRuntime | None = None,
    ) -> ModelConfig:
        """Discover this configuration's models and atomically refresh the cache.

        ``runtime`` lets an application pass the same workspace, environment,
        adapter and exec inputs used to construct its Agent.  Standalone callers
        may omit it and get the management default.
        """
        group = self.harness
        if group is None or group.impl is None:
            raise ValueError(
                "Harness impl must be bound before model discovery"
            )
        directory = self.adapterDirectory(root)
        if runtime is None:
            runtime = AgentRuntime(
                PathConfig(Path.cwd(), directory),
                {},
                EnvironmentPolicy(mode="host", inherit_home=True),
            )
        elif not isinstance(runtime, AgentRuntime):
            raise TypeError("Model discovery runtime must be an AgentRuntime")
        specs = group.impl(self, runtime).listModels()
        snapshot = ModelConfig(
            specs, ModelConfig.timestamp(), False, group.impl.name,
        )
        snapshot.save(self.modelsPath(directory))
        return ModelConfig.requireFresh(self.modelsPath(directory))

    def _validateProtectedPaths(
        self, environment: Mapping[str, str] | None = None,
    ) -> None:
        try:
            self.protectedPaths(environment=environment)
        except Exception as error:
            raise ValueError(
                f"Agent protected paths failed: {error}"
            ) from None

    def _mergeHarness(self, document: dict, value: object) -> None:
        if value is None:
            return
        if not isinstance(value, Mapping):
            raise AgentConfigRequestError("harness must be a JSON object")
        unknown = set(value) - {"impl"}
        if unknown:
            raise AgentConfigRequestError(
                f"Unsupported harness fields: {sorted(unknown)}"
            )
        harness = document.get("harness")
        if not isinstance(harness, dict):
            harness = {}
            document["harness"] = harness
        if "impl" in value:
            harness["impl"] = deepcopy(value["impl"])

    def _mergeProviderConfig(self, document: dict, value: object) -> None:
        if value is None:
            return
        from .configcodec import AgentConfigCodec

        document["provider_config"] = AgentConfigCodec.providerConfigDocument(
            AgentConfigCodec.providerConfigFromDocument(
                value, "provider_config",
            )
        )

    def toBuilder(self):
        """Return a static-only builder; runtime inputs are not copied.

        Workspace, adapter directory, environment and exec are application
        runtime inputs rather than AgentConfig values.  Use ``Agent.toBuilder``
        when the derived builder must keep the current runtime.
        """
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

    def model(self) -> ModelSpec | None:
        return self._model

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
        self, path: Path | str | None = None, *,
        expectedRevision: int | None | object = _EXPECTED_REVISION_UNSET,
    ) -> Path:
        """Persist the configuration with atomic replacement.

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
        target = (
            Path(path).expanduser() if path is not None
            else self.configPath()
        )
        target = Path(os.path.abspath(target))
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
        from .configcodec import AgentConfigCodec

        payload = json.dumps(
            AgentConfigCodec.encode(self, revision), ensure_ascii=False,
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
        if target == self.configPath(directory):
            group = self.harness
            harness = None if group is None or group.impl is None else getattr(
                group.impl, "name", None,
            )
            try:
                self.invalidateModels(
                    root=directory,
                    harness=(
                        harness
                        if isinstance(harness, str) and harness else None
                    ),
                )
            except Exception:
                pass
        return target

    def saveTo(
        self, root: str | Path, *,
        expectedRevision: int | None | object = _EXPECTED_REVISION_UNSET,
    ) -> Path:
        """Persist this configuration in the Agent-owned directory ``root``.

        The authoritative configuration is published first; the discovered-model
        cache is derived state and is invalidated by ``save`` on a best-effort
        basis because a stale cache must never roll back a published config.
        """
        directory = self.adapterDirectory(root)
        return self.save(
            self.configPath(directory), expectedRevision=expectedRevision,
        )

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
        path = directory / "config.json"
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
        return cls._documentRevision(cls.configPath(root))

    @classmethod
    def loadModels(
        cls, root: str | Path | None = None,
    ) -> ModelConfig | None:
        """Read the discovered-model cache owned by the Agent directory."""
        return ModelConfig.load(cls.modelsPath(root))

    @classmethod
    def saveModels(
        cls, specs: Iterable[ModelSpec], *, root: str | Path | None = None,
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
        return snapshot.save(cls.modelsPath(root))

    @classmethod
    def invalidateModels(
        cls, *, root: str | Path | None = None, harness: str | None = None,
    ) -> ModelConfig | None:
        """Mark the cache stale, repairing a corrupt file by atomic replacement."""
        return ModelConfig.invalidate(cls.modelsPath(root), harness=harness)

    @classmethod
    def requireFreshModels(
        cls, root: str | Path | None = None,
    ) -> ModelConfig:
        return ModelConfig.requireFresh(cls.modelsPath(root))

    @classmethod
    def load(
        cls, path: Path | str, *, impl: type | None = None,
    ) -> "AgentConfig":
        target = Path(path).expanduser()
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
        return cls.fromDocument(document, impl=impl)

    def toDocument(self) -> dict[str, object]:
        from .configcodec import AgentConfigCodec

        return AgentConfigCodec.encode(self, self._revision)

    @classmethod
    def fromDocument(
        cls, document: Mapping[str, object], *, impl: type | None = None,
    ) -> "AgentConfig":
        from .configcodec import AgentConfigCodec

        return AgentConfigCodec.decode(document, impl=impl,
        )
