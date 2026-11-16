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
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

from .values import JsonValue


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


class ProviderConfig:
    """Immutable provider id, endpoint and optional API key variable.

    ``provider`` is a required provider identity.  A configured endpoint
    without a provider id cannot be applied by any harness, so construction
    fails instead of persisting a value that only fails at run time.
    """

    _environmentName = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

    def __init__(
        self,
        base_url: str,
        api_key_env: str | None = None,
        *,
        provider: str,
    ) -> None:
        self._provider = self._validateProvider(provider)
        self._base_url = self._validateBaseUrl(base_url)
        self._api_key_env = self._validateApiKeyEnv(api_key_env)

    @classmethod
    def _validateProvider(cls, value: object) -> str:
        if not isinstance(value, str) or not value:
            raise ValueError("Provider id is required and must be a nonempty string")
        if any(
            character.isspace() or ord(character) < 32 or ord(character) == 127
            for character in value
        ):
            raise ValueError("Provider id must not contain whitespace or control characters")
        return value

    @classmethod
    def _validateBaseUrl(cls, value: object) -> str:
        if not isinstance(value, str) or not value:
            raise ValueError("Provider base_url must be a nonempty HTTP or HTTPS URL")
        if any(
            character.isspace() or ord(character) < 32 or ord(character) == 127
            for character in value
        ):
            raise ValueError(
                "Provider base_url must not contain whitespace or control characters"
            )
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.netloc or not parts.hostname:
            raise ValueError("Provider base_url must be an absolute HTTP or HTTPS URL")
        if parts.username is not None or parts.password is not None:
            raise ValueError("Provider base_url must not contain user information")
        if "?" in value or "#" in value or parts.query or parts.fragment:
            raise ValueError("Provider base_url must not contain a query or fragment")
        try:
            port = parts.port
        except ValueError as error:
            raise ValueError("Provider base_url has an invalid port") from error
        if port is not None and not 0 < port < 65536:
            raise ValueError("Provider base_url has an invalid port")
        return value

    @classmethod
    def _validateApiKeyEnv(cls, value: object) -> str | None:
        if value is None:
            return None
        if (
            not isinstance(value, str)
            or cls._environmentName.fullmatch(value) is None
        ):
            raise ValueError(
                "Provider api_key_env must be an environment variable name or None"
            )
        return value

    @property
    def provider(self) -> str:
        return self._provider

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def api_key_env(self) -> str | None:
        return self._api_key_env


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
    """One harness: implementation type, provider, environment and options."""

    def __init__(
        self,
        impl: type | None = None,
        options: Mapping[str, JsonValue] | None = None,
        *,
        executable: str | None = None,
        provider: ProviderConfig | None = None,
        config_file: str | Path | None = None,
        environment: Mapping[str, str] | None = None,
        base: Path | None = None,
    ) -> None:
        if impl is not None and not isinstance(impl, type):
            raise ValueError("Harness impl must be a type or None")
        if executable is not None and (
            not isinstance(executable, str) or not executable
        ):
            raise ValueError("Harness executable must be nonempty text or None")
        if provider is not None and not isinstance(provider, ProviderConfig):
            raise ValueError("Harness provider must be a ProviderConfig or None")
        self._impl = impl
        self._options = self._validateOptions(options)
        self._executable = executable
        self._provider = provider
        self._config_file = self._validateConfigFile(config_file, base=base)
        self._environment = self._validateEnvironment(environment)

    @staticmethod
    def _validateConfigFile(
        value: str | Path | None, *, base: Path | None = None,
    ) -> Path | None:
        if value is None:
            return None
        if isinstance(value, str):
            if not value.strip():
                raise ValueError("Harness config_file must be a path or None")
            path = Path(value).expanduser()
        elif isinstance(value, Path):
            path = value.expanduser()
        else:
            raise ValueError("Harness config_file must be a path or None")
        if not path.is_absolute():
            if base is None:
                raise ValueError(
                    "Harness config_file must be absolute or relative to the "
                    "Agent directory"
                )
            path = Path(base).expanduser() / path
        return path.resolve()

    @classmethod
    def _validateEnvironment(
        cls, value: Mapping[str, str] | None,
    ) -> dict[str, str]:
        if value is None:
            return {}
        if not isinstance(value, Mapping):
            raise ValueError("Harness environment must be a mapping")
        result: dict[str, str] = {}
        for key, item in value.items():
            cls._validateEnvironmentName(key)
            if not isinstance(item, str):
                raise ValueError("Harness environment values must be strings")
            result[key] = item
        return result

    @staticmethod
    def _validateEnvironmentName(value: object) -> None:
        if (
            not isinstance(value, str) or not value
            or "=" in value or "\x00" in value
        ):
            raise ValueError(
                "Harness environment names must be nonempty and contain no '=' or NUL"
            )

    @classmethod
    def _validateOptions(
        cls, options: Mapping[str, JsonValue] | None,
    ) -> dict[str, JsonValue]:
        if options is None:
            return {}
        if not isinstance(options, Mapping):
            raise ValueError("Harness options must be a mapping")
        result: dict[str, JsonValue] = {}
        for key, value in options.items():
            if not isinstance(key, str) or not key:
                raise ValueError("Harness option names must be nonempty strings")
            result[key] = cls._jsonValue(value, set())
        return result

    @classmethod
    def _jsonValue(cls, value: object, active: set[int]) -> JsonValue:
        if value is None or isinstance(value, (str, bool)):
            return value
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError("Harness option numbers must be finite")
            return value
        if isinstance(value, list):
            marker = id(value)
            if marker in active:
                raise ValueError("Harness options must not contain cycles")
            active.add(marker)
            try:
                return [cls._jsonValue(item, active) for item in value]
            finally:
                active.remove(marker)
        if isinstance(value, dict):
            marker = id(value)
            if marker in active:
                raise ValueError("Harness options must not contain cycles")
            active.add(marker)
            try:
                result: dict[str, JsonValue] = {}
                for key, item in value.items():
                    if not isinstance(key, str) or not key:
                        raise ValueError(
                            "Harness option object names must be nonempty strings"
                        )
                    result[key] = cls._jsonValue(item, active)
                return result
            finally:
                active.remove(marker)
        raise ValueError("Harness options must contain only JSON values")

    @property
    def impl(self) -> type | None:
        return self._impl

    @property
    def executable(self) -> str | None:
        return self._executable

    @property
    def provider(self) -> ProviderConfig | None:
        return self._provider

    @property
    def config_file(self) -> Path | None:
        return self._config_file

    @property
    def environment(self) -> dict[str, str]:
        return dict(self._environment)

    @property
    def options(self) -> dict[str, JsonValue]:
        return deepcopy(self._options)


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
        self._discoveredAt = discoveredAt
        self._stale = stale
        self._harness = harness

    @property
    def specs(self) -> tuple[ModelSpec, ...]:
        return self._specs

    @property
    def discoveredAt(self) -> str | None:
        return self._discoveredAt

    @property
    def stale(self) -> bool:
        return self._stale

    @property
    def harness(self) -> str | None:
        return self._harness

    @property
    def discovered(self) -> bool:
        return self._discoveredAt is not None

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ModelConfig):
            return NotImplemented
        return (
            self._specs, self._discoveredAt, self._stale, self._harness,
        ) == (
            other._specs, other._discoveredAt, other._stale, other._harness,
        )

    def __hash__(self) -> int:
        return hash((self._specs, self._discoveredAt, self._stale, self._harness))

    def __repr__(self) -> str:
        return (
            f"ModelConfig(specs={self._specs!r}, "
            f"discoveredAt={self._discoveredAt!r}, stale={self._stale!r}, "
            f"harness={self._harness!r})"
        )

    @staticmethod
    def timestamp() -> str:
        return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    def _requireDiscovered(self) -> None:
        if self._discoveredAt is None:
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
            "discoveredAt": self._discoveredAt,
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
    """Shared configuration and the Agent-owned directory it persists in.

    This object owns the ``~/.agents/adapter`` layout: directory resolution,
    ``config.json`` with optimistic revisions, the discovered-model snapshot in
    ``models.json`` and the ``contexts/`` location.  OpenLibr's business
    configuration lives elsewhere and never supplies this directory.
    """

    ENVIRONMENT = "OPENLIBR_AGENT_DIR"
    DEFAULT_ADAPTER = Path(".agents") / "adapter"

    def __init__(
        self,
        paths: PathConfig,
        environment: Mapping[str, str] | None = None,
        exec: EnvironmentPolicy | None = None,
        harness: HarnessConfig | None = None,
        revision: int = 0,
        model: ModelSpec | None = None,
    ) -> None:
        self._paths = deepcopy(paths)
        self._environment = self._mapping(deepcopy(environment), "environment")
        self._exec = deepcopy(exec) if exec is not None else EnvironmentPolicy()
        self._harness = deepcopy(harness) if harness is not None else None
        self._revision = revision
        if model is not None and not isinstance(model, ModelSpec):
            raise ValueError("AgentConfig model must be a ModelSpec or None")
        self._model = model
        self.validateStatic()

    @staticmethod
    def _mapping(value: Mapping | None, name: str) -> dict:
        if value is None:
            return {}
        if not isinstance(value, Mapping):
            raise ValueError(f"AgentConfig {name} must be a mapping")
        return dict(value)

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
        implementations: Mapping[str, type] | None = None,
        validateCandidate: Callable[["AgentConfig"], None] | None = None,
    ) -> "AgentConfig":
        """Validate one creation request and publish it as a new configuration."""
        directory = cls.adapterDirectory(root)
        base = cls(
            PathConfig(Path.cwd(), directory),
            harness=HarnessConfig(None, {}),
        )
        candidate = base.withSections(
            sections, implementations=implementations, requireHarness=True,
        )
        if validateCandidate is not None:
            validateCandidate(candidate)
        candidate.saveTo(directory, expectedRevision=None)
        return cls.loadFrom(directory, implementations=implementations)

    @classmethod
    def updateFrom(
        cls, root: str | Path, patch: Mapping[str, object], *,
        expectedRevision: int, implementations: Mapping[str, type] | None = None,
        validateCandidate: Callable[["AgentConfig"], None] | None = None,
    ) -> "AgentConfig":
        """Validate one update request and publish it against ``expectedRevision``."""
        directory = cls.adapterDirectory(root)
        expected = cls._expectedRevision(expectedRevision)
        current = cls.loadFrom(directory, implementations=implementations)
        if expected is not None and current.revision != expected:
            raise cls._revisionConflict(expected, current.revision)
        candidate = current.withSections(
            patch, implementations=implementations, requireHarness=True,
        )
        if validateCandidate is not None:
            validateCandidate(candidate)
        candidate.saveTo(directory, expectedRevision=expected)
        return cls.loadFrom(directory, implementations=implementations)

    def withSections(
        self, sections: Mapping[str, object], *,
        implementations: Mapping[str, type] | None = None,
        requireHarness: bool = False,
    ) -> "AgentConfig":
        """Return a validated candidate carrying the requested section patch."""
        if not isinstance(sections, Mapping):
            raise AgentConfigRequestError("The Agent configuration patch must be a mapping")
        unknown = set(sections) - {"paths", "environment", "exec", "harness"}
        if unknown:
            raise AgentConfigRequestError(
                f"Unsupported Agent configuration fields: {sorted(unknown)}"
            )
        document = self.toDocument()
        self._mergePaths(document, sections.get("paths"))
        self._mergeEnvironment(document, sections.get("environment"))
        self._mergeExec(document, sections.get("exec"))
        self._mergeHarness(document, sections.get("harness"))
        if requireHarness:
            harness = document.get("harness")
            impl = harness.get("impl") if isinstance(harness, dict) else None
            if not isinstance(impl, str) or not impl.strip():
                raise ValueError(
                    "harness.impl is required when creating the Agent configuration"
                )
        candidate = self.fromDocument(
            document, implementations=implementations,
        )
        candidate.toBuilder().build()
        candidate._validateProtectedPaths()
        return candidate

    def protectedPaths(self) -> tuple[Path, ...]:
        """Return the adapter-owned resources this configuration protects."""
        group = self.harness
        if group is None or group.impl is None:
            return ()
        environment = {**self.environment, **group.environment}
        return tuple(group.impl.protectedPaths(group, environment=environment))

    @property
    def models(self) -> ModelConfig:
        """Return this configuration's model cache, empty when undiscovered."""
        snapshot = self.loadModels(self.paths.adapter)
        return ModelConfig(stale=True) if snapshot is None else snapshot

    def refreshModels(self) -> ModelConfig:
        """Discover this configuration's models and atomically refresh the cache."""
        group = self.harness
        if group is None or group.impl is None:
            raise ValueError(
                "Harness impl must be bound before model discovery"
            )
        specs = group.impl(self).listModels()
        snapshot = ModelConfig(
            specs, ModelConfig.timestamp(), False, group.impl.name,
        )
        snapshot.save(self.modelsPath(self.paths.adapter))
        return ModelConfig.requireFresh(self.modelsPath(self.paths.adapter))

    def _validateProtectedPaths(self) -> None:
        try:
            self.protectedPaths()
        except Exception as error:
            raise ValueError(
                f"Agent protected paths failed: {error}"
            ) from None

    def _mergePaths(self, document: dict, value: object) -> None:
        if value is None:
            return
        if not isinstance(value, Mapping):
            raise AgentConfigRequestError("paths must be a JSON object")
        unknown = set(value) - {"workspace"}
        if unknown:
            raise AgentConfigRequestError(
                f"Unsupported Agent path fields: {sorted(unknown)}"
            )
        if "workspace" in value:
            workspace = value["workspace"]
            if not isinstance(workspace, str) or not workspace.strip():
                raise ValueError("paths.workspace must be a nonempty string")
            document["paths"]["workspace"] = workspace

    def _mergeExec(self, document: dict, value: object) -> None:
        if value is None:
            return
        if not isinstance(value, Mapping):
            raise AgentConfigRequestError("exec must be a JSON object")
        document["exec"].update(deepcopy(dict(value)))

    def _mergeHarness(self, document: dict, value: object) -> None:
        if value is None:
            return
        if not isinstance(value, Mapping):
            raise AgentConfigRequestError("harness must be a JSON object")
        harness = document.get("harness")
        if not isinstance(harness, dict):
            raise AgentConfigConflict("The Agent configuration has no harness")
        for key, item in value.items():
            if key == "environment":
                self._mergeEnvironment(
                    harness, item, "harness.environment", fullKey="environment",
                )
            elif key == "options":
                if not isinstance(item, dict):
                    raise ValueError("harness.options must be a JSON object")
                harness[key] = deepcopy(item)
            else:
                harness[key] = deepcopy(item)

    def _mergeEnvironment(
        self, document: dict, value: object, label: str = "environment",
        *, fullKey: str | None = None,
    ) -> None:
        if value is None:
            return
        if not isinstance(value, Mapping):
            raise AgentConfigRequestError(f"{label} must be a JSON object")
        key = "environment" if fullKey is None else fullKey
        target = document.get(key)
        if not isinstance(target, dict):
            target = {}
            document[key] = target
        for name, item in value.items():
            if (
                item is None
                or (
                    isinstance(item, str)
                    and item.strip().lower() in {"***", "<redacted>"}
                )
            ):
                raise AgentConfigRequestError(
                    f"{label}.{name} must be omitted, not sent as a redacted "
                    "placeholder"
                )
            if not isinstance(item, str):
                raise ValueError(f"{label}.{name} must be a string")
            target[name] = item

    def toBuilder(self):
        from .configbuilder import AgentConfigBuilder

        return AgentConfigBuilder(self)

    @property
    def paths(self) -> PathConfig:
        return self._paths

    @property
    def environment(self) -> dict[str, str]:
        return dict(self._environment)

    @property
    def exec(self) -> EnvironmentPolicy:
        return self._exec

    @property
    def harness(self) -> HarnessConfig | None:
        return self._harness

    @property
    def revision(self) -> int:
        return self._revision

    def model(self) -> ModelSpec | None:
        return self._model

    def validateStatic(self) -> None:
        if not isinstance(self._paths, PathConfig):
            raise ValueError("AgentConfig paths must be a PathConfig")
        if not isinstance(self._exec, EnvironmentPolicy):
            raise ValueError("AgentConfig exec must be an EnvironmentPolicy")
        if self._harness is not None and not isinstance(
            self._harness, HarnessConfig,
        ):
            raise ValueError(
                "AgentConfig harness must be a HarnessConfig or None"
            )
        if type(self._revision) is not int or self._revision < 0:
            raise ValueError("AgentConfig revision must be a nonnegative integer")
        if not isinstance(self._environment, Mapping):
            raise ValueError("AgentConfig environment must be a mapping")
        for key, value in self._environment.items():
            HarnessConfig._validateEnvironmentName(key)
            if not isinstance(value, str):
                raise ValueError("Environment values must be strings")
        group = self._harness
        if group is not None:
            if group.impl is not None and not isinstance(group.impl, type):
                raise ValueError("Harness impl must be a type or None")
            if group.executable is not None and (
                not isinstance(group.executable, str) or not group.executable
            ):
                raise ValueError("Harness executable must be nonempty text or None")
            if group.provider is not None and not isinstance(
                group.provider, ProviderConfig,
            ):
                raise ValueError("Harness provider must be a ProviderConfig or None")
            if group.config_file is not None and not isinstance(
                group.config_file, Path,
            ):
                raise ValueError("Harness config_file must be a Path or None")
            if (
                group.config_file is not None
                and not group.config_file.is_absolute()
            ):
                raise ValueError(
                    "Harness config_file must be anchored to the Agent "
                    "directory or an absolute path"
                )
            if not isinstance(group.environment, Mapping):
                raise ValueError("Harness environment must be a mapping")
            for key, value in group.environment.items():
                HarnessConfig._validateEnvironmentName(key)
                if not isinstance(value, str):
                    raise ValueError(
                        "Harness environment values must be strings"
                    )
            for key in group.options:
                if not isinstance(key, str) or not key:
                    raise ValueError(
                        "Harness option names must be nonempty strings"
                    )

    def explain(self, key: str) -> dict[str, object]:
        if not isinstance(key, str) or not key:
            raise KeyError(key)
        parts = key.split(".")
        value: object
        if parts == ["revision"]:
            value = self._revision
        elif parts == ["environment"]:
            value = self.environment
        elif parts[0] == "paths" and len(parts) == 2 and parts[1] in {
            "workspace", "adapter",
        }:
            value = getattr(self._paths, parts[1])
        elif parts[0] == "environment" and len(parts) == 2:
            if parts[1] not in self._environment:
                raise KeyError(key)
            value = self._environment[parts[1]]
        elif parts[0] == "exec":
            if len(parts) == 1:
                value = self._exec
            elif len(parts) == 2 and parts[1] in {
                item.name for item in fields(EnvironmentPolicy)
            }:
                value = getattr(self._exec, parts[1])
            else:
                raise KeyError(key)
        elif parts[0] == "harness":
            group = self._harness
            if group is None:
                if len(parts) == 1:
                    value = None
                else:
                    raise KeyError(key)
            elif len(parts) == 1:
                value = group
            elif len(parts) == 2 and parts[1] in {
                "impl", "executable", "provider", "config_file",
            }:
                value = getattr(group, parts[1])
            elif len(parts) == 2 and parts[1] == "environment":
                value = group.environment
            elif len(parts) == 2 and parts[1] == "options":
                value = group.options
            elif len(parts) == 3 and parts[1] == "provider" and parts[2] in {
                "provider", "base_url", "api_key_env",
            }:
                if group.provider is None:
                    raise KeyError(key)
                value = getattr(group.provider, parts[2])
            elif (
                len(parts) == 3 and parts[1] == "environment"
                and parts[2] in group.environment
            ):
                value = group.environment[parts[2]]
            elif (
                len(parts) == 3 and parts[1] == "options"
                and parts[2] in group.options
            ):
                value = group.options[parts[2]]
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
    def _documentRevision(path: Path) -> int | None:
        """Return the published revision, or None when the file is absent."""
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return None
        try:
            document = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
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
        target = (
            Path(path).expanduser() if path is not None
            else self.configPath(self._paths.adapter)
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
        if target == Path(os.path.abspath(self.configPath(self._paths.adapter))):
            group = self.harness
            harness = None if group is None or group.impl is None else getattr(
                group.impl, "name", None,
            )
            try:
                self.invalidateModels(
                    root=self._paths.adapter,
                    harness=(
                        harness
                        if isinstance(harness, str) and harness else None
                    ),
                )
            except Exception:
                pass
        return target

    def reanchoredTo(self, root: str | Path) -> "AgentConfig":
        """Return a copy whose adapter and relative config_file use ``root``.

        The persisted revision belongs to the document, not to the mutable
        builder, so re-anchoring keeps the current revision until a guarded
        save either publishes the next one or explicitly overwrites it.
        """
        directory = self.adapterDirectory(root)
        builder = self.toBuilder()
        builder.paths.adapter(directory)
        group = self.harness
        if group is not None and group.config_file is not None:
            try:
                configFile = group.config_file.relative_to(self.paths.adapter)
            except ValueError:
                configFile = group.config_file
            builder.harness.config_file(configFile)
        reanchored = builder.build()
        return AgentConfig(
            reanchored.paths,
            reanchored.environment,
            reanchored.exec,
            reanchored.harness,
            self._revision,
            reanchored.model(),
        )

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
        prepared = self.reanchoredTo(directory)
        return prepared.save(
            prepared.configPath(directory), expectedRevision=expectedRevision,
        )

    @classmethod
    def open(
        cls, directory: str | Path | None = None, *,
        implementations: Mapping[str, type] | None = None,
    ) -> "AgentConfig":
        """Open the configuration owned by one Agent directory.

        This is the complete downstream opening use case: the directory is
        resolved through ``adapterDirectory`` and the stored implementation
        name is resolved through the caller's explicit mapping. Callers do not
        compose those two steps themselves.
        """
        return cls.loadFrom(directory, implementations=implementations)

    @classmethod
    def loadFrom(
        cls, root: str | Path | None = None, *, impl: type | None = None,
        implementations: Mapping[str, type] | None = None,
    ) -> "AgentConfig":
        """Load the configuration owned by the Agent directory ``root``."""
        directory = cls.adapterDirectory(root)
        path = directory / "config.json"
        try:
            config = cls.load(
                path, impl=impl, implementations=implementations,
            )
        except FileNotFoundError:
            raise FileNotFoundError(
                f"Agent configuration not found: {path}"
            ) from None
        if config.paths.adapter != directory:
            raise ValueError(
                "Agent configuration paths.adapter must match the Agent "
                f"directory: expected {directory}, found {config.paths.adapter}"
            )
        return config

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
        implementations: Mapping[str, type] | None = None,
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
            document = json.loads(text)
        except json.JSONDecodeError as error:
            raise ValueError("Configuration file is not valid JSON") from error
        return cls.fromDocument(
            document, impl=impl, implementations=implementations,
        )

    def toDocument(self) -> dict[str, object]:
        from .configcodec import AgentConfigCodec

        return AgentConfigCodec.encode(self, self._revision)

    @classmethod
    def fromDocument(
        cls, document: Mapping[str, object], *, impl: type | None = None,
        implementations: Mapping[str, type] | None = None,
    ) -> "AgentConfig":
        from .configcodec import AgentConfigCodec

        return AgentConfigCodec.decode(
            document, impl=impl, implementations=implementations,
        )
