"""Launch one Agent per business activity and stop when state completion disagrees."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import re
from threading import Event
from time import monotonic
from uuid import uuid4

from openlibr.agent import Agent, AgentResult, EnvironmentUnavailable
from ..logging import RunLog
from ..prompts import PromptError, composeStartup, sourcePath
from .channel import WorkflowChannel
from .client import ClientResources
from .controller import WorkflowController, WorkflowError


@dataclass(frozen=True)
class WorkflowResult:
    """The final business outcome of one add/ask workflow run."""

    status: str
    activity: str | None
    action: str | None
    answer: dict | None = None
    counts: dict = field(default_factory=dict)
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.status not in {"succeeded", "failed", "cancelled", "incomplete"}:
            raise ValueError(f"Unknown workflow result status: {self.status}")
        for label, value in (
            ("activity", self.activity), ("action", self.action),
            ("reason", self.reason),
        ):
            if value is not None and not isinstance(value, str):
                raise TypeError(f"Workflow result {label} must be text or None")
        if self.answer is not None and not isinstance(self.answer, dict):
            raise TypeError("Workflow result answer must be an object or None")
        if not isinstance(self.counts, Mapping):
            raise TypeError("Workflow result counts must be a mapping")
        object.__setattr__(self, "counts", dict(self.counts))

    @staticmethod
    def failureReason(result: AgentResult) -> str:
        """Return one safe reason from the public AgentResult facts."""
        if result.status == "cancelled" or result.errorKind == "cancelled":
            return "Agent 调用已取消"
        if result.status == "unsupported" or result.errorKind == "unsupported":
            return WorkflowResult._unsupported(result.error)
        reason = WorkflowResult._safeReason(result.error)
        if reason is not None:
            return reason
        return (
            f"Agent 调用失败（{result.errorKind or result.status}）；"
            "没有可公开的具体原因，请检查配置和资源"
        )

    @staticmethod
    def constructionReason(error: BaseException) -> str:
        """Explain a construction failure with the same safe recognizer."""
        if isinstance(error, FileNotFoundError) and str(error).startswith(
            "Agent configuration not found: "
        ):
            return "Agent 初始化失败：Agent configuration not found；请检查 Agent 配置"
        reason = WorkflowResult._safeReason(str(error))
        return "Agent 初始化失败：" + (
            reason if reason is not None
            else "没有可公开的具体原因；请检查安装、模型配置和模型服务连接"
        )

    @staticmethod
    def _safeReason(error: str | None) -> str | None:
        if not isinstance(error, str):
            return None
        text = WorkflowResult._unwrapped(error)
        for prefix in (
            "Model HTTP request failed: ", "Model listing request failed: ",
        ):
            if text.startswith(prefix):
                text = text[len(prefix):].strip()
                break
        match = re.fullmatch(
            r"HTTP request failed with status ([1-5][0-9]{2})", text,
        )
        if match is not None:
            status = int(match.group(1))
            hints = {
                401: "认证失败；请检查 API key 和网关权限",
                403: "访问被拒绝；请检查网关权限",
                404: "接口不存在；请检查网关地址",
                429: "请求过多；请稍后重试",
            }
            hint = hints.get(status) or (
                "服务端错误；请检查模型服务状态"
                if 500 <= status <= 599 else "请检查网关和模型服务"
            )
            return f"模型服务返回 HTTP {status}（{hint}）"
        if re.fullmatch(r"OpenCode version probe timed out after [0-9.]+ seconds", text):
            return "OpenCode 版本检查超时；请检查本机 opencode 命令能否正常启动"
        if text == "OpenCode model listing timed out after 10 seconds":
            return "OpenCode 模型列表查询超时；请检查产品配置和网关连接"
        if text == "HTTP request timed out" or re.fullmatch(
            r"Model (?:HTTP|listing) request timed out after [0-9.]+ seconds", text,
        ):
            return "模型服务请求超时；请检查网关响应时间和超时配置"
        if re.fullmatch(
            r"Network request failed: [A-Za-z_][A-Za-z0-9_]*", text,
        ):
            return "无法连接模型服务；请检查网关地址、网络和代理"
        match = re.fullmatch(
            r"(?:Model (?:HTTP|listing) worker|OpenCode (?:version probe|model listing)|Process) "
            r"exited with code (-?[0-9]{1,3})", text,
        )
        if match is not None:
            return (
                f"子进程退出（代码 {match.group(1)}）；"
                "请检查模型服务或产品 CLI"
            )
        protocol = {
            "Model response is not a JSON object": "模型响应不是 JSON 对象；请检查网关协议",
            "Model response has no completion choice": "模型响应缺少 completion choice；请检查网关协议",
            "Model response choice is not an object": "模型响应的 choice 不是对象；请检查网关协议",
            "Model response had an invalid finish reason": "模型响应的结束标记无效；请检查网关协议",
            "Model response has no assistant message": "模型响应缺少 assistant 消息；请检查网关协议",
            "Model response message is not an assistant role": "模型响应不是 assistant 角色；请检查网关协议",
            "Model response content must be text or null": "模型响应内容不是文本；请检查网关协议",
            "Model response finished for tool calls without requests": "模型响应结束于工具调用但没有请求；请检查网关协议",
            "Model response has no final text": "模型响应没有合规回答；请检查网关协议",
        }
        if text in protocol:
            return protocol[text]
        if text == "Model response was incomplete: length":
            return "模型响应因长度限制未完整结束；请检查模型输出限制"
        if text == "Model response was incomplete: content_filter":
            return "模型响应因内容过滤未完整结束；请检查模型服务策略"
        if text in {
            "Model tool calls must be an array",
            "Model tool call is not an object",
            "Model tool call ids must be unique nonempty strings",
            "Model tool call type must be function",
            "Model tool call has no function object",
            "Model tool call has no function name",
            "Model tool call arguments must be JSON text",
        }:
            return "模型响应的工具调用格式无效；请检查网关协议"
        return None

    @staticmethod
    def _unsupported(error: str | None) -> str:
        features = frozenset({
            "alwaysOn", "sessionResume", "nativeTools", "cancellation",
            "streaming", "scopedEnvironment", "loopback",
        })
        text = WorkflowResult._unwrapped(error) if isinstance(error, str) else ""
        prefix = "Unsupported features: "
        names = sorted(
            features.intersection(text.removeprefix(prefix).split(", "))
        ) if text.startswith(prefix) else []
        if names:
            return (
                "Agent 不支持所需能力：" + "、".join(names)
                + "；请检查产品能力和请求参数"
            )
        return "Agent 不支持所需能力；请检查产品能力和请求参数"

    @staticmethod
    def _unwrapped(error: str) -> str:
        text = error.strip()
        for prefix in (
            "RuntimeError: ", "ValueError: ", "OSError: ", "NativeProtocolError: ",
        ):
            if text.startswith(prefix):
                return text[len(prefix):].strip()
        return text


class WorkflowRunner:
    def __init__(
        self,
        controller: WorkflowController,
        *,
        taskDirectory: Path | None = None,
        materialsFile: Path | None = None,
        materialPaths: tuple[Path, ...] = (),
        workspace: Path | None = None,
        pythonPath: Path | None = None,
    ) -> None:
        self.controller = controller
        self.task_directory = taskDirectory
        self.materials_file = materialsFile
        self.material_paths = tuple(materialPaths)
        self.workspace = workspace
        self.python_path = pythonPath

    def run(
        self, agentFactory: Callable[[], Agent], run: RunLog | None = None,
    ) -> WorkflowResult:
        if self.task_directory is not None:
            self.task_directory.mkdir(parents=True, exist_ok=True)
        observer = _RunObserver(run, self.controller) if run is not None else None
        state: str | None = None
        agent: Agent | None = None
        try:
            while not self.controller.finished:
                currentState = self.controller.activity
                if currentState != state:
                    # A new business activity gets its own Agent. An action is
                    # only an in-state phase: it must not restart the model or
                    # context.
                    self._close(agent)
                    state = currentState
                    agent = None
                if self.controller.stateComplete:
                    if not self.controller.stateEndConfirmed:
                        # A previous Agent may have completed the state and
                        # then failed or crashed. Re-open only this state's
                        # finish path; do not advance or redo any consumed
                        # task.
                        if agent is None:
                            agent, failure = self._createAgent(agentFactory, run)
                            if failure is not None:
                                return failure
                        result, fatal = self._invoke(
                            agent, observer, run, finishOnly=True,
                        )
                        if fatal is not None:
                            return self._fatal(fatal)
                        if result.status != "succeeded":
                            return self._failure(result)
                        self.controller.confirmStateEnd()
                        self._recordStateCompleted(run)
                    if not self.controller.advanceState():
                        break
                    if observer is not None:
                        observer.stateAdvanced()
                    continue
                task = self.controller.task()
                if task is None:
                    return self._incomplete("当前状态没有可提交任务")
                if agent is None:
                    agent, failure = self._createAgent(agentFactory, run)
                    if failure is not None:
                        return failure
                result, fatal = self._invoke(
                    agent, observer, run, finishOnly=False,
                )
                if fatal is not None:
                    return self._fatal(fatal)
                if result.status != "succeeded":
                    return self._failure(result)
                if self.controller.stateComplete:
                    self.controller.confirmStateEnd()
                    self._recordStateCompleted(run)
                elif not self.controller.finished:
                    return self._incomplete("Agent 正常结束，但当前状态没有完成记录")
            return WorkflowResult(
                "succeeded", self.controller.activity, self.controller.action,
                self.controller.answer, self.controller.counts(), None,
            )
        finally:
            self._close(agent)

    def _createAgent(
        self, agentFactory, run: RunLog | None = None,
    ) -> tuple[Agent | None, WorkflowResult | None]:
        try:
            return agentFactory(), None
        except EnvironmentUnavailable:
            # A missing isolation facility is a known environment condition,
            # not a model or provider failure.
            failure = WorkflowResult(
                "failed", self.controller.activity, self.controller.action,
                self.controller.answer, self.controller.counts(),
                self._stageReason(
                    "Agent 初始化失败: 执行环境不可用（EnvironmentUnavailable）；"
                    "请检查沙箱隔离设施"
                ),
            )
            self._publishConstructionFailure(run, failure, "EnvironmentUnavailable")
            return None, failure
        except (RuntimeError, ValueError, OSError, ImportError) as error:
            failure = WorkflowResult(
                "failed", self.controller.activity, self.controller.action,
                self.controller.answer, self.controller.counts(),
                self._stageReason(WorkflowResult.constructionReason(error)),
            )
            self._publishConstructionFailure(run, failure, type(error).__name__)
            return None, failure

    @staticmethod
    def _publishConstructionFailure(
        run: RunLog | None, failure: WorkflowResult, code: str,
    ) -> None:
        if run is None:
            return
        run.publish(
            "running", activity=failure.activity, action=failure.action,
            reason={"code": code}, trigger="agent_construction_failed",
        )

    @staticmethod
    def _close(agent: Agent | None) -> None:
        if agent is None:
            return
        close = getattr(agent, "close", None)
        if callable(close):
            close()

    def _invoke(self, agent, observer, run, *, finishOnly: bool):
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
                self._validate(finishOnly=finishOnly)
                context = agent.newContext()
                context.setEnvironment(environment)
                context.setCancellation(cancellation)
                context.setRequiredCapabilities(("loopback",))
                context.setAlwaysOn(
                    [
                        sourcePath("system.md"),
                        sourcePath("auxiliary/tools.md"),
                    ],
                    mode="replace",
                )
                try:
                    message = composeStartup(
                        self._startupData(finishOnly=finishOnly),
                        finishOnly=finishOnly,
                    )
                except PromptError as error:
                    raise WorkflowError(
                        f"Prompt composition failed: {error}"
                    ) from error
                result = agent.run(context, message)
            finally:
                if taskFile is not None:
                    taskFile.unlink(missing_ok=True)
            fatal = channel.fatalReason
            if observer is not None and fatal is None:
                # A faulted run log or controller must not mask the original
                # channel failure after the Agent has already stopped.
                observer.publish(
                    "agent_state_finished", runtimeStatus=result.status,
                    complete=result.complete,
                )
        return result, fatal

    def _recordStateCompleted(self, run: RunLog | None) -> None:
        if run is None:
            return
        run.logger(__name__).info(
            "本状态工作已完成",
            extra={"event": "workflow_state_completed", "data": {
                "activity": self.controller.activity,
                "action": self.controller.action,
            }, "required": True},
        )

    def _pythonPath(self) -> str:
        if self.python_path is not None:
            return str(self.python_path)
        return ClientResources().pythonPath()

    def _taskFile(self, invocationId: str) -> Path | None:
        if self.task_directory is None:
            return None
        path = self.task_directory / f"{invocationId}.task"
        path.unlink(missing_ok=True)
        return path

    def _validate(self, *, finishOnly: bool) -> None:
        activity = self.controller.activity
        action = self.controller.action
        derivedVisible = self.controller.derivedVisible
        self.controller.validateStagePermissions(
            activity, action, derivedVisible,
        )
        task = self.controller.task()
        if finishOnly:
            if task is not None:
                raise WorkflowError("Finish-only invocation still has a task")
        elif task is None:
            raise WorkflowError("No current task")
        if task is not None:
            self.controller.validateTaskPrompt(task)

    def _startupData(self, *, finishOnly: bool) -> dict:
        data: dict = {
            "activity": self.controller.activity,
            "action": self.controller.action,
            "readAccess": "allowed" if self.controller.derivedVisible else "denied",
            "finishOnly": finishOnly,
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
        if self.materials_file is not None and self.materials_file.exists():
            data["materialsFile"] = str(self.materials_file)
        if self.workspace is not None:
            data["workspace"] = str(self.workspace)
        if self.material_paths:
            data["materialPaths"] = [
                self._materialData(path) for path in self.material_paths
            ]
        return data

    def _materialData(self, path: Path) -> dict:
        if path.is_file():
            return {"path": str(path), "kind": "file", "entries": [], "unreadable": False}
        try:
            entries = sorted(path.iterdir(), key=lambda entry: entry.name)
        except OSError:
            return {"path": str(path), "kind": "directory", "entries": [], "unreadable": True}
        return {
            "path": str(path), "kind": "directory",
            "entries": [
                {"name": entry.name, "suffix": "/" if entry.is_dir() else ""}
                for entry in entries[:50]
            ],
            "more": max(0, len(entries) - 50),
            "unreadable": False,
        }

    def _fatal(self, reason: str) -> WorkflowResult:
        return WorkflowResult(
            "failed", self.controller.activity, self.controller.action,
            self.controller.answer, self.controller.counts(),
            self._stageReason(f"工作流通道失败：{reason}"),
        )

    def _failure(self, result: AgentResult) -> WorkflowResult:
        if result.status == "cancelled" or result.errorKind == "cancelled":
            return WorkflowResult(
                "cancelled", self.controller.activity, self.controller.action,
                self.controller.answer, self.controller.counts(),
                self._stageReason("Agent 调用已取消"),
            )
        return WorkflowResult(
            "failed", self.controller.activity, self.controller.action,
            self.controller.answer, self.controller.counts(),
            self._stageReason(WorkflowResult.failureReason(result)),
        )

    def _stageReason(self, explanation: str) -> str:
        activity = self.controller.activity
        action = self.controller.action
        if activity and action:
            return f"活动 {activity}（阶段 {action}）：{explanation}"
        if action:
            return f"阶段 {action}：{explanation}"
        return explanation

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
                self._observer.consumed(task, result)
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
        self._invocation_id: str | None = None
        self._activity: str | None = None
        self._action: str | None = None
        self._item: str | None = None
        self._state_entered_at: str | None = None
        self._action_started_at: str | None = None
        self._item_started_at: str | None = None
        self._state_started: float | None = None
        self._action_started: float | None = None
        self._item_started: float | None = None
        self._last_task_id: str | None = None

    def begin(self, invocationId: str) -> None:
        self._invocation_id = invocationId
        self._refreshClocks(monotonic())

    def stateAdvanced(self) -> None:
        # No Agent invocation has started for the next state yet. Keep the
        # transition record idle instead of attaching it to the previous call.
        self._invocation_id = None
        self.publish("state_advanced")

    def consumed(self, task, result) -> None:
        if task.taskId == self._last_task_id:
            return
        self._last_task_id = task.taskId
        self.publish(
            "task_consumed", lastTaskId=task.taskId, lastItemId=task.itemId,
            itemConsumed=self.controller.task() is None,
        )
        self.run.logger(__name__, invocationId=self._invocation_id).info(
            result.text,
            extra={"event": "workflow_work_completed", "data": {
                "activity": task.activity,
                "action": task.action,
                "itemId": task.itemId,
            }, "required": True},
        )

    def publish(
        self, trigger: str, *, runtimeStatus: str = "running",
        complete: bool | None = None,
        lastTaskId: str | None = None, lastItemId: str | None = None,
        itemConsumed: bool = False,
    ) -> None:
        observedAt = monotonic()
        self._refreshClocks(observedAt)
        current = {
            "invocationId": self._invocation_id,
            "itemId": self._item,
            "stateEnteredAt": self._state_entered_at,
            "actionStartedAt": self._action_started_at,
            "itemStartedAt": self._item_started_at,
            "elapsed": {
                "state": self._elapsed(self._state_started, observedAt),
                "action": self._elapsed(self._action_started, observedAt),
                "item": self._elapsed(self._item_started, observedAt),
            },
            "processingStage": trigger,
            "runtimeStatus": runtimeStatus,
            "itemConsumed": itemConsumed,
        }
        if lastTaskId is not None:
            current["lastTaskId"] = lastTaskId
        if lastItemId is not None:
            current["lastItemId"] = lastItemId
        if complete is not None:
            current["complete"] = complete
        self.run.publish(
            "running", activity=self.controller.activity,
            action=self.controller.action, current=current,
            progress=self.controller.counts(), trigger=trigger,
        )

    @staticmethod
    def _elapsed(started: float | None, observedAt: float) -> float:
        return 0.0 if started is None else max(0.0, observedAt - started)

    @staticmethod
    def _timestamp() -> str:
        return (
            datetime.now(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )

    def _refreshClocks(self, observedAt: float) -> None:
        now = self._timestamp()
        activity = self.controller.activity
        action = self.controller.action
        task = self.controller.task()
        item = task.itemId if task is not None else None
        if self._state_started is None or activity != self._activity:
            self._activity, self._state_entered_at = activity, now
            self._state_started = observedAt
        if self._action_started is None or action != self._action:
            self._action, self._action_started_at = action, now
            self._action_started = observedAt
        if self._item_started is None or item != self._item:
            self._item, self._item_started_at = item, now
            self._item_started = observedAt
