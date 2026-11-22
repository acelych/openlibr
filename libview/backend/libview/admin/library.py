"""Library settings projection, path protection and lifecycle operations."""

from __future__ import annotations

from pathlib import Path

from openlibr.config import Config, ConfigBusyError
from openlibr.logging import (
    RunAlreadyActive,
    RunCheckpointConflict,
    RunLog,
    RunLogError,
)
from openlibr.storage.library import (
    KnowledgeLibrary,
    LibraryBusyError,
    LibraryGitError,
    LibraryManagementError,
)

from ..library import GitMetadata, GitUnavailable, KNOWLEDGE_FILES
from ..monitor import ApiError, MonitorService
from ..runs import ConfigBinding, loadConfig
from .agent import AgentSettingsService
from .binding import ConfigurationState
from .paths import LIBRARY_ENTRIES, PathSafety


class LibraryInspector:
    """Project the configured library without creating or modifying it."""

    def __init__(self, monitor: MonitorService, safety: PathSafety) -> None:
        self._monitor = monitor
        self._safety = safety

    def view(
        self, binding: ConfigBinding, config: Config,
    ) -> tuple[dict, str | None]:
        path = config.getPath("library")
        view = {
            "path": None if path is None else str(path),
            "exists": False,
            "counts": None,
            "git": False,
            "checkpointPresent": False,
        }
        if path is None:
            return view, None
        rawValue = config.toDict()["paths"].get("library")
        if isinstance(rawValue, str):
            try:
                self._safety.assertNoSymlink(
                    self._safety.configuredPath(rawValue),
                )
            except ApiError as error:
                return view, error.message
        problem = None
        try:
            if path.is_symlink():
                return view, "The configured library path is a symlink"
            if path.exists() and not path.is_dir():
                return view, "The configured library path is not a directory"
            if not path.exists():
                return view, None
            entries = list(path.iterdir())
        except OSError:
            return view, "The configured library path could not be inspected"
        names = {entry.name for entry in entries}
        view["exists"] = bool(names & set(KNOWLEDGE_FILES)) or ".git" in names
        if view["exists"]:
            view["counts"] = self._monitor.libraryCounts(binding)
            try:
                view["git"] = GitMetadata(path).ownRoot()
            except GitUnavailable:
                view["git"] = False
        if names - LIBRARY_ENTRIES:
            problem = "The library directory contains entries outside the knowledge library"
        elif any(entry.is_symlink() for entry in entries):
            problem = "The library directory contains a symlink"
        return view, problem


class LibraryPathPolicy:
    """Reject library paths overlapping OpenLibr or Agent-owned resources."""

    def __init__(self, agent: AgentSettingsService, safety: PathSafety) -> None:
        self._agent = agent
        self._safety = safety

    def assertOverlap(self, config: Config, path: Path) -> None:
        candidate = self._safety.configuredPath(path)
        for resource in self._ownedResources(config):
            if resource is None:
                continue
            owned = self._safety.configuredPath(resource)
            if self._safety.overlaps(candidate, owned):
                raise ApiError(
                    400,
                    "The library path overlaps the configuration, state, logs or "
                    "Agent resources",
                )

    def _ownedResources(self, config: Config) -> tuple[Path | None, ...]:
        return (
            config.configFile,
            config.getPath("state"),
            config.getPath("logs"),
            config.getPath("temporary"),
            config.getPath("artifacts"),
            config.getPath("workspace"),
            self._agent.directory,
        )

    def validateChange(self, current: Config, candidate: Config) -> None:
        rawOld = current.toDict()["paths"]["library"]
        rawValue = candidate.toDict()["paths"]["library"]
        oldPath = current.getPath("library")
        newPath = candidate.getPath("library")
        if newPath is None:
            if oldPath is None:
                return
            raise ApiError(422, "paths.library must not be null")
        rawNew = self._safety.configuredPath(rawValue)
        self.assertOverlap(candidate, rawNew)
        if rawOld == rawValue:
            return
        self._safety.assertNoSymlink(rawNew)
        self._safety.assertDedicatedLibrary(rawNew)
        if oldPath is not None:
            rawOldPath = self._safety.configuredPath(rawOld)
            if self._safety.overlaps(rawNew, rawOldPath):
                raise ApiError(400, "The new and old library paths overlap")


class LibraryLifecycle:
    """Initialize or reset the bound library under the shared locks."""

    def __init__(
        self,
        state: ConfigurationState,
        pathPolicy: LibraryPathPolicy,
        safety: PathSafety,
    ) -> None:
        self._state = state
        self._path_policy = pathPolicy
        self._safety = safety

    def initialize(self, body: dict) -> dict:
        return self._operation(body, confirmation=False)

    def reset(self, body: dict) -> dict:
        return self._operation(body, confirmation=True)

    def _operation(self, body: dict, confirmation: bool) -> dict:
        allowed = {"revision", "confirmation"} if confirmation else {"revision"}
        self._rejectUnknown(body, allowed)
        revision = body.get("revision")
        binding = self._state.binding()
        location = binding.path
        if binding.missing:
            raise ApiError(409, "The configuration does not exist")
        try:
            with Config.lockFile(location):
                config = self._revisionUnderLock(location, revision)
                libraryPath = config.getPath("library")
                if libraryPath is None:
                    raise ApiError(422, "paths.library is not configured")
                rawValue = config.toDict()["paths"]["library"]
                libraryRoot = self._safety.configuredPath(rawValue)
                self._safety.assertNoSymlink(libraryRoot)
                if confirmation:
                    expected = body.get("confirmation")
                    if not isinstance(expected, str) or expected != str(libraryPath):
                        raise ApiError(
                            400,
                            "confirmation must equal the configured current library path",
                        )
                self._safety.assertDedicatedLibrary(libraryRoot)
                self._path_policy.assertOverlap(config, libraryRoot)
                try:
                    with RunLog.maintenance(config):
                        if confirmation:
                            result = KnowledgeLibrary.reset(libraryPath)
                        else:
                            result = KnowledgeLibrary.initialize(libraryPath)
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
        except LibraryBusyError as error:
            raise ApiError(409, "The library is being used by another operation") from None
        except LibraryManagementError as error:
            raise ApiError(409, "Library operation refused") from None
        except LibraryGitError as error:
            raise ApiError(500, "Library operation failed") from None
        except ValueError as error:
            raise ApiError(409, "Library operation refused") from None
        except OSError as error:
            raise ApiError(500, "Library operation failed; inspect the library state") from None
        self._state.invalidate()
        return dict(result) if isinstance(result, dict) else {}

    @staticmethod
    def _rejectUnknown(body: dict, allowed: set[str]) -> None:
        unknown = set(body) - allowed
        if unknown:
            raise ApiError(400, "Unsupported request fields")

    def _revisionUnderLock(self, location: Path, revision: object) -> Config:
        if not isinstance(revision, str) or not revision:
            raise ApiError(400, "revision must be the revision returned by GET settings")
        if not location.exists():
            raise ApiError(409, "The configuration does not exist")
        binding = loadConfig(
            location, implementations=self._state.implementations,
        )
        if not binding.available:
            raise ApiError(409, "The configuration is invalid and was not modified")
        if binding.sourceRevision != revision:
            raise ApiError(409, "The configuration changed since it was read")
        return binding.config
