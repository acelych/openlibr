"""Settings projection, redaction and retained run-state facts."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import os
import re

from openlibr.config import Config
from openlibr.logging import RunCheckpointConflict, RunLog

from ..monitor import ApiError
from ..runs import ConfigBinding
from ..system import SystemProbe
from .binding import ConfigurationState
from .library import LibraryInspector


class Redaction:
    """Null environment values and credential-like fields with their paths."""

    _SENSITIVE_NAME = re.compile(
        r"(token|secret|password|passwd|credential|api[-_]?key|access[-_]?key|"
        r"private[-_]?key|auth)",
        re.IGNORECASE,
    )
    _REDACTED_PLACEHOLDER = re.compile(r"^(?:\*{3,}|<redacted>)$", re.IGNORECASE)
    _ENVIRONMENT_PATH = re.compile(
        r"^(?:environment)$",
    )

    @classmethod
    def apply(cls, values: dict) -> tuple[dict, list[str]]:
        fields: list[str] = []
        return cls._redact(values, "", fields), fields

    @classmethod
    def rejectPlaceholders(cls, environment: dict, prefix: str) -> None:
        for scope, values in environment.items():
            if not isinstance(values, dict):
                continue
            for name, value in values.items():
                if value is None or (
                    isinstance(value, str)
                    and cls._REDACTED_PLACEHOLDER.fullmatch(value)
                ):
                    raise ApiError(
                        400,
                        f"{prefix}.{scope}.{name} must be omitted, not sent as a "
                        "redacted placeholder",
                    )

    @classmethod
    def _isEnvironmentPath(cls, path: str) -> bool:
        return cls._ENVIRONMENT_PATH.fullmatch(path) is not None

    @classmethod
    def _redactEnvironment(cls, values: dict, prefix: str, fields: list[str]) -> dict:
        result: dict = {}
        for key, value in values.items():
            path = f"{prefix}.{key}"
            if isinstance(value, dict):
                result[key] = cls._redactEnvironment(value, path, fields)
            else:
                fields.append(path)
                result[key] = None
        return result

    @classmethod
    def _redactSequence(cls, values: list, prefix: str, fields: list[str]) -> list:
        result: list = []
        for index, value in enumerate(values):
            path = f"{prefix}.{index}"
            if isinstance(value, dict):
                result.append(cls._redact(value, path, fields))
            elif isinstance(value, list):
                result.append(cls._redactSequence(value, path, fields))
            else:
                result.append(deepcopy(value))
        return result

    @classmethod
    def _redact(
        cls, values: dict, prefix: str = "", fields: list[str] | None = None,
    ) -> dict:
        fields = [] if fields is None else fields
        result: dict = {}
        for key, value in values.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if cls._SENSITIVE_NAME.search(str(key)):
                fields.append(path)
                result[key] = None
                continue
            if isinstance(value, dict):
                result[key] = (
                    cls._redactEnvironment(value, path, fields)
                    if cls._isEnvironmentPath(path)
                    else cls._redact(value, path, fields)
                )
            elif isinstance(value, list):
                result[key] = cls._redactSequence(value, path, fields)
            else:
                result[key] = deepcopy(value)
        return result


@dataclass(frozen=True)
class StateFacts:
    """Observed retained-state facts that decide settings write access."""

    checkpointPresent: bool
    problem: str | None
    lockHeld: bool | None
    repairable: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.checkpointPresent, bool):
            raise TypeError("checkpointPresent must be a boolean")
        if self.problem is not None and not isinstance(self.problem, str):
            raise TypeError("problem must be text or None")
        if self.lockHeld is not None and not isinstance(self.lockHeld, bool):
            raise TypeError("lockHeld must be a boolean or None")


class RunStateFacts:
    """Observe retained checkpoints and the state lock without taking it."""

    def __init__(self, probe: SystemProbe) -> None:
        self._probe = probe

    def observe(self, binding: ConfigBinding) -> StateFacts:
        if binding.config is None or binding.statePath is None:
            return StateFacts(False, None, None)
        statePath = binding.statePath
        snapshot = None
        problem = None
        try:
            snapshot = RunLog.readSnapshot(statePath)
            if snapshot is not None and snapshot.get("status") not in (
                "initializing", "running", "finalizing", "succeeded", "incomplete", "failed", "cancelled",
            ):
                problem = "The run state is unknown"
        except RunCheckpointConflict:
            problem = "The run state checkpoint is invalid"
        except (OSError, ValueError, TypeError):
            problem = "The run state file could not be read"
        lockHeld = None
        try:
            liveness = self._probe.observeOwner(statePath, snapshot, binding)
            lockHeld = liveness.get("lockHeld")
        except Exception:  # observation must not make settings unusable
            lockHeld = None
        checkpoint = snapshot.get("checkpoint") if isinstance(snapshot, dict) else None
        repairable = False
        if checkpoint is not None and problem is None and lockHeld is False:
            try:
                RunLog._validateRepairState(binding.config, snapshot)
                repairable = True
            except RunCheckpointConflict:
                problem = "The run state checkpoint is invalid or belongs to another library"
        return StateFacts(checkpoint is not None, problem, lockHeld, repairable)


class SettingsProjector:
    """Build the SettingsView without taking any write lock."""

    def __init__(
        self,
        state: ConfigurationState,
        library: LibraryInspector,
        runState: RunStateFacts,
    ) -> None:
        self._state = state
        self._library = library
        self._run_state = runState

    def view(self) -> dict:
        binding = self._state.readBinding()
        config = self._state.safeConfig(binding)
        values, redactedFields = Redaction.apply(config.toDict())
        library, libraryProblem = self._library.view(binding, config)
        blocked: list[str] = []
        checkpointPresent = False
        repairable = False
        if binding.config is not None:
            facts = self._run_state.observe(binding)
            checkpointPresent = facts.checkpointPresent
            repairable = facts.repairable
            library["checkpointPresent"] = facts.checkpointPresent
            if facts.problem is not None:
                blocked.append(facts.problem)
            if facts.checkpointPresent and not facts.repairable and facts.problem is None:
                blocked.append("An unfinished run checkpoint is retained")
            if facts.lockHeld is True:
                blocked.append("An OpenLibr run currently holds the state lock")
            elif facts.lockHeld is None:
                blocked.append("The run state lock cannot be observed")
        writable = self._writable(binding, config, blocked)
        libraryBlocked = [*blocked]
        if checkpointPresent and not any("checkpoint" in item.lower() for item in libraryBlocked):
            libraryBlocked.append("An unfinished run checkpoint is retained")
        if binding.missing:
            libraryBlocked.append("The configuration does not exist")
        elif not binding.available:
            libraryBlocked.append("The OpenLibr configuration is invalid")
        if libraryProblem is not None:
            libraryBlocked.append(libraryProblem)
        if library["path"] is None:
            libraryBlocked.append("paths.library is not configured")
        library["writable"] = not libraryBlocked
        library["blockedReason"] = "; ".join(libraryBlocked) if libraryBlocked else None
        return {
            "configPath": str(binding.path),
            "exists": binding.available,
            "revision": binding.sourceRevision,
            "values": values,
            "redactedFields": redactedFields,
            "library": library,
            "writable": writable,
            "blockedReason": "; ".join(blocked) if blocked else None,
            "editableFields": (["harness", "model"] if repairable else ["harness", "model", "paths", "logging"]) if writable else [],
        }

    def _writable(
        self, binding: ConfigBinding, config: Config, blocked: list[str],
    ) -> bool:
        writable = True
        if not binding.missing and not binding.available:
            writable = False
        if binding.available:
            try:
                if not os.access(config.configDirectory, os.W_OK):
                    writable = False
                    blocked.append("The configuration directory is not writable")
            except OSError:
                writable = False
                blocked.append("The configuration directory is not writable")
        elif binding.missing:
            parent = config.configDirectory
            while not parent.exists() and parent != parent.parent:
                parent = parent.parent
            if not parent.exists() or not os.access(parent, os.W_OK):
                writable = False
                blocked.append("The configuration parent directory is not writable")
        if blocked:
            writable = False
        return writable
