"""Launch one Agent per business state and stop when state completion disagrees."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from time import monotonic
from uuid import uuid4

from ..agent.context import (
    AlwaysOnContext,
    ContextBlock,
    ContextManifest,
    ContextPlan,
    StartupMessage,
)
from ..agent.executor import AgentInvocation, AgentExecutor
from ..logging import RunLog
from ..prompts import (
    PromptError,
    alwaysOnSources,
    composeStartup,
    systemSource,
)
from .channel import WorkflowChannel
from .controller import WorkflowController, WorkflowError


@dataclass(frozen=True)
class WorkflowResult:
    status: str
    activity: str | None
    action: str | None
    answer: dict | None = None
    counts: dict = field(default_factory=dict)
    reason: str | None = None


class WorkflowRunner:
    def __init__(
        self,
        controller: WorkflowController,
        *,
        taskDirectory: Path | None = None,
        materialsFile: Path | None = None,
        materialDirectories: tuple[Path, ...] = (),
        workDirectory: Path | None = None,
        pythonPath: Path | None = None,
    ) -> None:
        self.controller = controller
        self.taskDirectory = taskDirectory
        self.materialsFile = materialsFile
        self.materialDirectories = tuple(materialDirectories)
        self.workDirectory = workDirectory
        self.pythonPath = pythonPath

    def run(self, executor: AgentExecutor, run: RunLog | None = None) -> WorkflowResult:
        if self.taskDirectory is not None:
            self.taskDirectory.mkdir(parents=True, exist_ok=True)
        observer = _RunObserver(run, self.controller) if run is not None else None
        while not self.controller.finished:
            if self.controller.stateComplete:
                if not self.controller.stateEndConfirmed:
                    # A previous Agent may have completed the state and then
                    # failed or crashed. Re-open only this state's finish path;
                    # do not advance or redo any consumed task.
                    result, fatal = self._invoke(
                        executor, observer, run, finishOnly=True,
                    )
                    if fatal is not None:
                        return self._fatal(fatal)
                    if result.status != "succeeded":
                        return self._failure(result.status)
                    self.controller.confirmStateEnd()
                if not self.controller.advanceState():
                    break
                if observer is not None:
                    observer.stateAdvanced()
                continue
            task = self.controller.task()
            if task is None:
                return self._incomplete("当前状态没有可提交任务")
            result, fatal = self._invoke(
                executor, observer, run, finishOnly=False,
            )
            if fatal is not None:
                return self._fatal(fatal)
            if result.status != "succeeded":
                return self._failure(result.status)
            if self.controller.stateComplete:
                self.controller.confirmStateEnd()
            elif not self.controller.finished:
                return self._incomplete("Agent 正常结束，但当前状态没有完成记录")
        return WorkflowResult(
            "succeeded", self.controller.activity, self.controller.action,
            self.controller.answer, self.controller.counts(), None,
        )

    def _invoke(self, executor, observer, run, *, finishOnly: bool):
        invocationId = f"invocation-{uuid4().hex}"
        taskFile = self._taskFile(invocationId)
        cancellation = Event()
        if observer is not None:
            observer.begin(invocationId)
        channelController = (
            _ObservedController(self.controller, observer, cancellation)
            if observer is not None else self.controller
        )
        with WorkflowChannel(
            invocationId, channelController, cancellation,
        ) as channel:
            environment = dict(channel.environment())
            environment["PYTHONPATH"] = self._pythonPath()
            if taskFile is not None:
                environment["OPENLIBR_TASK_FILE"] = str(taskFile)
            if observer is not None:
                observer.publish("agent_state_started")
                run.logger(__name__, invocationId=invocationId).info(
                    "Starting business state Agent",
                    extra={"event": "state_invocation_started", "data": {
                        "activity": self.controller.activity,
                        "action": self.controller.action,
                        "finishOnly": finishOnly,
                    }},
                )
            try:
                result = executor.run(AgentInvocation(
                    invocationId,
                    self._context(invocationId),
                    requireSubmission=False,
                    requiredCapabilities=frozenset({"loopback"}),
                    cancellation=cancellation,
                    environment=environment,
                ))
            finally:
                if taskFile is not None:
                    taskFile.unlink(missing_ok=True)
            fatal = channel.fatalReason
            if observer is not None and fatal is None:
                # A faulted run log or controller must not mask the original
                # channel failure after the Agent has already stopped.
                observer.publish(
                    "agent_state_finished", runtimeStatus=result.status,
                    submitted=result.submitted, complete=result.complete,
                )
        return result, fatal

    def _pythonPath(self) -> str:
        if self.pythonPath is not None:
            return str(self.pythonPath)
        return str(Path(__file__).resolve().parents[2])

    def _taskFile(self, invocationId: str) -> Path | None:
        if self.taskDirectory is None:
            return None
        path = self.taskDirectory / f"{invocationId}.task"
        path.unlink(missing_ok=True)
        return path

    def _context(self, invocationId: str) -> ContextPlan:
        activity = self.controller.activity
        action = self.controller.action
        derivedVisible = self.controller.derivedVisible
        task = self.controller.task()
        if task is None and not self.controller.stateComplete:
            raise WorkflowError("No current task")
        self.controller.validateStagePermissions(
            activity, action, derivedVisible,
        )
        try:
            sources = [(*systemSource(), "common system prompt")]
            for reference, revision, content in alwaysOnSources():
                sources.append((
                    reference, revision, content,
                    "state-stable auxiliary guidance",
                ))
            if task is not None:
                self.controller.validateTaskPrompt(task)
            finishOnly = task is None
            startup = composeStartup(
                self._startupData(finishOnly=finishOnly), finishOnly=finishOnly,
            )
        except PromptError as error:
            raise WorkflowError(f"Prompt composition failed: {error}") from error
        blocks = [
            ContextBlock(reference, revision, "text", "full", content)
            for reference, revision, content, _reason in sources
        ]
        manifest = ContextManifest(
            [
                {
                    "source": reference,
                    "revision": revision,
                    "kind": "text",
                    "range": "full",
                    "state": "loaded",
                }
                for reference, revision, _content, _reason in sources
            ],
            [
                {"source": reference, "decision": "include", "reason": reason}
                for reference, _revision, _content, reason in sources
            ],
            [],
        )
        return ContextPlan(
            invocationId, "ready", None,
            AlwaysOnContext(blocks), StartupMessage(startup), manifest,
        )

    def _startupData(self, *, finishOnly: bool) -> dict:
        data: dict = {
            "activity": self.controller.activity,
            "action": self.controller.action,
            "readAccess": "allowed" if self.controller.derivedVisible else "denied",
        }
        if finishOnly:
            return data
        request = getattr(self.controller, "request", None)
        if request is not None:
            if getattr(request, "text", None):
                data["text"] = str(request.text)
            if getattr(request, "question", None):
                data["question"] = str(request.question)
            if getattr(request, "mergeIds", ()):
                data["mergeIds"] = list(request.mergeIds)
        if self.materialsFile is not None and self.materialsFile.exists():
            data["materialsFile"] = str(self.materialsFile)
        if self.workDirectory is not None:
            data["workDirectory"] = str(self.workDirectory)
        if self.materialDirectories:
            data["materialDirectories"] = [
                _directoryData(directory) for directory in self.materialDirectories
            ]
        return data

    def _fatal(self, reason: str) -> WorkflowResult:
        return WorkflowResult(
            "failed", self.controller.activity, self.controller.action,
            self.controller.answer, self.controller.counts(),
            f"Agent 调用失败: {reason}",
        )

    def _failure(self, status: str) -> WorkflowResult:
        if status == "cancelled":
            return WorkflowResult(
                "cancelled", self.controller.activity, self.controller.action,
                self.controller.answer, self.controller.counts(), "Agent 调用已取消",
            )
        return WorkflowResult(
            "failed", self.controller.activity, self.controller.action,
            self.controller.answer, self.controller.counts(), f"Agent 调用失败: {status}",
        )

    def _incomplete(self, reason: str) -> WorkflowResult:
        return WorkflowResult(
            "incomplete", self.controller.activity, self.controller.action,
            self.controller.answer, self.controller.counts(), reason,
        )


class _ObservedController:
    """Forward to the real controller and report consumed tasks to RunLog."""

    def __init__(
        self, controller: WorkflowController, observer: "_RunObserver",
        cancellation: Event | None = None,
    ) -> None:
        self._controller = controller
        self._observer = observer
        self._cancellation = cancellation

    def submit(self, payload, taskId: str | None = None):
        task = self._controller.task()
        result = self._controller.submit(payload, taskId)
        if task is not None and taskId == task.taskId:
            try:
                self._observer.consumed(task)
            except BaseException:
                if self._cancellation is not None:
                    self._cancellation.set()
                raise
        return result

    def __getattr__(self, name: str):
        return getattr(self._controller, name)


class _RunObserver:
    """Publish live activity/action/item clocks without exposing payloads.

    Wall timestamps locate the starts; monotonic elapsed values measure the
    independent state, action and item durations.
    """

    def __init__(self, run: RunLog, controller: WorkflowController) -> None:
        self.run = run
        self.controller = controller
        self._invocationId: str | None = None
        self._activity: str | None = None
        self._action: str | None = None
        self._item: str | None = None
        self._stateEnteredAt: str | None = None
        self._actionStartedAt: str | None = None
        self._itemStartedAt: str | None = None
        self._stateStarted: float | None = None
        self._actionStarted: float | None = None
        self._itemStarted: float | None = None
        self._lastTaskId: str | None = None

    def begin(self, invocationId: str) -> None:
        self._invocationId = invocationId
        self._refreshClocks(monotonic())

    def stateAdvanced(self) -> None:
        # No Agent invocation has started for the next state yet. Keep the
        # transition record idle instead of attaching it to the previous call.
        self._invocationId = None
        self.publish("state_advanced")

    def consumed(self, task) -> None:
        if task.taskId == self._lastTaskId:
            return
        self._lastTaskId = task.taskId
        self.publish(
            "task_consumed", lastTaskId=task.taskId, lastItemId=task.itemId,
            itemConsumed=self.controller.task() is None,
        )

    def publish(
        self, trigger: str, *, runtimeStatus: str = "running",
        submitted: bool | None = None, complete: bool | None = None,
        lastTaskId: str | None = None, lastItemId: str | None = None,
        itemConsumed: bool = False,
    ) -> None:
        observedAt = monotonic()
        self._refreshClocks(observedAt)
        current = {
            "invocationId": self._invocationId,
            "itemId": self._item,
            "stateEnteredAt": self._stateEnteredAt,
            "actionStartedAt": self._actionStartedAt,
            "itemStartedAt": self._itemStartedAt,
            "elapsed": {
                "state": _elapsed(self._stateStarted, observedAt),
                "action": _elapsed(self._actionStarted, observedAt),
                "item": _elapsed(self._itemStarted, observedAt),
            },
            "processingStage": trigger,
            "runtimeStatus": runtimeStatus,
            "itemConsumed": itemConsumed,
        }
        if lastTaskId is not None:
            current["lastTaskId"] = lastTaskId
        if lastItemId is not None:
            current["lastItemId"] = lastItemId
        if submitted is not None:
            current["submitted"] = submitted
        if complete is not None:
            current["complete"] = complete
        self.run.publish(
            "running", activity=self.controller.activity,
            action=self.controller.action, current=current,
            progress=self.controller.counts(), trigger=trigger,
        )

    def _refreshClocks(self, observedAt: float) -> None:
        now = _now()
        activity = self.controller.activity
        action = self.controller.action
        task = self.controller.task()
        item = task.itemId if task is not None else None
        if self._stateStarted is None or activity != self._activity:
            self._activity, self._stateEnteredAt = activity, now
            self._stateStarted = observedAt
        if self._actionStarted is None or action != self._action:
            self._action, self._actionStartedAt = action, now
            self._actionStarted = observedAt
        if self._itemStarted is None or item != self._item:
            self._item, self._itemStartedAt = item, now
            self._itemStarted = observedAt


def _elapsed(started: float | None, observedAt: float) -> float:
    return 0.0 if started is None else max(0.0, observedAt - started)


def _directoryData(directory: Path) -> dict:
    try:
        entries = sorted(directory.iterdir(), key=lambda entry: entry.name)
    except OSError:
        return {"path": str(directory), "entries": [], "unreadable": True}
    return {
        "path": str(directory),
        "entries": [
            {"name": entry.name, "suffix": "/" if entry.is_dir() else ""}
            for entry in entries[:50]
        ],
        "more": max(0, len(entries) - 50),
        "unreadable": False,
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

