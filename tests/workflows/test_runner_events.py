"""Runner business-work events: receipt summaries, dedupe and state completion."""

from http.client import HTTPConnection
import json
import os
from pathlib import Path
from urllib.parse import urlparse

import pytest

from openlibr import Config
from openlibr.agent import AgentContext, AgentResult, EnvironmentUnavailable
from openlibr.cli.knowledge import taskGet, taskSet
from openlibr.logging import RunLog
from openlibr.storage.library import KnowledgeLibrary
from openlibr.workflows.controller import (
    SubmissionResult, WorkflowController, WorkflowError, WorkflowRequest,
    WorkflowTask,
)
from openlibr.workflows.runner import WorkflowRunner, _ObservedController, _RunObserver


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def runFromTemporaryDirectory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def configured(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"library": str(tmp_path / "library")}})
    config.save()
    return config


def records(config):
    log = next(config.getPath("logs").glob("*.log"))
    lines = log.read_text(encoding="utf-8").splitlines()
    return log, [json.loads(line) for line in lines]


def call(environment, path, body=None):
    url = urlparse(environment["OPENLIBR_SUBMISSION_URL"])
    connection = HTTPConnection(url.hostname, url.port, timeout=10)
    headers = {"Authorization": "Bearer " + environment["OPENLIBR_SUBMISSION_TOKEN"]}
    content = None
    if body is not None:
        content = json.dumps(body)
        headers["Content-Type"] = "application/json"
        headers["Content-Length"] = str(len(content.encode("utf-8")))
    connection.request(
        "POST" if body is not None else "GET", url.path + path,
        body=content, headers=headers,
    )
    response = connection.getresponse()
    value = json.loads(response.read())
    connection.close()
    assert response.status == 200, value
    return value


def addController(tmp_path):
    return WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw material")
    )


def askController(tmp_path, persist=None):
    return WorkflowController(
        KnowledgeLibrary(tmp_path / "library"),
        WorkflowRequest("ask", question="what applies?"), persist=persist,
    )


FACT = {
    "title": "T", "cue": "C", "conclusion": "X",
    "facts": {"environment": [], "background": "", "process": "", "results": []},
}
ANSWER = {"abstract": "Only under the recorded condition.", "reference": []}


class _StageController:
    """Advance action phases inside an activity, then move to the next activity.

    The Agent contract is one task submission per run, so every action change
    crosses a runner invocation. That makes the activity/action boundary
    visible to ``WorkflowRunner`` instead of hiding it inside one Agent loop.
    """

    def __init__(self, stages, *, confirmations=1):
        self._stages = tuple(stages)
        self._stateIndex = 0
        self._actionIndex = 0
        self._sequence = 0
        self._task = None
        self._stateComplete = False
        self._stateEndConfirmed = False
        self._finished = False
        self._confirmations = 0
        self._confirmationTarget = confirmations
        self.derivedVisible = False
        self.answer = None
        self.request = None
        self._createTask()

    def _createTask(self):
        activity, actions = self._stages[self._stateIndex]
        action = actions[self._actionIndex]
        self._sequence += 1
        self._task = WorkflowTask(
            f"task-{self._sequence}", activity, action, None,
            f"{activity}/{action}",
        )

    @property
    def activity(self):
        return self._stages[self._stateIndex][0]

    @property
    def action(self):
        return self._stages[self._stateIndex][1][self._actionIndex]

    @property
    def stateComplete(self):
        return self._stateComplete

    @property
    def stateEndConfirmed(self):
        return self._stateEndConfirmed

    @property
    def finished(self):
        return self._finished

    def task(self):
        return self._task

    def submit(self, payload, taskId=None):
        if self._task is None or taskId != self._task.taskId:
            raise WorkflowError("Submission is not bound to the current task")
        task = self._task
        self._stateComplete = True
        self._task = None
        return SubmissionResult(
            text=f"consumed {task.action}", stateComplete=True,
        )

    def confirmStateEnd(self):
        self._confirmations += 1
        if self._confirmations >= self._confirmationTarget:
            self._stateEndConfirmed = True

    def advanceState(self):
        _, actions = self._stages[self._stateIndex]
        if self._actionIndex + 1 < len(actions):
            self._actionIndex += 1
        elif self._stateIndex + 1 < len(self._stages):
            self._stateIndex += 1
            self._actionIndex = 0
        else:
            self._finished = True
            return False
        self._stateComplete = False
        self._stateEndConfirmed = False
        self._confirmations = 0
        self._createTask()
        return True

    def validateStagePermissions(self, activity, action, derivedVisible):
        return None

    def validateTaskPrompt(self, task):
        return None

    def counts(self):
        return {}


