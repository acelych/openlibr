"""Per-run JSON logs and an atomic, temporary state snapshot.

The caller owns business transitions and resources. This module records them;
it does not infer completion from model output or replay knowledge operations.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import fcntl
import json
import logging as std_logging
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from threading import RLock
from time import monotonic
from uuid import uuid4

from .config import Config


_TERMINAL = {"succeeded", "incomplete", "failed", "cancelled"}
_TRANSITIONS = {
    None: {"initializing"},
    "initializing": {"running", "finalizing"},
    "running": {"running", "finalizing"},
    "finalizing": _TERMINAL,
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _timestamp() -> str:
    return _now().isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class RunLogError(OSError):
    """Run records could not be persisted; further work must stop."""


class RunAlreadyActive(RunLogError):
    """Another process owns the configured state path."""


class _RunHandler(std_logging.Handler):
    def __init__(self, run: "RunLog") -> None:
        super().__init__()
        self.run = run

    def emit(self, record: std_logging.LogRecord) -> None:
        if record.levelno < self.run._level:
            return
        # Exception bodies, traceback locals and native stderr are not dumped.
        self.run._record(
            record.levelno, record.name, record.getMessage(),
            event=getattr(record, "event", "diagnostic"),
            invocationId=getattr(record, "invocationId", None),
            data=getattr(record, "data", {}),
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

    def __init__(self, config: Config, operation: str) -> None:
        if not isinstance(operation, str) or not operation:
            raise ValueError("operation must be a nonempty string")
        self._directory = config.configDirectory
        self._logs = config.getPath("logs")
        self.stateFile = config.getPath("state")
        if self._logs is None or self.stateFile is None:
            raise ValueError("paths.logs and paths.state must be configured")
        self._lockFile = self.stateFile.with_name(f".{self.stateFile.name}.lock")
        if config.configFile in (self.stateFile, self._lockFile) or self._logs == self.stateFile:
            raise ValueError("Run record paths must not replace configuration or each other")
        self.runId = uuid4().hex
        self.logFile: Path | None = None
        self._operation = operation
        self._level = std_logging.getLevelName(config.getLoggingSettings()["level"])
        self._lock = RLock()
        self._lockFd = None
        self._stream = None
        self._state: dict = {}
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
    def open(cls, config: Config, operation: str) -> "RunLog":
        """Construct a scope; acquire resources only when entering it."""
        return cls(config, operation)

    @property
    def state(self) -> dict:
        """Return the last successfully published snapshot as a value copy."""
        with self._lock:
            return deepcopy(self._state)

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
                self.stateFile.parent.mkdir(parents=True, exist_ok=True)
                self._lockFd = os.open(self._lockFile, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600)
                try:
                    fcntl.flock(self._lockFd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise RunAlreadyActive("This configuration already has an active run") from None
                self._logs.mkdir(parents=True, exist_ok=True)
                stamp = _now()
                while True:
                    self.logFile = self._logs / f"{stamp.strftime('%Y%m%dT%H%M%S.%fZ')}.log"
                    try:
                        fd = os.open(self.logFile, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
                        break
                    except FileExistsError:
                        stamp += timedelta(microseconds=1)
                try:
                    os.fchmod(fd, 0o600)
                    self._stream = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
                except BaseException:
                    os.close(fd)
                    raise
                self._record_previous_state()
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
        reason: dict | None = None, trigger: str,
    ) -> None:
        """Publish complete live state, replacing the previous work item.

        No business activity graph is encoded here. The caller confirms its
        transition guard and supplies a stable, non-sensitive trigger.
        """
        if status in _TERMINAL:
            raise ValueError("Use finish() to request a terminal outcome")
        with self._lock:
            self._publish(status, activity=activity, action=action, current=current,
                          progress=progress, reason=reason, trigger=trigger)

    def finish(self, outcome: str, *, reason: dict | None = None) -> None:
        """Enter finalizing and request the outcome to commit on scope exit."""
        if outcome not in _TERMINAL:
            raise ValueError("Unknown run outcome")
        self._validate_reason(reason)
        with self._lock:
            self._ensure_open()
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
                self._close_stream()
                if not self._faulted:
                    self._remove_state()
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

    def _ensure_open(self) -> None:
        if self._stream is None or self._closed or self._pid != os.getpid():
            raise ValueError("RunLog is not active in this process")
        if self._faulted:
            raise RunLogError("Run records are no longer writable")

    @staticmethod
    def _validate_reason(reason) -> None:
        if reason is not None and (
            not isinstance(reason, dict) or not set(reason) <= {"code", "message"}
            or "code" not in reason or any(not isinstance(value, str) for value in reason.values())
        ):
            raise ValueError("reason must contain a string code and optional message")

    def _publish(self, status, *, activity=None, action=None, current=None, progress=None, reason=None, trigger):
        self._ensure_open()
        previous = self._state.get("status")
        if status not in _TRANSITIONS.get(previous, set()):
            raise ValueError(f"Invalid run transition: {previous} -> {status}")
        if any(value is not None and not isinstance(value, str) for value in (activity, action)):
            raise ValueError("activity and action must be strings or null")
        if not isinstance(trigger, str) or not trigger:
            raise ValueError("trigger must be a nonempty string")
        self._validate_reason(reason)
        if current is not None:
            if not isinstance(current, dict) or not set(current) <= {
                "factId", "invocationId", "runtimeStatus", "submitted", "complete",
            }:
                raise ValueError("current must contain work identifiers and execution flags only")
            for key, value in current.items():
                expected = bool if key in {"submitted", "complete"} else str
                if not isinstance(value, expected) and not (value is None and expected is str):
                    raise ValueError(f"Invalid current.{key}")
        if progress is not None and (
            not isinstance(progress, dict) or any(
                not isinstance(key, str) or type(value) is not int or value < 0
                for key, value in progress.items()
            )
        ):
            raise ValueError("progress must contain nonnegative integer counters")
        now = _timestamp()
        logFile = self.logFile
        if logFile.is_relative_to(self._directory):
            logFile = logFile.relative_to(self._directory)
        snapshot = {
            "schemaVersion": 1, "runId": self.runId, "pid": self._pid,
            "operation": self._operation, "status": status, "activity": activity, "action": action,
            "startedAt": self._state.get("startedAt", now), "updatedAt": now,
            "logFile": str(logFile), "revision": self._state.get("revision", 0) + 1,
            "lastEventSeq": None, "current": deepcopy(current),
            "progress": deepcopy(progress) if progress is not None else {}, "reason": deepcopy(reason),
        }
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
        self._write_state(snapshot)
        self._state = snapshot

    def _carry(self, status, *, reason, trigger):
        self._publish(status, **{key: self._state[key] for key in ("activity", "action", "current", "progress")},
                      reason=reason, trigger=trigger)

    def _record(self, level, owner, message, *, event, invocationId=None, data=None, required=False):
        with self._lock:
            self._ensure_open()
            seq = self._seq + 1
            line = _json({
                "timestamp": _timestamp(), "level": std_logging.getLevelName(level), "owner": owner,
                "message": message, "event": event, "runId": self.runId,
                "invocationId": invocationId, "seq": seq, "data": data if data is not None else {},
            })
            try:
                self._stream.write(line + "\n")
                self._stream.flush()
                if required:
                    os.fsync(self._stream.fileno())
            except OSError as error:
                self._storage_error(error)
            self._seq = seq
            return seq

    def _write_state(self, snapshot):
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.stateFile.parent,
                                    prefix=f".{self.stateFile.name}.", delete=False) as stream:
                temporary = Path(stream.name)
                os.fchmod(stream.fileno(), 0o600)
                stream.write(_json(snapshot) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.stateFile)
        except OSError as error:
            self._storage_error(error)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _record_previous_state(self):
        try:
            previous = json.loads(self.stateFile.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (ValueError, UnicodeError):
            previous = {}
        if not isinstance(previous, dict):
            previous = {}
        self._record(std_logging.WARNING, "openlibr.logging", "Previous run state found",
                     event="previous_state_found", required=True,
                     data={key: value for key in ("runId", "status", "activity", "logFile")
                           if isinstance(value := previous.get(key), str)})

    def _remove_state(self):
        try:
            current = json.loads(self.stateFile.read_text(encoding="utf-8"))
            if not isinstance(current, dict) or current.get("runId") != self.runId:
                raise OSError("Run state ownership changed")
            self.stateFile.unlink()
        except OSError as error:
            self._storage_error(error)
        except (ValueError, UnicodeError) as error:
            self._storage_error(error)

    def _close_stream(self):
        if self._stream is not None:
            stream, self._stream = self._stream, None
            try:
                stream.close()
            except OSError as error:
                self._storage_error(error)

    def _release(self):
        try:
            self._close_stream()
        finally:
            self._closed = True
            if self._lockFd is not None:
                fd, self._lockFd = self._lockFd, None
                os.close(fd)

    def _storage_error(self, error):
        self._faulted = True
        print("openlibr: unable to persist run records", file=sys.stderr)
        raise RunLogError("Unable to persist run records") from error
