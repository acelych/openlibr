"""Runner business-work events: receipt summaries, dedupe and state completion."""

from http.client import HTTPConnection
import json
from urllib.parse import urlparse

import pytest

from openlibr import Config
from openlibr.agent import AgentContext, AgentResult
from openlibr.logging import RunLog
from openlibr.storage.library import KnowledgeLibrary
from openlibr.workflows.controller import WorkflowController, WorkflowRequest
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

        def run(
            self, context, message, *, invocationId, requiredCapabilities,
            environment, cancellation=None, onEvent=None,
        ):
            assert "loopback" in requiredCapabilities
            task = call(environment, "/task")["task"]
            call(environment, "/task", {
                "invocationId": invocationId,
                "payload": ANSWER,
                "taskId": task["taskId"],
            })
            return AgentResult("succeeded")

    with RunLog.open(config, "ask") as run:
        result = WorkflowRunner(controller).run(AskExecutor(), run)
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

        def run(
            self, context, message, *, invocationId, requiredCapabilities,
            environment, cancellation=None, onEvent=None,
        ):
            assert "loopback" in requiredCapabilities
            return AgentResult("succeeded")

    with RunLog.open(config, "ask") as run:
        result = WorkflowRunner(controller).run(FinishExecutor(), run)
        run.finish("succeeded")

    assert result.status == "succeeded" and controller.finished
    _, entries = records(config)
    completed = [entry for entry in entries if entry["event"] == "workflow_state_completed"]
    assert len(completed) == 1
    assert completed[0]["data"] == {
        "activity": "answer_question", "action": "compose_answer",
    }


def test_agent_success_without_state_completion_does_not_log_state_completed(tmp_path):
    config = configured(tmp_path)
    controller = addController(tmp_path)

    class SuccessfulButIdleExecutor:
        def newContext(self):
            return AgentContext("idle", tmp_path)

        def run(
            self, context, message, *, invocationId, requiredCapabilities,
            environment, cancellation=None, onEvent=None,
        ):
            assert "loopback" in requiredCapabilities
            return AgentResult("succeeded")

    with RunLog.open(config, "add") as run:
        result = WorkflowRunner(controller).run(SuccessfulButIdleExecutor(), run)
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

        def run(
            self, context, message, *, invocationId, requiredCapabilities,
            environment, cancellation=None, onEvent=None,
        ):
            assert "loopback" in requiredCapabilities
            return AgentResult("succeeded")

    with pytest.raises(OSError, match="disk full"):
        with RunLog.open(config, "ask") as run:
            WorkflowRunner(controller).run(FinishExecutor(), run)

    _, entries = records(config)
    assert not any(entry["event"] == "workflow_state_completed" for entry in entries)