def test_work_completed_uses_receipt_summary_once_without_full_payload(tmp_path):
    config = configured(tmp_path)
    controller = addController(tmp_path)
    payload = {"facts": [dict(FACT, title="Sensitive title", cue="Sensitive cue")]}

    with RunLog.open(config, "add") as run:
        observer = _RunObserver(run, controller)
        observer.begin("invocation")
        observed = _ObservedController(controller, observer)
        task = controller.task()
        receipt = observed.submit(payload, task.taskId)
        observer.consumed(task, receipt)
        run.finish("incomplete")

    log, entries = records(config)
    completed = [entry for entry in entries if entry["event"] == "workflow_work_completed"]
    assert len(completed) == 1
    assert completed[0]["message"] == receipt.text
    assert completed[0]["data"] == {
        "activity": "initialize_experience",
        "action": "prepare_input",
        "itemId": None,
    }
    assert "Sensitive title" in completed[0]["message"]
    assert "Sensitive cue" not in log.read_text(encoding="utf-8")


def test_failed_submission_does_not_log_work_completed(tmp_path):
    config = configured(tmp_path)
    controller = askController(tmp_path)

    with RunLog.open(config, "ask") as run:
        observer = _RunObserver(run, controller)
        observer.begin("invocation")
        observed = _ObservedController(controller, observer)
        task = controller.task()
        with pytest.raises(ValueError):
            observed.submit({"wrong": True}, task.taskId)
        receipt = observed.submit(ANSWER, task.taskId)
        run.finish("incomplete")

    _, entries = records(config)
    completed = [entry for entry in entries if entry["event"] == "workflow_work_completed"]
    assert len(completed) == 1
    assert completed[0]["message"] == receipt.text


def test_state_completed_logged_after_normal_confirmation(tmp_path):
    config = configured(tmp_path)
    config.update({"logging": {"level": "ERROR"}})
    controller = askController(tmp_path)

    class AskExecutor:
        def newContext(self):
            return AgentContext("ask")

        def run(self, context, message):
            environment = context.environment()
            invocationId = environment["OPENLIBR_INVOCATION_ID"]
            assert "loopback" in context.requiredCapabilities()
            task = call(environment, "/task")["task"]
            call(environment, "/task", {
                "invocationId": invocationId,
                "payload": ANSWER,
                "taskId": task["taskId"],
            })
            return AgentResult("succeeded")

    with RunLog.open(config, "ask") as run:
        result = WorkflowRunner(controller).run(lambda: AskExecutor(), run)
        run.finish("succeeded")

    assert result.status == "succeeded" and controller.finished
    _, entries = records(config)
    work = [entry for entry in entries if entry["event"] == "workflow_work_completed"]
    assert len(work) == 1
    completed = [entry for entry in entries if entry["event"] == "workflow_state_completed"]
    assert len(completed) == 1
    assert completed[0]["message"] == "本状态工作已完成"
    assert completed[0]["data"] == {
        "activity": "answer_question", "action": "compose_answer",
    }


def test_state_completed_logged_on_finish_only_confirmation(tmp_path):
    config = configured(tmp_path)
    controller = askController(tmp_path)
    task = controller.task()
    controller.submit(ANSWER, task.taskId)
    assert controller.stateComplete and not controller.stateEndConfirmed

    class FinishExecutor:
        def newContext(self):
            return AgentContext("finish")

        def run(self, context, message):
            assert "loopback" in context.requiredCapabilities()
            return AgentResult("succeeded")

    created = []

    def factory():
        created.append(FinishExecutor())
        return created[-1]

    with RunLog.open(config, "ask") as run:
        result = WorkflowRunner(controller).run(factory, run)
        run.finish("succeeded")

    assert result.status == "succeeded" and controller.finished
    assert len(created) == 1
    _, entries = records(config)
    completed = [entry for entry in entries if entry["event"] == "workflow_state_completed"]
    assert len(completed) == 1
    assert completed[0]["data"] == {
        "activity": "answer_question", "action": "compose_answer",
    }


