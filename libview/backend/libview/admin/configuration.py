"""Validated configuration patches, saves and explicit default creation."""

from __future__ import annotations

from openlibr.config import Config, ConfigBusyError
from openlibr.logging import (
    RunAlreadyActive,
    RunCheckpointConflict,
    RunLog,
    RunLogError,
)
from ..monitor import ApiError
from .agent import AgentSettingsService
from .binding import ConfigurationState
from .library import LibraryPathPolicy
from .messages import MessageSanitizer


class ConfigurationEditor:
    """Validate and persist OpenLibr business configuration changes."""

    _TOP_LEVEL_PATCH_KEYS = {"harness", "model", "paths", "logging"}

    def __init__(
        self,
        state: ConfigurationState,
        agent: AgentSettingsService,
        libraryPaths: LibraryPathPolicy,
    ) -> None:
        self._state = state
        self._agent = agent
        self._library_paths = libraryPaths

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
        if not isinstance(patch, dict):
            raise ApiError(400, "patch must be a JSON object")
        try:
            with RunLog._stateLock(config) as stateFile:
                snapshot = RunLog.readSnapshot(stateFile)
                if snapshot is not None:
                    if snapshot.get("status") not in ("initializing", "running", "finalizing", "succeeded", "incomplete", "failed", "cancelled"):
                        raise RunCheckpointConflict("Existing run state is unknown")
                    if snapshot.get("checkpoint") is not None:
                        if not patch or not set(patch) <= {"model", "harness"}:
                            raise RunCheckpointConflict("Only model and harness can be repaired")
                        RunLog._validateRepairState(config, snapshot)
                candidate = self._validatePatch(config, patch)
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
                        500, "Configuration could not be saved",
                    ) from None
        except (RunAlreadyActive, RunCheckpointConflict, RunLogError, BlockingIOError, OSError):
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
        implementations = self._state.implementations
        defaults = Config(
            location, Config.defaults(implementations),
            implementations=implementations,
        )
        try:
            with Config.lockFile(location):
                if location.exists():
                    raise ApiError(409, "A configuration already exists")
                try:
                    with RunLog.maintenance(defaults):
                        Config.load(location, implementations=implementations)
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
                500, "Configuration could not be created",
            ) from None
        self._state.invalidate()

    @staticmethod
    def _rejectUnknown(body: dict, allowed: set[str]) -> None:
        unknown = set(body) - allowed
        if unknown:
            raise ApiError(400, "Unsupported request fields")

    def _validatePatch(self, config: Config, patch: dict) -> Config:
        if not isinstance(patch, dict):
            raise ApiError(400, "patch must be a JSON object")
        unknown = set(patch) - self._TOP_LEVEL_PATCH_KEYS
        if unknown:
            raise ApiError(
                400, "Unsupported configuration fields",
            )
        editablePaths = set(Config.defaults()["paths"])
        if isinstance(patch.get("paths"), dict):
            unknownPaths = set(patch["paths"]) - editablePaths
            if unknownPaths:
                raise ApiError(
                    400,
                    "Only OpenLibr business path settings are editable",
                )
        candidate = Config(
            config.configFile, config.toDict(),
            implementations=self._state.implementations,
        )
        try:
            candidate.update(patch)
        except (ValueError, TypeError, KeyError) as error:
            raise ApiError(
                422, f"Invalid configuration: {MessageSanitizer.sanitize(error)}",
            ) from None
        if candidate.model != config.model or candidate.harness != config.harness:
            self._validateModel(candidate)
        paths = patch.get("paths")
        if isinstance(paths, dict) and "library" in paths:
            self._library_paths.validateChange(config, candidate)
        return candidate

    def _validateModel(self, candidate: Config) -> None:
        selector = candidate.model
        if selector is None:
            return
        try:
            impl = candidate.implementations.get(candidate.harness)
            if impl is None:
                raise ValueError("the Agent harness is not configured")
            builder = self._agent.load(impl=impl)
            self._agent.validateModel(builder, impl, selector)
        except ApiError as error:
            raise ApiError(422, f"Invalid model: {error.message}") from None
        except (ValueError, TypeError, KeyError) as error:
            raise ApiError(
                422, f"Invalid model: {MessageSanitizer.sanitize(error)}",
            ) from None
        except Exception:
            raise ApiError(422, "Invalid model configuration") from None
