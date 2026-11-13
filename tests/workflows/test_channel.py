"""Loopback channel idempotency and CLI task-file binding."""

from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep
from urllib.parse import urlparse
from uuid import uuid4

import pytest

from openlibr.core import RelationType, Tag, TagAssociation
from openlibr.agent import AgentContext, AgentResult, ProcessRunner
from openlibr.storage.library import KnowledgeLibrary
from openlibr.workflows.channel import WorkflowChannel
from openlibr.workflows.controller import WorkflowController, WorkflowRequest
from openlibr.workflows.runner import WorkflowRunner, _ObservedController


ROOT = Path(__file__).resolve().parents[2]


pytestmark = pytest.mark.integration


def addFacts(library, expId):
    library.graph.createExperienceBuilder().createFactual(expId, {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": f"Title {expId}", "cue": "C", "conclusion": "conclusion"})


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


def query(environment, *steps):
    return call(environment, "/query", {
        "invocationId": environment["OPENLIBR_INVOCATION_ID"],
        "chain": list(steps),
    })["result"]


def questionController(tmp_path, count=3):
    library = KnowledgeLibrary(tmp_path / "library")
    for index in range(1, count + 1):
        addFacts(library, f"e{index}")
    library.graph.updateTagAssociations("e1", [], [
        TagAssociation(Tag("tag-a", "a"), RelationType.Primary, "a"),
    ], [])
    for index in range(1, count):
        library.graph.updateTagAssociations(f"e{index}", [], [
            TagAssociation(Tag(f"tag-t{index}", f"t{index}"), RelationType.Primary, "r"),
        ], [])
        library.graph.updateTagAssociations(f"e{index + 1}", [], [
            TagAssociation(Tag(f"tag-t{index}", f"t{index}"), RelationType.Primary, "r"),
        ], [])
    library.save()
    controller = WorkflowController(library, WorkflowRequest(
        "merge", mergeIds=tuple(f"e{index}" for index in range(1, count + 1))
    ))
    for index in range(1, count + 1):
        task = controller.task()
        controller.submit({"expId": f"e{index}", "connect": []}, task.taskId)
    advance(controller)
    return controller



def advance(controller):
    controller.confirmStateEnd()
    return controller.advanceState()

def test_replayed_http_submission_returns_cached_next_task_not_current_task(tmp_path):
    controller = questionController(tmp_path)
    with WorkflowChannel("invocation", controller) as channel:
        environment = channel.environment()
        first = call(environment, "/task")
        firstResponse = call(environment, "/task", {
            "invocationId": "invocation",
            "payload": {"questionTags": []},
            "taskId": first["task"]["taskId"],
        })
        firstReceipt = firstResponse["receipt"]
        assert "已检查" in firstReceipt["text"] and "新增待查" in firstReceipt["text"]
        assert firstReceipt["nextTask"]["action"] == "judge_current"
        second = call(environment, "/task")
        assert second["task"]["taskId"] == firstReceipt["nextTask"]["taskId"]

        secondResponse = call(environment, "/task", {
            "invocationId": "invocation",
            "payload": {"questionTags": []},
            "taskId": second["task"]["taskId"],
        })
        secondReceipt = secondResponse["receipt"]
        third = call(environment, "/task")
        assert third["task"]["taskId"] == secondReceipt["nextTask"]["taskId"]

        replay = call(environment, "/task", {
            "invocationId": "invocation",
            "payload": {"questionTags": []},
            "taskId": first["task"]["taskId"],
        })
        assert replay["receipt"] == firstReceipt
        assert replay["receipt"]["nextTask"]["taskId"] != third["task"]["taskId"]
        assert controller.counts()["checkedFactCount"] == 2

        last = call(environment, "/task", {
            "invocationId": "invocation",
            "payload": {"questionTags": []},
            "taskId": third["task"]["taskId"],
        })
        assert last["receipt"]["stateComplete"]
        replayLast = call(environment, "/task", {
            "invocationId": "invocation",
            "payload": {"questionTags": []},
            "taskId": third["task"]["taskId"],
        })
        assert replayLast == last


def test_new_state_channel_replays_old_task_with_identical_receipt(tmp_path, monkeypatch):
    from openlibr.workflows import runner as runner_module

    channels = []
    realChannel = runner_module.WorkflowChannel

    def recordChannel(invocationId, controller, cancellation=None):
        channel = realChannel(invocationId, controller, cancellation)
        channels.append(channel)
        return channel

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

        def newContext(self):
            return AgentContext(uuid4().hex, tmp_path)

        def run(self, context, message):
            environment = context.environment()
            invocationId = environment["OPENLIBR_INVOCATION_ID"]
            type(self).calls += 1
            if type(self).calls == 1:
                first = call(environment, "/task")
                type(self).firstTaskId = first["task"]["taskId"]
                type(self).firstResponse = call(environment, "/task", {
                    "invocationId": invocationId,
                    "payload": payload,
                    "taskId": first["task"]["taskId"],
                })
                tag = call(environment, "/task")
                call(environment, "/task", {
                    "invocationId": invocationId,
                    "payload": {"expId": tag["task"]["itemId"], "connect": []},
                    "taskId": tag["task"]["taskId"],
                })
                return AgentResult("succeeded")
            type(self).replay = call(environment, "/task", {
                "invocationId": invocationId,
                "payload": payload,
                "taskId": type(self).firstTaskId,
            })
            return AgentResult("failed")

    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )
    result = WorkflowRunner(controller).run(lambda: TwoStateExecutor())

    assert result.status == "failed"
    assert TwoStateExecutor.calls == 2
    assert TwoStateExecutor.replay == TwoStateExecutor.firstResponse
    assert len(channels) == 2
    assert channels[0] is not channels[1]


def test_receipt_snapshots_belong_to_each_controller_not_a_channel_cache(tmp_path, monkeypatch):
    from openlibr.workflows import runner as runner_module

    channels = []
    realChannel = runner_module.WorkflowChannel

    def recordChannel(invocationId, controller, cancellation=None):
        channel = realChannel(invocationId, controller, cancellation)
        channels.append(channel)
        return channel

    monkeypatch.setattr(runner_module, "WorkflowChannel", recordChannel)

    class ReplayingExecutor:
        def __init__(self):
            self.calls = 0

        def newContext(self):
            return AgentContext(uuid4().hex, tmp_path)

        def run(self, context, message):
            environment = context.environment()
            invocationId = environment["OPENLIBR_INVOCATION_ID"]
            self.calls += 1
            first = call(environment, "/task")
            response = call(environment, "/task", {
                "invocationId": invocationId,
                "payload": {"facts": [{
                    "title": "T",
                    "facts": {"environment": [], "background": "", "process": "", "results": []},
                }]},
                "taskId": first["task"]["taskId"],
            })
            replay = call(environment, "/task", {
                "invocationId": invocationId,
                "payload": {"facts": [{
                    "title": "T",
                    "facts": {"environment": [], "background": "", "process": "", "results": []},
                }]},
                "taskId": first["task"]["taskId"],
            })
            assert replay["receipt"] == response["receipt"]
            return AgentResult("failed")

    for index in (1, 2):
        controller = WorkflowController(
            KnowledgeLibrary(tmp_path / f"library{index}"),
            WorkflowRequest("add", text="raw"),
        )
        WorkflowRunner(controller).run(lambda: ReplayingExecutor())

    assert len(channels) == 2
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
        assert "not bound" in value["error"]["problem"]
        assert value["error"]["operation"] == "task --set"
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

        advance(controller)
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
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Primary, "f"),
    ], [])
    library.graph.updateTagAssociations("d", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Primary, "d"),
    ], [])
    library.save()
    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f",)))
    with WorkflowChannel("invocation", controller) as channel:
        environment = channel.environment()
        status, value = callRaw(environment, "/query", {
            "invocationId": "invocation",
            "chain": [{"command": "seek", "mode": "exp", "value": "d"}],
        })
        assert status == 422
        error = value["error"]["problem"]
        assert "SECRET" not in error
        tagText = query(environment, {"command": "seek", "mode": "tag", "value": "shared"})
        assert tagText["tag"] == {"id": "tag-shared", "name": "shared"}
        assert [item["id"] for item in tagText["experiences"]] == ["f"]
        assert "SECRET" not in repr(tagText)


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
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Primary, "f"),
    ], [])
    library.graph.updateTagAssociations("d1", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Primary, "d1"),
    ], [])
    library.graph.updateTagAssociations("d2", [], [
        TagAssociation(Tag("tag-other", "other"), RelationType.Primary, "d2"),
    ], [])
    library.save()
    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f",)))
    for payload in (
        {"expId": "f", "connect": []},
    ):
        task = controller.task()
        controller.submit(payload, task.taskId)
    advance(controller)
    task = controller.task()
    controller.submit({"questionTags": []}, task.taskId)
    advance(controller)
    task = controller.task()
    controller.submit({"noChange": True}, task.taskId)
    assert controller.action == "edit_derived"

    with WorkflowChannel("invocation", controller) as channel:
        environment = channel.environment()
        status, value = callRaw(environment, "/query", {
            "invocationId": "invocation",
            "chain": [{"command": "seek", "mode": "exp", "value": "d2"}],
        })
        assert status == 422
        assert "SECRET" not in value["error"]["problem"]
        other = query(environment, {"command": "seek", "mode": "tag", "value": "other"})
        assert other["experiences"] == []
        related = query(environment, {"command": "seek", "mode": "exp", "value": "d1"})
        assert "related body" in related["experience"]["desc"]

