"""Loopback channel idempotency and CLI task-file binding."""

from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from urllib.parse import urlparse

from openlibr.core import RelationType, Tag, TagAssociation
from openlibr.storage.library import KnowledgeLibrary
from openlibr.workflows.channel import WorkflowChannel
from openlibr.workflows.controller import WorkflowController, WorkflowRequest
from openlibr.workflows.runner import WorkflowRunner


ROOT = Path(__file__).resolve().parents[2]


def addFacts(library, expId):
    library.graph.createExperienceBuilder().createFactual(expId, {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": expId, "cue": "C", "conclusion": "conclusion"})


def callRaw(environment, path, body=None):
    url = urlparse(environment["OPENLIBR_SUBMISSION_URL"])
    connection = HTTPConnection(url.hostname, url.port, timeout=10)
    headers = {
        "Authorization": "Bearer " + environment["OPENLIBR_SUBMISSION_TOKEN"],
        "Content-Type": "application/json",
    }
    content = None
    if body is not None:
        content = json.dumps(body)
        headers["Content-Length"] = str(len(content.encode("utf-8")))
    connection.request("POST" if body is not None else "GET", url.path + path,
                       body=content, headers=headers)
    response = connection.getresponse()
    value = json.loads(response.read())
    connection.close()
    return response.status, value


def call(environment, path, body=None):
    status, value = callRaw(environment, path, body)
    assert status == 200, value
    return value


def questionController(tmp_path, count=3):
    library = KnowledgeLibrary(tmp_path / "library")
    for index in range(1, count + 1):
        addFacts(library, f"e{index}")
    library.graph.updateTagAssociations("e1", [], [
        TagAssociation(Tag("a"), RelationType.Association, "a"),
    ], [])
    for index in range(1, count):
        library.graph.updateTagAssociations(f"e{index}", [], [
            TagAssociation(Tag(f"t{index}"), RelationType.Association, "r"),
        ], [])
        library.graph.updateTagAssociations(f"e{index + 1}", [], [
            TagAssociation(Tag(f"t{index}"), RelationType.Association, "r"),
        ], [])
    library.save()
    controller = WorkflowController(library, WorkflowRequest(
        "merge", mergeIds=tuple(f"e{index}" for index in range(1, count + 1))
    ))
    for index in range(1, count + 1):
        task = controller.task()
        controller.submit({"expId": f"e{index}", "connect": []}, task.taskId)
    controller.advanceState()
    return controller


def test_replayed_http_submission_returns_cached_next_task_not_current_task(tmp_path):
    controller = questionController(tmp_path)
    with WorkflowChannel("invocation", controller) as channel:
        environment = channel.environment()
        first = call(environment, "/task")
        firstResponse = call(environment, "/task", {
            "invocationId": "invocation",
            "payload": {"questionTags": []},
            "taskId": first["taskId"],
        })
        assert "当前判断已消费" in firstResponse["text"]
        assert "judge_current" in firstResponse["text"]
        second = call(environment, "/task")
        assert second["taskId"] == firstResponse["taskId"]

        secondResponse = call(environment, "/task", {
            "invocationId": "invocation",
            "payload": {"questionTags": []},
            "taskId": second["taskId"],
        })
        third = call(environment, "/task")
        assert third["taskId"] == secondResponse["taskId"]

        replay = call(environment, "/task", {
            "invocationId": "invocation",
            "payload": {"questionTags": []},
            "taskId": first["taskId"],
        })
        assert replay["taskId"] == firstResponse["taskId"]
        assert replay["taskId"] != third["taskId"]
        assert replay["text"] == firstResponse["text"]
        assert controller.counts()["checkedFactCount"] == 2

        last = call(environment, "/task", {
            "invocationId": "invocation",
            "payload": {"questionTags": []},
            "taskId": third["taskId"],
        })
        assert last["stateComplete"]
        replayLast = call(environment, "/task", {
            "invocationId": "invocation",
            "payload": {"questionTags": []},
            "taskId": third["taskId"],
        })
        assert replayLast == last


def test_new_state_channel_replays_old_task_with_identical_receipt(tmp_path, monkeypatch):
    from openlibr.workflows import runner as runner_module

    channels = []
    realChannel = runner_module.WorkflowChannel

    def recordChannel(invocationId, controller, submissionTexts=None):
        channels.append(submissionTexts)
        return realChannel(invocationId, controller, submissionTexts)

    monkeypatch.setattr(runner_module, "WorkflowChannel", recordChannel)
    payload = {"facts": [{
        "title": "T",
        "facts": {"environment": [], "background": "", "process": "", "results": []},
    }]}

    class TwoStateExecutor:
        calls = 0
        firstTaskId = None
        firstResponse = None
        replay = None

        def run(self, invocation, onEvent=None):
            type(self).calls += 1
            environment = invocation.environment
            invocationId = environment["OPENLIBR_INVOCATION_ID"]
            if type(self).calls == 1:
                first = call(environment, "/task")
                type(self).firstTaskId = first["taskId"]
                type(self).firstResponse = call(environment, "/task", {
                    "invocationId": invocationId,
                    "payload": payload,
                    "taskId": first["taskId"],
                })
                tag = call(environment, "/task")
                call(environment, "/task", {
                    "invocationId": invocationId,
                    "payload": {"expId": "factual-1", "connect": []},
                    "taskId": tag["taskId"],
                })
                return SimpleNamespace(status="succeeded", submitted=True, complete=True)
            type(self).replay = call(environment, "/task", {
                "invocationId": invocationId,
                "payload": payload,
                "taskId": type(self).firstTaskId,
            })
            return SimpleNamespace(status="failed", submitted=False, complete=False)

    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )
    result = WorkflowRunner(controller).run(TwoStateExecutor())

    assert result.status == "failed"
    assert TwoStateExecutor.calls == 2
    assert TwoStateExecutor.replay == TwoStateExecutor.firstResponse
    assert len(channels) == 2
    assert channels[0] is not None and channels[0] is channels[1]


def test_receipt_cache_is_not_shared_between_workflow_runs(tmp_path, monkeypatch):
    from openlibr.workflows import runner as runner_module

    channels = []
    realChannel = runner_module.WorkflowChannel

    def recordChannel(invocationId, controller, submissionTexts=None):
        channels.append(submissionTexts)
        return realChannel(invocationId, controller, submissionTexts)

    monkeypatch.setattr(runner_module, "WorkflowChannel", recordChannel)

    class FailedExecutor:
        def run(self, invocation, onEvent=None):
            return SimpleNamespace(status="failed", submitted=False, complete=False)

    for index in (1, 2):
        controller = WorkflowController(
            KnowledgeLibrary(tmp_path / f"library{index}"),
            WorkflowRequest("add", text="raw"),
        )
        WorkflowRunner(controller).run(FailedExecutor())

    assert len(channels) == 2
    assert channels[0] is not None and channels[1] is not None
    assert channels[0] is not channels[1]


def test_channel_rejects_submission_without_a_bound_task(tmp_path):
    controller = questionController(tmp_path)
    with WorkflowChannel("invocation", controller) as channel:
        environment = channel.environment()
        call(environment, "/task")
        connection = HTTPConnection(
            urlparse(environment["OPENLIBR_SUBMISSION_URL"]).hostname,
            urlparse(environment["OPENLIBR_SUBMISSION_URL"]).port,
            timeout=10,
        )
        content = json.dumps({
            "invocationId": "invocation",
            "payload": {"questionTags": []},
            "taskId": None,
        })
        connection.request("POST", "/workflow/task", body=content, headers={
            "Authorization": "Bearer " + environment["OPENLIBR_SUBMISSION_TOKEN"],
            "Content-Type": "application/json",
            "Content-Length": str(len(content.encode("utf-8"))),
        })
        response = connection.getresponse()
        value = json.loads(response.read())
        connection.close()
        assert response.status == 422
        assert "not bound" in value["error"]
        assert controller.counts()["checkedFactCount"] == 0


def test_repeating_the_same_task_set_command_replays_instead_of_consuming_next(tmp_path):
    controller = questionController(tmp_path, count=2)
    with WorkflowChannel("invocation", controller) as channel:
        environment = {**os.environ, **channel.environment(), "PYTHONPATH": str(ROOT)}

        def run(*args):
            return subprocess.run(
                [sys.executable, "-m", "openlibr", *args],
                env=environment, capture_output=True, text=True, timeout=20,
            )

        fetched = run("task", "--get")
        assert fetched.returncode == 0, fetched.stderr
        assert controller.task().itemId == "e1"

        first = run("task", "--set", json.dumps({"questionTags": []}))
        assert first.returncode == 0, first.stderr
        assert controller.task().itemId == "e2"
        assert controller.counts()["checkedFactCount"] == 1

        replay = run("task", "--set", json.dumps({"questionTags": []}))
        assert replay.returncode == 0, replay.stderr
        assert replay.stdout == first.stdout
        assert controller.task().itemId == "e2"
        assert controller.counts()["checkedFactCount"] == 1

        fetched = run("task", "--get")
        assert fetched.returncode == 0, fetched.stderr
        second = run("task", "--set", json.dumps({"questionTags": []}))
        assert second.returncode == 0, second.stderr
        assert controller.stateComplete
        assert controller.counts()["checkedFactCount"] == 2


def test_completion_query_keeps_final_binding_for_cli_retry(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("ask", question="what applies?"))
    with WorkflowChannel("invocation", controller) as channel:
        environment = {**os.environ, **channel.environment(), "PYTHONPATH": str(ROOT)}

        def run(*args):
            return subprocess.run(
                [sys.executable, "-m", "openlibr", *args],
                env=environment, capture_output=True, text=True, timeout=20,
            )

        fetched = run("task", "--get")
        assert fetched.returncode == 0, fetched.stderr
        assert "compose_answer" in fetched.stdout
        payload = json.dumps({"abstract": "Answer.", "reference": []})
        first = run("task", "--set", payload)
        assert first.returncode == 0, first.stderr
        assert controller.stateComplete

        complete = run("task", "--get")
        assert complete.returncode == 0, complete.stderr
        assert "当前状态工作完成" in complete.stdout
        binding = Path(environment["OPENLIBR_TASK_FILE"])
        assert binding.read_text(encoding="utf-8").strip()

        retry = run("task", "--set", payload)
        assert retry.returncode == 0, retry.stderr
        assert retry.stdout == first.stdout
        assert controller.stateComplete

        controller.advanceState()
        assert controller.finished
        finished = run("task", "--get")
        assert finished.returncode == 0, finished.stderr
        assert "任务完成" in finished.stdout
        retryFinal = run("task", "--set", payload)
        assert retryFinal.returncode == 0, retryFinal.stderr
        assert retryFinal.stdout == first.stdout


def test_hidden_derived_read_errors_do_not_leak_content(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f")
    library.graph.createExperienceBuilder().createDerived("d", {
        "title": "SECRET_TITLE", "cue": "SECRET_CUE", "conclusion": "SECRET_CONCLUSION",
        "desc": "SECRET_DESC",
    })
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("shared"), RelationType.Association, "f"),
    ], [])
    library.graph.updateTagAssociations("d", [], [
        TagAssociation(Tag("shared"), RelationType.Association, "d"),
    ], [])
    library.save()
    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f",)))
    with WorkflowChannel("invocation", controller) as channel:
        environment = channel.environment()
        status, value = callRaw(environment, "/seek/exp?id=d")
        assert status == 422
        error = value["error"]
        assert "SECRET" not in error
        tagText = call(environment, "/seek/tag?name=shared")["text"]
        assert "f" in tagText
        assert "SECRET" not in tagText