def test_runner_creates_one_agent_per_business_state_and_reuses_within_state(
    tmp_path,
):
    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw"),
    )
    created = []

    def payloadFor(task):
        if task.action == "prepare_input":
            return {"facts": [
                dict(FACT, title="T1"), dict(FACT, title="T2"),
            ]}
        if task.action == "tag_fact":
            return {"expId": task.itemId, "connect": []}
        if task.action == "judge_current":
            return {"questionTags": []}
        if task.action == "reorganize_tags":
            return {"noChange": True}
        if task.action == "edit_derived":
            return {"create": [], "update": [], "delete": []}
        if task.action in {"tag_derived", "tag_facts", "edit_description"}:
            return {"changes": []}
        raise AssertionError(f"Unexpected action: {task.action}")

    class StateAgent:
        def __init__(self):
            self.activity = controller.activity
            self.processed = []

        def newContext(self):
            return AgentContext("state")

        def run(self, context, message):
            while (task := controller.task()) is not None:
                self.processed.append(task.action)
                controller.submit(payloadFor(task), task.taskId)
            return AgentResult("succeeded")

    def factory():
        created.append(StateAgent())
        return created[-1]

    result = WorkflowRunner(controller).run(factory)

    assert result.status == "succeeded" and controller.finished
    assert [agent.activity for agent in created] == [
        "initialize_experience",
        "question_experiences",
        "reorganize_prior",
        "retag_experiences",
        "edit_facts",
    ]
    assert len({id(agent) for agent in created}) == len(created)
    assert created[0].processed == ["prepare_input", "tag_fact", "tag_fact"]
    assert created[2].processed == ["reorganize_tags", "edit_derived"]
    assert created[3].processed == ["tag_derived", "tag_facts"]


def test_runner_reuses_agent_when_action_changes_within_activity(tmp_path):
    controller = _StageController([
        ("initialize_experience", ("prepare_input", "tag_fact")),
        ("question_experiences", ("judge_current",)),
    ])
    created = []

    def factory():
        class SingleTaskAgent:
            def __init__(self):
                self.activity = controller.activity
                self.calls = []

            def newContext(self):
                return AgentContext("state")

            def run(self, context, message):
                task = controller.task()
                if task is None:
                    self.calls.append(("finish", None))
                else:
                    self.calls.append(("task", task.action))
                    controller.submit({}, task.taskId)
                return AgentResult("succeeded")

        created.append(SingleTaskAgent())
        return created[-1]

    result = WorkflowRunner(controller).run(factory)

    assert result.status == "succeeded" and controller.finished
    assert [agent.activity for agent in created] == [
        "initialize_experience", "question_experiences",
    ]
    assert created[0].calls == [
        ("task", "prepare_input"), ("task", "tag_fact"),
    ]


def test_runner_creates_new_agent_when_activity_advances(tmp_path):
    controller = _StageController([
        ("initialize_experience", ("prepare_input", "tag_fact")),
        ("question_experiences", ("judge_current",)),
    ])
    created = []

    def factory():
        class ActivityAgent:
            def __init__(self):
                self.activity = controller.activity
                self.identity = object()

            def newContext(self):
                return AgentContext("state")

            def run(self, context, message):
                task = controller.task()
                if task is not None:
                    controller.submit({}, task.taskId)
                return AgentResult("succeeded")

        created.append(ActivityAgent())
        return created[-1]

    WorkflowRunner(controller).run(factory)

    assert [agent.activity for agent in created] == [
        "initialize_experience", "question_experiences",
    ]
    assert created[0].identity is not created[1].identity


def test_runner_reuses_agent_for_task_and_finish_only_in_same_activity(tmp_path):
    controller = _StageController(
        [("answer_question", ("compose_answer",))], confirmations=2,
    )
    created = []

    def factory():
        class FinishAwareAgent:
            def __init__(self):
                self.activity = controller.activity
                self.calls = []

            def newContext(self):
                return AgentContext("state")

            def run(self, context, message):
                task = controller.task()
                if task is None:
                    self.calls.append(("finish", None))
                else:
                    self.calls.append(("task", task.action))
                    controller.submit({}, task.taskId)
                return AgentResult("succeeded")

        created.append(FinishAwareAgent())
        return created[-1]

    result = WorkflowRunner(controller).run(factory)

    assert result.status == "succeeded" and controller.finished
    assert len(created) == 1
    assert created[0].activity == "answer_question"
    assert created[0].calls == [
        ("task", "compose_answer"), ("finish", None),
    ]