def askController(tmp_path, persist=None):
    return WorkflowController(
        KnowledgeLibrary(tmp_path / "library"),
        WorkflowRequest("ask", question="what applies?"),
        persist=persist,
    )


def test_ordinary_submission_errors_do_not_cancel_and_can_be_corrected(tmp_path):
    controller = askController(tmp_path)
    stop = Event()
    with WorkflowChannel("invocation", controller, cancellation=stop) as channel:
        environment = channel.environment()
        task = call(environment, "/task")
        status, value = callRaw(environment, "/task", {
            "invocationId": "invocation",
            "payload": {"wrong": 1},
            "taskId": task["task"]["taskId"],
        })
        assert status == 422
        assert value["error"]
        assert not stop.is_set()
        assert channel.fatalReason is None

        accepted = call(environment, "/task", {
            "invocationId": "invocation",
            "payload": {"abstract": "Answer.", "reference": []},
            "taskId": task["task"]["taskId"],
        })
        assert accepted["receipt"]["stateComplete"]
        assert not stop.is_set()
        assert channel.fatalReason is None


def test_observed_submit_callback_failure_signals_fatal_without_cancelling_validation(tmp_path):
    controller = askController(tmp_path)

    class FaultingObserver:
        def consumed(self, task, result):
            raise OSError("run records are no longer writable")

    stop = Event()
    wrapped = _ObservedController(controller, FaultingObserver(), stop)
    with WorkflowChannel("invocation", wrapped, cancellation=stop) as channel:
        environment = channel.environment()
        task = call(environment, "/task")
        status, _ = callRaw(environment, "/task", {
            "invocationId": "invocation",
            "payload": {"wrong": 1},
            "taskId": task["task"]["taskId"],
        })
        assert status == 422
        assert not stop.is_set()
        assert channel.fatalReason is None

        status, _ = callRaw(environment, "/task", {
            "invocationId": "invocation",
            "payload": {"abstract": "Answer.", "reference": []},
            "taskId": task["task"]["taskId"],
        })
        assert status == 500
        assert stop.is_set()
        assert channel.fatalReason == "OSError"


