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
    _PATCH_PROBLEM_FIELDS = ("harness", "model", "paths", "logging")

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
        editablePaths = set(Config.defaults()["paths"])
        if isinstance(patch.get("paths"), dict):
            unknownPaths = set(patch["paths"]) - editablePaths
            if unknownPaths:
                raise ApiError(
                    400,
                    "Only OpenLibr business path settings are editable: "
                    + ", ".join(sorted(unknownPaths)),
                )
        candidate = Config(
            config.configFile, config.toDict(),
            implementations=self._state.implementations,
        )
        try:
            candidate.update(patch)
        except (ValueError, TypeError, KeyError) as error:
            field = self._patchProblem(str(error))
            raise ApiError(
                422, f"Invalid {field}: {MessageSanitizer.sanitize(error)}",
            ) from None
        if candidate.model != config.model:
            self._validateModel(candidate)
        paths = patch.get("paths")
        if isinstance(paths, dict) and editablePaths & set(paths):
            self._library_paths.validateChange(config, candidate)
        return candidate

    def _validateModel(self, candidate: Config) -> None:
        selector = candidate.model
        if selector is None:
            return
        try:
            config = self._agent.load()
            group = config.harness
            if group is None or group.impl is None:
                raise ValueError("the Agent harness is not configured")
            model = group.impl.parseModel(selector)
            providers = config.provider_config.providers
            if providers and model.provider not in providers:
                raise ValueError(
                    "the selected model provider "
                    f"{model.provider!r} is not a configured Agent provider; "
                    f"configured providers are {sorted(providers)}"
                )
        except ApiError as error:
            raise ApiError(422, f"Invalid model: {error.message}") from None
        except (ValueError, TypeError, KeyError) as error:
            raise ApiError(
                422, f"Invalid model: {MessageSanitizer.sanitize(error)}",
            ) from None
        try:
            snapshot = self._agent.requireFreshModels()
        except ApiError as error:
            raise ApiError(
                422,
                "Invalid model: the Agent model cache is missing or stale; "
                "refresh it in the Agent configuration area and select a "
                f"discovered model ({MessageSanitizer.sanitize(error.message)})",
            ) from None
        except (FileNotFoundError, ValueError) as error:
            raise ApiError(
                422,
                "Invalid model: the Agent model cache is missing or stale; "
                "refresh it in the Agent configuration area and select a "
                f"discovered model ({MessageSanitizer.sanitize(error)})",
            ) from None
        except OSError as error:
            raise ApiError(
                422,
                "Invalid model: the Agent model cache could not be read: "
                f"{MessageSanitizer.sanitize(error)}",
            ) from None
        harness = group.impl.name
        if snapshot.harness is not None and snapshot.harness != harness:
            raise ApiError(
                422,
                "Invalid model: the Agent model cache was discovered for "
                f"{snapshot.harness!r}, not {harness!r}; refresh it in the "
                "Agent configuration area",
            )
        matches = [
            entry for entry in snapshot.specs
            if entry.provider == model.provider and entry.name == model.name
        ]
        if not any(
            self._agent.modelSelector(snapshot.harness, entry) == selector
            for entry in matches
        ):
            raise ApiError(
                422,
                f"Invalid model: {selector!r} is not a saved selector in the "
                "Agent model cache; refresh it in the Agent configuration "
                "area and select a discovered model",
            )
