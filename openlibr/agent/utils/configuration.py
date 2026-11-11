"""Configuration value contracts shared by Agent, harness and exec."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
import json
import os
from pathlib import Path
import tempfile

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
        for value in (self.network, self.persistSessions, self.retainOnFailure):
            if not isinstance(value, bool):
                raise ValueError("Environment switches must be booleans")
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


class HarnessConfig:
    """One harness group: selected name, model and uninterpreted options."""

    def __init__(
        self,
        harness: str,
        model: str | None = None,
        options: Mapping[str, JsonValue] | None = None,
    ) -> None:
        if not isinstance(harness, str) or not harness.strip():
            raise ValueError("Harness group name must be a nonempty string")
        if model is not None and not isinstance(model, str):
            raise ValueError("Harness model must be text or None")
        self._harness = harness
        self._model = model
        self._options = self._validateOptions(options)

    @staticmethod
    def _validateOptions(options: Mapping[str, JsonValue] | None) -> dict[str, JsonValue]:
        if options is None:
            return {}
        if not isinstance(options, Mapping):
            raise ValueError("Harness options must be a mapping")
        result: dict[str, JsonValue] = {}
        for key, value in options.items():
            if not isinstance(key, str) or not key:
                raise ValueError("Harness option names must be nonempty strings")
            result[key] = value
        return result

    @property
    def harness(self) -> str:
        return self._harness

    @property
    def model(self) -> str | None:
        return self._model

    @property
    def options(self) -> dict[str, JsonValue]:
        return dict(self._options)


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
        self._paths = paths
        self._environment = self._mapping(environment, "environment")
        self._exec = exec if exec is not None else EnvironmentPolicy()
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
        return dict(value)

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
            for key in group.options:
                if not isinstance(key, str) or not key:
                    raise ValueError("Harness option names must be nonempty strings")
        if self._activeHarness not in self._harnesses:
            raise ValueError(
                f"Active harness {self._activeHarness!r} is not configured"
            )

    def _setActiveHarness(self, name: str) -> None:
        if not isinstance(name, str) or not name:
            raise ValueError("Harness name must be a nonempty string")
        if name not in self._harnesses:
            raise ValueError(f"Harness group {name!r} is not configured")
        self._activeHarness = name
        self._revision += 1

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
            elif len(parts) == 3 and parts[2] in {"harness", "model"}:
                value = getattr(group, parts[2])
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
        newRevision = self._revision + 1
        payload = json.dumps(
            self._document(newRevision), ensure_ascii=False, indent=2,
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
        self._revision = newRevision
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
                    "model": group.model,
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
            groupUnknown = set(group) - {"harness", "model", "options"}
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
            model = group.get("model")
            if model is not None and not isinstance(model, str):
                raise ValueError("Harness model must be text or None")
            options = cls._requireMapping(
                group.get("options"), f"harnesses.{name}.options",
            )
            harnesses[name] = HarnessConfig(name, model, options)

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
    def _policyFromDocument(cls, document: Mapping[str, object]) -> EnvironmentPolicy:
        allowed = {
            "mode", "backendExecutable", "tempRoot", "artifactDirectory",
            "workspaceAccess", "inheritEnvironment", "readOnlyPaths",
            "writablePaths", "bindings", "protectedRoots", "runtimePaths",
            "network", "persistSessions", "retainOnFailure",
        }
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown execution keys: {sorted(unknown)}")
        missing = allowed - set(document)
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


class AgentConfigBuilder:
    """Immutable copy-on-write builder for AgentConfig without product semantics."""

    def __init__(self, source: "AgentConfigBuilder | None" = None) -> None:
        if source is None:
            self._workspace = Path.cwd().resolve()
            self._adapter = (Path.home() / ".agents" / "adapter").resolve()
            self._environment: dict[str, str] = {}
            self._exec = EnvironmentPolicy()
            self._selected = "opencode"
            self._harnesses: dict[str, HarnessConfig] = {
                "opencode": HarnessConfig("opencode"),
            }
            return
        if not isinstance(source, AgentConfigBuilder):
            raise TypeError("Source must be an AgentConfigBuilder")
        self._workspace = source._workspace
        self._adapter = source._adapter
        self._environment = dict(source._environment)
        self._exec = source._exec
        self._selected = source._selected
        self._harnesses = {
            name: HarnessConfig(group.harness, group.model, group.options)
            for name, group in source._harnesses.items()
        }

    def group(
        self, block: HarnessConfig | "AgentConfigBuilder",
    ) -> "AgentConfigBuilder":
        if isinstance(block, AgentConfigBuilder):
            clone = self._copy()
            for name, group in block._harnesses.items():
                clone._harnesses[name] = HarnessConfig(
                    group.harness, group.model, group.options,
                )
            return clone
        if not isinstance(block, HarnessConfig):
            raise ValueError("Harness group must be a HarnessConfig")
        clone = self._copy()
        clone._harnesses[block.harness] = HarnessConfig(
            block.harness, block.model, block.options,
        )
        return clone

    def active(self, value: str | "AgentConfigBuilder") -> "AgentConfigBuilder":
        name = value._selected if isinstance(value, AgentConfigBuilder) else value
        if not isinstance(name, str) or not name:
            raise ValueError("Harness name must be a nonempty string")
        if name not in self._harnesses:
            raise ValueError(f"Harness group {name!r} is not configured")
        clone = self._copy()
        clone._selected = name
        return clone

    def harness(self, name: str) -> "AgentConfigBuilder":
        if not isinstance(name, str) or not name:
            raise ValueError("Harness name must be a nonempty string")
        clone = self._copy()
        if name not in clone._harnesses:
            clone._harnesses[name] = HarnessConfig(name)
        clone._selected = name
        return clone

    def workspace(
        self, value: Path | str | "AgentConfigBuilder",
    ) -> "AgentConfigBuilder":
        path = value._workspace if isinstance(value, AgentConfigBuilder) else value
        clone = self._copy()
        clone._workspace = self._path(path, "workspace")
        return clone

    def adapter(
        self, value: Path | str | "AgentConfigBuilder",
    ) -> "AgentConfigBuilder":
        path = value._adapter if isinstance(value, AgentConfigBuilder) else value
        clone = self._copy()
        clone._adapter = self._path(path, "adapter")
        return clone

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
            clone = self._copy()
            clone._environment = dict(name._environment)
            return clone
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
        clone = self._copy()
        clone._environment[name] = resolved
        return clone

    def exec(
        self,
        name: str | "AgentConfigBuilder" | object = _UNSET,
        value: object = _UNSET,
    ) -> EnvironmentPolicy | "AgentConfigBuilder":
        if name is _UNSET and value is _UNSET:
            return self._exec
        if isinstance(name, AgentConfigBuilder):
            if value is not _UNSET:
                raise TypeError("exec does not accept a value with a source builder")
            clone = self._copy()
            clone._exec = name._exec
            return clone
        if not isinstance(name, str) or not name:
            raise ValueError("Execution setting names must be nonempty strings")
        if name not in {item.name for item in fields(EnvironmentPolicy)}:
            raise ValueError(f"Unknown execution setting: {name}")
        if value is _UNSET:
            raise TypeError("exec requires a setting name and value")
        resolved = (
            getattr(value._exec, name)
            if isinstance(value, AgentConfigBuilder)
            else value
        )
        policy = replace(self._exec, **{name: resolved})
        clone = self._copy()
        clone._exec = policy
        return clone

    def execPolicy(
        self, policy: EnvironmentPolicy | "AgentConfigBuilder",
    ) -> "AgentConfigBuilder":
        if isinstance(policy, AgentConfigBuilder):
            resolved = policy._exec
        elif isinstance(policy, EnvironmentPolicy):
            resolved = policy
        else:
            raise ValueError("Execution policy must be an EnvironmentPolicy")
        clone = self._copy()
        clone._exec = resolved
        return clone

    def model(
        self, model: str | None | "AgentConfigBuilder",
    ) -> "AgentConfigBuilder":
        if isinstance(model, AgentConfigBuilder):
            if self._selected not in model._harnesses:
                raise ValueError(
                    f"Harness group {self._selected!r} is not configured in source"
                )
            resolved = model._harnesses[self._selected].model
        else:
            resolved = model
        clone = self._copy()
        group = clone._harnesses[clone._selected]
        clone._harnesses[group.harness] = HarnessConfig(
            group.harness, resolved, group.options,
        )
        return clone

    def option(
        self, name: str, value: JsonValue | "AgentConfigBuilder",
    ) -> "AgentConfigBuilder":
        if not isinstance(name, str) or not name:
            raise ValueError("Harness option names must be nonempty strings")
        if isinstance(value, AgentConfigBuilder):
            if self._selected not in value._harnesses:
                raise ValueError(
                    f"Harness group {self._selected!r} is not configured in source"
                )
            sourceOptions = value._harnesses[self._selected].options
            if name not in sourceOptions:
                raise KeyError(name)
            resolved = sourceOptions[name]
        else:
            resolved = value
        clone = self._copy()
        group = clone._harnesses[clone._selected]
        options = group.options
        options[name] = resolved
        clone._harnesses[group.harness] = HarnessConfig(
            group.harness, group.model, options,
        )
        return clone

    def validate(self) -> None:
        self._compose().validateStatic()

    def build(self) -> AgentConfig:
        config = self._compose()
        config.validateStatic()
        return config

    def _copy(self) -> "AgentConfigBuilder":
        clone = object.__new__(type(self))
        clone._workspace = self._workspace
        clone._adapter = self._adapter
        clone._environment = dict(self._environment)
        clone._exec = self._exec
        clone._selected = self._selected
        clone._harnesses = dict(self._harnesses)
        return clone

    def _compose(self) -> AgentConfig:
        harnesses = {
            name: HarnessConfig(group.harness, group.model, group.options)
            for name, group in self._harnesses.items()
        }
        return AgentConfig(
            PathConfig(self._workspace, self._adapter),
            dict(self._environment),
            self._exec,
            self._selected,
            harnesses,
            0,
        )

    @staticmethod
    def _path(value: Path | str, name: str) -> Path:
        if not isinstance(value, (str, Path)):
            raise TypeError(f"{name} must be a path")
        if isinstance(value, str) and not value.strip():
            raise ValueError(f"{name} must not be empty")
        return Path(value).expanduser().resolve()
