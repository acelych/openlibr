"""Finalization phases and library commit outcomes through the CLI adapter."""

import json
import os
from pathlib import Path
import subprocess

import pytest

from openlibr import Config
from openlibr.agent import AgentConfig, AgentContext, AgentResult
from openlibr.agent.harness.entry import OpenCodeHarness
from openlibr.cli.knowledge import taskGet, taskSet
from openlibr.cli.workflows import WorkflowInvocation
from openlibr.logging import RunLog, RunLogError
from openlibr.storage.library import KnowledgeLibrary, LibraryGitError
from openlibr.workflows.controller import (
    SubmissionResult, WorkflowController, WorkflowRequest,
)


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def runFromTemporaryDirectory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


FACT = {
    "title": "T", "cue": "C", "conclusion": "X",
    "facts": {"environment": [], "background": "b", "process": "p", "results": []},
}


@pytest.fixture(autouse=True)
def agentHome(monkeypatch, tmp_path):
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(tmp_path / "agent"))


def writeAgentConfig(tmp_path):
    directory = Path(os.environ[AgentConfig.ENVIRONMENT])
    AgentConfig.createFrom(directory, {}, impl=OpenCodeHarness)
    return directory


def configured(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"library": str(tmp_path / "library")}})
    config.save()
    writeAgentConfig(tmp_path)
    return config


def _commitCount(root):
    value = subprocess.run(
        ["git", "-C", str(root), "rev-list", "--count", "HEAD"],
        capture_output=True, text=True,
    ).stdout.strip()
    return int(value) if value else 0


def _gitStatus(root):
    return subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain", "--", "tag.jsonl", "fact.jsonl", "deriv.jsonl"],
        capture_output=True, text=True,
    ).stdout


class InProcessAgent:
    """Drive the task routes in process so no CLI subprocess is required."""

    def __init__(self, base, shared=None):
        self.base = base
        self.shared = shared if shared is not None else {"factualId": None}

    @property
    def factualId(self):
        return self.shared["factualId"]

    @factualId.setter
    def factualId(self, value):
        self.shared["factualId"] = value

    def newContext(self):
        return AgentContext("finalization")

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
            self.factualId = task.itemId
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


class NoChangeAgent(InProcessAgent):
    def _payload(self, task):
        action = task.action
        if action == "prepare_input":
            return {"facts": [FACT]}
        if action == "tag_fact":
            return {"expId": task.itemId, "connect": []}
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


def execute(config, request):
    invocation = WorkflowInvocation(config, request).prepare()
    with RunLog.open(
        config, request.operation, checkpointKey=invocation.requestKey,
    ) as run:
        result = invocation.bind(run).runAdd()
        if result.status == "succeeded":
            run.finish("succeeded")
        else:
            run.finish("failed", reason={"code": f"workflow_{result.status}"})
        return result


def test_finalization_publishes_each_phase_before_its_action(tmp_path, monkeypatch):
    config = configured(tmp_path)
    agent = InProcessAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.workflows.invocation.Agent", lambda *args, **kwargs: agent)
    observed = {}

    def capture(phase):
        snapshot = RunLog.readSnapshot(config.getPath("state"))
        observed[phase] = {
            "status": snapshot["status"],
            "phase": snapshot["current"]["processingStage"],
            "activity": snapshot["activity"],
            "action": snapshot["action"],
            "progress": snapshot["progress"],
            "invocationId": snapshot["current"].get("invocationId"),
        }

    realPrepare = WorkflowController.prepareFinalize

    def prepare(self, result):
        capture("preparing_commit")
        return realPrepare(self, result)

    monkeypatch.setattr(WorkflowController, "prepareFinalize", prepare)

    realFinalize = KnowledgeLibrary.finalizeIteration

    def finalize(self, finalize):
        capture("committing_knowledge")
        return realFinalize(self, finalize)

    monkeypatch.setattr(KnowledgeLibrary, "finalizeIteration", finalize)

    realRecord = WorkflowController.recordCommit

    def record(self, marker):
        capture("confirming_commit")
        return realRecord(self, marker)

    monkeypatch.setattr(WorkflowController, "recordCommit", record)

    result = execute(config, WorkflowRequest("add", text="raw material"))
    assert result.status == "succeeded"
    expectedCounts = {
        "markedTagCount": 0, "pendingFactCount": 0,
        "checkedFactCount": 1, "scopeIteration": 1,
    }
    for phase in ("preparing_commit", "committing_knowledge", "confirming_commit"):
        assert observed[phase]["status"] == "finalizing"
        assert observed[phase]["phase"] == phase
        assert observed[phase]["activity"] == "edit_facts"
        assert observed[phase]["action"] == "edit_description"
        assert observed[phase]["progress"] == expectedCounts
        assert observed[phase]["invocationId"] is None
    assert not config.getPath("state").exists()
    assert _commitCount(config.getPath("library")) == 1


