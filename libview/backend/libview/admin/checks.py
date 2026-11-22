"""Static environment checks for OpenLibr paths and the Agent configuration."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from openlibr.agent import AgentConfig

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

    def __init__(self, agent: "AgentSettingsService") -> None:
        self._agent = agent

    def view(self) -> dict:
        checks: list[Check] = []
        agentConfig = None
        try:
            agentConfig = self._agent.load(validate=False)
        except ApiError as error:
            if error.status_code == 404:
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
            validated, agentChecks = self._agentChecks(agentConfig)
            checks.extend(agentChecks)
            agentConfig = validated
        checks.append(self._modelCacheCheck(agentConfig))
        return {"checks": [check.asDict() for check in checks]}

    def _agentChecks(
        self, config: AgentConfig,
    ) -> tuple[AgentConfig | None, list[Check]]:
        group = config.harness
        if group is None or group.impl is None:
            return None, [Check(
                "agent.harness", "missing",
                "The Agent configuration does not select a harness",
            )]
        name = group.impl.name
        label = f"agent.{name}"
        try:
            config = self._agent.withEnvironment(config)
        except Exception as error:
            return None, [Check(
                label, "unavailable",
                f"Invalid Agent settings: {MessageSanitizer.sanitize(error)}",
            )]
        checks: list[Check] = []
        try:
            prerequisites = group.impl.prerequisitePaths(config)
        except Exception as error:
            checks.append(Check(
                label, "unavailable", MessageSanitizer.sanitize(error),
            ))
            return config, checks
        for resource, path in prerequisites:
            if not path.is_file():
                checks.append(Check(
                    label, "unavailable",
                    f"The {resource} resource is missing",
                ))
                return config, checks
        checks.append(Check(
            label, "ready",
            f"{name} settings and installed resources are valid; "
            "no model request was made",
        ))
        return config, checks

    def _modelCacheCheck(self, config: AgentConfig | None) -> Check:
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
        problem = self._agent.modelCacheProblem(
            snapshot, config, requireSelectedModel=True,
        )
        if problem is not None:
            return Check("agent.models", "unavailable", problem)
        return Check(
            "agent.models", "ready",
            f"{len(snapshot.specs)} cached model(s), discovered "
            f"{snapshot.discoveredAt}",
        )
