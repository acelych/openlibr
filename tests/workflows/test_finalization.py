"""Finalization phases and library commit outcomes through the CLI adapter."""

import json
import os
from copy import deepcopy
from pathlib import Path
import subprocess

import pytest

from openlibr import Config
from openlibr.agent import AgentConfigBuilder, AgentContext, AgentResult
from openlibr.agent.harness.entry import OpenCodeHarness
from openlibr.cli.knowledge import taskGet, taskSet
from openlibr.cli.workflows import WorkflowInvocation
from openlibr.logging import RunLog, RunLogError
from openlibr.storage.library import KnowledgeLibrary, LibraryGitError
from openlibr.workflows.controller import (
    SubmissionResult, WorkflowController, WorkflowError, WorkflowRequest,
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
    monkeypatch.setenv("OPENLIBR_AGENT_DIR", str(tmp_path / "agent"))


def writeAgentConfig(tmp_path):
    directory = Path(os.environ["OPENLIBR_AGENT_DIR"])
    AgentConfigBuilder.createFrom(directory, {"provider_config": {}}, impl=OpenCodeHarness)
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

    def close(self):
        pass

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
    return WorkflowInvocation(config, request).runAdd()


def test_public_invocation_owns_lifecycle_and_does_not_accept_run(tmp_path):
    config = Config.load(tmp_path / "config.json")
    request = WorkflowRequest("add", text="raw material")
    invocation = WorkflowInvocation(config, request)
    for name in ("run", "requestKey", "bind", "prepare"):
        assert not hasattr(invocation, name)
    with pytest.raises(TypeError):
        WorkflowInvocation(config, request, None)


@pytest.mark.parametrize("failure", ["missing_config", "unsupported_tool"])
def test_initial_agent_failure_keeps_checkpoint_and_same_request_recovers(
    tmp_path, monkeypatch, failure,
):
    config = configured(tmp_path)
    agent_file = Path(os.environ["OPENLIBR_AGENT_DIR"]) / "config.json"
    document = agent_file.read_bytes()
    original_options = OpenCodeHarness.commandOptions
    if failure == "missing_config":
        agent_file.unlink()
    else:
        monkeypatch.setattr(OpenCodeHarness, "commandOptions", classmethod(lambda cls: None))
    request = WorkflowRequest("add", text="raw material")
    result = execute(config, request)
    assert (result.status, result.activity, result.action) == (
        "failed", "initialize_experience", "prepare_input",
    )
    snapshot = RunLog.readSnapshot(config.getPath("state"))
    assert snapshot["checkpoint"]["controller"]["stateComplete"] is False
    assert snapshot["activity"] == result.activity
    assert snapshot["action"] == result.action
    if failure == "missing_config":
        agent_file.write_bytes(document)
    else:
        monkeypatch.setattr(OpenCodeHarness, "commandOptions", original_options)
    monkeypatch.setattr(AgentConfigBuilder, "validate", lambda self: None)
    monkeypatch.setattr(
        "openlibr.workflows.invocation.Agent",
        lambda *args, **kwargs: InProcessAgent(tmp_path / "work"),
    )
    resumed = execute(config, request)
    assert resumed.status == "succeeded"
    assert _commitCount(config.getPath("library")) == 1
    assert not config.getPath("state").exists()


def test_initial_checkpoint_publication_failure_stops_before_agent_and_knowledge(
    tmp_path, monkeypatch,
):
    config = configured(tmp_path)
    def fail(self, checkpoint, **kwargs):
        raise RunLogError("initial checkpoint publication failed")
    def unexpected(*args, **kwargs):
        raise AssertionError("Agent must not start before checkpoint publication")
    monkeypatch.setattr(RunLog, "setCheckpoint", fail)
    monkeypatch.setattr("openlibr.workflows.invocation.Agent", unexpected)
    with pytest.raises(RunLogError, match="initial checkpoint publication failed"):
        execute(config, WorkflowRequest("add", text="raw material"))
    library = config.getPath("library")
    assert not (library / "fact.jsonl").exists() or not (library / "fact.jsonl").read_bytes()
    assert _commitCount(library) == 0


def test_run_lock_conflict_does_not_create_library_or_run_records(tmp_path):
    from openlibr.logging import RunAlreadyActive

    config = configured(tmp_path)
    with RunLog.maintenance(config):
        with pytest.raises(RunAlreadyActive):
            execute(config, WorkflowRequest("add", text="raw material"))
        assert not config.getPath("library").exists()
        assert not config.getPath("state").exists()
        assert not config.getPath("logs").exists()


@pytest.mark.parametrize("failure", ["missing_config", "unsupported_tool"])
def test_cli_initial_agent_failure_and_recovery(tmp_path, monkeypatch, capsys, failure):
    from openlibr.cli.main import main

    config = configured(tmp_path)
    agent_file = Path(os.environ["OPENLIBR_AGENT_DIR"]) / "config.json"
    document = agent_file.read_bytes()
    with monkeypatch.context() as broken:
        if failure == "missing_config":
            agent_file.unlink()
        else:
            broken.setattr(OpenCodeHarness, "commandOptions", classmethod(lambda cls: None))
        assert main(["--config", str(config.configFile), "add", "raw material"]) == 1
        error = capsys.readouterr().err
        assert "initialize_experience" in error and "prepare_input" in error
        snapshot = RunLog.readSnapshot(config.getPath("state"))
        assert snapshot["checkpoint"]["controller"]["stateComplete"] is False
    if failure == "missing_config":
        agent_file.write_bytes(document)
    monkeypatch.setattr(AgentConfigBuilder, "validate", lambda self: None)
    monkeypatch.setattr(
        "openlibr.workflows.invocation.Agent",
        lambda *args, **kwargs: InProcessAgent(tmp_path / "work"),
    )
    assert main(["--config", str(config.configFile), "add", "raw material"]) == 0
    assert _commitCount(config.getPath("library")) == 1
    assert not config.getPath("state").exists()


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
    with pytest.raises(RunLogError, match="simulated phase publish failure"):
        WorkflowInvocation(config, request).runAdd()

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
    (Path(os.environ["OPENLIBR_AGENT_DIR"]) / "config.json").unlink()
    monkeypatch.setattr(Config, "harnessImplementation", must_not_build)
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
    with pytest.raises(OSError, match="simulated crash after commit"):
        WorkflowInvocation(config, request).runAdd()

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


def test_finalization_checkpoint_rejects_forgery_before_git(tmp_path, monkeypatch):
    from openlibr.logging import _checkpointDigest

    config = configured(tmp_path)
    monkeypatch.setattr("openlibr.workflows.invocation.Agent", lambda *args, **kwargs: InProcessAgent(tmp_path))
    real_finalize = KnowledgeLibrary.finalizeIteration
    monkeypatch.setattr(KnowledgeLibrary, "finalizeIteration", lambda *args: (_ for _ in ()).throw(LibraryGitError("stop")))
    request = WorkflowRequest("add", text="raw material")
    assert execute(config, request).status == "failed"
    state = RunLog.readSnapshot(config.getPath("state"))
    checkpoint = state["checkpoint"]
    library = KnowledgeLibrary(config.getPath("library"))
    WorkflowController.validateCheckpointStructure(checkpoint, library.root)
    mutations = [
        lambda c: c.update(finalize={}),
        lambda c: c.update(finalize=None, commit={"committed": True}),
        lambda c: c["controller"].update(finished=False),
        lambda c: c["controller"].update(stateComplete=False),
        lambda c: c.update(pending={}),
        lambda c: c["finalize"].update(baseVersion="a" * 40),
        lambda c: c["finalize"]["baseKnowledge"].update({"fact.jsonl": "tampered"}),
        lambda c: c["finalize"]["snapshot"].update({"fact.jsonl": "tampered"}),
        lambda c: c["finalize"].update(reservedResourceIds=["forged"]),
        lambda c: c["finalize"].update(message="forged"),
        lambda c: c["finalize"]["result"]["counts"].update(checkedFactCount=999),
        lambda c: c["finalize"]["result"].update(answer={"forged": True}),
        lambda c: c.update(commit={"committed": True}),
        lambda c: c.update(commit={"committed": True, "commit": None, "parent": None,
                                   "tree": None, "files": ["fact.jsonl"]}),
    ]
    for mutate in mutations:
        bad = deepcopy(checkpoint)
        mutate(bad)
        with pytest.raises(WorkflowError):
            WorkflowController.validateCheckpointStructure(bad, library.root)
        with pytest.raises(WorkflowError):
            WorkflowInvocation(config, request)._finishCheckpoint(library, bad)
    marker = real_finalize(library, checkpoint["finalize"])
    marked = deepcopy(checkpoint)
    marked["commit"] = {**marker, "committed": True}
    WorkflowController.validateCheckpointStructure(marked, library.root)
    marked["commit"]["commit"] = "f" * 40
    invocation = WorkflowInvocation(config, request)
    from types import SimpleNamespace
    invocation._runlog = SimpleNamespace(checkpointKey=checkpoint["key"])
    monkeypatch.setattr(invocation, "_publishFinalizing", lambda *args, **kwargs: None)
    monkeypatch.setattr(KnowledgeLibrary, "finalizeIteration", real_finalize)
    with pytest.raises(WorkflowError, match="does not match Git"):
        invocation._finishCheckpoint(library, marked)

    bad = deepcopy(checkpoint)
    bad.update(finalize=None, commit={"committed": True})
    state["checkpoint"] = bad
    state["checkpointDigest"] = _checkpointDigest(bad)
    config.getPath("state").write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(WorkflowError):
        execute(config, request)
    assert RunLog.readSnapshot(config.getPath("state"))["checkpoint"] == bad


def test_recorded_git_marker_rejects_head_rollback_without_writes(tmp_path, monkeypatch):
    config = configured(tmp_path)
    monkeypatch.setattr(AgentConfigBuilder, "validate", lambda self: None)
    monkeypatch.setattr(
        "openlibr.workflows.invocation.Agent",
        lambda *args, **kwargs: InProcessAgent(tmp_path / "work"),
    )
    assert execute(config, WorkflowRequest("add", text="first")).status == "succeeded"
    root = config.getPath("library")
    base = KnowledgeLibrary(root).version()
    monkeypatch.setitem(FACT, "title", "second fact")
    original = WorkflowController.recordCommit

    def crash_after_record(self, marker):
        original(self, marker)
        raise OSError("crash after marker publication")

    monkeypatch.setattr(WorkflowController, "recordCommit", crash_after_record)
    request = WorkflowRequest("add", text="second")
    with pytest.raises(OSError, match="crash after marker"):
        execute(config, request)
    checkpoint = RunLog.readSnapshot(config.getPath("state"))["checkpoint"]
    marker = checkpoint["commit"]
    assert marker["committed"] and marker["parent"] == base
    assert _commitCount(root) == 2
    subprocess.run(["git", "-C", str(root), "reset", "--soft", base], check=True)
    before_head = KnowledgeLibrary(root).version()
    before_index = (root / ".git" / "index").read_bytes()
    before_count = _commitCount(root)
    forged = {**marker, "commit": None, "tree": subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD^{tree}"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()}
    assert not KnowledgeLibrary(root).verifyCommittedIteration(checkpoint["finalize"], forged)
    before_objects = subprocess.run(
        ["git", "-C", str(root), "cat-file", "--batch-all-objects", "--batch-check=%(objectname) %(objecttype)"],
        check=True, capture_output=True, text=True,
    ).stdout
    with pytest.raises(WorkflowError, match="does not match Git"):
        execute(config, request)
    assert KnowledgeLibrary(root).version() == before_head == base
    assert (root / ".git" / "index").read_bytes() == before_index
    assert _commitCount(root) == before_count
    after_objects = subprocess.run(
        ["git", "-C", str(root), "cat-file", "--batch-all-objects", "--batch-check=%(objectname) %(objecttype)"],
        check=True, capture_output=True, text=True,
    ).stdout
    assert after_objects == before_objects
    assert RunLog.readSnapshot(config.getPath("state"))["checkpoint"]["commit"] == marker


def test_recorded_git_marker_verifies_ancestors_and_no_change(tmp_path):
    legacy = KnowledgeLibrary(tmp_path / "legacy")
    empty = legacy.contents()
    legacy_finalize = {"baseVersion": None, "baseKnowledge": empty,
                       "snapshot": empty, "message": "legacy noop"}
    legacy_marker = {**legacy.finalizeIteration(legacy_finalize), "committed": True}
    assert legacy.verifyCommittedIteration(legacy_finalize, legacy_marker)
    assert not (legacy.root / ".git").exists()
    library = KnowledgeLibrary(tmp_path / "library")
    library.graph.createExperienceBuilder().createFactual("f1", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "one", "cue": "C", "conclusion": "X"})
    library.save()
    first = library.finalizeIteration({
        "baseVersion": None, "snapshot": library.contents(), "message": "first",
    })
    baseline = library.contents()
    noop = {"baseVersion": first["commit"], "baseKnowledge": baseline,
            "snapshot": baseline, "message": "noop"}
    no_marker = {**library.finalizeIteration(noop), "committed": True}
    assert library.verifyCommittedIteration(noop, no_marker)
    library.graph.createExperienceBuilder().createFactual("f2", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "two", "cue": "C", "conclusion": "X"})
    library.save()
    second = {"baseVersion": first["commit"], "baseKnowledge": baseline,
              "snapshot": library.contents(), "message": "second"}
    marker = {**library.finalizeIteration(second), "committed": True}
    assert not library.verifyCommittedIteration(second, no_marker)
    assert library.verifyCommittedIteration(second, marker)
    for field, value in (("tree", "f" * 40), ("commit", "f" * 40),
                         ("parent", None), ("files", [])):
        assert not library.verifyCommittedIteration(second, {**marker, field: value})
    assert not library.verifyCommittedIteration({**second, "message": "wrong"}, marker)
    # A later commit may be HEAD while the recorded commit remains in bounded history.
    subprocess.run(
        ["git", "-C", str(library.root), "-c", "user.name=T", "-c", "user.email=t@example.com",
         "commit", "--allow-empty", "-m", "later"], check=True, capture_output=True,
    )
    assert library.verifyCommittedIteration(second, marker)
    assert not library.verifyCommittedIteration(noop, no_marker)
