"""Configuration value contracts shared by Agent, harness and exec.

Construction-time builders live in :mod:`openlibr.agent.configuration`; this
module owns only the frozen value snapshots they compose.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field, fields
import json
import math
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

from .values import JsonValue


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


class GatewayConfig:
    """Immutable HTTP gateway endpoint and optional API key variable."""

    _environmentName = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

    def __init__(self, base_url: str, api_key_env: str | None = None) -> None:
        self._base_url = self._validateBaseUrl(base_url)
        self._api_key_env = self._validateApiKeyEnv(api_key_env)

    @classmethod
    def _validateBaseUrl(cls, value: object) -> str:
        if not isinstance(value, str) or not value:
            raise ValueError("Gateway base_url must be a nonempty HTTP or HTTPS URL")
        if any(
            character.isspace() or ord(character) < 32 or ord(character) == 127
            for character in value
        ):
            raise ValueError(
                "Gateway base_url must not contain whitespace or control characters"
            )
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.netloc or not parts.hostname:
            raise ValueError("Gateway base_url must be an absolute HTTP or HTTPS URL")
        if parts.username is not None or parts.password is not None:
            raise ValueError("Gateway base_url must not contain user information")
        if "?" in value or "#" in value or parts.query or parts.fragment:
            raise ValueError("Gateway base_url must not contain a query or fragment")
        try:
            port = parts.port
        except ValueError as error:
            raise ValueError("Gateway base_url has an invalid port") from error
        if port is not None and not 0 < port < 65536:
            raise ValueError("Gateway base_url has an invalid port")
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
                "Gateway api_key_env must be an environment variable name or None"
            )
        return value

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def api_key_env(self) -> str | None:
        return self._api_key_env


class ModelConfig:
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
        if not isinstance(other, ModelConfig):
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
            f"ModelConfig(provider={self._provider!r}, name={self._name!r}, "
            f"reasoning={self._reasoning!r})"
        )


class HarnessConfig:
    """One harness: implementation type, endpoint, environment and options."""

    def __init__(
        self,
        impl: type | None = None,
        options: Mapping[str, JsonValue] | None = None,
        *,
        executable: str | None = None,
        gateway: GatewayConfig | None = None,
        config_file: str | Path | None = None,
        environment: Mapping[str, str] | None = None,
    ) -> None:
        if impl is not None and not isinstance(impl, type):
            raise ValueError("Harness impl must be a type or None")
        if executable is not None and (
            not isinstance(executable, str) or not executable
        ):
            raise ValueError("Harness executable must be nonempty text or None")
        if gateway is not None and not isinstance(gateway, GatewayConfig):
            raise ValueError("Harness gateway must be a GatewayConfig or None")
        self._impl = impl
        self._options = self._validateOptions(options)
        self._executable = executable
        self._gateway = gateway
        self._config_file = self._validateConfigFile(config_file)
        self._environment = self._validateEnvironment(environment)

    @staticmethod
    def _validateConfigFile(value: str | Path | None) -> Path | None:
        if value is None:
            return None
        if isinstance(value, str):
            if not value.strip():
                raise ValueError("Harness config_file must be a path or None")
            return Path(value).expanduser().resolve()
        if isinstance(value, Path):
            return value.expanduser().resolve()
        raise ValueError("Harness config_file must be a path or None")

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
    def gateway(self) -> GatewayConfig | None:
        return self._gateway

    @property
    def config_file(self) -> Path | None:
        return self._config_file

    @property
    def environment(self) -> dict[str, str]:
        return dict(self._environment)

    @property
    def options(self) -> dict[str, JsonValue]:
        return deepcopy(self._options)


class AgentConfig:
    """Shared configuration: paths, environment, exec policy and one harness."""

    def __init__(
        self,
        paths: PathConfig,
        environment: Mapping[str, str] | None = None,
        exec: EnvironmentPolicy | None = None,
        harness: HarnessConfig | None = None,
        revision: int = 0,
        model: ModelConfig | None = None,
    ) -> None:
        self._paths = deepcopy(paths)
        self._environment = self._mapping(deepcopy(environment), "environment")
        self._exec = deepcopy(exec) if exec is not None else EnvironmentPolicy()
        self._harness = deepcopy(harness) if harness is not None else None
        self._revision = revision
        if model is not None and not isinstance(model, ModelConfig):
            raise ValueError("AgentConfig model must be a ModelConfig or None")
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
    def builder(cls) -> "AgentConfigBuilder":
        from ..configuration import AgentConfigBuilder

        return AgentConfigBuilder()

    def toBuilder(self) -> "AgentConfigBuilder":
        from ..configuration import AgentConfigBuilder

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

    def model(self) -> ModelConfig | None:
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
            if group.gateway is not None and not isinstance(
                group.gateway, GatewayConfig,
            ):
                raise ValueError("Harness gateway must be a GatewayConfig or None")
            if group.config_file is not None and not isinstance(
                group.config_file, Path,
            ):
                raise ValueError("Harness config_file must be a Path or None")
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
                "impl", "executable", "gateway", "config_file",
            }:
                value = getattr(group, parts[1])
            elif len(parts) == 2 and parts[1] == "environment":
                value = group.environment
            elif len(parts) == 2 and parts[1] == "options":
                value = group.options
            elif len(parts) == 3 and parts[1] == "gateway" and parts[2] in {
                "base_url", "api_key_env",
            }:
                if group.gateway is None:
                    raise KeyError(key)
                value = getattr(group.gateway, parts[2])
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

    def save(self, path: Path | str | None = None) -> Path:
        self.validateStatic()
        target = (
            Path(path).expanduser() if path is not None
            else self._paths.adapter / "config.json"
        )
        target = Path(os.path.abspath(target))
        directory = target.parent
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
        payload = json.dumps(
            self._document(self._revision), ensure_ascii=False, indent=2,
            allow_nan=False,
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
        return target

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
            document = json.loads(text)
        except json.JSONDecodeError as error:
            raise ValueError("Configuration file is not valid JSON") from error
        return cls.fromDocument(document, impl=impl)

    def toDocument(self) -> dict[str, object]:
        return self._document(self._revision)

    def _document(self, revision: int) -> dict[str, object]:
        group = self._harness
        harness = None if group is None else {
            "executable": group.executable,
            "gateway": (
                None if group.gateway is None else {
                    "base_url": group.gateway.base_url,
                    "api_key_env": group.gateway.api_key_env,
                }
            ),
            "config_file": (
                None if group.config_file is None else str(group.config_file)
            ),
            "environment": group.environment,
            "options": group.options,
        }
        return {
            "schemaVersion": 3,
            "paths": {
                "workspace": str(self._paths.workspace),
                "adapter": str(self._paths.adapter),
            },
            "environment": dict(self._environment),
            "exec": self._policyDocument(self._exec),
            "harness": harness,
            "revision": revision,
        }

    @staticmethod
    def _policyDocument(policy: EnvironmentPolicy) -> dict[str, object]:
        return {
            "mode": policy.mode,
            "backend_executable": policy.backend_executable,
            "temp_root": str(policy.temp_root),
            "artifact_directory": str(policy.artifact_directory),
            "workspace_access": policy.workspace_access,
            "inherit_environment": list(policy.inherit_environment),
            "read_only_paths": [str(path) for path in policy.read_only_paths],
            "writable_paths": [str(path) for path in policy.writable_paths],
            "bindings": [
                {
                    "source": str(binding.source),
                    "target": binding.target,
                    "writable": binding.writable,
                }
                for binding in policy.bindings
            ],
            "protected_roots": [str(path) for path in policy.protected_roots],
            "runtime_paths": [str(path) for path in policy.runtime_paths],
            "network": policy.network,
            "persist_sessions": policy.persist_sessions,
            "retain_on_failure": policy.retain_on_failure,
            "inherit_home": policy.inherit_home,
        }

    @classmethod
    def fromDocument(
        cls, document: Mapping[str, object], *, impl: type | None = None,
    ) -> "AgentConfig":
        if not isinstance(document, Mapping):
            raise ValueError("Configuration document must be a mapping")
        schema = document.get("schemaVersion")
        if type(schema) is not int or schema not in {1, 2, 3}:
            raise ValueError("Configuration schemaVersion must be 1, 2 or 3")
        if schema == 1:
            return cls._fromVersionOne(document, impl)
        if schema == 2:
            return cls._fromVersionTwo(document, impl)
        return cls._fromVersionThree(document, impl)

    @classmethod
    def _fromVersionThree(
        cls, document: Mapping[str, object], impl: type | None,
    ) -> "AgentConfig":
        allowed = {
            "schemaVersion", "paths", "environment", "exec", "harness",
            "revision",
        }
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown configuration keys: {sorted(unknown)}")
        missing = allowed - set(document)
        if missing:
            raise ValueError(f"Missing configuration keys: {sorted(missing)}")

        paths = cls._requireMapping(document.get("paths"), "paths")
        pathsUnknown = set(paths) - {"workspace", "adapter"}
        if pathsUnknown:
            raise ValueError(f"Unknown path keys: {sorted(pathsUnknown)}")
        pathsMissing = {"workspace", "adapter"} - set(paths)
        if pathsMissing:
            raise ValueError(f"Missing path keys: {sorted(pathsMissing)}")
        workspace = cls._text(paths.get("workspace"), "paths.workspace")
        adapter = cls._text(paths.get("adapter"), "paths.adapter")
        pathConfig = PathConfig(workspace, adapter)

        environment = cls._requireMapping(
            document.get("environment"), "environment",
        )
        for key, value in environment.items():
            cls._text(key, "environment name")
            if not isinstance(value, str):
                raise ValueError("Environment values must be strings")

        execDocument = cls._requireMapping(document.get("exec"), "exec")
        policy = cls._policyFromDocument(execDocument, 3)

        revision = document.get("revision")
        if type(revision) is not int or revision < 0:
            raise ValueError("Configuration revision must be a nonnegative integer")

        harnessDocument = document.get("harness")
        if harnessDocument is None:
            harness = None
        else:
            harness = cls._harnessFromDocument(
                cls._requireMapping(harnessDocument, "harness"),
                "harness", 3, impl,
            )
        return cls(pathConfig, environment, policy, harness, revision)

    @classmethod
    def _fromVersionTwo(
        cls, document: Mapping[str, object], impl: type | None,
    ) -> "AgentConfig":
        allowed = {
            "schemaVersion", "paths", "environment", "exec", "harness",
            "revision",
        }
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown configuration keys: {sorted(unknown)}")
        missing = allowed - set(document)
        if missing:
            raise ValueError(f"Missing configuration keys: {sorted(missing)}")

        paths = cls._requireMapping(document.get("paths"), "paths")
        pathsUnknown = set(paths) - {"workspace", "adapter"}
        if pathsUnknown:
            raise ValueError(f"Unknown path keys: {sorted(pathsUnknown)}")
        pathsMissing = {"workspace", "adapter"} - set(paths)
        if pathsMissing:
            raise ValueError(f"Missing path keys: {sorted(pathsMissing)}")
        workspace = cls._text(paths.get("workspace"), "paths.workspace")
        adapter = cls._text(paths.get("adapter"), "paths.adapter")
        pathConfig = PathConfig(workspace, adapter)

        environment = cls._requireMapping(
            document.get("environment"), "environment",
        )
        for key, value in environment.items():
            cls._text(key, "environment name")
            if not isinstance(value, str):
                raise ValueError("Environment values must be strings")

        execDocument = cls._requireMapping(document.get("exec"), "exec")
        policy = cls._policyFromDocument(execDocument, 2)

        revision = document.get("revision")
        if type(revision) is not int or revision < 0:
            raise ValueError("Configuration revision must be a nonnegative integer")

        harnessDocument = cls._requireMapping(
            document.get("harness"), "harness",
        )
        harness = cls._harnessFromDocument(
            harnessDocument, "harness", 2, impl,
        )
        return cls(pathConfig, environment, policy, harness, revision)

    @classmethod
    def _fromVersionOne(
        cls, document: Mapping[str, object], impl: type | None,
    ) -> "AgentConfig":
        allowed = {
            "schemaVersion", "paths", "environment", "exec", "activeHarness",
            "harnesses", "revision",
        }
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown configuration keys: {sorted(unknown)}")
        missing = allowed - set(document)
        if missing:
            raise ValueError(f"Missing configuration keys: {sorted(missing)}")

        paths = cls._requireMapping(document.get("paths"), "paths")
        pathsUnknown = set(paths) - {"workspace", "adapter"}
        if pathsUnknown:
            raise ValueError(f"Unknown path keys: {sorted(pathsUnknown)}")
        pathsMissing = {"workspace", "adapter"} - set(paths)
        if pathsMissing:
            raise ValueError(f"Missing path keys: {sorted(pathsMissing)}")
        workspace = cls._text(paths.get("workspace"), "paths.workspace")
        adapter = cls._text(paths.get("adapter"), "paths.adapter")
        pathConfig = PathConfig(workspace, adapter)

        environment = cls._requireMapping(
            document.get("environment"), "environment",
        )
        for key, value in environment.items():
            cls._text(key, "environment name")
            if not isinstance(value, str):
                raise ValueError("Environment values must be strings")

        execDocument = cls._requireMapping(document.get("exec"), "exec")
        policy = cls._policyFromDocument(execDocument, 1)

        activeHarness = cls._text(document.get("activeHarness"), "activeHarness")
        revision = document.get("revision")
        if type(revision) is not int or revision < 0:
            raise ValueError("Configuration revision must be a nonnegative integer")

        harnessesDocument = cls._requireMapping(
            document.get("harnesses"), "harnesses",
        )
        if not harnessesDocument:
            raise ValueError("Configuration must contain at least one harness group")
        if activeHarness not in harnessesDocument:
            raise ValueError(
                f"Active harness {activeHarness!r} is not configured"
            )
        group = cls._requireMapping(
            harnessesDocument[activeHarness], f"harnesses.{activeHarness}",
        )
        harness = cls._harnessFromDocument(
            group, f"harnesses.{activeHarness}", 1, impl,
        )
        return cls(pathConfig, environment, policy, harness, revision)

    @classmethod
    def _harnessFromDocument(
        cls, document: Mapping[str, object], label: str, schema: int,
        impl: type | None,
    ) -> HarnessConfig:
        configFileKey = "configFile" if schema == 1 else "config_file"
        allowed = {
            "executable", "gateway", configFileKey,
            "environment", "options",
        }
        if schema == 1:
            allowed.update({"harness", "model"})
        elif schema == 2:
            allowed.add("name")
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown {label} keys: {sorted(unknown)}")
        if "options" not in document:
            raise ValueError(f"Missing {label} keys: ['options']")
        if impl is None:
            raise ValueError(
                f"Configuration {label} impl type is required; "
                "pass impl=... to load a bound harness"
            )
        executable = cls._optionalText(
            document.get("executable"), f"{label}.executable",
        )
        gateway = cls._gatewayFromDocument(
            document.get("gateway"), f"{label}.gateway", schema,
        )
        configFile = cls._optionalText(
            document.get(configFileKey), f"{label}.{configFileKey}",
        )
        if "environment" in document:
            groupEnvironment = cls._requireMapping(
                document.get("environment"), f"{label}.environment",
            )
            for key, value in groupEnvironment.items():
                HarnessConfig._validateEnvironmentName(key)
                if not isinstance(value, str):
                    raise ValueError("Harness environment values must be strings")
        else:
            groupEnvironment = {}
        options = cls._requireMapping(
            document.get("options"), f"{label}.options",
        )
        return HarnessConfig(
            impl, options,
            executable=executable, gateway=gateway,
            config_file=configFile, environment=groupEnvironment,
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
    def _gatewayFromDocument(
        value: object, label: str, schema: int,
    ) -> GatewayConfig | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError(f"Configuration {label} must be a mapping or null")
        baseUrlKey = "baseUrl" if schema == 1 else "base_url"
        apiKeyEnvKey = "apiKeyEnv" if schema == 1 else "api_key_env"
        unknown = set(value) - {baseUrlKey, apiKeyEnvKey}
        if unknown:
            raise ValueError(
                f"Unknown gateway keys for {label}: {sorted(unknown)}"
            )
        if baseUrlKey not in value:
            raise ValueError(f"Configuration {label}.{baseUrlKey} is required")
        baseUrl = value.get(baseUrlKey)
        if not isinstance(baseUrl, str):
            raise ValueError(f"Configuration {label}.{baseUrlKey} must be text")
        apiKeyEnv = value.get(apiKeyEnvKey)
        if apiKeyEnv is not None and not isinstance(apiKeyEnv, str):
            raise ValueError(
                f"Configuration {label}.{apiKeyEnvKey} must be text or null"
            )
        return GatewayConfig(baseUrl, apiKeyEnv)

    @classmethod
    def _policyFromDocument(
        cls, document: Mapping[str, object], schema: int,
    ) -> EnvironmentPolicy:
        names = {
            "mode": "mode",
            "backend_executable": "backend_executable",
            "temp_root": "temp_root",
            "artifact_directory": "artifact_directory",
            "workspace_access": "workspace_access",
            "inherit_environment": "inherit_environment",
            "read_only_paths": "read_only_paths",
            "writable_paths": "writable_paths",
            "bindings": "bindings",
            "protected_roots": "protected_roots",
            "runtime_paths": "runtime_paths",
            "network": "network",
            "persist_sessions": "persist_sessions",
            "retain_on_failure": "retain_on_failure",
            "inherit_home": "inherit_home",
        }
        if schema == 1:
            names.update({
                "backend_executable": "backendExecutable",
                "temp_root": "tempRoot",
                "artifact_directory": "artifactDirectory",
                "workspace_access": "workspaceAccess",
                "inherit_environment": "inheritEnvironment",
                "read_only_paths": "readOnlyPaths",
                "writable_paths": "writablePaths",
                "protected_roots": "protectedRoots",
                "runtime_paths": "runtimePaths",
                "persist_sessions": "persistSessions",
                "retain_on_failure": "retainOnFailure",
                "inherit_home": "inheritHome",
            })
        allowed = set(names.values())
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown execution keys: {sorted(unknown)}")
        missing = set(names.values()) - set(document) - {names["inherit_home"]}
        if missing:
            raise ValueError(f"Missing execution keys: {sorted(missing)}")

        bindingValues = document.get(names["bindings"])
        if not isinstance(bindingValues, list):
            raise ValueError("exec.bindings must be a list")
        bindings: list[PathBinding] = []
        for index, item in enumerate(bindingValues):
            if not isinstance(item, Mapping):
                raise ValueError(f"exec.bindings[{index}] must be a mapping")
            itemUnknown = set(item) - {"source", "target", "writable"}
            if itemUnknown:
                raise ValueError(
                    f"Unknown binding keys at exec.bindings[{index}]: "
                    f"{sorted(itemUnknown)}"
                )
            source = cls._text(
                item.get("source"), f"exec.bindings[{index}].source",
            )
            target = item.get("target")
            if target is not None and not isinstance(target, str):
                raise ValueError(f"exec.bindings[{index}].target must be text or None")
            writable = item.get("writable")
            if not isinstance(writable, bool):
                raise ValueError(f"exec.bindings[{index}].writable must be a boolean")
            bindings.append(PathBinding(Path(source), target, writable))

        inherit = document.get(names["inherit_environment"])
        if not isinstance(inherit, list) or any(
            not isinstance(name, str) or not name for name in inherit
        ):
            raise ValueError("exec.inherit_environment must contain variable names")

        return EnvironmentPolicy(
            mode=cls._text(document.get(names["mode"]), "exec.mode"),
            backend_executable=cls._text(
                document.get(names["backend_executable"]),
                "exec.backend_executable",
            ),
            temp_root=Path(cls._text(
                document.get(names["temp_root"]), "exec.temp_root",
            )),
            artifact_directory=Path(cls._text(
                document.get(names["artifact_directory"]),
                "exec.artifact_directory",
            )),
            workspace_access=cls._text(
                document.get(names["workspace_access"]),
                "exec.workspace_access",
            ),
            inherit_environment=tuple(inherit),
            read_only_paths=cls._pathSequence(
                document.get(names["read_only_paths"]), "exec.read_only_paths",
            ),
            writable_paths=cls._pathSequence(
                document.get(names["writable_paths"]), "exec.writable_paths",
            ),
            bindings=tuple(bindings),
            protected_roots=cls._pathSequence(
                document.get(names["protected_roots"]), "exec.protected_roots",
            ),
            runtime_paths=cls._pathSequence(
                document.get(names["runtime_paths"]), "exec.runtime_paths",
            ),
            network=cls._switch(
                document.get(names["network"]), "exec.network",
            ),
            persist_sessions=cls._switch(
                document.get(names["persist_sessions"]), "exec.persist_sessions",
            ),
            retain_on_failure=cls._switch(
                document.get(names["retain_on_failure"]), "exec.retain_on_failure",
            ),
            inherit_home=cls._switch(
                document.get(names["inherit_home"], False), "exec.inherit_home",
            ),
        )

    @classmethod
    def _pathSequence(cls, value: object, label: str) -> tuple[Path, ...]:
        if not isinstance(value, list):
            raise ValueError(f"{label} must be a list")
        result: list[Path] = []
        for item in value:
            result.append(Path(cls._text(item, label)))
        return tuple(result)

    @staticmethod
    def _switch(value: object, label: str) -> bool:
        if not isinstance(value, bool):
            raise ValueError(f"{label} must be a boolean")
        return value
