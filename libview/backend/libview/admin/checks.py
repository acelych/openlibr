"""Static environment checks for OpenLibr paths and the Agent configuration."""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

from openlibr.agent import AgentConfig, Harness

from ..monitor import ApiError
from .binding import ConfigurationState
from .messages import MessageSanitizer
from .paths import PathSafety
from .version import Check, PathProbe, VersionProbe

if TYPE_CHECKING:
    from .agent import AgentSettingsService


class ChecksService:
    """Assemble OpenLibr application checks without starting an Agent."""

    def __init__(
        self,
        state: ConfigurationState,
        versions: VersionProbe,
        paths: PathProbe,
        safety: PathSafety,
    ) -> None:
        self._state = state
        self._versions = versions
        self._paths = paths
        self._safety = safety

    def view(self) -> dict:
        config = self._state.safeConfig(self._state.readBinding())
        checks: list[Check] = [
            self._pythonCheck(), self._versions.check("git", "git"),
        ]
        checks.append(self._paths.check(
            "path.config", config.configDirectory, "directory",
        ))
        checks.append(self._paths.check(
            "path.library", config.getPath("library"), "directory",
        ))
        checks.append(self._paths.check("path.state", config.getPath("state"), "file"))
        checks.append(self._paths.check("path.logs", config.getPath("logs"), "directory"))
        checks.append(self._paths.check(
            "path.temporary", config.getPath("temporary"), "directory",
        ))
        checks.append(self._paths.check(
            "path.artifacts", config.getPath("artifacts"), "directory",
        ))
        return {"checks": [check.asDict() for check in checks]}

    @staticmethod
    def _pythonCheck() -> Check:
        if sys.version_info >= (3, 11):
            return Check(
                "python", "ready",
                f"Python {sys.version_info.major}.{sys.version_info.minor}",
            )
        return Check("python", "unsupported", "Python 3.11 or newer is required")


