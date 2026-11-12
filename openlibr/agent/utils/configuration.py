"""Configuration value contracts shared by Agent, harness and exec."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field, fields, replace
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
    """One harness: identity, endpoint, environment and options."""

    def __init__(
        self,
        name: str,
        options: Mapping[str, JsonValue] | None = None,
        *,
        executable: str | None = None,
        gateway: GatewayConfig | None = None,
        config_file: str | Path | None = None,
        environment: Mapping[str, str] | None = None,
    ) -> None:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Harness name must be a nonempty string")
        if executable is not None and (
            not isinstance(executable, str) or not executable
        ):
            raise ValueError("Harness executable must be nonempty text or None")
        if gateway is not None and not isinstance(gateway, GatewayConfig):
            raise ValueError("Harness gateway must be a GatewayConfig or None")
        self._name = name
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
    def name(self) -> str:
        return self._name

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
    ) -> None:
        self._paths = deepcopy(paths)
        self._environment = self._mapping(deepcopy(environment), "environment")
        self._exec = deepcopy(exec) if exec is not None else EnvironmentPolicy()
        self._harness = (
            deepcopy(harness) if harness is not None else HarnessConfig("opencode")
        )
        self._revision = revision
        self._model: ModelConfig | None = None
        self._availableModels: tuple[ModelConfig, ...] | None = None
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
        return AgentConfigBuilder()

    def toBuilder(self) -> "AgentConfigBuilder":
        return (
            AgentConfigBuilder()
            .paths.workspace(self._paths.workspace)
            .paths.adapter(self._paths.adapter)
            .environment.update(self._environment)
            .exec.policy(deepcopy(self._exec))
            .harness(self._harness)
        )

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
    def harness(self) -> HarnessConfig:
        return self._harness

    @property
    def revision(self) -> int:
        return self._revision

    def model(self) -> ModelConfig | None:
        return self._model

    def availableModels(self) -> tuple[ModelConfig, ...] | None:
        return self._availableModels

    def _setAvailableModels(self, models: tuple[ModelConfig, ...]) -> None:
        self._availableModels = tuple(models)

    def useModel(self, model: ModelConfig | None) -> None:
        if model is not None and not isinstance(model, ModelConfig):
            raise ValueError("AgentConfig model must be a ModelConfig or None")
        if model is None:
            self._model = None
            return
        if self._availableModels is not None:
            for candidate in self._availableModels:
                if candidate == model:
                    self._model = candidate
                    return
            raise ValueError(
                "Model is not in the discovered catalog: "
                f"{model.provider}/{model.name}"
            )
        self._model = model

    def validateStatic(self) -> None:
        if not isinstance(self._paths, PathConfig):
            raise ValueError("AgentConfig paths must be a PathConfig")
        if not isinstance(self._exec, EnvironmentPolicy):
            raise ValueError("AgentConfig exec must be an EnvironmentPolicy")
        if not isinstance(self._harness, HarnessConfig):
            raise ValueError("AgentConfig harness must be a HarnessConfig")
        if type(self._revision) is not int or self._revision < 0:
            raise ValueError("AgentConfig revision must be a nonnegative integer")
        if not isinstance(self._environment, Mapping):
            raise ValueError("AgentConfig environment must be a mapping")
        for key, value in self._environment.items():
            HarnessConfig._validateEnvironmentName(key)
            if not isinstance(value, str):
                raise ValueError("Environment values must be strings")
        group = self._harness
        if not isinstance(group.name, str) or not group.name:
            raise ValueError("Harness name must be a nonempty string")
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
                raise ValueError("Harness environment values must be strings")
        for key in group.options:
            if not isinstance(key, str) or not key:
                raise ValueError("Harness option names must be nonempty strings")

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
            if len(parts) == 1:
                value = group
            elif len(parts) == 2 and parts[1] in {
                "name", "executable", "gateway", "config_file",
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
    def load(cls, path: Path | str) -> "AgentConfig":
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
        return cls.fromDocument(document)

    def toDocument(self) -> dict[str, object]:
        return self._document(self._revision)

    def _document(self, revision: int) -> dict[str, object]:
        group = self._harness
        return {
            "schemaVersion": 2,
            "paths": {
                "workspace": str(self._paths.workspace),
                "adapter": str(self._paths.adapter),
            },
            "environment": dict(self._environment),
            "exec": self._policyDocument(self._exec),
            "harness": {
                "name": group.name,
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
            },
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
    def fromDocument(cls, document: Mapping[str, object]) -> "AgentConfig":
        if not isinstance(document, Mapping):
            raise ValueError("Configuration document must be a mapping")
        schema = document.get("schemaVersion")
        if type(schema) is not int or schema not in {1, 2}:
            raise ValueError("Configuration schemaVersion must be 1 or 2")
        if schema == 1:
            return cls._fromVersionOne(document)
        return cls._fromVersionTwo(document)

    @classmethod
    def _fromVersionTwo(cls, document: Mapping[str, object]) -> "AgentConfig":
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
        harness = cls._harnessFromDocument(harnessDocument, "harness", 2)
        return cls(pathConfig, environment, policy, harness, revision)

    @classmethod
    def _fromVersionOne(cls, document: Mapping[str, object]) -> "AgentConfig":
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
        harnessName = cls._text(
            group.get("harness"), f"harnesses.{activeHarness}.harness",
        )
        if harnessName != activeHarness:
            raise ValueError(
                f"Harness group key {activeHarness!r} does not match its name "
                f"{harnessName!r}"
            )
        harness = cls._harnessFromDocument(
            group, f"harnesses.{activeHarness}", 1,
        )
        return cls(pathConfig, environment, policy, harness, revision)

    @classmethod
    def _harnessFromDocument(
        cls, document: Mapping[str, object], label: str, schema: int,
    ) -> HarnessConfig:
        nameKey = "harness" if schema == 1 else "name"
        configFileKey = "configFile" if schema == 1 else "config_file"
        allowed = {
            nameKey, "executable", "gateway", configFileKey,
            "environment", "options",
        }
        if schema == 1:
            allowed.add("model")
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown {label} keys: {sorted(unknown)}")
        missing = {nameKey, "options"} - set(document)
        if missing:
            raise ValueError(f"Missing {label} keys: {sorted(missing)}")
        name = cls._text(document.get(nameKey), f"{label}.{nameKey}")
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
            name, options,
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


_UNSET = object()


def _harnessWith(group: HarnessConfig, **changes: object) -> HarnessConfig:
    values: dict[str, object] = {
        "name": group.name,
        "options": group.options,
        "executable": group.executable,
        "gateway": group.gateway,
        "config_file": group.config_file,
        "environment": group.environment,
    }
    values.update(changes)
    return HarnessConfig(**values)


def _copyHarness(group: HarnessConfig) -> HarnessConfig:
    return _harnessWith(group)


class PathConfigBuilder:
    """Construction-time view over one root builder's paths."""

    def __init__(self, root: "AgentConfigBuilder") -> None:
        self._root = root

    def workspace(
        self, value: Path | str | "AgentConfigBuilder" | object = _UNSET,
    ) -> Path | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._workspace
        resolved = value._workspace if isinstance(value, AgentConfigBuilder) else value
        self._root._workspace = AgentConfigBuilder._path(resolved, "workspace")
        return self._root

    def adapter(
        self, value: Path | str | "AgentConfigBuilder" | object = _UNSET,
    ) -> Path | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._adapter
        resolved = value._adapter if isinstance(value, AgentConfigBuilder) else value
        self._root._adapter = AgentConfigBuilder._path(resolved, "adapter")
        return self._root


