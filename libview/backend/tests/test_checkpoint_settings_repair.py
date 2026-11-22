"""A real failed workflow can resume after a LibView model repair."""

from fastapi.testclient import TestClient
from copy import deepcopy
import fcntl
import json
import os
import pytest
import shutil

from libview.app import create_app
from openlibr.agent import Agent, AgentConfigBuilder, AgentResult, Harness, ModelSpec
from openlibr.cli.knowledge import WorkflowClient
from openlibr.config import Config
from openlibr.agent.exec.environment import ExecutionEnvironment
from openlibr.logging import RunLog, _checkpointDigest
from openlibr.storage.library import KnowledgeLibrary
from openlibr.workflows.controller import WorkflowController, WorkflowRequest, requestKey
from openlibr.workflows.invocation import WorkflowInvocation


pytestmark = pytest.mark.integration


class OfflineHarness(Harness):
    name = "offline-repair"
    features = ("loopback",)

    @classmethod
    def commandOptions(cls):
        return {}

    def listModels(self):
        return [ModelSpec("vendor", "available")]

    def execute(self):
        raise AssertionError("The test uses a local Agent.run substitute")


def test_failed_add_repairs_model_and_resumes_original_task(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    agent_dir = tmp_path / "adapter"
    monkeypatch.setenv("OPENLIBR_AGENT_DIR", str(agent_dir))
    # The run itself is replaced below; no sandbox command is ever started.
    # Keep real Agent construction and model discovery independent of bwrap.
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name: "/bin/true" if name == "bwrap" else which(name))
    monkeypatch.setattr(ExecutionEnvironment, "_probe", lambda self: None)
    implementations = {OfflineHarness.name: OfflineHarness}
    config = Config(tmp_path / "config.json", {
        "harness": OfflineHarness.name,
        "model": "vendor/missing",
        "paths": {"library": str(tmp_path / "library")},
    }, implementations=implementations)
    config.save()
    AgentConfigBuilder.createFrom(agent_dir, {"provider_config": {
        "vendor": {"gateway": "http://127.0.0.1:12345/v1", "api_key": "test",
                   "models": [{"name": "missing"}, {"name": "available"}]},
    }}, impl=OfflineHarness)
    discoveries = []
    list_models = OfflineHarness.listModels

    def discover(harness):
        discoveries.append(harness.cfg.model())
        return list_models(harness)

    monkeypatch.setattr(OfflineHarness, "listModels", discover)
    request = WorkflowRequest(operation="add", text="An observation")
    first = WorkflowInvocation(config, request, implementations=implementations)
    failure = first.runAdd()
    assert (failure.status, failure.activity, failure.action) == (
        "failed", "initialize_experience", "prepare_input",
    )
    assert discoveries == [ModelSpec("vendor", "missing")]
    state_path = config.getPath("state")
    state_before = state_path.read_bytes()
    checkpoint = RunLog.readSnapshot(state_path)["checkpoint"]
    original_task = checkpoint["controller"]["task"]

    client = TestClient(create_app(config.configFile, implementations=implementations))
    view = client.get("/api/admin/settings")
    assert view.status_code == 200, view.text
    assert view.json()["editableFields"] == ["harness", "model"]
    assert view.json()["library"]["writable"] is False
    repaired = client.put("/api/admin/settings", json={
        "revision": view.json()["revision"], "patch": {"model": "vendor/available"},
    })
    assert repaired.status_code == 200, repaired.text
    assert state_path.read_bytes() == state_before
    with pytest.raises(RuntimeError, match="already been consumed"):
        first.runAdd()

    tasks = []

    def local_run(self, context, message):
        tasks.append(WorkflowClient(context.environment()).taskGet())
        return AgentResult("succeeded")

    monkeypatch.setattr(Agent, "run", local_run)
    new_config = Config.load(config.configFile, implementations=implementations)
    resumed = WorkflowInvocation(new_config, request, implementations=implementations).runAdd()
    assert resumed.status == "incomplete"
    assert discoveries == [ModelSpec("vendor", "missing"), ModelSpec("vendor", "available")]
    assert (resumed.activity, resumed.action) == (failure.activity, failure.action)
    assert len(tasks) == 1
    assert tasks[0].toDict() == original_task


