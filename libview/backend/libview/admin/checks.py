"""Static environment checks for configuration, adapters and paths."""

from __future__ import annotations

import os
from pathlib import Path
import sys

from openlibr.agent import Harness, HarnessConfig
from openlibr.config import Config
from openlibr.pipeline import environmentPolicyFromConfig

from ..monitor import ApiError
from .binding import ConfigurationState
from .harnesses import HarnessSettings
from .messages import MessageSanitizer
from .paths import PathSafety
from .version import Check, PathProbe, VersionProbe


class ChecksService:
    """Assemble the static check list without starting an Agent."""

    def __init__(
        self,
        state: ConfigurationState,
        harnesses: HarnessSettings,
        versions: VersionProbe,
        paths: PathProbe,
        safety: PathSafety,
    ) -> None:
        self._state = state
        self._harnesses = harnesses
        self._versions = versions
        self._paths = paths
        self._safety = safety

    def view(self) -> dict:
        config = self._state.safeConfig(self._state.readBinding())
        checks: list[Check] = [self._pythonCheck(), self._versions.check("git", "git")]
        try:
            policy = environmentPolicyFromConfig(config)
        except (ValueError, TypeError, KeyError, OSError):
            policy = None
        selected = config.defaultHarness
        try:
            harnessClass = self._harnesses.resolve(selected)
        except KeyError:
            harnessClass = None
        try:
            settings = config.getHarnessSettings(selected)
        except KeyError:
            settings = None
        if harnessClass is None:
            checks.append(Check(
                f"harness.{selected}", "unavailable",
                "The selected harness is not registered",
            ))
        elif settings is None:
            checks.append(Check(
                f"harness.{selected}", "missing",
                f"The selected {selected} harness is not configured",
            ))
        else:
            checks.append(self._harnessCheck(
                config, selected, harnessClass, settings, policy,
            ))
        if harnessClass is not None:
            try:
                group = self._harnesses.assemble(config, selected)
            except ApiError as error:
                configFileCheck = Check(
                    f"harness.{selected}.configFile", "unavailable", error.message,
                )
            else:
                configFileCheck = self._configFileCheck(
                    config, selected, harnessClass, group,
                )
            checks.append(configFileCheck)
            if policy is not None and policy.mode == "sandbox":
                checks.append(self._sandboxModelCheck(
                    selected, harnessClass, settings or {}, configFileCheck,
                ))
        if policy is None:
            checks.append(Check(
                "executionEnvironment", "unavailable",
                "The execution environment is invalid",
            ))
        else:
            checks.append(Check(
                "executionEnvironment", "ready",
                f"Mode {policy.mode}, network "
                f"{'enabled' if policy.network else 'disabled'}",
            ))
        if policy is not None:
            if policy.mode == "sandbox":
                checks.append(self._versions.check(
                    "bwrap", policy.backend_executable,
                ))
            else:
                checks.append(Check(
                    "bwrap", "unsupported",
                    "Host mode does not use a sandbox backend",
                ))
            required = [
                *policy.read_only_paths,
                *(
                    item.source for item in policy.bindings
                    if not item.writable
                ),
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
        else:
            checks.append(Check("bwrap", "unavailable", "Sandbox policy is invalid"))
            checks.append(Check(
                "sandbox.paths", "unavailable", "Sandbox policy is invalid",
            ))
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

    def _configFileCheck(
        self, config: Config, name: str, harnessClass: type[Harness],
        group: HarnessConfig | None,
    ) -> Check:
        label = f"harness.{name}.configFile"
        path = group.config_file if group is not None else None
        candidates: list[Path] = []
        if path is not None:
            candidates.append(path)
        try:
            settings = config.getHarnessSettings(name)
        except KeyError:
            settings = {}
        raw = settings.get("config_file")
        if raw is not None:
            candidates.append(self._harnesses.configPath(config, raw))
        for setting in harnessClass.configPathSettings():
            value = config.toDict()["paths"].get(setting)
            if isinstance(value, str) and value:
                candidates.append(self._safety.configuredPath(config, value))
        if path is None:
            return Check(
                label, "unsupported",
                f"No {name} configuration file is configured",
            )
        if any(candidate.is_symlink() for candidate in candidates):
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

    def _harnessCheck(
        self, config: Config, name: str, harnessClass: type[Harness],
        settings: dict, policy: object | None,
    ) -> Check:
        label = f"harness.{name}"
        missing = self._harnesses.missingSettings(name, harnessClass, settings)
        if missing:
            return Check(
                label, "missing",
                f"Required {name} settings are missing: " + ", ".join(missing),
            )
        try:
            group = self._harnesses.assemble(config, name)
        except ApiError as error:
            return Check(label, "unavailable", error.message)
        try:
            validated = self._harnesses.validateValues(
                config, name, harnessClass, settings,
            )
        except (ValueError, TypeError, OSError, RuntimeError) as error:
            return Check(
                label, "unavailable",
                f"Invalid {name} settings: {MessageSanitizer.sanitize(error)}",
            )
        environment = self._harnesses.effectiveEnvironment(config, policy, name)
        environment.update(validated.environment)
        environment.update(validated.harness.environment)
        gateway = validated.harness.gateway
        if gateway is not None and not settings.get("model"):
            return Check(
                label, "unavailable",
                f"{name} gateway requires an explicit model",
            )
        if (
            gateway is not None
            and gateway.api_key_env is not None
            and not environment.get(gateway.api_key_env)
        ):
            return Check(
                label, "missing",
                "Declared API key environment variable is missing or empty: "
                + gateway.api_key_env,
            )
        try:
            self._harnesses.protectedPaths(config, name, group)
            prerequisites = harnessClass.prerequisitePaths(group)
        except ApiError as error:
            return Check(label, "unavailable", error.message)
        except Exception as error:
            return Check(
                label, "unavailable", MessageSanitizer.sanitize(error),
            )
        for resource, path in prerequisites:
            if not path.is_file():
                return Check(
                    label, "unavailable",
                    f"The {resource} resource is missing",
                )
        executable = validated.harness.executable
        if isinstance(executable, str) and executable:
            result = self._versions.check(
                label, executable, harnessClass.supportedVersion,
                environment=environment,
            )
            if result.status == "ready":
                return Check(
                    result.name, result.status,
                    result.detail + "; version check only, no model request was made",
                )
            return result
        return Check(
            label, "ready",
            f"{name} settings, installed resources and declared environment are "
            "valid; no model request was made",
        )

    @staticmethod
    def _sandboxModelCheck(
        name: str, harnessClass: type[Harness], settings: dict,
        configFileCheck: Check,
    ) -> Check:
        if settings.get("model") is not None:
            return Check(
                "sandbox.model", "ready", "An explicit model is configured",
            )
        if "model" in harnessClass.requiredSettings():
            return Check(
                "sandbox.model", "missing",
                f"An explicit model is required by {name}",
            )
        if configFileCheck.status == "ready":
            return Check(
                "sandbox.model", "ready",
                f"The readable {name} configuration supplies the default model",
            )
        if configFileCheck.status == "unsupported":
            return Check(
                "sandbox.model", "unsupported",
                f"Sandboxed {name} default model needs an explicit model or a "
                "readable configuration file",
            )
        return Check(
            "sandbox.model", "unavailable",
            f"The configured {name} configuration is not usable",
        )
