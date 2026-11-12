"""Configuration value contracts shared by Agent, harness and exec."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field, replace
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
    backendExecutable: str = "bwrap"
    tempRoot: Path = field(
        default_factory=lambda: Path.home() / ".cache" / "agent" / "tmp",
    )
    artifactDirectory: Path = field(
        default_factory=lambda: Path.home() / ".cache" / "agent" / "artifacts",
    )
    workspaceAccess: str = "read-only"
    inheritEnvironment: tuple[str, ...] = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ")
    readOnlyPaths: tuple[Path, ...] = ()
    writablePaths: tuple[Path, ...] = ()
    bindings: tuple[PathBinding, ...] = ()
    protectedRoots: tuple[Path, ...] = ()
    runtimePaths: tuple[Path, ...] = tuple(Path(path) for path in (
        "/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc/ssl/certs",
        "/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf", "/etc/localtime",
    ))
    network: bool = True
    persistSessions: bool = True
    retainOnFailure: bool = False
    inheritHome: bool = False

    def __post_init__(self):
        for name in (
            "inheritEnvironment", "readOnlyPaths", "writablePaths",
            "bindings", "protectedRoots", "runtimePaths",
        ):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        if self.mode not in {"sandbox", "host"}:
            raise ValueError("Environment mode must be sandbox or host")
        if self.workspaceAccess not in {"none", "read-only", "read-write"}:
            raise ValueError("workspaceAccess must be none, read-only or read-write")
        if not isinstance(self.tempRoot, Path) or not isinstance(self.artifactDirectory, Path):
            raise ValueError("Temporary and artifact resource directories must be configured")
        if not isinstance(self.backendExecutable, str) or not self.backendExecutable:
            raise ValueError("backendExecutable must be a nonempty string")
        for value in (
            self.network, self.persistSessions, self.retainOnFailure,
            self.inheritHome,
        ):
            if not isinstance(value, bool):
                raise ValueError("Environment switches must be booleans")
        if self.inheritHome and self.mode != "host":
            raise ValueError("inheritHome is only valid in host mode")
        if any(not isinstance(name, str) or not name for name in self.inheritEnvironment):
            raise ValueError("inheritEnvironment must contain variable names")
        if not all(isinstance(binding, PathBinding) for binding in self.bindings):
            raise ValueError("bindings must contain PathBinding values")
        for paths in (self.readOnlyPaths, self.writablePaths, self.runtimePaths,
                      self.protectedRoots):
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

    def __init__(self, baseUrl: str, apiKeyEnv: str | None = None) -> None:
        self._baseUrl = self._validateBaseUrl(baseUrl)
        self._apiKeyEnv = self._validateApiKeyEnv(apiKeyEnv)

    @classmethod
    def _validateBaseUrl(cls, value: object) -> str:
        if not isinstance(value, str) or not value:
            raise ValueError("Gateway baseUrl must be a nonempty HTTP or HTTPS URL")
        if any(
            character.isspace() or ord(character) < 32 or ord(character) == 127
            for character in value
        ):
            raise ValueError(
                "Gateway baseUrl must not contain whitespace or control characters"
            )
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.netloc or not parts.hostname:
            raise ValueError("Gateway baseUrl must be an absolute HTTP or HTTPS URL")
        if parts.username is not None or parts.password is not None:
            raise ValueError("Gateway baseUrl must not contain user information")
        if "?" in value or "#" in value or parts.query or parts.fragment:
            raise ValueError("Gateway baseUrl must not contain a query or fragment")
        try:
            port = parts.port
        except ValueError as error:
            raise ValueError("Gateway baseUrl has an invalid port") from error
        if port is not None and not 0 < port < 65536:
            raise ValueError("Gateway baseUrl has an invalid port")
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
                "Gateway apiKeyEnv must be an environment variable name or None"
            )
        return value

    @property
    def baseUrl(self) -> str:
        return self._baseUrl

    @property
    def apiKeyEnv(self) -> str | None:
        return self._apiKeyEnv


class HarnessConfig:
    """One harness group: identity, endpoint, model, environment and options."""

    def __init__(
        self,
        harness: str,
        model: str | None = None,
        options: Mapping[str, JsonValue] | None = None,
        *,
        executable: str | None = None,
        gateway: GatewayConfig | None = None,
        configFile: str | Path | None = None,
        environment: Mapping[str, str] | None = None,
    ) -> None:
        if not isinstance(harness, str) or not harness.strip():
            raise ValueError("Harness group name must be a nonempty string")
        if model is not None and not isinstance(model, str):
            raise ValueError("Harness model must be text or None")
        if executable is not None and (
            not isinstance(executable, str) or not executable
        ):
            raise ValueError("Harness executable must be nonempty text or None")
        if gateway is not None and not isinstance(gateway, GatewayConfig):
            raise ValueError("Harness gateway must be a GatewayConfig or None")
        self._harness = harness
        self._model = model
        self._options = self._validateOptions(options)
        self._executable = executable
        self._gateway = gateway
        self._configFile = self._validateConfigFile(configFile)
        self._environment = self._validateEnvironment(environment)

    @staticmethod
    def _validateConfigFile(value: str | Path | None) -> Path | None:
        if value is None:
            return None
        if isinstance(value, str):
            if not value.strip():
                raise ValueError("Harness configFile must be a path or None")
            return Path(value).expanduser().resolve()
        if isinstance(value, Path):
            return value.expanduser().resolve()
        raise ValueError("Harness configFile must be a path or None")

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
    def harness(self) -> str:
        return self._harness

    @property
    def executable(self) -> str | None:
        return self._executable

    @property
    def model(self) -> str | None:
        return self._model

    @property
    def gateway(self) -> GatewayConfig | None:
        return self._gateway

    @property
    def configFile(self) -> Path | None:
        return self._configFile

    @property
    def environment(self) -> dict[str, str]:
        return dict(self._environment)

    @property
    def options(self) -> dict[str, JsonValue]:
        return deepcopy(self._options)


class AgentConfig:
    """Shared configuration: paths, environment, exec policy and harness groups."""

    def __init__(
        self,
        paths: PathConfig,
        environment: Mapping[str, str] | None = None,
        exec: EnvironmentPolicy | None = None,
        activeHarness: str = "opencode",
        harnesses: Mapping[str, HarnessConfig] | None = None,
        revision: int = 0,
    ) -> None:
        self._paths = deepcopy(paths)
        self._environment = self._mapping(deepcopy(environment), "environment")
        self._exec = deepcopy(exec) if exec is not None else EnvironmentPolicy()
        self._activeHarness = activeHarness
        self._harnesses = self._harnessMapping(harnesses)
        self._revision = revision
        self.validateStatic()

    @staticmethod
    def _mapping(value: Mapping | None, name: str) -> dict:
        if value is None:
            return {}
        if not isinstance(value, Mapping):
            raise ValueError(f"AgentConfig {name} must be a mapping")
        return dict(value)

    @staticmethod
    def _harnessMapping(
        value: Mapping[str, HarnessConfig] | None,
    ) -> dict[str, HarnessConfig]:
        if value is None:
            return {"opencode": HarnessConfig("opencode")}
        if not isinstance(value, Mapping):
            raise ValueError("AgentConfig harnesses must be a mapping")
        return deepcopy(dict(value))

    @classmethod
    def builder(cls) -> "AgentConfigBuilder":
        return AgentConfigBuilder()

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
    def activeHarness(self) -> str:
        return self._activeHarness

    @property
    def harnesses(self) -> Mapping[str, HarnessConfig]:
        return dict(self._harnesses)

    @property
    def revision(self) -> int:
        return self._revision

    def optionsFor(self, name: str) -> dict[str, JsonValue]:
        if name not in self._harnesses:
            raise KeyError(name)
        return self._harnesses[name].options

    def validateStatic(self) -> None:
        if not isinstance(self._paths, PathConfig):
            raise ValueError("AgentConfig paths must be a PathConfig")
        if not isinstance(self._exec, EnvironmentPolicy):
            raise ValueError("AgentConfig exec must be an EnvironmentPolicy")
        if not isinstance(self._activeHarness, str) or not self._activeHarness:
            raise ValueError("AgentConfig activeHarness must be a nonempty string")
        if type(self._revision) is not int or self._revision < 0:
            raise ValueError("AgentConfig revision must be a nonnegative integer")
        if not isinstance(self._environment, Mapping):
            raise ValueError("AgentConfig environment must be a mapping")
        for key, value in self._environment.items():
            if not isinstance(key, str) or not key:
                raise ValueError("Environment names must be nonempty strings")
            if not isinstance(value, str):
                raise ValueError("Environment values must be strings")
        if not isinstance(self._harnesses, Mapping) or not self._harnesses:
            raise ValueError("AgentConfig must contain at least one harness group")
        for name, group in self._harnesses.items():
            if not isinstance(name, str) or not name:
                raise ValueError("Harness group names must be nonempty strings")
            if not isinstance(group, HarnessConfig):
                raise ValueError("Harness groups must be HarnessConfig values")
            if group.harness != name:
                raise ValueError(
                    f"Harness group key {name!r} does not match its name {group.harness!r}"
                )
            if group.model is not None and not isinstance(group.model, str):
                raise ValueError("Harness model must be text or None")
            if group.executable is not None and (
                not isinstance(group.executable, str) or not group.executable
            ):
                raise ValueError("Harness executable must be nonempty text or None")
            if group.gateway is not None and not isinstance(
                group.gateway, GatewayConfig,
            ):
                raise ValueError("Harness gateway must be a GatewayConfig or None")
            if group.configFile is not None and not isinstance(
                group.configFile, Path,
            ):
                raise ValueError("Harness configFile must be a Path or None")
            if not isinstance(group.environment, Mapping):
                raise ValueError("Harness environment must be a mapping")
            for key, value in group.environment.items():
                HarnessConfig._validateEnvironmentName(key)
                if not isinstance(value, str):
                    raise ValueError("Harness environment values must be strings")
            for key in group.options:
                if not isinstance(key, str) or not key:
                    raise ValueError("Harness option names must be nonempty strings")
        if self._activeHarness not in self._harnesses:
            raise ValueError(
                f"Active harness {self._activeHarness!r} is not configured"
            )

    def withActiveHarness(self, name: str) -> "AgentConfig":
        if not isinstance(name, str) or not name:
            raise ValueError("Harness name must be a nonempty string")
        if name not in self._harnesses:
            raise ValueError(f"Harness group {name!r} is not configured")
        return AgentConfig(
            self._paths,
            self._environment,
            self._exec,
            name,
            self._harnesses,
            self._revision + 1,
        )

    def explain(self, key: str) -> dict[str, object]:
        if not isinstance(key, str) or not key:
            raise KeyError(key)
        parts = key.split(".")
        value: object
        if parts == ["activeHarness"]:
            value = self._activeHarness
        elif parts == ["revision"]:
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
            elif len(parts) == 2 and hasattr(self._exec, parts[1]) and not parts[1].startswith("_"):
                value = getattr(self._exec, parts[1])
            else:
                raise KeyError(key)
        elif parts[0] == "harnesses" and len(parts) >= 2:
            name = parts[1]
            if name not in self._harnesses:
                raise KeyError(key)
            group = self._harnesses[name]
            if len(parts) == 2:
                value = group
            elif len(parts) == 3 and parts[2] in {
                "harness", "model", "executable", "gateway", "configFile",
            }:
                value = getattr(group, parts[2])
            elif len(parts) == 3 and parts[2] == "environment":
                value = group.environment
            elif len(parts) == 3 and parts[2] == "options":
                value = group.options
            elif len(parts) == 4 and parts[2] == "options" and parts[3] in group.options:
                value = group.options[parts[3]]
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
        return {
            "schemaVersion": 1,
            "paths": {
                "workspace": str(self._paths.workspace),
                "adapter": str(self._paths.adapter),
            },
            "environment": dict(self._environment),
            "exec": self._policyDocument(self._exec),
            "activeHarness": self._activeHarness,
            "harnesses": {
                name: {
                    "harness": group.harness,
                    "executable": group.executable,
                    "model": group.model,
                    "gateway": (
                        None if group.gateway is None else {
                            "baseUrl": group.gateway.baseUrl,
                            "apiKeyEnv": group.gateway.apiKeyEnv,
                        }
                    ),
                    "configFile": (
                        None if group.configFile is None else str(group.configFile)
                    ),
                    "environment": group.environment,
                    "options": group.options,
                }
                for name, group in self._harnesses.items()
            },
            "revision": revision,
        }

    @staticmethod
    def _policyDocument(policy: EnvironmentPolicy) -> dict[str, object]:
        return {
            "mode": policy.mode,
            "backendExecutable": policy.backendExecutable,
            "tempRoot": str(policy.tempRoot),
            "artifactDirectory": str(policy.artifactDirectory),
            "workspaceAccess": policy.workspaceAccess,
            "inheritEnvironment": list(policy.inheritEnvironment),
            "readOnlyPaths": [str(path) for path in policy.readOnlyPaths],
            "writablePaths": [str(path) for path in policy.writablePaths],
            "bindings": [
                {
                    "source": str(binding.source),
                    "target": binding.target,
                    "writable": binding.writable,
                }
                for binding in policy.bindings
            ],
            "protectedRoots": [str(path) for path in policy.protectedRoots],
            "runtimePaths": [str(path) for path in policy.runtimePaths],
            "network": policy.network,
            "persistSessions": policy.persistSessions,
            "retainOnFailure": policy.retainOnFailure,
            "inheritHome": policy.inheritHome,
        }

    @classmethod
    def fromDocument(cls, document: Mapping[str, object]) -> "AgentConfig":
        if not isinstance(document, Mapping):
            raise ValueError("Configuration document must be a mapping")
        allowed = {
            "schemaVersion", "paths", "environment", "exec", "activeHarness",
            "harnesses", "revision",
        }
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown configuration keys: {sorted(unknown)}")
        schema = document.get("schemaVersion")
        if type(schema) is not int or schema != 1:
            raise ValueError("Configuration schemaVersion must be 1")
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
        policy = cls._policyFromDocument(execDocument)

        activeHarness = cls._text(document.get("activeHarness"), "activeHarness")
        revision = document.get("revision")
        if type(revision) is not int or revision < 0:
            raise ValueError("Configuration revision must be a nonnegative integer")

        harnessesDocument = cls._requireMapping(
            document.get("harnesses"), "harnesses",
        )
        if not harnessesDocument:
            raise ValueError("Configuration must contain at least one harness group")
        harnesses: dict[str, HarnessConfig] = {}
        for name, groupDocument in harnessesDocument.items():
            if not isinstance(name, str) or not name:
                raise ValueError("Harness group names must be nonempty strings")
            group = cls._requireMapping(groupDocument, f"harnesses.{name}")
            groupUnknown = set(group) - {
                "harness", "executable", "model", "gateway", "configFile",
                "environment", "options",
            }
            if groupUnknown:
                raise ValueError(
                    f"Unknown harness keys for {name}: {sorted(groupUnknown)}"
                )
            groupMissing = {"harness", "model", "options"} - set(group)
            if groupMissing:
                raise ValueError(
                    f"Missing harness keys for {name}: {sorted(groupMissing)}"
                )
            harnessName = cls._text(group.get("harness"), f"harnesses.{name}.harness")
            if harnessName != name:
                raise ValueError(
                    f"Harness group key {name!r} does not match its name {harnessName!r}"
                )
            executable = cls._optionalText(
                group.get("executable"), f"harnesses.{name}.executable",
            )
            model = group.get("model")
            if model is not None and not isinstance(model, str):
                raise ValueError("Harness model must be text or None")
            gateway = cls._gatewayFromDocument(
                group.get("gateway"), f"harnesses.{name}.gateway",
            )
            configFile = cls._optionalText(
                group.get("configFile"), f"harnesses.{name}.configFile",
            )
            if "environment" in group:
                groupEnvironment = cls._requireMapping(
                    group.get("environment"), f"harnesses.{name}.environment",
                )
                for key, value in groupEnvironment.items():
                    HarnessConfig._validateEnvironmentName(key)
                    if not isinstance(value, str):
                        raise ValueError(
                            "Harness environment values must be strings"
                        )
            else:
                groupEnvironment = {}
            options = cls._requireMapping(
                group.get("options"), f"harnesses.{name}.options",
            )
            harnesses[name] = HarnessConfig(
                name, model, options,
                executable=executable, gateway=gateway,
                configFile=configFile, environment=groupEnvironment,
            )

        return cls(
            pathConfig, environment, policy, activeHarness, harnesses, revision,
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
        value: object, label: str,
    ) -> GatewayConfig | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError(f"Configuration {label} must be a mapping or null")
        unknown = set(value) - {"baseUrl", "apiKeyEnv"}
        if unknown:
            raise ValueError(
                f"Unknown gateway keys for {label}: {sorted(unknown)}"
            )
        if "baseUrl" not in value:
            raise ValueError(f"Configuration {label}.baseUrl is required")
        baseUrl = value.get("baseUrl")
        if not isinstance(baseUrl, str):
            raise ValueError(f"Configuration {label}.baseUrl must be text")
        apiKeyEnv = value.get("apiKeyEnv")
        if apiKeyEnv is not None and not isinstance(apiKeyEnv, str):
            raise ValueError(
                f"Configuration {label}.apiKeyEnv must be text or null"
            )
        return GatewayConfig(baseUrl, apiKeyEnv)

    @classmethod
    def _policyFromDocument(cls, document: Mapping[str, object]) -> EnvironmentPolicy:
        allowed = {
            "mode", "backendExecutable", "tempRoot", "artifactDirectory",
            "workspaceAccess", "inheritEnvironment", "readOnlyPaths",
            "writablePaths", "bindings", "protectedRoots", "runtimePaths",
            "network", "persistSessions", "retainOnFailure", "inheritHome",
        }
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown execution keys: {sorted(unknown)}")
        missing = allowed - set(document) - {"inheritHome"}
        if missing:
            raise ValueError(f"Missing execution keys: {sorted(missing)}")

        bindingValues = document.get("bindings")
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

        inherit = document.get("inheritEnvironment")
        if not isinstance(inherit, list) or any(
            not isinstance(name, str) or not name for name in inherit
        ):
            raise ValueError("exec.inheritEnvironment must contain variable names")

        return EnvironmentPolicy(
            mode=cls._text(document.get("mode"), "exec.mode"),
            backendExecutable=cls._text(
                document.get("backendExecutable"), "exec.backendExecutable",
            ),
            tempRoot=Path(cls._text(document.get("tempRoot"), "exec.tempRoot")),
            artifactDirectory=Path(cls._text(
                document.get("artifactDirectory"), "exec.artifactDirectory",
            )),
            workspaceAccess=cls._text(
                document.get("workspaceAccess"), "exec.workspaceAccess",
            ),
            inheritEnvironment=tuple(inherit),
            readOnlyPaths=cls._pathSequence(
                document.get("readOnlyPaths"), "exec.readOnlyPaths",
            ),
            writablePaths=cls._pathSequence(
                document.get("writablePaths"), "exec.writablePaths",
            ),
            bindings=tuple(bindings),
            protectedRoots=cls._pathSequence(
                document.get("protectedRoots"), "exec.protectedRoots",
            ),
            runtimePaths=cls._pathSequence(
                document.get("runtimePaths"), "exec.runtimePaths",
            ),
            network=cls._switch(document.get("network"), "exec.network"),
            persistSessions=cls._switch(
                document.get("persistSessions"), "exec.persistSessions",
            ),
            retainOnFailure=cls._switch(
                document.get("retainOnFailure"), "exec.retainOnFailure",
            ),
            inheritHome=cls._switch(
                document.get("inheritHome", False), "exec.inheritHome",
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
                self._root._exec, mode=resolved, inheritHome=False,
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

    def backendExecutable(
        self, value: str | "AgentConfigBuilder" | object = _UNSET,
    ) -> str | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.backendExecutable
        return self._assign("backendExecutable", value)

    def tempRoot(
        self, value: Path | "AgentConfigBuilder" | object = _UNSET,
    ) -> Path | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.tempRoot
        return self._assign("tempRoot", value)

    def artifactDirectory(
        self, value: Path | "AgentConfigBuilder" | object = _UNSET,
    ) -> Path | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.artifactDirectory
        return self._assign("artifactDirectory", value)

    def workspaceAccess(
        self, value: str | "AgentConfigBuilder" | object = _UNSET,
    ) -> str | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.workspaceAccess
        return self._assign("workspaceAccess", value)

    def inheritEnvironment(
        self,
        value: tuple[str, ...] | "AgentConfigBuilder" | object = _UNSET,
    ) -> tuple[str, ...] | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.inheritEnvironment
        return self._assign("inheritEnvironment", value)

    def readOnlyPaths(
        self,
        value: tuple[Path, ...] | "AgentConfigBuilder" | object = _UNSET,
    ) -> tuple[Path, ...] | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.readOnlyPaths
        return self._assign("readOnlyPaths", value)

    def writablePaths(
        self,
        value: tuple[Path, ...] | "AgentConfigBuilder" | object = _UNSET,
    ) -> tuple[Path, ...] | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.writablePaths
        return self._assign("writablePaths", value)

    def bindings(
        self,
        value: tuple[PathBinding, ...] | "AgentConfigBuilder" | object = _UNSET,
    ) -> tuple[PathBinding, ...] | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.bindings
        return self._assign("bindings", value)

    def protectedRoots(
        self,
        value: tuple[Path, ...] | "AgentConfigBuilder" | object = _UNSET,
    ) -> tuple[Path, ...] | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.protectedRoots
        return self._assign("protectedRoots", value)

    def runtimePaths(
        self,
        value: tuple[Path, ...] | "AgentConfigBuilder" | object = _UNSET,
    ) -> tuple[Path, ...] | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.runtimePaths
        return self._assign("runtimePaths", value)

    def network(
        self, value: bool | "AgentConfigBuilder" | object = _UNSET,
    ) -> bool | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.network
        return self._assign("network", value)

    def persistSessions(
        self, value: bool | "AgentConfigBuilder" | object = _UNSET,
    ) -> bool | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.persistSessions
        return self._assign("persistSessions", value)

    def retainOnFailure(
        self, value: bool | "AgentConfigBuilder" | object = _UNSET,
    ) -> bool | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.retainOnFailure
        return self._assign("retainOnFailure", value)

    def inheritHome(
        self, value: bool | "AgentConfigBuilder" | object = _UNSET,
    ) -> bool | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._exec.inheritHome
        return self._assign("inheritHome", value)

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


def _copyGroup(group: HarnessConfig) -> HarnessConfig:
    return HarnessConfig(
        group.harness,
        group.model,
        group.options,
        executable=group.executable,
        gateway=group.gateway,
        configFile=group.configFile,
        environment=group.environment,
    )


class HarnessConfigBuilder:
    """Construction-time view over one root builder's harness groups."""

    def __init__(self, root: "AgentConfigBuilder") -> None:
        self._root = root

    def _current(self) -> HarnessConfig:
        return self._root._harnesses[self._root._selected]

    def _sourceGroup(self, source: "AgentConfigBuilder") -> HarnessConfig:
        selected = self._root._selected
        if selected not in source._harnesses:
            raise ValueError(
                f"Harness group {selected!r} is not configured in source"
            )
        return source._harnesses[selected]

    def _store(self, group: HarnessConfig) -> "AgentConfigBuilder":
        self._root._harnesses[group.harness] = group
        return self._root

    def _replaceCurrent(self, **changes: object) -> "AgentConfigBuilder":
        group = self._current()
        values: dict[str, object] = {
            "harness": group.harness,
            "model": group.model,
            "options": group.options,
            "executable": group.executable,
            "gateway": group.gateway,
            "configFile": group.configFile,
            "environment": group.environment,
        }
        values.update(changes)
        return self._store(HarnessConfig(**values))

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
            group = self._sourceGroup(value)
        elif isinstance(value, HarnessConfigBuilder):
            group = value._current()
        else:
            raise TypeError(
                "Harness value must be a HarnessConfig or builder"
            )
        self._root._harnesses[group.harness] = _copyGroup(group)
        self._root._selected = group.harness
        return self._root

    def active(
        self, value: str | "AgentConfigBuilder" | object = _UNSET,
    ) -> str | "AgentConfigBuilder":
        if value is _UNSET:
            return self._root._selected
        name = value._selected if isinstance(value, AgentConfigBuilder) else value
        if not isinstance(name, str) or not name:
            raise ValueError("Harness name must be a nonempty string")
        if name not in self._root._harnesses:
            self._root._harnesses[name] = HarnessConfig(name)
        self._root._selected = name
        return self._root

    def group(
        self, block: HarnessConfig | "AgentConfigBuilder",
    ) -> "AgentConfigBuilder":
        if isinstance(block, AgentConfigBuilder):
            for name, group in block._harnesses.items():
                self._root._harnesses[name] = _copyGroup(group)
            return self._root
        if not isinstance(block, HarnessConfig):
            raise ValueError("Harness group must be a HarnessConfig")
        self._root._harnesses[block.harness] = _copyGroup(block)
        return self._root

    def executable(
        self, value: str | None | "AgentConfigBuilder" | object = _UNSET,
    ) -> str | None | "AgentConfigBuilder":
        if value is _UNSET:
            return self._current().executable
        if isinstance(value, AgentConfigBuilder):
            resolved = self._sourceGroup(value).executable
        else:
            resolved = value
        return self._replaceCurrent(executable=resolved)

    def model(
        self, value: str | None | "AgentConfigBuilder" | object = _UNSET,
    ) -> str | None | "AgentConfigBuilder":
        if value is _UNSET:
            return self._current().model
        if isinstance(value, AgentConfigBuilder):
            resolved = self._sourceGroup(value).model
        else:
            resolved = value
        return self._replaceCurrent(model=resolved)

    def gateway(
        self,
        value: str | GatewayConfig | None | "AgentConfigBuilder" | object = _UNSET,
    ) -> GatewayConfig | None | "AgentConfigBuilder":
        if value is _UNSET:
            return self._current().gateway
        if isinstance(value, AgentConfigBuilder):
            resolved = self._sourceGroup(value).gateway
        elif value is None or isinstance(value, GatewayConfig):
            resolved = value
        elif isinstance(value, str):
            resolved = GatewayConfig(value)
        else:
            raise ValueError(
                "Harness gateway must be a GatewayConfig, URL string or None"
            )
        return self._replaceCurrent(gateway=resolved)

    def configFile(
        self, value: str | Path | None | "AgentConfigBuilder" | object = _UNSET,
    ) -> Path | None | "AgentConfigBuilder":
        if value is _UNSET:
            return self._current().configFile
        if isinstance(value, AgentConfigBuilder):
            resolved = self._sourceGroup(value).configFile
        else:
            resolved = value
        return self._replaceCurrent(configFile=resolved)

    def environment(
        self,
        name: str | "AgentConfigBuilder" | object = _UNSET,
        value: str | object = _UNSET,
    ) -> dict[str, str] | "AgentConfigBuilder":
        if name is _UNSET:
            return self._current().environment
        if isinstance(name, AgentConfigBuilder):
            if value is not _UNSET:
                raise TypeError(
                    "environment does not accept a value with a source builder"
                )
            return self._replaceCurrent(
                environment=self._sourceGroup(name).environment,
            )
        if not isinstance(name, str):
            raise ValueError("Harness environment names must be nonempty strings")
        if value is _UNSET:
            raise TypeError("environment requires a value or source builder")
        if not isinstance(value, str):
            raise ValueError("Harness environment values must be strings")
        HarnessConfig._validateEnvironmentName(name)
        environment = self._current().environment
        environment[name] = value
        return self._replaceCurrent(environment=environment)

    def native(
        self,
        name: str | "AgentConfigBuilder" | object = _UNSET,
        value: JsonValue | object = _UNSET,
    ) -> dict[str, JsonValue] | "AgentConfigBuilder":
        if name is _UNSET:
            return self._current().options
        if isinstance(name, AgentConfigBuilder):
            if value is not _UNSET:
                raise TypeError(
                    "native does not accept a value with a source builder"
                )
            return self._replaceCurrent(options=self._sourceGroup(name).options)
        if value is _UNSET:
            if isinstance(name, Mapping):
                return self._replaceCurrent(options=name)
            raise TypeError(
                "native requires a mapping, a value or a source builder"
            )
        if not isinstance(name, str) or not name:
            raise ValueError("Harness option names must be nonempty strings")
        options = self._current().options
        options[name] = value
        return self._replaceCurrent(options=options)

    def default(
        self, name: str, value: JsonValue,
    ) -> "AgentConfigBuilder":
        if name in self._current().options:
            return self._root
        return self.native(name, value)

    def defaultModel(
        self, value: str | None,
    ) -> "AgentConfigBuilder":
        if self._current().model is not None:
            return self._root
        return self.model(value)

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
            self._exec = EnvironmentPolicy(mode="host", inheritHome=True)
            self._selected = "opencode"
            self._harnesses: dict[str, HarnessConfig] = {
                "opencode": HarnessConfig("opencode"),
            }
        else:
            if not isinstance(source, AgentConfigBuilder):
                raise TypeError("Source must be an AgentConfigBuilder")
            self._workspace = source._workspace
            self._adapter = source._adapter
            self._environment = dict(source._environment)
            self._exec = deepcopy(source._exec)
            self._selected = source._selected
            self._harnesses = {
                name: _copyGroup(group)
                for name, group in source._harnesses.items()
            }
        self._execView = ExecConfigBuilder(self)
        self._harnessView = HarnessConfigBuilder(self)

    @property
    def exec(self) -> ExecConfigBuilder:
        return self._execView

    @property
    def harness(self) -> HarnessConfigBuilder:
        return self._harnessView

    def workspace(
        self, value: Path | str | "AgentConfigBuilder",
    ) -> "AgentConfigBuilder":
        path = value._workspace if isinstance(value, AgentConfigBuilder) else value
        self._workspace = self._path(path, "workspace")
        return self

    def adapter(
        self, value: Path | str | "AgentConfigBuilder",
    ) -> "AgentConfigBuilder":
        path = value._adapter if isinstance(value, AgentConfigBuilder) else value
        self._adapter = self._path(path, "adapter")
        return self

    def environment(
        self,
        name: str | "AgentConfigBuilder",
        value: str | "AgentConfigBuilder" | object = _UNSET,
    ) -> "AgentConfigBuilder":
        if isinstance(name, AgentConfigBuilder):
            if value is not _UNSET:
                raise TypeError(
                    "environment does not accept a value with a source builder"
                )
            self._environment = dict(name._environment)
            return self
        if not isinstance(name, str) or not name:
            raise ValueError("Environment names must be nonempty strings")
        if value is _UNSET:
            raise TypeError("environment requires a value or source builder")
        if isinstance(value, AgentConfigBuilder):
            if name not in value._environment:
                raise KeyError(name)
            resolved = value._environment[name]
        elif isinstance(value, str):
            resolved = value
        else:
            raise ValueError("Environment values must be strings")
        self._environment[name] = resolved
        return self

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
            self._selected,
            self._harnesses,
            0,
        )

    @staticmethod
    def _path(value: Path | str, name: str) -> Path:
        if not isinstance(value, (str, Path)):
            raise TypeError(f"{name} must be a path")
        if isinstance(value, str) and not value.strip():
            raise ValueError(f"{name} must not be empty")
        return Path(value).expanduser().resolve()