def test_runner_maps_channel_fatal_to_failed_and_waits_on_cancellation(tmp_path):
    def diskFull(checkpoint):
        raise OSError("disk full")

    controller = askController(tmp_path, persist=diskFull)

    class WaitingExecutor:
        elapsed = None

        def newContext(self):
            return AgentContext(uuid4().hex, tmp_path)

        def run(self, context, message):
            environment = context.environment()
            invocationId = environment["OPENLIBR_INVOCATION_ID"]
            cancellation = context.cancellation()
            assert isinstance(cancellation, Event)
            task = call(environment, "/task")
            errors = []

            def trigger():
                try:
                    status, _ = callRaw(environment, "/task", {
                        "invocationId": invocationId,
                        "payload": {"abstract": "Answer.", "reference": []},
                        "taskId": task["task"]["taskId"],
                    })
                    assert status == 500
                except BaseException as error:
                    errors.append(error)

            worker = Thread(target=trigger)
            worker.start()
            started = monotonic()
            assert cancellation.wait(timeout=5)
            type(self).elapsed = monotonic() - started
            worker.join(timeout=5)
            assert not errors, errors
            return AgentResult("cancelled")

    result = WorkflowRunner(controller).run(lambda: WaitingExecutor())

    assert result.status == "failed"
    assert "OSError" in result.reason
    assert WaitingExecutor.elapsed < 5
    assert controller.task() is not None
    assert controller.checkpoint()["controller"]["task"] is not None