def test_settings_repair_real_pending_and_rejection_boundaries(tmp_path, monkeypatch):
    config = Config(tmp_path / "config.json", {
        "model": "vendor/missing",
        "paths": {"library": str(tmp_path / "library")},
    })
    config.save()
    library = KnowledgeLibrary(config.getPath("library"))
    saved = {}
    controller = WorkflowController(
        library, WorkflowRequest("add", text="observation"),
        persist=lambda value: saved.update(checkpoint=deepcopy(value)),
    )
    def fail_install(contents):
        raise OSError("interrupted installation")
    monkeypatch.setattr(library, "install", fail_install)
    with pytest.raises(OSError):
        controller.submit({"facts": [{
            "title": "T", "cue": "C", "conclusion": "X",
            "facts": {"environment": [], "background": "b", "process": "p", "results": []},
        }]}, controller.task().taskId)
    with RunLog.open(config, "add", checkpointKey=controller.checkpointKey) as run:
        run.setCheckpoint(saved["checkpoint"])
        run.finish("failed")
    path = config.getPath("state")
    original = path.read_bytes()
    client = TestClient(create_app(config.configFile))
    view = client.get("/api/admin/settings").json()
    assert view["editableFields"] == ["harness", "model"]
    assert view["writable"] and view["blockedReason"] is None
    assert not view["library"]["writable"]
    revision = view["revision"]
    for patch in ({}, {"model": None, "logging": view["values"]["logging"]},
                  {"paths": view["values"]["paths"]}):
        response = client.put("/api/admin/settings", json={"revision": revision, "patch": patch})
        assert response.status_code == 409, response.text
    lock = path.with_name(f".{path.name}.lock")
    fd = os.open(lock, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert client.get("/api/admin/settings").json()["editableFields"] == []
        assert client.put("/api/admin/settings", json={"revision": revision, "patch": {"model": None}}).status_code == 409
    finally:
        os.close(fd)
    for mutation in ("digest", "library", "controller", "status", "identity", "empty_finalize", "orphan_commit"):
        state = json.loads(original)
        if mutation == "digest":
            state["checkpointDigest"] = "invalid"
        elif mutation == "status":
            state["status"] = "unknown"
        else:
            if mutation == "library":
                state["checkpoint"]["libraryRoot"] = str(tmp_path / "other")
            elif mutation == "controller":
                state["checkpoint"]["pending"]["desired"]["derivedVisible"] = "invalid"
            elif mutation == "identity":
                state["operation"] = "ask"
            elif mutation == "empty_finalize":
                state["checkpoint"]["finalize"] = {}
            else:
                state["checkpoint"]["commit"] = {"committed": True}
            state["checkpointDigest"] = _checkpointDigest(state["checkpoint"])
        path.write_text(json.dumps(state), encoding="utf-8")
        bad = client.get("/api/admin/settings").json()
        assert bad["editableFields"] == [] and not bad["writable"] and bad["blockedReason"]
        assert client.put("/api/admin/settings", json={"revision": revision, "patch": {"model": None}}).status_code == 409
    path.write_bytes(original)
    response = client.put("/api/admin/settings", json={"revision": revision, "patch": {"model": None}})
    assert response.status_code == 200, response.text
    assert response.json()["revision"] != revision
    assert path.read_bytes() == original
    stale = client.put("/api/admin/settings", json={"revision": revision, "patch": {"model": None}})
    assert stale.status_code == 409


def test_settings_reject_forged_finalization_checkpoint(tmp_path):
    config = Config(tmp_path / "config.json", {
        "paths": {"library": str(tmp_path / "library")},
    })
    config.save()
    library = KnowledgeLibrary(config.getPath("library"))
    request = WorkflowRequest("add", text="raw material")
    key = requestKey(request)
    with RunLog.open(config, "add", checkpointKey=key) as run:
        controller = WorkflowController(
            library, request, persist=run.setCheckpoint, checkpointKey=key,
        )
        while not controller.finished:
            task = controller.task()
            if task is None:
                controller.confirmStateEnd()
                controller.advanceState()
                continue
            payloads = {
                "prepare_input": {"facts": [{
                    "title": "T", "cue": "C", "conclusion": "X",
                    "facts": {"environment": [], "background": "b", "process": "p", "results": []},
                }]},
                "tag_fact": {"expId": task.itemId, "connect": []},
                "judge_current": {"questionTags": []},
                "reorganize_tags": {"noChange": True},
                "edit_derived": {"create": [], "update": [], "delete": []},
                "tag_derived": {"changes": []},
                "tag_facts": {"changes": []},
                "edit_description": {"changes": []},
            }
            controller.submit(payloads[task.action], task.taskId)
        controller.prepareFinalize({
            "status": "succeeded", "activity": controller.activity,
            "action": controller.action, "answer": None,
            "counts": controller.counts(), "reason": None,
        })
        run.finish("failed")
    state = RunLog.readSnapshot(config.getPath("state"))
    checkpoint = state["checkpoint"]
    WorkflowController.validateCheckpointStructure(checkpoint, library.root)
    client = TestClient(create_app(config.configFile))
    view = client.get("/api/admin/settings").json()
    assert view["writable"]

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
        damaged = deepcopy(state)
        damaged["checkpoint"] = bad
        damaged["checkpointDigest"] = _checkpointDigest(bad)
        config.getPath("state").write_text(json.dumps(damaged), encoding="utf-8")
        assert not client.get("/api/admin/settings").json()["writable"]
        response = client.put("/api/admin/settings", json={
            "revision": view["revision"], "patch": {"model": None},
        })
        assert response.status_code == 409
