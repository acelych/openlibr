"""Runner business-work events: receipt summaries, dedupe and state completion."""

from http.client import HTTPConnection
import json
from urllib.parse import urlparse

import pytest

from openlibr import Config
from openlibr.agent import AgentContext, AgentResult
from openlibr.logging import RunLog
from openlibr.storage.library import KnowledgeLibrary
from openlibr.workflows.controller import (
    SubmissionResult, WorkflowController, WorkflowError, WorkflowRequest,
    WorkflowTask,
)
from openlibr.workflows.runner import WorkflowRunner, _ObservedController, _RunObserver


pytestmark = pytest.mark.integration


def configured(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"library": "library"}, "executionEnvironment": {"mode": "sandbox"}})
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
            return AgentContext("ask", tmp_path)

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
            return AgentContext("finish", tmp_path)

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
            return AgentContext("state", tmp_path)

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
                return AgentContext("state", tmp_path)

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
                return AgentContext("state", tmp_path)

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
                return AgentContext("state", tmp_path)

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
            return AgentContext("idle", tmp_path)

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
            return AgentContext("finish", tmp_path)

        def run(self, context, message):
            assert "loopback" in context.requiredCapabilities()
            return AgentResult("succeeded")

    with pytest.raises(OSError, match="disk full"):
        with RunLog.open(config, "ask") as run:
            WorkflowRunner(controller).run(lambda: FinishExecutor(), run)

    _, entries = records(config)
    assert not any(entry["event"] == "workflow_state_completed" for entry in entries)