def test_fatal_channel_error_cancels_real_process_without_deadline(tmp_path):
    def diskFull(checkpoint):
        raise OSError("disk full")

    controller = askController(tmp_path, persist=diskFull)
    stop = Event()
    with WorkflowChannel("invocation", controller, cancellation=stop) as channel:
        environment = channel.environment()
        task = call(environment, "/task")
        responses = []

        def trigger():
            try:
                sleep(0.2)
                responses.append(callRaw(environment, "/task", {
                    "invocationId": "invocation",
                    "payload": {"abstract": "Answer.", "reference": []},
                    "taskId": task["task"]["taskId"],
                }))
            except BaseException as error:
                responses.append(error)

        worker = Thread(target=trigger)
        worker.start()
        started = monotonic()
        execution = ProcessRunner().run(
            [sys.executable, "-u", "-c", "import time; time.sleep(30)"],
            cwd=tmp_path, environment=os.environ, input="",
            cancellation=stop.is_set,
        )
        elapsed = monotonic() - started
        worker.join(timeout=5)

    assert execution.status == "cancelled"
    assert elapsed < 5
    assert responses and isinstance(responses[0], tuple) and responses[0][0] == 500
    assert stop.is_set()
    assert channel.fatalReason == "OSError"

def test_runner_does_not_mask_channel_fatal_with_a_faulted_run_log(tmp_path):
    def diskFull(checkpoint):
        raise OSError("disk full")

    controller = askController(tmp_path, persist=diskFull)

    class FaultingRun:
        faulted = False

        def publish(self, status, **kwargs):
            if self.faulted:
                raise OSError("run records are no longer writable")

        def logger(self, owner, invocationId=None):
            run = self

            class Logger:
                def info(self, *args, **kwargs):
                    if run.faulted:
                        raise OSError("run records are no longer writable")

            return Logger()

    run = FaultingRun()

    class FatalExecutor:
        def newContext(self):
            return AgentContext(uuid4().hex, tmp_path)

        def run(self, context, message):
            environment = context.environment()
            invocationId = environment["OPENLIBR_INVOCATION_ID"]
            cancellation = context.cancellation()
            task = call(environment, "/task")
            errors = []

            def trigger():
                try:
                    status, _ = callRaw(environment, "/task", {
                        "invocationId": invocationId,
                        "payload": {"abstract": "Answer.", "reference": []},
                        "taskId": task["task"]["taskId"],
                    })
                    assert status == 500
                except BaseException as error:
                    errors.append(error)

            worker = Thread(target=trigger)
            worker.start()
            assert cancellation.wait(timeout=5)
            worker.join(timeout=5)
            assert not errors, errors
            run.faulted = True
            return AgentResult("cancelled")

    result = WorkflowRunner(controller).run(lambda: FatalExecutor(), run)

    assert result.status == "failed"
    assert "OSError" in result.reason


def test_invalid_commit_hash_is_correctable_and_does_not_cancel(tmp_path):
    controller = askController(tmp_path)
    stop = Event()
    with WorkflowChannel("invocation", controller, cancellation=stop) as channel:
        environment = channel.environment()
        status, value = callRaw(environment, "/query", {
            "invocationId": "invocation",
            "chain": [{"command": "trace", "hash": "zzzz"}],
        })
        assert status == 422
        assert value["error"]["stage"] == 1
        assert value["error"]["command"] == "trace"
        assert not stop.is_set()
        assert channel.fatalReason is None
        assert call(environment, "/task")["task"] is not None


def test_tag_and_association_views_keep_names_with_stable_ids(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f")
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("tag-topic", "主题"), RelationType.Primary, "reason"),
    ], [])
    library.save()
    controller = WorkflowController(library, WorkflowRequest("ask", question="q"))
    with WorkflowChannel("invocation", controller) as channel:
        environment = channel.environment()
        allTags = query(environment, {"command": "seek", "mode": "tags"})
        assert allTags["tags"] == [{"id": "tag-topic", "name": "主题"}]
        one = query(environment, {"command": "seek", "mode": "tag", "value": "主题"})
        assert one["tag"] == {"id": "tag-topic", "name": "主题"}
        experience = query(
            environment, {"command": "seek", "mode": "exp", "value": "f"}
        )["experience"]
        assert experience["tagAsso"] == [{
            "tag": "tag-topic", "name": "主题",
            "relation": "Primary", "reason": "reason",
        }]