def test_agent_success_without_state_completion_does_not_log_state_completed(tmp_path):
    config = configured(tmp_path)
    controller = addController(tmp_path)

    class SuccessfulButIdleExecutor:
        def newContext(self):
            return AgentContext("idle")

        def run(self, context, message):
            assert "loopback" in context.requiredCapabilities()
            return AgentResult("succeeded")

    with RunLog.open(config, "add") as run:
        result = WorkflowRunner(controller).run(
            lambda: SuccessfulButIdleExecutor(), run,
        )
        run.finish("incomplete")

    assert result.status == "incomplete"
    _, entries = records(config)
    assert not any(entry["event"] == "workflow_state_completed" for entry in entries)


def test_confirmation_persistence_failure_does_not_log_state_completed(tmp_path):
    config = configured(tmp_path)

    def persist(checkpoint):
        if checkpoint["controller"]["stateEndConfirmed"]:
            raise OSError("disk full")

    controller = askController(tmp_path, persist=persist)
    task = controller.task()
    controller.submit(ANSWER, task.taskId)
    assert controller.stateComplete and not controller.stateEndConfirmed

    class FinishExecutor:
        def newContext(self):
            return AgentContext("finish")

        def run(self, context, message):
            assert "loopback" in context.requiredCapabilities()
            return AgentResult("succeeded")

    with pytest.raises(OSError, match="disk full"):
        with RunLog.open(config, "ask") as run:
            WorkflowRunner(controller).run(lambda: FinishExecutor(), run)

    _, entries = records(config)
    assert not any(entry["event"] == "workflow_state_completed" for entry in entries)


class InProcessAgent:
    """Drive the task routes in process so run-log tests need no subprocess."""

    def __init__(self, base):
        self.base = base

    def newContext(self):
        return AgentContext("run log")

    def run(self, context, message):
        environment = context.environment()
        assert "loopback" in context.requiredCapabilities()
        while True:
            task = taskGet(environment)
            if isinstance(task, SubmissionResult):
                assert task.stateComplete
                return AgentResult("succeeded")
            taskSet(environment, self._payload(task))

    def _payload(self, task):
        action = task.action
        if action == "prepare_input":
            return {"facts": [FACT]}
        if action == "tag_fact":
            return {"expId": task.itemId, "connect": [
                {"tag": "a", "relation": "Primary", "reason": "r"},
            ]}
        if action == "judge_current":
            return {"questionTags": []}
        if action == "reorganize_tags":
            return {"noChange": True}
        if action == "edit_derived":
            return {"create": [], "update": [], "delete": []}
        if action in {"tag_derived", "tag_facts"}:
            return {"changes": []}
        if action == "edit_description":
            return {"changes": []}
        raise AssertionError(f"Unexpected action: {action}")


def test_agent_that_exits_before_state_completion_does_not_advance(tmp_path):
    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )

    class EarlyExit:
        def newContext(self):
            return AgentContext("early-exit")

        def run(self, context, message):
            first = controller.task()
            controller.submit({"facts": [dict(FACT, title="T")]}, first.taskId)
            # Return normally without submitting tag_fact.
            return AgentResult("succeeded")

    result = WorkflowRunner(controller).run(lambda: EarlyExit())
    assert result.status == "incomplete"
    assert controller.activity == "initialize_experience"
    assert controller.action == "tag_fact"
    assert controller.task() is not None
    assert not controller.stateComplete


def test_runner_uses_a_private_task_file_and_declares_loopback(tmp_path):
    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )
    taskDirectory = tmp_path / "work" / "task"
    captured = {}

    class FakeAgent:
        def newContext(self):
            return AgentContext("task-file")

        def run(self, context, message):
            environment = context.environment()
            captured["capabilities"] = context.requiredCapabilities()
            taskFile = Path(environment["OPENLIBR_TASK_FILE"])
            captured["taskFile"] = taskFile
            taskFile.write_text("task metadata", encoding="utf-8")
            captured["content"] = taskFile.read_text(encoding="utf-8")
            return AgentResult("failed")

    result = WorkflowRunner(controller, taskDirectory=taskDirectory).run(
        lambda: FakeAgent(),
    )
    assert result.status == "failed"
    assert "loopback" in captured["capabilities"]
    assert captured["taskFile"].parent == taskDirectory
    assert captured["content"] == "task metadata"
    assert not captured["taskFile"].exists()


