"""Document codecs for Agent-owned configuration values.

This module only translates between persisted JSON documents and the frozen
value objects in :mod:`openlibr.agent.utils.config`. It owns no directory,
revision check or file I/O; those lifecycle rules stay with ``AgentConfig``,
and the ``models.json`` cache document is owned by ``ModelConfig``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from .config import (
    AgentConfig,
    EnvironmentPolicy,
    HarnessConfig,
    PathBinding,
    PathConfig,
    ProviderConfig,
)


class AgentConfigCodec:
    """Translate one AgentConfig value to and from its schema v5 document."""

    SCHEMA_VERSION = 5

    @classmethod
    def encode(cls, config: AgentConfig, revision: int) -> dict[str, object]:
        group = config.harness
        harness = None if group is None else {
            "impl": cls._implName(group.impl),
            "executable": group.executable,
            "provider": (
                None if group.provider is None else {
                    "provider": group.provider.provider,
                    "base_url": group.provider.base_url,
                    "api_key_env": group.provider.api_key_env,
                }
            ),
            "config_file": (
                None if group.config_file is None else str(group.config_file)
            ),
            "environment": group.environment,
            "options": group.options,
        }
        return {
            "schemaVersion": cls.SCHEMA_VERSION,
            "paths": {
                "workspace": str(config.paths.workspace),
                "adapter": str(config.paths.adapter),
            },
            "environment": config.environment,
            "exec": cls._policyDocument(config.exec),
            "harness": harness,
            "revision": revision,
        }

    @staticmethod
    def _implName(impl: type | None) -> str | None:
        if impl is None:
            return None
        name = getattr(impl, "name", None)
        if not isinstance(name, str) or not name:
            raise ValueError(
                "Harness impl must declare a nonempty name for serialization"
            )
        return name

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
    def decode(
        cls, document: Mapping[str, object], *, impl: type | None = None,
        implementations: Mapping[str, type] | None = None,
    ) -> AgentConfig:
        if not isinstance(document, Mapping):
            raise ValueError("Configuration document must be a mapping")
        schema = document.get("schemaVersion")
        if type(schema) is not int or schema not in {1, 2, 3, 4, 5}:
            raise ValueError("Configuration schemaVersion must be 1, 2, 3, 4 or 5")
        if schema == 1:
            return cls._fromVersionOne(document, impl)
        if schema == 2:
            return cls._fromVersionTwo(document, impl)
        return cls._fromFlatVersion(document, impl, implementations, schema)

    @classmethod
    def _fromFlatVersion(
        cls, document: Mapping[str, object], impl: type | None,
        implementations: Mapping[str, type] | None, schema: int,
    ) -> AgentConfig:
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
        policy = cls._policyFromDocument(execDocument, schema)

        revision = document.get("revision")
        if type(revision) is not int or revision < 0:
            raise ValueError("Configuration revision must be a nonnegative integer")

        harnessDocument = document.get("harness")
        if harnessDocument is None:
            harness = None
        else:
            harness = cls._harnessFromDocument(
                cls._requireMapping(harnessDocument, "harness"),
                "harness", schema, impl, implementations,
                base=pathConfig.adapter,
            )
        return AgentConfig(pathConfig, environment, policy, harness, revision)

    @classmethod
    def _fromVersionTwo(
        cls, document: Mapping[str, object], impl: type | None,
    ) -> AgentConfig:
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
            base=pathConfig.adapter,
        )
        return AgentConfig(pathConfig, environment, policy, harness, revision)

    @classmethod
    def _fromVersionOne(
        cls, document: Mapping[str, object], impl: type | None,
    ) -> AgentConfig:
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
            base=pathConfig.adapter,
        )
        return AgentConfig(pathConfig, environment, policy, harness, revision)

    @classmethod
    def _harnessFromDocument(
        cls, document: Mapping[str, object], label: str, schema: int,
        impl: type | None,
        implementations: Mapping[str, type] | None = None,
        *, base: Path | None = None,
    ) -> HarnessConfig:
        configFileKey = "configFile" if schema == 1 else "config_file"
        providerKey = "provider" if schema == 5 else "gateway"
        allowed = {
            "executable", providerKey, configFileKey,
            "environment", "options",
        }
        if schema == 1:
            allowed.update({"harness", "model"})
        elif schema == 2:
            allowed.add("name")
        elif schema in {4, 5}:
            allowed.add("impl")
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown {label} keys: {sorted(unknown)}")
        if "options" not in document:
            raise ValueError(f"Missing {label} keys: ['options']")
        implName: str | None = None
        if schema in {4, 5}:
            if "impl" not in document:
                raise ValueError(f"Missing {label} keys: ['impl']")
            implName = cls._optionalText(
                document.get("impl"), f"{label}.impl",
            )
        resolvedImpl = cls._resolveImplementation(
            implName, impl, implementations, label,
        )
        executable = cls._optionalText(
            document.get("executable"), f"{label}.executable",
        )
        provider = (
            cls._providerFromDocument(
                document.get("provider"), f"{label}.provider",
            )
            if schema == 5 else
            cls._legacyGatewayFromDocument(
                document.get("gateway"), f"{label}.gateway", schema,
            )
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
            resolvedImpl, options,
            executable=executable, provider=provider,
            config_file=configFile, environment=groupEnvironment,
            base=base,
        )

    @classmethod
    def _resolveImplementation(
        cls, name: str | None, impl: type | None,
        implementations: Mapping[str, type] | None, label: str,
    ) -> type:
        if impl is not None:
            if not isinstance(impl, type):
                raise ValueError(f"Configuration {label} impl must be a type")
            return impl
        if name is None:
            raise ValueError(
                f"Configuration {label} impl type is required; "
                "pass impl=... to load a bound harness"
            )
        if implementations is None:
            raise ValueError(
                f"Configuration {label} impl {name!r} cannot be resolved; "
                "pass implementations=..."
            )
        if not isinstance(implementations, Mapping):
            raise ValueError("Configuration implementations must be a mapping")
        try:
            resolved = implementations[name]
        except KeyError:
            raise ValueError(
                f"Configuration {label} impl {name!r} is not registered in "
                "implementations"
            ) from None
        if not isinstance(resolved, type):
            raise ValueError(
                f"Configuration {label} impl {name!r} must map to a type"
            )
        return resolved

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

    @classmethod
    def _providerFromDocument(
        cls, value: object, label: str,
    ) -> ProviderConfig | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError(f"Configuration {label} must be a mapping or null")
        unknown = set(value) - {"provider", "base_url", "api_key_env"}
        if unknown:
            raise ValueError(
                f"Unknown provider keys for {label}: {sorted(unknown)}"
            )
        if "provider" not in value:
            raise ValueError(f"Configuration {label}.provider is required")
        provider = value.get("provider")
        if not isinstance(provider, str) or not provider:
            raise ValueError(
                f"Configuration {label}.provider must be a nonempty string"
            )
        if "base_url" not in value:
            raise ValueError(f"Configuration {label}.base_url is required")
        baseUrl = value.get("base_url")
        if not isinstance(baseUrl, str):
            raise ValueError(f"Configuration {label}.base_url must be text")
        apiKeyEnv = value.get("api_key_env")
        if apiKeyEnv is not None and not isinstance(apiKeyEnv, str):
            raise ValueError(
                f"Configuration {label}.api_key_env must be text or null"
            )
        return ProviderConfig(baseUrl, apiKeyEnv, provider=provider)

    @classmethod
    def _legacyGatewayFromDocument(
        cls, value: object, label: str, schema: int,
    ) -> ProviderConfig | None:
        if value is None:
            return None
        raise ValueError(
            f"Configuration {label} uses the legacy schema v{schema} gateway "
            "shape, which has no provider id. Rewrite it as schema v5 "
            f"{label}.provider with an explicit provider id, base_url and "
            "api_key_env before loading."
        )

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
