"""Read-only configuration, state snapshots and run log observation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading

from openlibr.config import Config
from openlibr.logging import RunCheckpointConflict, RunLog


TERMINAL_STATUSES = {"succeeded", "incomplete", "failed", "cancelled"}
WORK_COMPLETED_EVENT = "workflow_work_completed"
STATE_COMPLETED_EVENT = "workflow_state_completed"
CLOSING_TRIGGERS = {
    "preparing_commit": "准备提交知识库",
    "committing_knowledge": "提交知识库",
    "confirming_commit": "确认提交",
}
CLOSING_FAILURES = {
    "preparing_commit": "准备提交失败",
    "committing_knowledge": "提交知识库失败",
    "confirming_commit": "确认版本失败",
}
CHAT_TRIGGERS = {
    "request_received": "开始装配会话上下文",
    "invocation_prepared": "开始执行会话",
    "invocation_finished": "已收到执行结果",
}
TERMINAL_MESSAGES = {
    "succeeded": "更新完成",
    "failed": "运行失败",
    "cancelled": "已取消",
    "incomplete": "未完成",
}
FALLBACK_TASK_MESSAGE = "已处理一项工作"
UNKNOWN_TERMINAL_MESSAGE = "运行结束"
STAGES = (
    {
        "id": "initialize_experience",
        "label": "初始化经验",
        "description": "整理输入事实，再判定暂定标签。",
        "actions": ["prepare_input", "tag_fact"],
    },
    {
        "id": "question_experiences",
        "label": "经验质疑",
        "description": "判断当前事实，提交后由 CLI 返回下一经验。",
        "actions": ["judge_current"],
    },
    {
        "id": "reorganize_prior",
        "label": "先验知识重组",
        "description": "先重组标签，应用后开放派生，再维护内容。",
        "actions": ["reorganize_tags", "edit_derived"],
    },
    {
        "id": "retag_experiences",
        "label": "经验再标签化",
        "description": "先判定派生标签，再判定事实新标签。",
        "actions": ["tag_derived", "tag_facts"],
    },
    {
        "id": "edit_facts",
        "label": "事实描述维护",
        "description": "维护事实共有可编辑描述。",
        "actions": ["edit_description"],
    },
)
STAGE_INDEX = {stage["id"]: index for index, stage in enumerate(STAGES)}


def utcNow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def defaultConfigPath() -> Path:
    return (Path.home() / ".config" / "openlibr" / "config.json").expanduser().resolve()


def _statFingerprint(path: Path) -> tuple:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return ("missing",)
    except OSError as error:
        return ("error", type(error).__name__)
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _rejectConstant(value: str):
    raise ValueError(f"non-JSON numeric constant: {value}")


def _statIdentity(info: os.stat_result) -> tuple:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _followIdentity(path: Path) -> tuple:
    try:
        return _statIdentity(path.stat())
    except FileNotFoundError:
        return ("missing",)
    except OSError as error:
        return ("error", type(error).__name__)


def _configFingerprint(path: Path) -> tuple:
    fingerprint = _statFingerprint(path)
    if fingerprint == ("missing",) or fingerprint[:1] == ("error",):
        return fingerprint
    return fingerprint + (_followIdentity(path),)


def _sanitizeConfigError(error: BaseException) -> str:
    text = " ".join(str(error).split())
    text = re.sub(r"'[^']*'|\"[^\"]*\"", "'?'", text)
    return text[:200]


def _readStableConfig(location: Path) -> tuple[bytes | None, tuple, str | None]:
    fingerprint = _configFingerprint(location)
    for _attempt in range(3):
        beforePath = _configFingerprint(location)
        if beforePath == ("missing",):
            return None, beforePath, None
        if beforePath[:1] == ("error",):
            return None, beforePath, "the configuration could not be inspected"
        try:
            pathInfo = location.stat()
        except FileNotFoundError:
            fingerprint = _configFingerprint(location)
            continue
        except OSError:
            return None, beforePath, "the configuration could not be inspected"
        if not stat.S_ISREG(pathInfo.st_mode):
            return None, beforePath, "the configuration is not a regular file"
        followBefore = _statIdentity(pathInfo)
        try:
            fd = os.open(
                location,
                os.O_RDONLY | os.O_CLOEXEC | getattr(os, "O_NONBLOCK", 0),
            )
        except FileNotFoundError:
            fingerprint = _configFingerprint(location)
            continue
        except OSError as error:
            return None, beforePath, f"the configuration could not be read: {type(error).__name__}"
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode):
                return None, beforePath, "the configuration is not a regular file"
            chunks = []
            while True:
                chunk = os.read(fd, 1024 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
            after = os.fstat(fd)
        except OSError as error:
            return None, beforePath, f"the configuration could not be read: {type(error).__name__}"
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        afterPath = _configFingerprint(location)
        followAfter = _followIdentity(location)
        if (
            beforePath == afterPath
            and _statIdentity(before) == _statIdentity(after) == followBefore
            and followBefore == followAfter
        ):
            return b"".join(chunks), afterPath, None
        fingerprint = afterPath
    return None, fingerprint, "the configuration changed while being read; retry"


@dataclass
class ConfigBinding:
    """One existing OpenLibr configuration, read without creating anything."""

    path: Path
    config: Config | None
    error: str | None
    fingerprint: tuple
    sourceRevision: str | None = None

    @property
    def available(self) -> bool:
        return self.config is not None

    @property
    def missing(self) -> bool:
        return self.fingerprint == ("missing",)

    @property
    def statePath(self) -> Path | None:
        return None if self.config is None else self.config.getPath("state")

    @property
    def libraryPath(self) -> Path | None:
        return None if self.config is None else self.config.getPath("library")

    @property
    def logsPath(self) -> Path | None:
        return None if self.config is None else self.config.getPath("logs")

    @property
    def resolvedLibraryPath(self) -> Path | None:
        """Return the library identity used for checkpoints, not for display."""
        path = self.libraryPath
        return None if path is None else Path(path).expanduser().resolve()

    def source(self) -> dict[str, str | None]:
        return {
            "config": str(self.path),
            "state": None if self.statePath is None else str(self.statePath),
            "library": None if self.libraryPath is None else str(self.libraryPath),
            "logs": None if self.logsPath is None else str(self.logsPath),
        }

    def resolveLogFile(self, value: object) -> Path | None:
        if self.config is None or not isinstance(value, str) or not value:
            return None
        return Path(value)


def loadConfig(
    path: str | Path | None, previous: ConfigBinding | None = None, *,
    implementations: Mapping[str, type] | None = None,
) -> ConfigBinding:
    location = defaultConfigPath() if path is None else Path(path).expanduser().resolve()
    fingerprint = _configFingerprint(location)
    if previous is not None and previous.path == location and previous.fingerprint == fingerprint:
        return previous
    if fingerprint == ("missing",):
        return ConfigBinding(location, None, None, fingerprint)
    data, fingerprint, problem = _readStableConfig(location)
    if problem is not None:
        return ConfigBinding(
            location, None,
            f"Invalid OpenLibr configuration {location}: {problem}",
            fingerprint,
        )
    if data is None:
        return ConfigBinding(location, None, None, fingerprint)
    revision = hashlib.sha256(data).hexdigest()
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        return ConfigBinding(
            location, None,
            f"Invalid OpenLibr configuration {location}: it is not valid UTF-8",
            fingerprint, revision,
        )
    try:
        values = json.loads(text, parse_constant=_rejectConstant)
    except json.JSONDecodeError as error:
        return ConfigBinding(
            location, None,
            f"Invalid OpenLibr configuration {location}: JSON syntax error at "
            f"line {error.lineno} column {error.colno}",
            fingerprint, revision,
        )
    except (ValueError, TypeError) as error:
        return ConfigBinding(
            location, None,
            f"Invalid OpenLibr configuration {location}: {_sanitizeConfigError(error)}",
            fingerprint, revision,
        )
    try:
        config = Config(
            location, values, implementations=implementations,
        )
    except (ValueError, TypeError, KeyError) as error:
        return ConfigBinding(
            location, None,
            f"Invalid OpenLibr configuration {location}: {_sanitizeConfigError(error)}",
            fingerprint, revision,
        )
    return ConfigBinding(location, config, None, fingerprint, revision)


@dataclass
class StateObservation:
    path: Path | None
    exists: bool
    snapshot: dict | None
    error: str | None
    fingerprint: tuple

    @property
    def valid(self) -> bool:
        return self.snapshot is not None

    @property
    def runId(self) -> str | None:
        if not self.snapshot:
            return None
        value = self.snapshot.get("runId")
        return value if isinstance(value, str) else None


class _LogIndex:
    """Incrementally owned view of one append-only run log."""

    def __init__(self, path: Path, *, issues: list[str] | None = None) -> None:
        if not isinstance(path, Path):
            raise TypeError("A run log index requires a Path")
        self.path = path
        self.identity: tuple | None = None
        self.fingerprint: tuple | None = None
        self.prefix = b""
        self.offset = 0
        self.events: list[dict] = []
        self._run_id: str | None = None
        self.issues = list(issues or ())

    @property
    def runId(self) -> str | None:
        return self._run_id

    @runId.setter
    def runId(self, value: str | None) -> None:
        if value is not None and (not isinstance(value, str) or not value):
            raise ValueError("Run index runId must be a nonempty string or None")
        self._run_id = value

    def reset(self, identity: tuple, prefix: bytes) -> None:
        self.identity = identity
        self.prefix = prefix
        self.offset = 0
        self.events = []
        self._run_id = None
        self.issues = []

    def appendEvent(self, record: dict) -> None:
        if not isinstance(record, dict):
            raise TypeError("Run log records must be objects")
        self.events.append(record)
        runId = record.get("runId")
        if self._run_id is None and isinstance(runId, str) and runId:
            self._run_id = runId

    def addIssue(self, message: str) -> None:
        if not isinstance(message, str) or not message:
            raise ValueError("Run log issues must be nonempty text")
        self.issues.append(message)

    def advance(self, chunk: bytes) -> None:
        self.offset += len(chunk)

    def mark(self, fingerprint: tuple) -> None:
        self.fingerprint = fingerprint


def _projectCurrent(value: object) -> dict | None:
    if not isinstance(value, dict):
        return None
    keys = (
        "itemId", "invocationId", "processingStage", "runtimeStatus",
        "stateEnteredAt", "actionStartedAt", "itemStartedAt", "elapsed",
        "complete", "itemConsumed", "submitted",
    )
    return {key: value.get(key) for key in keys}


def _projectRun(
    *, runId: str | None, operation: str | None, status: str | None,
    activity: str | None, action: str | None, startedAt: str | None,
    updatedAt: str | None, endedAt: str | None, reason: object,
    current: object, progress: object, checkpointPresent: bool, historical: bool,
) -> dict:
    return {
        "runId": runId,
        "operation": operation,
        "status": status,
        "activity": activity,
        "action": action,
        "startedAt": startedAt,
        "updatedAt": updatedAt,
        "endedAt": endedAt,
        "reason": reason if isinstance(reason, dict) else None,
        "current": _projectCurrent(current),
        "progress": progress if isinstance(progress, dict) else {},
        "checkpointPresent": checkpointPresent,
        "historical": historical,
    }


class RunReader:
    """Read RunLog state and append-only logs without taking the run lock."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._logs: dict[Path, _LogIndex] = {}

    def readState(self, binding: ConfigBinding, previous: StateObservation | None = None) -> StateObservation:
        path = binding.statePath
        if path is None:
            return StateObservation(None, False, None, None, ("none",))
        fingerprint = _statFingerprint(path)
        if previous is not None and previous.path == path and previous.fingerprint == fingerprint:
            return previous
        if fingerprint == ("missing",):
            return StateObservation(path, False, None, None, fingerprint)
        try:
            snapshot = RunLog.readSnapshot(path)
            error = None
        except (RunCheckpointConflict, OSError) as failure:
            snapshot = None
            error = str(failure)
        return StateObservation(path, True, snapshot, error, fingerprint)

    def stateFingerprint(self, binding: ConfigBinding) -> tuple:
        path = binding.statePath
        return ("none",) if path is None else _statFingerprint(path)

    def _refresh(self, path: Path) -> _LogIndex:
        try:
            info = path.lstat()
        except FileNotFoundError:
            index = _LogIndex(path)
            return index
        if not stat.S_ISREG(info.st_mode):
            index = _LogIndex(path, issues=[f"Run log is not a regular file: {path}"])
            return index
        fingerprint = (
            info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
        )
        identity = (info.st_dev, info.st_ino)
        index = self._logs.get(path)
        if index is None:
            index = _LogIndex(path)
            self._logs[path] = index
        reset = (
            index.identity != identity
            or index.fingerprint is None
            or info.st_size < index.offset
        )
        try:
            with path.open("rb") as stream:
                head = stream.read(64)
                if not reset and index.prefix and head[:len(index.prefix)] != index.prefix:
                    reset = True
                if not reset and index.fingerprint == fingerprint:
                    return index
                if reset:
                    index.reset(identity, head)
                stream.seek(index.offset)
                data = stream.read()
        except OSError as error:
            index.addIssue(f"Run log is unreadable: {path}: {type(error).__name__}")
            return index
        complete = data.rfind(b"\n")
        if complete < 0:
            index.mark(fingerprint)
            return index
        chunk = data[: complete + 1]
        for raw in chunk.splitlines():
            if not raw.strip():
                continue
            try:
                record = json.loads(raw.decode("utf-8"))
            except (UnicodeError, ValueError):
                index.addIssue(f"Run log has an invalid JSON line at byte offset {index.offset}")
                continue
            if not isinstance(record, dict):
                index.addIssue(f"Run log line is not an object at byte offset {index.offset}")
                continue
            index.appendEvent(record)
        index.advance(chunk)
        index.mark(fingerprint)
        return index

    def logIndex(self, path: Path) -> _LogIndex:
        with self._lock:
            return self._refresh(path)

    def _logFiles(self, binding: ConfigBinding) -> list[Path]:
        directory = binding.logsPath
        if directory is None:
            return []
        try:
            entries = [entry for entry in os.scandir(directory) if entry.name.endswith(".log")]
        except OSError:
            return []
        paths = []
        for entry in entries:
            try:
                if entry.is_file(follow_symlinks=False):
                    paths.append(Path(entry.path))
            except OSError:
                continue
        paths.sort(key=lambda item: item.name, reverse=True)
        return paths

    def _logForRun(self, binding: ConfigBinding, runId: str, state: StateObservation | None = None) -> _LogIndex | None:
        if state is not None and state.snapshot is not None and state.runId == runId:
            path = binding.resolveLogFile(state.snapshot.get("logFile"))
            if path is not None and path.exists():
                return self.logIndex(path)
        for path in self._logFiles(binding):
            index = self.logIndex(path)
            if index.runId == runId:
                return index
        return None

    def _latestIndex(self, binding: ConfigBinding, state: StateObservation) -> _LogIndex | None:
        if state.snapshot is not None:
            path = binding.resolveLogFile(state.snapshot.get("logFile"))
            if path is not None and path.exists():
                return self.logIndex(path)
        for path in self._logFiles(binding):
            return self.logIndex(path)
        return None

    @staticmethod
    def _runFromState(snapshot: dict) -> dict:
        status = snapshot.get("status") if isinstance(snapshot.get("status"), str) else None
        updatedAt = snapshot.get("updatedAt") if isinstance(snapshot.get("updatedAt"), str) else None
        checkpoint = snapshot.get("checkpoint")
        return _projectRun(
            runId=snapshot.get("runId") if isinstance(snapshot.get("runId"), str) else None,
            operation=snapshot.get("operation") if isinstance(snapshot.get("operation"), str) else None,
            status=status,
            activity=snapshot.get("activity") if isinstance(snapshot.get("activity"), str) else None,
            action=snapshot.get("action") if isinstance(snapshot.get("action"), str) else None,
            startedAt=snapshot.get("startedAt") if isinstance(snapshot.get("startedAt"), str) else None,
            updatedAt=updatedAt,
            endedAt=updatedAt if status in TERMINAL_STATUSES else None,
            reason=snapshot.get("reason"),
            current=snapshot.get("current"),
            progress=snapshot.get("progress"),
            checkpointPresent=isinstance(checkpoint, dict),
            historical=False,
        )

    @staticmethod
    def _runFromIndex(index: _LogIndex) -> dict | None:
        if not index.events:
            return None
        firstTimestamp = None
        status = None
        activity = None
        action = None
        updatedAt = None
        endedAt = None
        reason = None
        current = None
        progress = None
        for record in index.events:
            timestamp = record.get("timestamp")
            if firstTimestamp is None and isinstance(timestamp, str):
                firstTimestamp = timestamp
            data = record.get("data")
            if not isinstance(data, dict):
                continue
            target = data.get("to")
            if isinstance(target, dict):
                targetStatus = target.get("status")
                if isinstance(targetStatus, str):
                    status = targetStatus
                    updatedAt = timestamp if isinstance(timestamp, str) else updatedAt
                    endedAt = updatedAt if targetStatus in TERMINAL_STATUSES else None
                targetActivity = target.get("activity")
                if isinstance(targetActivity, str):
                    activity = targetActivity
                targetAction = target.get("action")
                if isinstance(targetAction, str):
                    action = targetAction
            if "reason" in data:
                reason = data.get("reason")
            if isinstance(data.get("current"), dict):
                current = data.get("current")
            if isinstance(data.get("progress"), dict):
                progress = data.get("progress")
        return _projectRun(
            runId=index.runId,
            operation=None,
            status=status,
            activity=activity,
            action=action,
            startedAt=firstTimestamp,
            updatedAt=updatedAt,
            endedAt=endedAt,
            reason=reason,
            current=current,
            progress=progress,
            checkpointPresent=False,
            historical=True,
        )

    def _stopTerminalTimestamp(self, events: list[dict]) -> str | None:
        result = None
        for record in events:
            data = record.get("data")
            target = data.get("to") if isinstance(data, dict) else None
            if isinstance(target, dict) and target.get("status") in TERMINAL_STATUSES:
                if isinstance(record.get("timestamp"), str):
                    result = record["timestamp"]
        return result

    def _stageViews(
        self, events: list[dict], run: dict, livenessStatus: str | None,
    ) -> list[dict]:
        operation = run.get("operation")
        if operation in {"ask", "chat"}:
            return []
        entries: list[tuple[str | None, str, str | None]] = []
        advanced: dict[str, str | None] = {}
        finished: dict[str, str | None] = {}
        for record in events:
            data = record.get("data")
            if not isinstance(data, dict):
                continue
            timestamp = record.get("timestamp") if isinstance(record.get("timestamp"), str) else None
            target = data.get("to")
            target = target if isinstance(target, dict) else {}
            source = data.get("from")
            source = source if isinstance(source, dict) else {}
            toActivity = target.get("activity") if isinstance(target.get("activity"), str) else None
            fromActivity = source.get("activity") if isinstance(source.get("activity"), str) else None
            if toActivity in STAGE_INDEX:
                action = target.get("action") if isinstance(target.get("action"), str) else None
                entries.append((timestamp, toActivity, action))
            trigger = data.get("trigger")
            if (
                trigger == "state_advanced"
                and fromActivity in STAGE_INDEX
                and toActivity in STAGE_INDEX
                and STAGE_INDEX[toActivity] > STAGE_INDEX[fromActivity]
            ):
                advanced.setdefault(fromActivity, timestamp)
            if trigger == "agent_state_finished":
                current = data.get("current")
                if (
                    isinstance(current, dict)
                    and current.get("complete") is True
                    and current.get("runtimeStatus") == "succeeded"
                ):
                    activity = (
                        toActivity if toActivity in STAGE_INDEX
                        else fromActivity if fromActivity in STAGE_INDEX
                        else None
                    )
                    if activity is not None:
                        finished.setdefault(activity, timestamp)
        if (
            not entries
            and not advanced
            and not finished
            and run.get("activity") not in STAGE_INDEX
        ):
            return []
        currentActivity = run.get("activity")
        if currentActivity not in STAGE_INDEX:
            currentActivity = entries[-1][1] if entries else None
        currentIndex = STAGE_INDEX.get(currentActivity) if currentActivity in STAGE_INDEX else None
        status = run.get("status")
        terminal = status in TERMINAL_STATUSES
        terminalTimestamp = self._stopTerminalTimestamp(events) or run.get("endedAt")
        views = []
        for index, definition in enumerate(STAGES):
            activity = definition["id"]
            seen = [entry for entry in entries if entry[1] == activity]
            enteredAt = seen[0][0] if seen else None
            completed = activity in advanced or activity in finished
            if completed:
                stageStatus = "completed"
            elif index == currentIndex:
                stageStatus = "stopped" if terminal or livenessStatus == "stopped" else "active"
            elif seen:
                stageStatus = "stopped" if terminal or livenessStatus == "stopped" else "pending"
            else:
                stageStatus = "pending"
            endedAt = None
            if stageStatus == "completed":
                endedAt = advanced.get(activity) or finished.get(activity)
                if endedAt is None and terminal:
                    endedAt = terminalTimestamp
            elif stageStatus == "stopped":
                endedAt = terminalTimestamp or run.get("updatedAt")
            views.append({
                "id": activity,
                "label": definition["label"],
                "description": definition["description"],
                "actions": list(definition["actions"]),
                "status": stageStatus,
                "enteredAt": enteredAt,
                "endedAt": endedAt,
            })
        return views

    @staticmethod
    def _projectEvent(record: dict) -> dict | None:
        event = record.get("event")
        if not isinstance(event, str):
            return None
        data = record.get("data")
        data = data if isinstance(data, dict) else {}
        target = data.get("to")
        target = target if isinstance(target, dict) else {}
        activity = data.get("activity")
        if not isinstance(activity, str):
            activity = target.get("activity") if isinstance(target.get("activity"), str) else None
        action = data.get("action")
        if not isinstance(action, str):
            action = target.get("action") if isinstance(target.get("action"), str) else None
        current = data.get("current")
        itemId = data.get("itemId") if isinstance(data.get("itemId"), str) else None
        if itemId is None and isinstance(current, dict):
            itemId = current.get("itemId") if isinstance(current.get("itemId"), str) else None
            if itemId is None and isinstance(current.get("lastItemId"), str):
                itemId = current.get("lastItemId")
        trigger = data.get("trigger") if isinstance(data.get("trigger"), str) else None
        if trigger == "task_consumed":
            source = data.get("from")
            source = source if isinstance(source, dict) else {}
            if isinstance(source.get("activity"), str):
                activity = source["activity"]
            if isinstance(source.get("action"), str):
                action = source["action"]
            if isinstance(current, dict) and "lastItemId" in current:
                lastItemId = current.get("lastItemId")
                itemId = lastItemId if isinstance(lastItemId, str) else None
            elif isinstance(current, dict) and "lastTaskId" in current:
                itemId = None
        return {
            "timestamp": record.get("timestamp") if isinstance(record.get("timestamp"), str) else None,
            "event": event,
            "trigger": trigger,
            "activity": activity,
            "action": action,
            "itemId": itemId,
            "invocationId": record.get("invocationId") if isinstance(record.get("invocationId"), str) else None,
            "level": record.get("level") if isinstance(record.get("level"), str) else "INFO",
            "message": record.get("message") if isinstance(record.get("message"), str) else "",
        }

    @staticmethod
    def _workKey(event: dict) -> tuple:
        return (
            event.get("invocationId"),
            event.get("activity"),
            event.get("action"),
            event.get("itemId"),
        )

    @staticmethod
    def _runFinishedMessage(record: dict) -> str:
        data = record.get("data")
        data = data if isinstance(data, dict) else {}
        target = data.get("to")
        target = target if isinstance(target, dict) else {}
        current = data.get("current")
        current = current if isinstance(current, dict) else {}
        status = target.get("status")
        activity = target.get("activity")
        if status == "succeeded":
            if activity == "chat":
                return "会话已完成"
            if activity == "answer_question":
                return "回答已完成"
            return "更新完成"
        if status == "failed":
            phase = current.get("processingStage")
            if phase in CLOSING_FAILURES:
                return CLOSING_FAILURES[phase]
            return "运行失败"
        return TERMINAL_MESSAGES.get(status, UNKNOWN_TERMINAL_MESSAGE)

    def _projectWorkEvent(
        self, record: dict, event: dict, summaries: dict[tuple, int],
    ) -> dict | None:
        """Project one log record to a business-facing work record, or None.

        Technical checkpoints, Agent invocation bookkeeping and state changes
        without a business trigger are excluded. Older logs that only contain
        ``task_consumed`` keep a limited generic entry unless the same task has
        a real business summary.
        """
        name = event.get("event")
        trigger = event.get("trigger")
        if name == WORK_COMPLETED_EVENT:
            key = self._workKey(event)
            summaries[key] = summaries.get(key, 0) + 1
            return event
        if name == STATE_COMPLETED_EVENT:
            summary = dict(event)
            summary["message"] = "本状态工作已完成"
            return summary
        if name == "run_finished":
            summary = dict(event)
            summary["message"] = self._runFinishedMessage(record)
            return summary
        if name == "state_changed" and event.get("activity") == "chat" and trigger in CHAT_TRIGGERS:
            summary = dict(event)
            summary["message"] = CHAT_TRIGGERS[trigger]
            return summary
        if name == "state_changed" and trigger in CLOSING_TRIGGERS:
            summary = dict(event)
            summary["message"] = CLOSING_TRIGGERS[trigger]
            return summary
        if name == "state_changed" and trigger == "task_consumed":
            key = self._workKey(event)
            remaining = summaries.get(key, 0)
            if remaining:
                summaries[key] = remaining - 1
                return None
            summary = dict(event)
            summary["message"] = FALLBACK_TASK_MESSAGE
            return summary
        return None

    def events(
        self, index: _LogIndex | None, limit: int = 100, *, workOnly: bool = False,
    ) -> list[dict]:
        if index is None:
            return []
        projected = []
        summaries: dict[tuple, int] = {}
        for record in reversed(index.events):
            event = self._projectEvent(record)
            if event is None:
                continue
            if workOnly:
                event = self._projectWorkEvent(record, event, summaries)
                if event is None:
                    continue
            projected.append(event)
            if len(projected) >= limit:
                break
        return projected

    def latestRun(self, binding: ConfigBinding, state: StateObservation) -> dict | None:
        if state.snapshot is not None:
            return self._runFromState(state.snapshot)
        index = self._latestIndex(binding, state)
        if index is None:
            return None
        return self._runFromIndex(index)

    def listRuns(self, binding: ConfigBinding, state: StateObservation) -> list[dict]:
        runs: dict[str, dict] = {}
        stateRun = self._runFromState(state.snapshot) if state.snapshot is not None else None
        if stateRun is not None and stateRun.get("runId"):
            runs[stateRun["runId"]] = stateRun
        for path in self._logFiles(binding):
            index = self.logIndex(path)
            run = self._runFromIndex(index)
            if run is None or not run.get("runId"):
                continue
            runId = run["runId"]
            if runId in runs:
                if stateRun is not None and runId == stateRun.get("runId"):
                    runs[runId]["historical"] = False
                continue
            runs[runId] = run
        return sorted(
            runs.values(),
            key=lambda item: (item.get("startedAt") or "", item.get("runId") or ""),
            reverse=True,
        )

    def findRun(
        self, binding: ConfigBinding, runId: str, state: StateObservation,
    ) -> tuple[dict | None, _LogIndex | None]:
        if state.snapshot is not None and state.runId == runId:
            return self._runFromState(state.snapshot), self._logForRun(binding, runId, state)
        index = self._logForRun(binding, runId, state)
        if index is None:
            return None, None
        return self._runFromIndex(index), index

    def stages(self, events: list[dict], run: dict, livenessStatus: str | None) -> list[dict]:
        return self._stageViews(events, run, livenessStatus)

    @staticmethod
    def issues(index: _LogIndex | None) -> list[str]:
        return [] if index is None else list(index.issues)