@pytest.mark.parametrize("runtimeStatus,expected", [
    ("failed", "failed"),
    ("unsupported", "failed"),
    ("cancelled", "cancelled"),
])
def test_runner_preserves_failure_and_cancellation_status(tmp_path, runtimeStatus, expected):
    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )

    class FakeAgent:
        def newContext(self):
            return AgentContext("status")

        def run(self, context, message):
            return AgentResult(runtimeStatus)

    result = WorkflowRunner(controller).run(lambda: FakeAgent())
    assert result.status == expected
    assert controller.activity == "initialize_experience"


def test_agent_construction_failure_returns_a_safe_failed_result(tmp_path):
    controller = addController(tmp_path)

    class FailingFactory:
        def __call__(self):
            raise RuntimeError(
                "connection refused: http://127.0.0.1:12345 key=private"
            )

    result = WorkflowRunner(controller).run(FailingFactory())

    assert result.status == "failed"
    assert "活动 initialize_experience（阶段 prepare_input）" in result.reason
    assert "Agent 初始化失败" in result.reason
    assert "没有可公开的具体原因" in result.reason
    assert "模型发现" not in result.reason
    for leaked in ("connection refused", "127.0.0.1", "private"):
        assert leaked not in result.reason
    assert controller.activity == "initialize_experience"
    assert controller.task() is not None
    assert not controller.finished


def test_agent_construction_network_failure_reports_a_verifiable_reason(tmp_path):
    controller = addController(tmp_path)

    class FailingFactory:
        def __call__(self):
            raise RuntimeError(
                "Model listing request failed: "
                "HTTP request failed with status 401"
            )

    result = WorkflowRunner(controller).run(FailingFactory())

    assert result.status == "failed"
    assert "活动 initialize_experience（阶段 prepare_input）" in result.reason
    assert "Agent 初始化失败" in result.reason
    assert "HTTP 401（认证失败" in result.reason
    assert controller.activity == "initialize_experience"
    assert not controller.finished


def test_agent_environment_failure_returns_environment_specific_result(tmp_path):
    controller = addController(tmp_path)

    class FailingFactory:
        def __call__(self):
            raise EnvironmentUnavailable("Sandbox backend not found: bwrap")

    result = WorkflowRunner(controller).run(FailingFactory())

    assert result.status == "failed"
    assert "活动 initialize_experience（阶段 prepare_input）" in result.reason
    assert "执行环境不可用" in result.reason
    assert "EnvironmentUnavailable" in result.reason
    assert "构造阶段失败" not in result.reason
    assert "Sandbox backend" not in result.reason


def test_agent_construction_failure_preserves_consumed_state(tmp_path):
    controller = askController(tmp_path)
    task = controller.task()
    controller.submit(ANSWER, task.taskId)
    before = controller.checkpoint()

    class FailingFactory:
        def __call__(self):
            raise RuntimeError("model discovery failed")

    result = WorkflowRunner(controller).run(FailingFactory())

    assert result.status == "failed"
    assert controller.stateComplete
    assert not controller.stateEndConfirmed
    assert controller.checkpoint() == before


def test_runner_does_not_forward_untrusted_error_text(tmp_path):
    controller = addController(tmp_path)

    class FakeAgent:
        def newContext(self):
            return AgentContext("status")

        def run(self, context, message):
            return AgentResult(
                "failed", error="private provider body /secret/path",
                errorKind="harness",
            )

    result = WorkflowRunner(controller).run(lambda: FakeAgent())

    assert result.status == "failed"
    assert "prepare_input" in result.reason
    assert "没有可公开的具体原因" in result.reason
    for leaked in ("private provider body", "/secret/path"):
        assert leaked not in result.reason


def test_runner_explains_a_local_http_failure_at_the_failed_stage(tmp_path):
    controller = addController(tmp_path)

    class FakeAgent:
        def newContext(self):
            return AgentContext("status")

        def run(self, context, message):
            return AgentResult(
                "failed",
                error=(
                    "RuntimeError: Model HTTP request failed: "
                    "HTTP request failed with status 500"
                ),
                errorKind="harness",
            )

    result = WorkflowRunner(controller).run(lambda: FakeAgent())

    assert result.status == "failed"
    assert "prepare_input" in result.reason
    assert "HTTP 500" in result.reason
    assert "RuntimeError" not in result.reason


