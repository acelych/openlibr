"""Validated configuration patches, saves and explicit default creation."""

from __future__ import annotations

from openlibr.config import Config, ConfigBusyError
from openlibr.logging import (
    RunAlreadyActive,
    RunCheckpointConflict,
    RunLog,
    RunLogError,
)
from openlibr.pipeline import environmentPolicyFromConfig

from ..monitor import ApiError
from .binding import ConfigurationState
from .harnesses import HarnessSettings
from .library import LibraryPathPolicy
from .messages import MessageSanitizer
from .settings import Redaction


class ConfigurationEditor:
    """Validate and persist explicit configuration changes."""

    _TOP_LEVEL_PATCH_KEYS = {
        "defaultHarness", "harnesses", "paths", "logging", "environment",
        "executionEnvironment",
    }
    _PATCH_PROBLEM_FIELDS = (
        "defaultHarness", "harnesses", "paths", "logging", "environment",
        "executionEnvironment",
    )

    def __init__(
        self,
        state: ConfigurationState,
        harnesses: HarnessSettings,
        libraryPaths: LibraryPathPolicy,
    ) -> None:
        self._state = state
        self._harnesses = harnesses
        self._libraryPaths = libraryPaths

    def update(self, body: dict) -> None:
        self._rejectUnknown(body, {"revision", "patch"})
        revision = body.get("revision")
        if not isinstance(revision, str) or not revision:
            raise ApiError(
                400,
                "revision must be the revision returned by GET settings",
            )
        patch = body.get("patch")
        binding = self._state.binding()
        if binding.missing:
            raise ApiError(409, "The configuration does not exist; create it first")
        if not binding.available:
            raise ApiError(409, "The configuration is invalid and was not modified")
        if binding.sourceRevision != revision:
            raise ApiError(409, "The configuration changed since it was read")
        config = binding.config
        candidate = self._validatePatch(config, patch)
        try:
            with RunLog.maintenance(config):
                try:
                    candidate.save(expectedRevision=revision)
                except ConfigBusyError:
                    raise ApiError(
                        409,
                        "The configuration is being changed by another writer",
                    ) from None
                except (ValueError, RuntimeError, OSError) as error:
                    if Config.revision(config.configFile) != revision:
                        raise ApiError(
                            409, "The configuration changed since it was read",
                        ) from None
                    raise ApiError(
                        500, f"Configuration could not be saved: {error}",
                    ) from None
        except (RunAlreadyActive, RunCheckpointConflict, RunLogError, BlockingIOError):
            raise ApiError(
                409, "An OpenLibr run is active or a checkpoint is retained",
            ) from None
        self._state.invalidate()

    def create(self, body: dict) -> None:
        self._rejectUnknown(body, {"revision"})
        if body.get("revision") is not None:
            raise ApiError(
                400, "revision must be null when creating a configuration",
            )
        binding = self._state.binding()
        location = binding.path
        defaults = Config(location, Config.defaults())
        try:
            with Config.lockFile(location):
                if location.exists():
                    raise ApiError(409, "A configuration already exists")
                try:
                    with RunLog.maintenance(defaults):
                        Config.load(location)
                except (RunAlreadyActive, RunCheckpointConflict, RunLogError, BlockingIOError):
                    raise ApiError(
                        409, "An OpenLibr run is active or a checkpoint is retained",
                    ) from None
        except (ApiError, BlockingIOError):
            raise
        except ConfigBusyError:
            raise ApiError(
                409, "The configuration is being changed by another writer",
            ) from None
        except ValueError:
            raise ApiError(
                409, "A configuration appeared but is invalid; it was not replaced",
            ) from None
        except OSError as error:
            raise ApiError(
                500, f"Configuration could not be created: {error}",
            ) from None
        self._state.invalidate()

    @staticmethod
    def _rejectUnknown(body: dict, allowed: set[str]) -> None:
        unknown = set(body) - allowed
        if unknown:
            raise ApiError(400, f"Unsupported request fields: {sorted(unknown)}")

    @classmethod
    def _patchProblem(cls, message: str) -> str:
        lowered = message.lower()
        for field in cls._PATCH_PROBLEM_FIELDS:
            if field.lower() in lowered:
                return field
        return "configuration"

    def _validatePatch(self, config: Config, patch: dict) -> Config:
        if not isinstance(patch, dict):
            raise ApiError(400, "patch must be a JSON object")
        unknown = set(patch) - self._TOP_LEVEL_PATCH_KEYS
        if unknown:
            raise ApiError(
                400, f"Unsupported configuration fields: {sorted(unknown)}",
            )
        editablePaths = self._harnesses.editablePaths()
        if isinstance(patch.get("paths"), dict):
            unknownPaths = set(patch["paths"]) - editablePaths
            if unknownPaths:
                raise ApiError(
                    400,
                    "Only paths.library and adapter-declared path settings are "
                    "editable: " + ", ".join(sorted(unknownPaths)),
                )
        environment = patch.get("environment")
        if isinstance(environment, dict):
            Redaction.rejectPlaceholders(environment, "environment")
        harnesses = patch.get("harnesses")
        if isinstance(harnesses, dict):
            registered = {item["name"] for item in self._harnesses.views()}
            for name, settings in harnesses.items():
                if name not in registered:
                    raise ApiError(
                        400, f"harnesses.{name} is not a registered harness",
                    )
                if not isinstance(settings, dict):
                    raise ApiError(400, f"harnesses.{name} must be an object")
                settingsEnvironment = settings.get("environment")
                if isinstance(settingsEnvironment, dict):
                    Redaction.rejectPlaceholders(
                        settingsEnvironment, f"harnesses.{name}.environment",
                    )
                allowed = self._harnesses.editableSettings(
                    self._harnesses.resolve(name),
                )
                unknownSettings = set(settings) - allowed
                if unknownSettings:
                    raise ApiError(
                        400,
                        f"harnesses.{name} contains unsupported fields: "
                        + ", ".join(sorted(unknownSettings)),
                    )
        candidate = Config(config.configFile, config.toDict())
        try:
            candidate.update(patch)
        except (ValueError, TypeError, KeyError) as error:
            field = self._patchProblem(str(error))
            raise ApiError(
                422, f"Invalid {field}: {MessageSanitizer.sanitize(error)}",
            ) from None
        try:
            policy = environmentPolicyFromConfig(candidate)
        except (ValueError, TypeError, KeyError, OSError):
            raise ApiError(422, "Invalid executionEnvironment settings") from None
        names = dict(harnesses) if isinstance(harnesses, dict) else {}
        names[candidate.defaultHarness] = candidate.getHarnessSettings(
            candidate.defaultHarness,
        )
        self._validateHarnessSettings(candidate, names, policy)
        paths = patch.get("paths")
        if isinstance(paths, dict) and editablePaths & set(paths):
            self._libraryPaths.validateChange(config, candidate)
        return candidate

    def _validateHarnessSettings(
        self, candidate: Config, names: dict, policy: object,
    ) -> None:
        for name in names:
            try:
                harnessClass = self._harnesses.resolve(name)
            except KeyError:
                raise ApiError(400, f"harnesses.{name} is not configured") from None
            try:
                settings = candidate.getHarnessSettings(name)
            except KeyError:
                raise ApiError(400, f"harnesses.{name} is not configured") from None
            allowed = self._harnesses.editableSettings(harnessClass)
            unknown = set(settings) - allowed
            if unknown:
                raise ApiError(
                    400,
                    f"harnesses.{name} contains unsupported fields: "
                    + ", ".join(sorted(unknown)),
                )
            missing = self._harnesses.missingSettings(name, harnessClass, settings)
            if missing:
                raise ApiError(
                    422,
                    f"Invalid harnesses.{name}: missing required "
                    + ", ".join(missing),
                )
            try:
                self._harnesses.validateValues(
                    candidate, name, harnessClass, settings, policy,
                )
            except (ValueError, TypeError, OSError, RuntimeError) as error:
                raise ApiError(
                    422,
                    f"Invalid harnesses.{name} settings: "
                    f"{MessageSanitizer.sanitize(error)}",
                ) from None
            self._harnesses.assemble(candidate, name)
