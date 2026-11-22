"""Per-run JSON logs and an atomic, temporary state snapshot.

The caller owns business transitions and resources. This module records them;
it does not infer completion from model output or replay knowledge operations.
"""

from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import logging as std_logging
import os
import stat
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from threading import RLock
from time import monotonic
from uuid import uuid4

from .config import Config


_UNSET = object()

_TERMINAL = {"succeeded", "incomplete", "failed", "cancelled"}
_TRANSITIONS = {
    None: {"initializing"},
    "initializing": {"running", "finalizing"},
    "running": {"running", "finalizing"},
    # Finalization phases are metadata updates inside the same closing scope;
    # leaving finalizing for a business status is still forbidden.
    "finalizing": _TERMINAL | {"finalizing"},
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _timestamp() -> str:
    return _now().isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _checkpointDigest(value) -> str | None:
    if value is None:
        return None
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


class RunLogError(OSError):
    """Run records could not be persisted; further work must stop."""


class RunAlreadyActive(RunLogError):
    """Another process owns the configured state path."""


class RunCheckpointConflict(RunLogError):
    """An unfinished workflow checkpoint belongs to a different request."""


class _RunHandler(std_logging.Handler):
    def __init__(self, run: "RunLog") -> None:
        super().__init__()
        self.run = run

    def emit(self, record: std_logging.LogRecord) -> None:
        required = getattr(record, "required", False) is True
        if record.levelno < self.run._level and not required:
            return
        # Exception bodies, traceback locals and native stderr are not dumped.
        self.run._record(
            record.levelno, record.name, record.getMessage(),
            event=getattr(record, "event", "diagnostic"),
            invocationId=getattr(record, "invocationId", None),
            data=getattr(record, "data", {}),
            required=required,
        )


class _RunAdapter(std_logging.LoggerAdapter):
    def process(self, msg, kwargs):
        kwargs["extra"] = {**self.extra, **kwargs.get("extra", {})}
        return msg, kwargs


class RunLog:
    """A single-use run scope. Use ``with RunLog.open(config, operation)``.

    ``publish`` records live state; ``finish`` requests an outcome. The terminal
    record is published on scope exit, after the caller's nested resources have
    closed. Exiting without finish records incomplete, never assumed success.
    """

    def __init__(self, config: Config, operation: str, *, checkpointKey: str | None = None) -> None:
        if not isinstance(operation, str) or not operation:
            raise ValueError("operation must be a nonempty string")
        if checkpointKey is not None and (not isinstance(checkpointKey, str) or not checkpointKey):
            raise ValueError("checkpointKey must be a nonempty string or null")
        self._directory = config.configDirectory
        self._logs = config.getPath("logs")
        self.state_file = config.getPath("state")
        if self._logs is None or self.state_file is None:
            raise ValueError("paths.logs and paths.state must be configured")
        self._lock_file = self.state_file.with_name(f".{self.state_file.name}.lock")
        if config.configFile in (self.state_file, self._lock_file) or self._logs == self.state_file:
            raise ValueError("Run record paths must not replace configuration or each other")
        self.run_id = uuid4().hex
        self.log_file: Path | None = None
        self._operation = operation
        self._level = std_logging.getLevelName(config.getLoggingSettings()["level"])
        self._lock = RLock()
        self._lock_fd = None
        self._stream = None
        self._state: dict = {}
        self._checkpoint: dict | None = None
        self._checkpoint_key = checkpointKey
        self._previous: dict | None = None
        self._seq = 0
        self._used = False
        self._closed = False
        self._faulted = False
        self._outcome = None
        self._reason = None
        self._pid = None
        self._started = None
        self._handler = _RunHandler(self)

    @classmethod
    def open(cls, config: Config, operation: str, *, checkpointKey: str | None = None) -> "RunLog":
        """Construct a scope; acquire resources only when entering it."""
        return cls(config, operation, checkpointKey=checkpointKey)

    @classmethod
    def readSnapshot(cls, path: str | Path) -> dict | None:
        """Read one published state snapshot without creating or locking anything.

        The observation envelope, ``schemaVersion`` and ``checkpointDigest`` are
        validated. A missing file returns None; damaged or unsupported files
        raise ``RunCheckpointConflict``. Controller restore is not performed.
        """
        return cls._readSnapshot(Path(path), requireVersion=True)

    @classmethod
    @contextmanager
    def maintenance(cls, config: Config):
        """Hold the real run-state lock without creating run records or state.

        Management operations that must not race an active workflow use this
        scope. It may create the state lock file and its parent directory as
        locking infrastructure, but it creates no runId, log or state.json and
        publishes nothing. It acquires the same ``.<state>.lock`` as
        ``RunLog.open`` and rejects a retained checkpoint, including a damaged
        or unreadable state file. Leaving the scope only releases the lock.
        """
        with cls._stateLock(config) as stateFile:
            previous = cls._readSnapshot(stateFile, requireVersion=False)
            if isinstance(previous, dict) and previous.get("checkpoint") is not None:
                raise RunCheckpointConflict(
                    "An unfinished workflow checkpoint is present; "
                    "finish or recover it before maintenance"
                )
            yield

    @classmethod
    @contextmanager
    def _stateLock(cls, config: Config):
        """Acquire the nonblocking run-state lock for internal operations."""
        if not isinstance(config, Config):
            raise TypeError("maintenance requires a Config instance")
        logs = config.getPath("logs")
        stateFile = config.getPath("state")
        if logs is None or stateFile is None:
            raise ValueError("paths.logs and paths.state must be configured")
        lockFile = stateFile.with_name(f".{stateFile.name}.lock")
        if config.configFile in (stateFile, lockFile) or logs == stateFile:
            raise ValueError("Run record paths must not replace configuration or each other")
        stateFile.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(lockFile, flags, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RunAlreadyActive("This configuration already has an active run") from None
            yield stateFile
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    @classmethod
    def _validateRepairState(cls, config: Config, snapshot: dict) -> None:
        """Validate a retained update checkpoint without changing its sources."""
        from .workflows.controller import WorkflowController, WorkflowError

        checkpoint = snapshot.get("checkpoint")
        root = config.getPath("library")
        request = checkpoint.get("request") if isinstance(checkpoint, dict) else None
        if (root is None or not isinstance(checkpoint, dict)
                or not isinstance(request, dict)
                or snapshot.get("operation") not in ("add", "merge")
                or snapshot.get("operation") != request.get("operation")
                or snapshot.get("status") not in ("initializing", "running", "finalizing", *_TERMINAL)
                or not isinstance(snapshot.get("runId"), str) or not snapshot["runId"]
                or type(snapshot.get("pid")) is not int or snapshot["pid"] <= 0):
            raise RunCheckpointConflict("Existing run state identity is invalid")
        try:
            WorkflowController.validateCheckpointStructure(checkpoint, root.expanduser().resolve())
        except (WorkflowError, ValueError, TypeError, OSError) as error:
            raise RunCheckpointConflict("Existing workflow checkpoint is invalid") from error

    @property
    def state(self) -> dict:
        """Return the last successfully published snapshot as a value copy."""
        with self._lock:
            return deepcopy(self._state)

    @property
    def previousCheckpoint(self) -> dict | None:
        """The inherited checkpoint read under the run lock, if any."""
        with self._lock:
            return deepcopy(self._checkpoint if self._previous is not None else None)

    @property
    def checkpoint(self) -> dict | None:
        with self._lock:
            return deepcopy(self._checkpoint)

    @property
    def checkpointKey(self) -> str | None:
        return self._checkpoint_key

    def setCheckpoint(self, checkpoint: dict | None, *, trigger: str = "checkpoint_updated") -> None:
        """Persist business checkpoint data; it is never copied into log data."""
        if checkpoint is not None and not isinstance(checkpoint, dict):
            raise ValueError("checkpoint must be a JSON object or null")
        with self._lock:
            self._ensureOpen()
            status = self._state.get("status")
            if status in _TERMINAL:
                raise ValueError("Cannot change a checkpoint after the run is terminal")
            self._checkpoint = deepcopy(checkpoint)
            self._publish(
                status, activity=self._state.get("activity"),
                action=self._state.get("action"), current=self._state.get("current"),
                progress=self._state.get("progress"), checkpoint=checkpoint,
                trigger=trigger, transition=False,
            )

    def logger(self, owner: str, *, invocationId: str | None = None) -> std_logging.LoggerAdapter:
        """Return a run-bound standard logger, safe to pass to another thread.

        It does not install handlers on global/root loggers. Use ``extra`` for
        event and JSON data; callers select metadata, not payloads or secrets.
        """
        if not isinstance(owner, str) or not owner:
            raise ValueError("owner must be a nonempty string")
        if invocationId is not None and not isinstance(invocationId, str):
            raise ValueError("invocationId must be a string or null")
        logger = std_logging.Logger(owner, std_logging.DEBUG)
        logger.propagate = False
        logger.addHandler(self._handler)
        return _RunAdapter(logger, {"invocationId": invocationId})

    def __enter__(self) -> "RunLog":
        with self._lock:
            if self._used:
                raise ValueError("A RunLog scope cannot be reused")
            self._used = True
            self._pid = os.getpid()
            self._started = monotonic()
            try:
                self.state_file.parent.mkdir(parents=True, exist_ok=True)
                self._lock_fd = os.open(self._lock_file, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600)
                try:
                    fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise RunAlreadyActive("This configuration already has an active run") from None
                self._readPreviousState()
                previousCheckpoint = (
                    self._previous.get("checkpoint")
                    if isinstance(self._previous, dict) else None
                )
                if previousCheckpoint is not None:
                    if not isinstance(previousCheckpoint, dict):
                        raise RunCheckpointConflict("Existing run checkpoint is invalid")
                    if self._checkpoint_key is None or previousCheckpoint.get("key") != self._checkpoint_key:
                        raise RunCheckpointConflict(
                            "An unfinished workflow checkpoint belongs to a different request"
                        )
                    self._checkpoint = deepcopy(previousCheckpoint)
                self._logs.mkdir(parents=True, exist_ok=True)
                stamp = _now()
                while True:
                    self.log_file = self._logs / f"{stamp.strftime('%Y%m%dT%H%M%S.%fZ')}.log"
                    try:
                        fd = os.open(self.log_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
                        break
                    except FileExistsError:
                        stamp += timedelta(microseconds=1)
                try:
                    os.fchmod(fd, 0o600)
                    self._stream = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
                except BaseException:
                    os.close(fd)
                    raise
                self._recordPreviousState()
                self._publish("initializing", trigger="run_started")
                return self
            except BaseException:
                try:
                    self._release()
                except OSError:
                    pass
                raise

    def publish(
        self, status: str, *, activity: str | None = None, action: str | None = None,
        current: dict | None = None, progress: dict | None = None,
        reason: dict | None = None, checkpoint=_UNSET, trigger: str,
    ) -> None:
        """Publish complete live state, replacing the previous work item.

        No business activity graph is encoded here. The caller confirms its
        transition guard and supplies a stable, non-sensitive trigger.
        """
        if status in _TERMINAL:
            raise ValueError("Use finish() to request a terminal outcome")
        with self._lock:
            self._publish(status, activity=activity, action=action, current=current,
                          progress=progress, reason=reason, checkpoint=checkpoint,
                          trigger=trigger)

    def finish(self, outcome: str, *, reason: dict | None = None) -> None:
        """Enter finalizing and request the outcome to commit on scope exit."""
        if outcome not in _TERMINAL:
            raise ValueError("Unknown run outcome")
        self._validateReason(reason)
        with self._lock:
            self._ensureOpen()
            if self._outcome is not None:
                raise ValueError("An outcome has already been requested")
            if self._state["status"] != "finalizing":
                self._carry("finalizing", reason=reason, trigger="finish_requested")
            self._outcome, self._reason = outcome, deepcopy(reason)

    def __exit__(self, errorType, error, traceback) -> bool:
        with self._lock:
            try:
                if self._faulted:
                    if error is None:
                        raise RunLogError("Run records are no longer writable")
                else:
                    outcome = self._outcome or "incomplete"
                    reason = self._reason or {"code": "finish_not_requested"}
                    if error is not None:
                        outcome = "cancelled" if isinstance(error, KeyboardInterrupt) else "failed"
                        reason = {"code": type(error).__name__}
                    elif self._outcome is not None:
                        reason = self._reason
                    if self._state["status"] != "finalizing":
                        self._carry("finalizing", reason=reason, trigger="scope_exiting")
                    self._carry(outcome, reason=reason, trigger="scope_closed")
                self._closeStream()
                if not self._faulted and not self._keepState(outcome):
                    self._removeState()
            except (OSError, ValueError):
                if error is None:
                    raise
                # Preserve the original business exception; persistence failures
                # have already emitted a minimal stderr diagnostic.
            finally:
                try:
                    self._release()
                except OSError:
                    if error is None:
                        raise
        return False

    def _ensureOpen(self) -> None:
        if self._stream is None or self._closed or self._pid != os.getpid():
            raise ValueError("RunLog is not active in this process")
        if self._faulted:
            raise RunLogError("Run records are no longer writable")

    @staticmethod
    def _validateReason(reason) -> None:
        if reason is not None and (
            not isinstance(reason, dict) or not set(reason) <= {"code", "message"}
            or "code" not in reason or any(not isinstance(value, str) for value in reason.values())
        ):
            raise ValueError("reason must contain a string code and optional message")

    def _publish(self, status, *, activity=None, action=None, current=None, progress=None,
                 reason=None, checkpoint=_UNSET, trigger, transition=True):
        self._ensureOpen()
        previous = self._state.get("status")
        if transition and status not in _TRANSITIONS.get(previous, set()):
            raise ValueError(f"Invalid run transition: {previous} -> {status}")
        if not transition and status in _TERMINAL:
            raise ValueError("Cannot rewrite a terminal run snapshot")
        if checkpoint is not _UNSET:
            self._checkpoint = deepcopy(checkpoint)
        if any(value is not None and not isinstance(value, str) for value in (activity, action)):
            raise ValueError("activity and action must be strings or null")
        if not isinstance(trigger, str) or not trigger:
            raise ValueError("trigger must be a nonempty string")
        self._validateReason(reason)
        if current is not None:
            if not isinstance(current, dict) or any(not isinstance(key, str) for key in current):
                raise ValueError("current must be a JSON object with string keys")
            invocationId = current.get("invocationId")
            if invocationId is not None and not isinstance(invocationId, str):
                raise ValueError("current.invocationId must be a string or null")
        if progress is not None and (
            not isinstance(progress, dict) or any(
                not isinstance(key, str) or type(value) is not int or value < 0
                for key, value in progress.items()
            )
        ):
            raise ValueError("progress must contain nonnegative integer counters")
        now = _timestamp()
        logFile = self.log_file
        if logFile.is_relative_to(self._directory):
            logFile = logFile.relative_to(self._directory)
        snapshot = {
            "schemaVersion": 1, "runId": self.run_id, "pid": self._pid,
            "operation": self._operation, "status": status, "activity": activity, "action": action,
            "startedAt": self._state.get("startedAt", now), "updatedAt": now,
            "logFile": str(logFile), "revision": self._state.get("revision", 0) + 1,
            "lastEventSeq": None, "current": deepcopy(current),
            "progress": deepcopy(progress) if progress is not None else {}, "reason": deepcopy(reason),
        }
        snapshot["checkpoint"] = deepcopy(self._checkpoint)
        snapshot["checkpointDigest"] = _checkpointDigest(self._checkpoint)
        _json(snapshot)  # Validate before writing either file.
        event = "run_started" if previous is None else "run_finished" if status in _TERMINAL else "state_changed"
        level = std_logging.ERROR if status == "failed" else std_logging.WARNING if status == "incomplete" else std_logging.INFO
        data = {
            "from": {key: self._state.get(key) for key in ("status", "activity", "action")},
            "to": {key: snapshot[key] for key in ("status", "activity", "action")},
            "trigger": trigger, "revision": snapshot["revision"],
            "current": snapshot["current"], "progress": snapshot["progress"],
            "reason": snapshot["reason"],
        }
        if status in _TERMINAL:
            data["durationSeconds"] = monotonic() - self._started
        snapshot["lastEventSeq"] = self._record(
            level, "openlibr.logging", "Run state published", event=event,
            invocationId=(current or {}).get("invocationId"), data=data, required=True,
        )
        self._writeState(snapshot)
        self._state = snapshot

    def _carry(self, status, *, reason, trigger):
        self._publish(status, **{key: self._state[key] for key in ("activity", "action", "current", "progress")},
                      reason=reason, trigger=trigger)

    def _record(self, level, owner, message, *, event, invocationId=None, data=None, required=False):
        with self._lock:
            self._ensureOpen()
            seq = self._seq + 1
            line = _json({
                "timestamp": _timestamp(), "level": std_logging.getLevelName(level), "owner": owner,
                "message": message, "event": event, "runId": self.run_id,
                "invocationId": invocationId, "seq": seq, "data": data if data is not None else {},
            })
            try:
                self._stream.write(line + "\n")
                self._stream.flush()
                if required:
                    os.fsync(self._stream.fileno())
            except OSError as error:
                self._storageError(error)
            self._seq = seq
            return seq

    def _writeState(self, snapshot):
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.state_file.parent,
                                    prefix=f".{self.state_file.name}.", delete=False) as stream:
                temporary = Path(stream.name)
                os.fchmod(stream.fileno(), 0o600)
                stream.write(_json(snapshot) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.state_file)
        except OSError as error:
            self._storageError(error)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _readPreviousState(self) -> None:
        self._previous = self._readSnapshot(self.state_file, requireVersion=False)

    @staticmethod
    def _readSnapshot(path: Path, *, requireVersion: bool) -> dict | None:
        def rejectConstant(value: str):
            raise ValueError(f"Non-JSON numeric constant: {value}")

        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        except OSError as error:
            raise RunCheckpointConflict(
                "Existing run state is unreadable; refusing to overwrite it"
            ) from error
        if not stat.S_ISREG(info.st_mode):
            label = "symlink" if stat.S_ISLNK(info.st_mode) else "non-regular file"
            raise RunCheckpointConflict(
                f"Existing run state is a {label}, not a regular file; "
                "refusing to overwrite it"
            )
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError) as error:
            raise RunCheckpointConflict(
                "Existing run state is unreadable; refusing to overwrite it"
            ) from error
        try:
            previous = json.loads(text, parse_constant=rejectConstant)
        except ValueError as error:
            raise RunCheckpointConflict(
                "Existing run state is damaged; refusing to overwrite it"
            ) from error
        if not isinstance(previous, dict):
            raise RunCheckpointConflict(
                "Existing run state is not an object; refusing to overwrite it"
            )
        version = previous.get("schemaVersion", _UNSET)
        if version is _UNSET:
            if requireVersion:
                raise RunCheckpointConflict(
                    "Existing run state has no schemaVersion; refusing to overwrite it"
                )
        elif type(version) is not int or version != 1:
            raise RunCheckpointConflict(
                "Existing run state version is unsupported; refusing to overwrite it"
            )
        checkpoint = previous.get("checkpoint")
        if checkpoint is not None:
            if not isinstance(checkpoint, dict):
                raise RunCheckpointConflict(
                    "Existing run checkpoint is invalid; refusing to overwrite it"
                )
            if previous.get("checkpointDigest") != _checkpointDigest(checkpoint):
                raise RunCheckpointConflict(
                    "Existing run checkpoint digest is invalid; refusing to overwrite it"
                )
        return previous

    def _recordPreviousState(self):
        previous = self._previous or {}
        data = {key: value for key in ("runId", "status", "activity", "logFile")
                if isinstance(value := previous.get(key), str)}
        data["hasCheckpoint"] = isinstance(previous.get("checkpoint"), dict)
        self._record(std_logging.WARNING, "openlibr.logging", "Previous run state found",
                     event="previous_state_found", required=True, data=data)

    def _keepState(self, outcome: str) -> bool:
        if self._checkpoint is None:
            return False
        if outcome != "succeeded":
            return True
        commit = self._checkpoint.get("commit")
        return not (isinstance(commit, dict) and commit.get("committed") is True)

    def _removeState(self):
        try:
            current = json.loads(self.state_file.read_text(encoding="utf-8"))
            if not isinstance(current, dict) or current.get("runId") != self.run_id:
                raise OSError("Run state ownership changed")
            self.state_file.unlink()
        except OSError as error:
            self._storageError(error)
        except (ValueError, UnicodeError) as error:
            self._storageError(error)

    def _closeStream(self):
        if self._stream is not None:
            stream, self._stream = self._stream, None
            try:
                stream.close()
            except OSError as error:
                self._storageError(error)

    def _release(self):
        try:
            self._closeStream()
        finally:
            self._closed = True
            if self._lock_fd is not None:
                fd, self._lock_fd = self._lock_fd, None
                os.close(fd)

    def _storageError(self, error):
        self._faulted = True
        print("openlibr: unable to persist run records", file=sys.stderr)
        raise RunLogError("Unable to persist run records") from error