@pytest.mark.parametrize("status,errorKind,error,expected", [
    (
        "failed", "harness",
        "RuntimeError: Model HTTP request failed: "
        "Network request failed: secret_token /private/path",
        "没有可公开的具体原因",
    ),
    (
        "unsupported", "unsupported",
        "Unsupported features: secret_token", "Agent 不支持所需能力",
    ),
    (
        "failed", "harness",
        "RuntimeError: Model HTTP request failed: "
        "Network request failed: secret_token",
        "无法连接模型服务",
    ),
])
def test_runner_does_not_print_untrusted_network_or_unsupported_tokens(
    tmp_path, status, errorKind, error, expected,
):
    controller = addController(tmp_path)

    class FakeAgent:
        def newContext(self):
            return AgentContext("status")

        def run(self, context, message):
            return AgentResult(status, error=error, errorKind=errorKind)

    result = WorkflowRunner(controller).run(lambda: FakeAgent())

    assert result.status == "failed"
    assert "prepare_input" in result.reason
    assert expected in result.reason
    for leaked in ("secret_token", "/private/path"):
        assert leaked not in result.reason


@pytest.mark.parametrize("status,errorKind,error,expected", [
    (
        "failed", "harness",
        "RuntimeError: Model HTTP request failed: "
        "HTTP request failed with status 401",
        "HTTP 401（认证失败",
    ),
    (
        "failed", "harness",
        "RuntimeError: Model HTTP request failed: "
        "Network request failed: ConnectionRefusedError",
        "无法连接模型服务",
    ),
    (
        "failed", "harness",
        "RuntimeError: Model HTTP request timed out after 2 seconds",
        "模型服务请求超时",
    ),
    ("failed", "harness", "Process exited with code 3", "子进程退出（代码 3）"),
    ("failed", "harness", "OpenCode version probe timed out after 5 seconds", "OpenCode 版本检查超时"),
    ("failed", "harness", "Model HTTP request failed: HTTP request timed out", "模型服务请求超时"),
    (
        "unsupported", "unsupported", "Unsupported features: loopback",
        "Agent 不支持所需能力：loopback",
    ),
])
def test_runner_explains_local_failure_categories(
    tmp_path, status, errorKind, error, expected,
):
    controller = addController(tmp_path)

    class FakeAgent:
        def newContext(self):
            return AgentContext("status")

        def run(self, context, message):
            return AgentResult(status, error=error, errorKind=errorKind)

    result = WorkflowRunner(controller).run(lambda: FakeAgent())

    assert result.status == "failed"
    assert expected in result.reason


def test_run_log_tracks_consumed_tasks_without_payloads(tmp_path):
    config = configured(tmp_path)
    controller = addController(tmp_path)

    with RunLog.open(config, "add") as run:
        result = WorkflowRunner(controller).run(
            lambda: InProcessAgent(tmp_path / "work"), run,
        )
        run.finish("succeeded")

    assert result.status == "succeeded"
    log, entries = records(config)
    text = log.read_text()
    consumed = [record for record in entries if record["data"].get("trigger") == "task_consumed"]
    assert consumed
    assert any(record["data"]["progress"]["checkedFactCount"] == 1 for record in consumed)
    assert any(record["data"]["current"].get("lastItemId") for record in consumed)
    assert any(
        record["data"]["current"].get("itemId") != record["data"]["current"].get("lastItemId")
        for record in consumed
    )
    assert any(
        record["data"]["to"]["action"] == "tag_fact" for record in consumed
    )
    assert any(
        record["data"]["from"]["action"] == "prepare_input" for record in consumed
    )
    initialize = [
        record for record in consumed
        if record["data"]["to"]["activity"] == "initialize_experience"
    ]
    assert initialize and len({
        record["data"]["current"]["stateEnteredAt"] for record in initialize
    }) == 1
    advanced = [record for record in entries if record["data"].get("trigger") == "state_advanced"]
    assert advanced
    assert all(record["data"]["current"]["invocationId"] is None for record in advanced)
    assert "raw material" not in text
    assert "questionTags" not in text
    assert "A recorded observation" not in text