def test_edit_derived_scope_errors_do_not_leak_unrelated_content(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f")
    library.graph.createExperienceBuilder().createDerived("d1", {
        "title": "Related", "cue": "Related cue", "conclusion": "c", "desc": "related body",
    })
    library.graph.createExperienceBuilder().createDerived("d2", {
        "title": "SECRET_TITLE", "cue": "SECRET_CUE", "conclusion": "SECRET_CONCLUSION",
        "desc": "SECRET_DESC",
    })
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("shared"), RelationType.Association, "f"),
    ], [])
    library.graph.updateTagAssociations("d1", [], [
        TagAssociation(Tag("shared"), RelationType.Association, "d1"),
    ], [])
    library.graph.updateTagAssociations("d2", [], [
        TagAssociation(Tag("other"), RelationType.Association, "d2"),
    ], [])
    library.save()
    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f",)))
    for payload in (
        {"expId": "f", "connect": []},
    ):
        task = controller.task()
        controller.submit(payload, task.taskId)
    controller.advanceState()
    task = controller.task()
    controller.submit({"questionTags": []}, task.taskId)
    controller.advanceState()
    task = controller.task()
    controller.submit({"noChange": True}, task.taskId)
    assert controller.action == "edit_derived"

    with WorkflowChannel("invocation", controller) as channel:
        environment = channel.environment()
        status, value = callRaw(environment, "/seek/exp?id=d2")
        assert status == 422
        assert "SECRET" not in value["error"]
        other = call(environment, "/seek/tag?name=other")["text"]
        assert other == ""
        related = call(environment, "/seek/exp?id=d1")["text"]
        assert "related body" in related