class AgentChecksService:
    """Assemble the Agent-owned static checks without starting an Agent."""

    def __init__(
        self, agent: "AgentSettingsService",
        versions: VersionProbe | None = None,
    ) -> None:
        self._agent = agent
        self._versions = versions if versions is not None else VersionProbe()

    def view(self) -> dict:
        checks: list[Check] = []
        agentConfig = None
        try:
            agentConfig = self._agent.load()
        except ApiError as error:
            if error.statusCode == 404:
                checks.append(Check(
                    "agent", "missing",
                    f"Agent configuration is missing: "
                    f"{self._agent.configFile}",
                ))
            else:
                checks.append(Check(
                    "agent", "unavailable",
                    "Agent configuration is invalid: "
                    f"{MessageSanitizer.sanitize(error)}",
                ))
        else:
            checks.extend(self._agentChecks(agentConfig))
        checks.append(self._modelCacheCheck())
        policy = None if agentConfig is None else agentConfig.exec
        if policy is None:
            checks.append(Check(
                "executionEnvironment", "unavailable",
                "The Agent execution environment is unavailable",
            ))
        else:
            checks.append(Check(
                "executionEnvironment", "ready",
                f"Mode {policy.mode}, network "
                f"{'enabled' if policy.network else 'disabled'}",
            ))
        checks.extend(self._sandboxChecks(policy))
        return {"checks": [check.asDict() for check in checks]}

    def _agentChecks(self, config: AgentConfig) -> list[Check]:
        group = config.harness
        if group is None or group.impl is None:
            return [Check(
                "agent.harness", "missing",
                "The Agent configuration does not select a harness",
            )]
        name = group.impl.name
        label = f"agent.{name}"
        try:
            Harness.validate(config)
        except Exception as error:
            return [Check(
                label, "unavailable",
                f"Invalid Agent settings: {MessageSanitizer.sanitize(error)}",
            )]
        checks = [self._configFileCheck(name, config)]
        environment = {**config.environment, **group.environment}
        try:
            config.protectedPaths()
        except Exception as error:
            checks.append(Check(
                f"{label}.protectedPaths", "unavailable",
                "Agent protected paths failed: "
                f"{MessageSanitizer.sanitize(error)}",
            ))
            return checks
        provider = group.provider
        if (
            provider is not None
            and provider.api_key_env is not None
            and not environment.get(provider.api_key_env)
        ):
            checks.append(Check(
                label, "missing",
                "Declared API key environment variable is missing or empty: "
                + provider.api_key_env,
            ))
            return checks
        try:
            prerequisites = group.impl.prerequisitePaths(group)
        except Exception as error:
            checks.append(Check(
                label, "unavailable", MessageSanitizer.sanitize(error),
            ))
            return checks
        for resource, path in prerequisites:
            if not path.is_file():
                checks.append(Check(
                    label, "unavailable",
                    f"The {resource} resource is missing",
                ))
                return checks
        executable = group.executable
        if isinstance(executable, str) and executable:
            result = self._versions.check(
                label, executable, group.impl.supportedVersion,
                environment=environment,
            )
            if result.status != "ready":
                checks.append(result)
            else:
                checks.append(Check(
                    result.name, result.status,
                    result.detail + "; version check only, no model request was made",
                ))
        else:
            checks.append(Check(
                label, "ready",
                f"{name} settings, installed resources and declared environment "
                "are valid; no model request was made",
            ))
        return checks

    def _configFileCheck(self, name: str, config: AgentConfig) -> Check:
        label = f"agent.{name}.configFile"
        path = config.harness.config_file
        if path is None:
            return Check(
                label, "unsupported",
                f"No {name} configuration file is configured",
            )
        if path.is_symlink():
            return Check(
                label, "unavailable",
                f"The {name} configuration file is a symlink",
            )
        try:
            if not path.exists():
                return Check(
                    label, "missing",
                    f"The {name} configuration file is missing",
                )
            if not path.is_file():
                return Check(
                    label, "unavailable",
                    f"The {name} configuration file is not a regular file",
                )
            if not os.access(path, os.R_OK):
                return Check(
                    label, "unavailable",
                    f"The {name} configuration file is not readable",
                )
        except OSError:
            return Check(
                label, "unavailable",
                f"The {name} configuration file could not be inspected",
            )
        return Check(
            label, "ready",
            f"The {name} configuration file is readable",
        )

    def _modelCacheCheck(self) -> Check:
        try:
            snapshot = self._agent.cachedModels()
        except Exception as error:
            return Check(
                "agent.models", "unavailable",
                "The Agent model cache is invalid: "
                f"{MessageSanitizer.sanitize(error)}",
            )
        if snapshot is None:
            return Check(
                "agent.models", "missing",
                "The Agent model cache has not been discovered yet",
            )
        if snapshot.stale:
            return Check(
                "agent.models", "unavailable",
                "The Agent model cache is stale; refresh it before selecting a model",
            )
        return Check(
            "agent.models", "ready",
            f"{len(snapshot.specs)} cached model(s), discovered "
            f"{snapshot.discoveredAt}",
        )

    def _sandboxChecks(self, policy) -> list[Check]:
        if policy is None:
            return [
                Check("bwrap", "unavailable", "Sandbox policy is unavailable"),
                Check("sandbox.paths", "unavailable", "Sandbox policy is unavailable"),
            ]
        checks: list[Check] = []
        if policy.mode == "sandbox":
            checks.append(self._versions.check("bwrap", policy.backend_executable))
        else:
            checks.append(Check(
                "bwrap", "unsupported",
                "Host mode does not use a sandbox backend",
            ))
        required = [
            *policy.read_only_paths,
            *(item.source for item in policy.bindings if not item.writable),
        ]
        missingPaths = [path for path in required if not path.exists()]
        if missingPaths:
            checks.append(Check(
                "sandbox.paths", "missing",
                f"{len(missingPaths)} configured sandbox source path(s) are missing",
            ))
        else:
            checks.append(Check(
                "sandbox.paths", "ready",
                "Configured sandbox source paths are available",
            ))
        return checks