class EnvironmentConfigBuilder:
    """Open-key map scope shared by the root and one harness."""

    def __init__(
        self,
        root: "AgentConfigBuilder",
        reader: Callable[[], Mapping[str, str]],
        writer: Callable[[dict[str, str]], None],
        validateName: Callable[[object], None],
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

    def _current(self) -> HarnessConfig:
        return self._root._harness

    def _replace(self, **changes: object) -> "AgentConfigBuilder":
        group = self._root._harness
        values: dict[str, object] = {
            "name": group.name,
            "options": group.options,
            "executable": group.executable,
            "gateway": group.gateway,
            "config_file": group.config_file,
            "environment": group.environment,
        }
        values.update(changes)
        self._root._harness = HarnessConfig(**values)
        return self._root

    def __call__(
        self,
        value: HarnessConfig | "AgentConfigBuilder"
        | "HarnessConfigBuilder" | object = _UNSET,
    ) -> HarnessConfig | "AgentConfigBuilder":
        if value is _UNSET:
            return self._current()
        if isinstance(value, HarnessConfig):
            group = value
        elif isinstance(value, AgentConfigBuilder):
            group = value._harness
        elif isinstance(value, HarnessConfigBuilder):
            group = value._current()
        else:
            raise TypeError(
                "Harness value must be a HarnessConfig or builder"
            )
        self._root._harness = _copyHarness(group)
        return self._root

    def name(
        self, value: str | object = _UNSET,
    ) -> str | "AgentConfigBuilder":
        if value is _UNSET:
            return self._current().name
        if not isinstance(value, str) or not value:
            raise ValueError("Harness name must be a nonempty string")
        return self._replace(name=value)

    def executable(
        self, value: str | None | "AgentConfigBuilder" | object = _UNSET,
    ) -> str | None | "AgentConfigBuilder":
        if value is _UNSET:
            return self._current().executable
        if isinstance(value, AgentConfigBuilder):
            resolved = value._harness.executable
        else:
            resolved = value
        return self._replace(executable=resolved)

    def gateway(
        self,
        value: str | GatewayConfig | None | "AgentConfigBuilder" | object = _UNSET,
    ) -> GatewayConfig | None | "AgentConfigBuilder":
        if value is _UNSET:
            return self._current().gateway
        if isinstance(value, AgentConfigBuilder):
            resolved = value._harness.gateway
        elif value is None or isinstance(value, GatewayConfig):
            resolved = value
        elif isinstance(value, str):
            resolved = GatewayConfig(value)
        else:
            raise ValueError(
                "Harness gateway must be a GatewayConfig, URL string or None"
            )
        return self._replace(gateway=resolved)

    def config_file(
        self,
        value: str | Path | None | "AgentConfigBuilder" | object = _UNSET,
    ) -> Path | None | "AgentConfigBuilder":
        if value is _UNSET:
            return self._current().config_file
        if isinstance(value, AgentConfigBuilder):
            resolved = value._harness.config_file
        else:
            resolved = value
        return self._replace(config_file=resolved)

    @property
    def environment(self) -> EnvironmentConfigBuilder:
        return EnvironmentConfigBuilder(
            self._root,
            lambda: self._root._harness.environment,
            lambda mapping: setattr(
                self._root,
                "_harness",
                _harnessWith(self._root._harness, environment=mapping),
            ),
            HarnessConfig._validateEnvironmentName,
        )

    def native(
        self,
        name: str | Mapping | "AgentConfigBuilder" | object = _UNSET,
        value: JsonValue | object = _UNSET,
    ) -> dict[str, JsonValue] | "AgentConfigBuilder":
        if name is _UNSET:
            return self._current().options
        if isinstance(name, AgentConfigBuilder):
            if value is not _UNSET:
                raise TypeError(
                    "native does not accept a value with a source builder"
                )
            return self._replace(options=name._harness.options)
        if value is _UNSET:
            if isinstance(name, Mapping):
                return self._replace(options=name)
            raise TypeError(
                "native requires a mapping, a value or a source builder"
            )
        if not isinstance(name, str) or not name:
            raise ValueError("Harness option names must be nonempty strings")
        options = self._current().options
        options[name] = value
        return self._replace(options=options)

    def default(
        self, name: str, value: JsonValue,
    ) -> "AgentConfigBuilder":
        if name in self._current().options:
            return self._root
        return self.native(name, value)

    def assembleWith(
        self, assembler: Callable[["HarnessConfigBuilder"], None],
    ) -> "AgentConfigBuilder":
        if not callable(assembler):
            raise TypeError("Harness assembler must be callable")
        if assembler(self) is not None:
            raise TypeError("Harness assembler must return None")
        return self._root


class AgentConfigBuilder:
    """Mutable fluent builder for AgentConfig snapshots."""

    def __init__(self, source: "AgentConfigBuilder | None" = None) -> None:
        if source is None:
            self._workspace = Path.cwd().resolve()
            self._adapter = (Path.home() / ".agents" / "adapter").resolve()
            self._environment: dict[str, str] = {}
            self._exec = EnvironmentPolicy(mode="host", inherit_home=True)
            self._harness = HarnessConfig("opencode")
        else:
            if not isinstance(source, AgentConfigBuilder):
                raise TypeError("Source must be an AgentConfigBuilder")
            self._workspace = source._workspace
            self._adapter = source._adapter
            self._environment = dict(source._environment)
            self._exec = deepcopy(source._exec)
            self._harness = _copyHarness(source._harness)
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

    def validate(self) -> None:
        self._compose().validateStatic()

    def build(self) -> AgentConfig:
        config = self._compose()
        config.validateStatic()
        return config

    def _compose(self) -> AgentConfig:
        return AgentConfig(
            PathConfig(self._workspace, self._adapter),
            dict(self._environment),
            self._exec,
            self._harness,
            0,
        )

    @staticmethod
    def _path(value: Path | str, name: str) -> Path:
        if not isinstance(value, (str, Path)):
            raise TypeError(f"{name} must be a path")
        if isinstance(value, str) and not value.strip():
            raise ValueError(f"{name} must not be empty")
        return Path(value).expanduser().resolve()