def test_replaying_an_old_task_does_not_report_the_current_task_as_consumed(tmp_path):
    config = configured(tmp_path)
    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )
    payload = {"facts": [dict(FACT)]}
    with RunLog.open(config, "add") as run:
        observer = _RunObserver(run, controller)
        observer.begin("invocation")
        observed = _ObservedController(controller, observer)
        first = controller.task()
        observed.submit(payload, first.taskId)
        revision = run.state["revision"]
        assert run.state["current"]["lastTaskId"] == first.taskId
        assert run.state["current"].get("lastItemId") is None
        second = controller.task()
        assert second.taskId != first.taskId

        observed.submit(payload, first.taskId)
        assert run.state["revision"] == revision
        assert run.state["current"]["lastTaskId"] == first.taskId
        assert controller.task().taskId == second.taskId
        run.finish("incomplete")


def test_observer_monotonic_clocks_ignore_replayed_tasks(tmp_path, monkeypatch):
    ticks = iter([100.0, 101.0, 102.0, 103.0, 104.0])
    monkeypatch.setattr("openlibr.workflows.runner.monotonic", lambda: next(ticks))
    config = configured(tmp_path)
    controller = addController(tmp_path)
    facts = {"facts": [dict(FACT)]}
    with RunLog.open(config, "add") as run:
        observer = _RunObserver(run, controller)
        observed = _ObservedController(controller, observer)
        observer.begin("invocation")
        first = controller.task()
        observed.submit(facts, first.taskId)
        assert run.state["current"]["elapsed"] == {"state": 1.0, "action": 0.0, "item": 0.0}
        entered = run.state["current"]["stateEnteredAt"]
        revision = run.state["revision"]

        observed.submit(facts, first.taskId)
        assert run.state["revision"] == revision
        assert run.state["current"]["stateEnteredAt"] == entered
        assert run.state["current"]["elapsed"] == {"state": 1.0, "action": 0.0, "item": 0.0}

        observer.publish("agent_state_finished")
        assert run.state["current"]["elapsed"] == {"state": 2.0, "action": 1.0, "item": 1.0}
        second = controller.task()
        observed.submit({"expId": second.itemId, "connect": []}, second.taskId)
        assert run.state["current"]["elapsed"] == {"state": 3.0, "action": 2.0, "item": 0.0}
        run.finish("incomplete")


def test_runner_publishes_construction_failure_with_current_stage(tmp_path):
    config = configured(tmp_path)
    controller = addController(tmp_path)

    class FailingFactory:
        def __call__(self):
            raise RuntimeError(
                "Model listing request failed: "
                "HTTP request failed with status 401"
            )

    with RunLog.open(config, "add") as run:
        result = WorkflowRunner(controller).run(FailingFactory(), run)
        run.finish("failed", reason={"code": "workflow_failed"})

    assert result.status == "failed"
    log, entries = records(config)
    published = [
        entry for entry in entries
        if entry["data"].get("trigger") == "agent_construction_failed"
    ]
    assert published
    data = published[-1]["data"]
    assert data["to"]["activity"] == "initialize_experience"
    assert data["to"]["action"] == "prepare_input"
    assert data["reason"] == {"code": "RuntimeError"}
    assert "HTTP request failed with status 401" not in log.read_text()


def test_runner_fatal_reason_names_the_current_stage(tmp_path):
    controller = addController(tmp_path)

    result = WorkflowRunner(controller)._fatal("workflow_faulted")

    assert result.status == "failed"
    assert "活动 initialize_experience（阶段 prepare_input）" in result.reason
    assert "工作流通道失败" in result.reason
    assert "workflow_faulted" in result.reason


@pytest.mark.parametrize("error,expected", [
    (
        "NativeProtocolError: Model response has no completion choice",
        "模型响应缺少 completion choice",
    ),
    (
        "NativeProtocolError: Model response had an invalid finish reason",
        "模型响应的结束标记无效",
    ),
    (
        "NativeProtocolError: Model response has no final text",
        "模型响应没有合规回答",
    ),
])
def test_runner_explains_local_native_protocol_failures(
    tmp_path, error, expected,
):
    controller = addController(tmp_path)

    class FakeAgent:
        def newContext(self):
            return AgentContext("status")

        def run(self, context, message):
            return AgentResult("failed", error=error, errorKind="harness")

    result = WorkflowRunner(controller).run(lambda: FakeAgent())

    assert result.status == "failed"
    assert "活动 initialize_experience（阶段 prepare_input）" in result.reason
    assert expected in result.reason
    assert "NativeProtocolError" not in result.reason