def test_finalization_publish_failure_blocks_the_guarded_action(tmp_path, monkeypatch):
    config = configured(tmp_path)
    agent = InProcessAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.workflows.invocation.Agent", lambda *args, **kwargs: agent)

    realPublish = RunLog.publish

    def failCommitting(self, status, **kwargs):
        if status == "finalizing" and kwargs.get("trigger") == "committing_knowledge":
            raise RunLogError("simulated phase publish failure")
        return realPublish(self, status, **kwargs)

    monkeypatch.setattr(RunLog, "publish", failCommitting)

    called = {"finalize": False}
    realFinalize = KnowledgeLibrary.finalizeIteration

    def spy(self, finalize):
        called["finalize"] = True
        return realFinalize(self, finalize)

    monkeypatch.setattr(KnowledgeLibrary, "finalizeIteration", spy)

    request = WorkflowRequest("add", text="raw material")
    invocation = WorkflowInvocation(config, request).prepare()
    with pytest.raises(RunLogError, match="simulated phase publish failure"):
        with RunLog.open(
            config, request.operation, checkpointKey=invocation.requestKey,
        ) as run:
            invocation.bind(run).runAdd()

    assert called["finalize"] is False
    snapshot = RunLog.readSnapshot(config.getPath("state"))
    assert snapshot["status"] == "failed"
    assert snapshot["activity"] == "edit_facts"
    assert snapshot["action"] == "edit_description"
    assert snapshot["current"] == {"processingStage": "preparing_commit"}
    assert snapshot["progress"]["checkedFactCount"] == 1
    assert _commitCount(config.getPath("library")) == 0


def test_commit_failure_retry_only_commits_and_never_reruns_business(tmp_path, monkeypatch):
    config = configured(tmp_path)
    agent = InProcessAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.workflows.invocation.Agent", lambda *args, **kwargs: agent)
    real = KnowledgeLibrary.finalizeIteration
    failed = {"once": False}
    observedRetry = {}

    def flaky(self, finalize):
        if not failed["once"]:
            failed["once"] = True
            raise LibraryGitError("simulated git failure")
        snapshot = RunLog.readSnapshot(config.getPath("state"))
        observedRetry["committing"] = {
            "status": snapshot["status"],
            "phase": snapshot["current"]["processingStage"],
            "activity": snapshot["activity"],
            "action": snapshot["action"],
        }
        return real(self, finalize)

    monkeypatch.setattr(KnowledgeLibrary, "finalizeIteration", flaky)
    request = WorkflowRequest("add", text="raw material")
    result = execute(config, request)
    assert result.status == "failed"
    state = json.loads(config.getPath("state").read_text())
    assert state["checkpoint"]["finalize"] is not None
    snapshot = RunLog.readSnapshot(config.getPath("state"))
    assert snapshot["status"] == "failed"
    assert snapshot["activity"] == "edit_facts"
    assert snapshot["action"] == "edit_description"
    assert snapshot["current"] == {"processingStage": "committing_knowledge"}
    assert snapshot["progress"]["checkedFactCount"] == 1
    library = config.getPath("library")
    assert _commitCount(library) == 0
    assert all((library / name).is_file() for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl"))

    def must_not_build(*args, **kwargs):
        raise AssertionError("retry must not start another business Agent")

    realSetCheckpoint = RunLog.setCheckpoint

    def captureMarker(self, checkpoint, **kwargs):
        if isinstance(checkpoint, dict) and (checkpoint.get("commit") or {}).get("committed") is True:
            snapshot = RunLog.readSnapshot(self.state_file)
            observedRetry["confirming"] = {
                "status": snapshot["status"],
                "phase": snapshot["current"]["processingStage"],
                "activity": snapshot["activity"],
                "action": snapshot["action"],
            }
        return realSetCheckpoint(self, checkpoint, **kwargs)

    monkeypatch.setattr(RunLog, "setCheckpoint", captureMarker)
    monkeypatch.setattr("openlibr.workflows.invocation.Agent", must_not_build)
    result = execute(config, request)
    assert result.status == "succeeded"
    assert observedRetry["committing"] == {
        "status": "finalizing", "phase": "committing_knowledge",
        "activity": "edit_facts", "action": "edit_description",
    }
    assert observedRetry["confirming"] == {
        "status": "finalizing", "phase": "confirming_commit",
        "activity": "edit_facts", "action": "edit_description",
    }
    assert _commitCount(library) == 1
    assert _gitStatus(library) == ""
    assert not config.getPath("state").exists()


def test_crash_after_commit_before_checkpoint_cleanup_does_not_duplicate_version(
    tmp_path, monkeypatch,
):
    config = configured(tmp_path)
    agent = InProcessAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.workflows.invocation.Agent", lambda *args, **kwargs: agent)

    def crashAfterCommit(self, marker):
        raise OSError("simulated crash after commit")

    monkeypatch.setattr(WorkflowController, "recordCommit", crashAfterCommit)
    request = WorkflowRequest("add", text="raw material")
    invocation = WorkflowInvocation(config, request).prepare()
    with pytest.raises(OSError, match="simulated crash after commit"):
        with RunLog.open(
            config, request.operation, checkpointKey=invocation.requestKey,
        ) as run:
            invocation.bind(run).runAdd()

    state = json.loads(config.getPath("state").read_text())
    assert state["checkpoint"]["finalize"] is not None
    assert "committed" not in (state["checkpoint"].get("commit") or {})
    snapshot = RunLog.readSnapshot(config.getPath("state"))
    assert snapshot["status"] == "failed"
    assert snapshot["activity"] == "edit_facts"
    assert snapshot["action"] == "edit_description"
    assert snapshot["current"] == {"processingStage": "confirming_commit"}
    assert snapshot["progress"]["checkedFactCount"] == 1
    library = config.getPath("library")
    assert _commitCount(library) == 1
    assert _gitStatus(library) == ""

    def must_not_build(*args, **kwargs):
        raise AssertionError("committed retry must not run business work")

    monkeypatch.setattr("openlibr.workflows.invocation.Agent", must_not_build)
    result = execute(config, request)
    assert result.status == "succeeded"
    assert _commitCount(library) == 1
    assert not config.getPath("state").exists()


def test_successful_iteration_without_jsonl_change_makes_no_empty_commit(tmp_path, monkeypatch):
    config = configured(tmp_path)
    library = KnowledgeLibrary(config.getPath("library"))
    library.graph.createExperienceBuilder().createFactual("factual-1", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "T", "cue": "C", "conclusion": "X"})
    library.save()
    library.finalizeIteration({
        "baseVersion": None, "snapshot": library.serialize(), "message": "baseline",
    })
    before = library.contents()
    assert _commitCount(library.root) == 1

    agent = NoChangeAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.workflows.invocation.Agent", lambda *args, **kwargs: agent)
    result = execute(config, WorkflowRequest("merge", mergeIds=("factual-1",)))
    assert result.status == "succeeded"
    assert _commitCount(library.root) == 1
    assert KnowledgeLibrary(library.root).contents() == before
    assert not config.getPath("state").exists()


def test_library_is_reloaded_after_the_writer_lock_before_base_version(tmp_path, monkeypatch):
    from contextlib import contextmanager

    config = configured(tmp_path)
    library = KnowledgeLibrary(config.getPath("library"))
    library.graph.createExperienceBuilder().createFactual("factual-1", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "T", "cue": "C", "conclusion": "X"})
    library.save()
    library.finalizeIteration({
        "baseVersion": None, "snapshot": library.serialize(), "message": "baseline",
    })
    originalLock = KnowledgeLibrary.lock

    @contextmanager
    def competingCommitBeforeLock(self):
        other = KnowledgeLibrary(self.root)
        other.graph.createExperienceBuilder().createFactual("factual-2", {
            "environment": [], "background": "b", "process": "p", "results": [],
        }, {"title": "T2", "cue": "C2", "conclusion": "X2"})
        other.save()
        other.finalizeIteration({
            "baseVersion": other.version(),
            "snapshot": other.serialize(),
            "message": "other config iteration",
        })
        with originalLock(self) as value:
            yield value

    monkeypatch.setattr(KnowledgeLibrary, "lock", competingCommitBeforeLock)
    agent = NoChangeAgent(tmp_path / "work")
    monkeypatch.setattr("openlibr.workflows.invocation.Agent", lambda *args, **kwargs: agent)
    result = execute(config, WorkflowRequest("merge", mergeIds=("factual-1",)))
    assert result.status == "succeeded"
    assert _commitCount(library.root) == 2
    loaded = [
        json.loads(line) for line in (library.root / "fact.jsonl").read_text().splitlines()
    ]
    ids = {next(iter(record)) for record in loaded}
    assert ids == {"factual-1", "factual-2"}
