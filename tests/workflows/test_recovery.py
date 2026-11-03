"""Durable workflow checkpoints: journal recovery, permissions and endings."""

from copy import deepcopy
import json
import os

import pytest

from openlibr.core import RelationType, Tag, TagAssociation
from openlibr.storage.library import KnowledgeLibrary
from openlibr.workflows.controller import WorkflowController, WorkflowError, WorkflowRequest


pytestmark = pytest.mark.integration


FACT = {
    "title": "T", "cue": "C", "conclusion": "X",
    "facts": {"environment": [], "background": "b", "process": "p", "results": []},
}


def addFact(library, expId="f", title=None):
    library.graph.createExperienceBuilder().createFactual(expId, {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": title or f"Title {expId}", "cue": "C", "conclusion": "X"})


def addDerived(library, expId="d"):
    library.graph.createExperienceBuilder().createDerived(expId, {
        "title": "D", "cue": "DC", "conclusion": "c", "desc": "body",
    })


def memoryStore():
    holder = {}

    def persist(checkpoint):
        holder["checkpoint"] = deepcopy(checkpoint)

    return holder, persist


def failingStore():
    holder = {}
    state = {"fail": False}

    def persist(checkpoint):
        if state["fail"]:
            raise OSError("state unavailable")
        holder["checkpoint"] = deepcopy(checkpoint)

    return holder, state, persist


def finishMerge(library, persist):
    controller = WorkflowController(
        library, WorkflowRequest("merge", mergeIds=("f",)), persist=persist,
    )
    controller.submit({"expId": "f", "connect": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    controller.submit({"questionTags": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    controller.submit({"noChange": True}, controller.task().taskId)
    controller.submit({}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    controller.submit({"changes": []}, controller.task().taskId)
    controller.submit({"changes": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    controller.submit({"changes": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    assert controller.finished
    return controller


def test_crash_between_the_two_jsonl_writes_rolls_forward_once(tmp_path, monkeypatch):
    library = KnowledgeLibrary(tmp_path / "library")
    holder, persist = memoryStore()
    controller = WorkflowController(
        library, WorkflowRequest("add", text="raw"), persist=persist,
    )
    task = controller.task()
    original = library.install
    calls = {"count": 0}

    def partial(contents):
        if calls["count"] == 0:
            calls["count"] += 1
            library.root.mkdir(parents=True, exist_ok=True)
            library._writeText(library.factFile, contents["fact.jsonl"])
            raise OSError("crash after fact.jsonl")
        return original(contents)

    monkeypatch.setattr(library, "install", partial)
    with pytest.raises(OSError, match="crash after"):
        controller.submit({"facts": [FACT]}, task.taskId)

    checkpoint = holder["checkpoint"]
    assert checkpoint["pending"] is not None
    factId = next(iter(json.loads(
        checkpoint["pending"]["desiredKnowledge"]["fact.jsonl"]
    )))
    assert factId in (tmp_path / "library" / "fact.jsonl").read_text()

    recoveredLibrary = KnowledgeLibrary(tmp_path / "library")
    recoveredHolder, recoveredPersist = memoryStore()
    recovered = WorkflowController.recover(
        recoveredLibrary, WorkflowRequest("add", text="raw"), checkpoint,
        persist=recoveredPersist,
    )
    assert recovered.action == "tag_fact"
    assert recovered.checkpoint()["pending"] is None
    assert recoveredHolder["checkpoint"]["pending"] is None
    assert recoveredLibrary.graph.getExperience(factId).title == "T"
    # The receipt is part of the desired checkpoint: replaying the consumed
    # task returns the old result and does not create factual-2.
    replay = recovered.submit({"facts": [FACT]}, task.taskId)
    assert replay.text == f"已创建 1 条事实：《T》（{factId}）。"
    assert len(recoveredLibrary.graph.getExperiences()) == 1


def test_knowledge_written_but_checkpoint_transition_missing_is_not_double_applied(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    holder = {}
    calls = {"count": 0}

    def persist(checkpoint):
        calls["count"] += 1
        if calls["count"] == 1:
            holder["checkpoint"] = deepcopy(checkpoint)
        else:
            raise OSError("checkpoint after knowledge failed")

    controller = WorkflowController(
        library, WorkflowRequest("add", text="raw"), persist=persist,
    )
    task = controller.task()
    with pytest.raises(OSError, match="after knowledge"):
        controller.submit({"facts": [FACT]}, task.taskId)

    # The desired JSONL is already installed; the journal still says the
    # program operation was not marked consumed.
    factId = next(iter(json.loads(
        (tmp_path / "library" / "fact.jsonl").read_text()
    )))
    assert factId in (tmp_path / "library" / "fact.jsonl").read_text()
    with pytest.raises(WorkflowError, match="incomplete|retry"):
        controller.task()
    with pytest.raises(WorkflowError, match="incomplete|retry"):
        controller.submit({"facts": [FACT]}, task.taskId)
    recoveredLibrary = KnowledgeLibrary(tmp_path / "library")
    recoveredHolder, recoveredPersist = memoryStore()
    recovered = WorkflowController.recover(
        recoveredLibrary, WorkflowRequest("add", text="raw"), holder["checkpoint"],
        persist=recoveredPersist,
    )
    assert len(recoveredLibrary.graph.getExperiences()) == 1
    assert recoveredLibrary.graph.getExperience(factId).title == "T"
    assert recovered.submit({"facts": [FACT]}, task.taskId).text == f"已创建 1 条事实：《T》（{factId}）。"
    assert len(recoveredLibrary.graph.getExperiences()) == 1


def test_checkpoint_failure_before_install_consumes_nothing(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    calls = {"count": 0}

    def persist(checkpoint):
        calls["count"] += 1
        raise OSError("journal unavailable")

    controller = WorkflowController(
        library, WorkflowRequest("add", text="raw"), persist=persist,
    )
    task = controller.task()
    with pytest.raises(OSError, match="journal unavailable"):
        controller.submit({"facts": [FACT]}, task.taskId)
    assert library.graph.getExperiences() == []
    assert controller.task().taskId == task.taskId
    assert controller.counts()["checkedFactCount"] == 0
    factFile = tmp_path / "library" / "fact.jsonl"
    assert not factFile.exists() or factFile.read_text() == ""


def test_external_library_change_and_different_request_are_rejected(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    holder, persist = memoryStore()
    controller = WorkflowController(
        library, WorkflowRequest("add", text="raw"), persist=persist,
    )
    task = controller.task()
    controller.submit({"facts": [FACT]}, task.taskId)
    checkpoint = holder["checkpoint"]

    with pytest.raises(WorkflowError, match="different request"):
        WorkflowController.recover(
            KnowledgeLibrary(tmp_path / "library"),
            WorkflowRequest("add", text="other"), checkpoint,
        )

    extra = {
        "external": {
            "title": "External", "cue": "", "conclusion": "", "tagAsso": [],
            "facts": {"environment": [], "background": "", "process": "", "results": []},
        }
    }
    import json
    with (tmp_path / "library" / "fact.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(extra) + "\n")
    with pytest.raises(WorkflowError, match="changed outside"):
        WorkflowController.recover(
            KnowledgeLibrary(tmp_path / "library"),
            WorkflowRequest("add", text="raw"), checkpoint,
        )


def test_base_version_change_is_rejected_even_with_matching_request(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    holder, persist = memoryStore()
    controller = WorkflowController(
        library, WorkflowRequest("add", text="raw"), persist=persist,
    )
    task = controller.task()
    controller.submit({"facts": [FACT]}, task.taskId)
    checkpoint = holder["checkpoint"]
    library.finalizeIteration({
        "baseVersion": None,
        "snapshot": library.serialize(),
        "message": "external checkpoint boundary",
    })
    with pytest.raises(WorkflowError, match="Git version changed"):
        WorkflowController.recover(
            KnowledgeLibrary(tmp_path / "library"),
            WorkflowRequest("add", text="raw"), checkpoint,
        )


def test_state_complete_without_normal_agent_end_cannot_advance(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    holder, persist = memoryStore()
    controller = WorkflowController(
        library, WorkflowRequest("add", text="raw"), persist=persist,
    )
    controller.submit({"facts": [FACT]}, controller.task().taskId)
    controller.submit({"expId": controller.task().itemId, "connect": []}, controller.task().taskId)
    assert controller.stateComplete and not controller.stateEndConfirmed
    checkpoint = holder["checkpoint"]

    recovered = WorkflowController.recover(
        KnowledgeLibrary(tmp_path / "library"),
        WorkflowRequest("add", text="raw"), checkpoint,
    )
    assert recovered.stateComplete and not recovered.stateEndConfirmed
    assert recovered.task() is None
    with pytest.raises(WorkflowError, match="normal Agent end"):
        recovered.advanceState()
    recovered.confirmStateEnd()
    assert recovered.advanceState()
    assert recovered.activity == "question_experiences"


def test_recovery_never_opens_derived_permission_early(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    addDerived(library, "d")
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Association, "f"),
    ], [])
    library.graph.updateTagAssociations("d", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Association, "d"),
    ], [])
    library.save()
    holder, persist = memoryStore()
    controller = WorkflowController(
        library, WorkflowRequest("merge", mergeIds=("f",)), persist=persist,
    )
    controller.submit({"expId": "f", "connect": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    controller.submit({"questionTags": []}, controller.task().taskId)
    checkpoint = holder["checkpoint"]

    recovered = WorkflowController.recover(
        KnowledgeLibrary(tmp_path / "library"),
        WorkflowRequest("merge", mergeIds=("f",)), checkpoint,
    )
    assert not recovered.derivedVisible
    with pytest.raises(WorkflowError, match="not visible"):
        recovered.query([{"command": "seek", "mode": "exp", "value": "d"}])
    assert recovered.counts()["checkedFactCount"] == 1
    recovered.confirmStateEnd()
    recovered.advanceState()
    assert recovered.action == "reorganize_tags"
    assert not recovered.derivedVisible


def test_ask_is_read_only_and_never_initializes_git_or_jsonl(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("ask", question="what applies?"))
    controller.submit({"abstract": "answer", "reference": []},
                      controller.task().taskId)
    assert not (tmp_path / "library").exists()

    library.root.mkdir()
    (library.root / "fact.jsonl").write_text("", encoding="utf-8")
    (library.root / "deriv.jsonl").write_text("", encoding="utf-8")
    before = {path.name: path.read_bytes() for path in library.root.iterdir()}
    controller = WorkflowController(
        KnowledgeLibrary(library.root), WorkflowRequest("ask", question="what applies?"),
    )
    controller.submit({"abstract": "answer", "reference": []},
                      controller.task().taskId)
    assert {path.name: path.read_bytes() for path in library.root.iterdir()} == before
    assert not (library.root / ".git").exists()


def test_recovery_resumes_the_same_queue_and_task_ids_without_rechecking(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "e1")
    addFact(library, "e2")
    addFact(library, "e3")
    library.graph.updateTagAssociations("e1", [], [
        TagAssociation(Tag("tag-a", "a"), RelationType.Association, "a"),
    ], [])
    library.graph.updateTagAssociations("e2", [], [
        TagAssociation(Tag("tag-a", "a"), RelationType.Association, "a"),
    ], [])
    library.save()
    holder, persist = memoryStore()
    controller = WorkflowController(
        library, WorkflowRequest("merge", mergeIds=("e1",)), persist=persist,
    )
    controller.submit({"expId": "e1", "connect": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    first = controller.task()
    payload = {"questionTags": [{"tag": "a", "reason": "scope"}]}
    controller.submit(payload, first.taskId)
    assert controller.counts()["checkedFactCount"] == 1
    nextTask = controller.task()
    checkpoint = holder["checkpoint"]

    recovered = WorkflowController.recover(
        KnowledgeLibrary(tmp_path / "library"),
        WorkflowRequest("merge", mergeIds=("e1",)), checkpoint,
    )
    assert recovered.counts()["checkedFactCount"] == 1
    assert recovered.counts()["scopeIteration"] == 1
    assert recovered.task().taskId == nextTask.taskId
    assert recovered.task().itemId == "e2"
    replay = recovered.submit(payload, first.taskId)
    assert "已检查 e1" in replay.text and "新增待查" in replay.text
    assert recovered.counts()["checkedFactCount"] == 1
    recovered.submit({"questionTags": []}, recovered.task().taskId)
    assert recovered.counts()["checkedFactCount"] == 2


def test_raw_crlf_files_stay_byte_exact_until_a_real_graph_change(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    rawFact = (
        '  {"f": {"title": "T", "cue": "C", "tagAsso": [], "conclusion": "X", '
        '"facts": {"environment": [], "background": "", "process": "", "results": []}}}\r\n\r\n'
    )
    rawDeriv = "\r\n"
    (root / "fact.jsonl").write_bytes(rawFact.encode("utf-8"))
    (root / "deriv.jsonl").write_bytes(rawDeriv.encode("utf-8"))
    raw = {"tag.jsonl": "", "fact.jsonl": rawFact, "deriv.jsonl": rawDeriv}
    library = KnowledgeLibrary(root)
    assert library.contents() == raw

    holder, persist = memoryStore()
    controller = WorkflowController(
        library, WorkflowRequest("merge", mergeIds=("f",)), persist=persist,
    )
    controller.submit({"expId": "f", "connect": []}, controller.task().taskId)
    assert library.contents() == raw
    checkpoint = holder["checkpoint"]
    assert checkpoint["knowledge"] == raw

    recovered = WorkflowController.recover(
        KnowledgeLibrary(root), WorkflowRequest("merge", mergeIds=("f",)), checkpoint,
        persist=persist,
    )
    assert recovered.library.contents() == raw
    recovered.confirmStateEnd()
    recovered.advanceState()
    recovered.submit({"questionTags": []}, recovered.task().taskId)
    recovered.confirmStateEnd()
    recovered.advanceState()
    recovered.submit({"noChange": True}, recovered.task().taskId)
    recovered.submit({}, recovered.task().taskId)
    recovered.confirmStateEnd()
    recovered.advanceState()
    recovered.submit({"changes": []}, recovered.task().taskId)
    recovered.submit({"changes": []}, recovered.task().taskId)
    recovered.confirmStateEnd()
    recovered.advanceState()
    recovered.submit(
        {"changes": [{"expId": "f", "patch": {"title": "T2"}}]},
        recovered.task().taskId,
    )
    assert recovered.library.contents()["deriv.jsonl"] == rawDeriv
    assert recovered.library.contents()["fact.jsonl"] != rawFact
    assert recovered.library.graph.getExperience("f").title == "T2"


@pytest.mark.parametrize("field,value", [
    ("derivedVisible", "false"),
    ("stateEndConfirmed", "false"),
    ("checked", ["e1", 4]),
    ("counter", True),
    ("task", "not-an-object"),
])
def test_recovery_rejects_wrong_field_types(tmp_path, field, value):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    holder, persist = memoryStore()
    controller = WorkflowController(
        library, WorkflowRequest("merge", mergeIds=("f",)), persist=persist,
    )
    controller.submit({"expId": "f", "connect": []}, controller.task().taskId)
    checkpoint = holder["checkpoint"]
    checkpoint["controller"][field] = value
    with pytest.raises(WorkflowError, match="must be|invalid"):
        WorkflowController.recover(
            KnowledgeLibrary(tmp_path / "library"),
            WorkflowRequest("merge", mergeIds=("f",)), checkpoint,
        )


def _questionCheckpoint(tmp_path, holder):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    library.save()
    holder, persist = holder
    controller = WorkflowController(
        library, WorkflowRequest("merge", mergeIds=("f",)), persist=persist,
    )
    controller.submit({"expId": "f", "connect": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    return library, controller, holder["checkpoint"]


def test_external_jsonl_change_is_detected_before_a_transaction_and_not_published(tmp_path):
    holder = memoryStore()
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f", title="Old")
    library.save()
    holder, persist = holder
    controller = WorkflowController(
        library, WorkflowRequest("merge", mergeIds=("f",)), persist=persist,
    )
    controller.submit({"expId": "f", "connect": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    beforeCheckpoint = deepcopy(holder["checkpoint"])

    external = {
        "f": {
            "title": "External", "cue": "C", "tagAsso": [], "conclusion": "X",
            "facts": {"environment": [], "background": "b", "process": "",
                      "results": []},
        }
    }
    import json
    (library.root / "fact.jsonl").write_text(json.dumps(external) + "\n", encoding="utf-8")
    externalText = (library.root / "fact.jsonl").read_text(encoding="utf-8")

    with pytest.raises(WorkflowError, match="outside this checkpoint"):
        controller.submit({"questionTags": []}, controller.task().taskId)
    assert (library.root / "fact.jsonl").read_text(encoding="utf-8") == externalText
    assert holder["checkpoint"] == beforeCheckpoint
    assert controller.checkpoint()["knowledge"] == beforeCheckpoint["knowledge"]
    with pytest.raises(WorkflowError, match="outside this checkpoint"):
        controller.confirmStateEnd()


def test_faulted_reorganize_blocks_task_and_seek_until_recovery(tmp_path, monkeypatch):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    addDerived(library, "d")
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Association, "f"),
    ], [])
    library.graph.updateTagAssociations("d", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Association, "d"),
    ], [])
    library.save()
    holder, persist = memoryStore()
    controller = WorkflowController(
        library, WorkflowRequest("merge", mergeIds=("f",)), persist=persist,
    )
    controller.submit({"expId": "f", "connect": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    controller.submit({"questionTags": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    assert controller.action == "reorganize_tags"
    task = controller.task()

    def diskFull(contents):
        raise OSError("disk full")

    monkeypatch.setattr(library, "install", diskFull)
    with pytest.raises(OSError, match="disk full"):
        controller.submit({"changes": [{
            "expId": "f", "detach": [], "revise": [],
            "connect": [{"tag": "new", "relation": "Association", "reason": "r"}],
        }]}, task.taskId)
    assert holder["checkpoint"]["pending"] is not None
    assert controller.faulted is True
    for call in (
        lambda: controller.task(),
        lambda: controller.query([{"command": "seek", "mode": "exp", "value": "d"}]),
        lambda: controller.query([{"command": "seek", "mode": "tag", "value": "shared"}]),
        lambda: controller.submit({"delete": []}, task.taskId),
    ):
        with pytest.raises(WorkflowError, match="incomplete|retry"):
            call()

    recovered = WorkflowController.recover(
        KnowledgeLibrary(tmp_path / "library"),
        WorkflowRequest("merge", mergeIds=("f",)), holder["checkpoint"],
        persist=persist,
    )
    assert recovered.action == "edit_derived"
    assert recovered.derivedVisible
    assert "body" in recovered.query([
        {"command": "seek", "mode": "exp", "value": "d"},
    ])["experience"].desc


def test_recovery_rejects_cross_field_invariants(tmp_path):
    holder = memoryStore()
    _library, _controller, checkpoint = _questionCheckpoint(tmp_path, holder)
    cases = []

    changed = deepcopy(checkpoint)
    changed["controller"]["activity"] = "question_experiences"
    changed["controller"]["action"] = "edit_description"
    cases.append(changed)

    changed = deepcopy(checkpoint)
    changed["controller"]["task"]["activity"] = "reorganize_prior"
    cases.append(changed)

    changed = deepcopy(checkpoint)
    changed["controller"]["stateComplete"] = True
    cases.append(changed)

    changed = deepcopy(checkpoint)
    changed["controller"]["currentItem"] = "another-item"
    cases.append(changed)

    changed = deepcopy(checkpoint)
    changed["controller"]["derivedVisible"] = True
    cases.append(changed)

    for candidate in cases:
        with pytest.raises(WorkflowError):
            WorkflowController.recover(
                KnowledgeLibrary(tmp_path / "library"),
                WorkflowRequest("merge", mergeIds=("f",)), candidate,
            )


def test_early_initialize_checkpoint_cannot_claim_derived_visibility(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    holder, persist = memoryStore()
    controller = WorkflowController(
        library, WorkflowRequest("add", text="raw"), persist=persist,
    )
    controller.submit({"facts": [FACT]}, controller.task().taskId)
    checkpoint = deepcopy(holder["checkpoint"])
    checkpoint["controller"]["derivedVisible"] = True
    with pytest.raises(WorkflowError, match="derived visibility"):
        WorkflowController.recover(
            KnowledgeLibrary(tmp_path / "library"),
            WorkflowRequest("add", text="raw"), checkpoint,
        )


@pytest.mark.parametrize("kind", ["file", "directory"])
def test_material_changes_are_rejected_by_direct_controller_recovery(tmp_path, kind):
    materials = tmp_path / "materials"
    if kind == "directory":
        materials.mkdir()
    source = materials / "run.log" if kind == "directory" else materials
    source.write_text("first batch", encoding="utf-8")
    request = WorkflowRequest("add", text="raw", materials=(str(materials),))
    library = KnowledgeLibrary(tmp_path / "library")
    holder, persist = memoryStore()
    controller = WorkflowController(library, request, persist=persist)
    oldKey = controller.checkpointKey
    controller.submit({"facts": [FACT]}, controller.task().taskId)
    checkpoint = holder["checkpoint"]

    from openlibr.workflows.controller import requestKey
    source.write_text("second batch", encoding="utf-8")
    assert requestKey(request) != oldKey
    with pytest.raises(WorkflowError, match="[Mm]aterial"):
        WorkflowController.recover(
            KnowledgeLibrary(tmp_path / "library"), request, checkpoint,
            persist=persist, checkpointKey=oldKey,
        )
    with pytest.raises(WorkflowError, match="[Mm]aterial"):
        WorkflowController(
            KnowledgeLibrary(tmp_path / "library"), request,
            persist=persist, checkpointKey=oldKey,
        )

    if kind == "directory":
        (materials / "second.log").write_text("added", encoding="utf-8")
    with pytest.raises(WorkflowError, match="[Mm]aterial"):
        WorkflowController.recover(
            KnowledgeLibrary(tmp_path / "library"), request, checkpoint,
            persist=persist,
        )


@pytest.mark.unit
@pytest.mark.parametrize("operation", ["add", "ask"])
def test_file_material_identity_tracks_content_and_entry_type(tmp_path, operation):
    from openlibr.workflows.controller import requestKey

    material = tmp_path / "observation.txt"
    material.write_text("first", encoding="utf-8")
    request = WorkflowRequest(
        operation, text="input" if operation == "add" else None,
        question="question" if operation == "ask" else None, materials=(str(material),),
    )
    original = requestKey(request)
    material.write_text("other", encoding="utf-8")
    changed = requestKey(request)
    assert changed != original
    material.unlink()
    material.mkdir()
    (material / material.name).write_text("other", encoding="utf-8")
    assert requestKey(request) != changed


@pytest.mark.unit
def test_material_manifest_rejects_symlinks_and_unknown_entries(tmp_path):
    from openlibr.workflows.controller import requestKey

    materials = tmp_path / "materials"
    materials.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("host secret", encoding="utf-8")
    (materials / "link.txt").symlink_to(outside)
    with pytest.raises(ValueError, match="symbolic link"):
        requestKey(WorkflowRequest("add", text="raw", materials=(str(materials),)))

    (materials / "link.txt").unlink()
    os.mkfifo(materials / "pipe")
    with pytest.raises(ValueError, match="unsupported non-file"):
        requestKey(WorkflowRequest("add", text="raw", materials=(str(materials),)))

    linked = tmp_path / "linked-material"
    linked.symlink_to(materials)
    with pytest.raises(ValueError, match="must not be a symbolic link"):
        requestKey(WorkflowRequest("add", text="raw", materials=(str(linked),)))
    traversed = str(linked / ".." / outside.name)
    with pytest.raises(ValueError, match="symbolic link"):
        requestKey(WorkflowRequest("add", text="raw", materials=(traversed,)))


def _question_state_with_derived(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    addDerived(library, "d")
    addDerived(library, "d2")
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Association, "f"),
    ], [])
    library.graph.updateTagAssociations("d", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Association, "d"),
    ], [])
    library.graph.updateTagAssociations("d2", [], [
        TagAssociation(Tag("tag-other", "other"), RelationType.Association, "d2"),
    ], [])
    library.save()
    return library


def test_external_write_between_journal_and_install_is_rejected_and_preserved(tmp_path):
    import json

    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f", title="Old")
    library.save()
    holder = {}
    calls = {"count": 0}

    def persist(checkpoint):
        calls["count"] += 1
        holder["checkpoint"] = deepcopy(checkpoint)
        if calls["count"] == 1:
            external = {
                "f": {
                    "title": "External", "cue": "C", "tagAsso": [], "conclusion": "X",
                    "facts": {"environment": [], "background": "", "process": "",
                              "results": []},
                }
            }
            (library.root / "fact.jsonl").write_text(
                json.dumps(external) + "\n", encoding="utf-8",
            )

    controller = WorkflowController(
        library, WorkflowRequest("merge", mergeIds=("f",)), persist=persist,
    )
    task = controller.task()
    with pytest.raises(WorkflowError, match="refusing to install"):
        controller.submit({"expId": "f", "connect": [
            {"tag": "new", "relation": "Association", "reason": "r"},
        ]}, task.taskId)
    externalText = (library.root / "fact.jsonl").read_text(encoding="utf-8")
    assert json.loads(externalText)["f"]["title"] == "External"
    assert holder["checkpoint"]["pending"] is not None
    with pytest.raises(WorkflowError, match="incomplete|retry"):
        controller.task()
    with pytest.raises(WorkflowError, match="changed outside"):
        WorkflowController.recover(
            KnowledgeLibrary(tmp_path / "library"),
            WorkflowRequest("merge", mergeIds=("f",)), holder["checkpoint"],
        )


def test_post_apply_memory_error_rolls_back_before_opening_derived(tmp_path, monkeypatch):
    library = _question_state_with_derived(tmp_path)
    holder, persist = memoryStore()
    controller = WorkflowController(
        library, WorkflowRequest("merge", mergeIds=("f",)), persist=persist,
    )
    controller.submit({"expId": "f", "connect": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    controller.submit({"questionTags": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    assert controller.action == "reorganize_tags"
    task = controller.task()
    original = library.serialize
    calls = {"count": 0}

    def failSecondSerialization():
        calls["count"] += 1
        if calls["count"] == 2:
            raise MemoryError("simulated serialization failure")
        return original()

    monkeypatch.setattr(library, "serialize", failSecondSerialization)
    with pytest.raises(MemoryError, match="simulated"):
        controller.submit({"noChange": True}, task.taskId)
    assert controller.task().taskId == task.taskId
    assert controller.action == "reorganize_tags"
    assert not controller.derivedVisible
    with pytest.raises(WorkflowError, match="not visible"):
        controller.query([{"command": "seek", "mode": "exp", "value": "d"}])

    monkeypatch.setattr(library, "serialize", original)
    controller.submit({"noChange": True}, task.taskId)
    assert controller.action == "edit_derived" and controller.derivedVisible


def test_recovery_rejects_injected_affected_facts_and_derived_scope(tmp_path):
    holder = memoryStore()
    _library, _controller, checkpoint = _questionCheckpoint(tmp_path, holder)
    injected = deepcopy(checkpoint)
    injected["controller"]["affectedFacts"] = ["f", "outside"]
    with pytest.raises(WorkflowError, match="affected facts"):
        WorkflowController.recover(
            KnowledgeLibrary(tmp_path / "library"),
            WorkflowRequest("merge", mergeIds=("f",)), injected,
        )

    derived_library = _question_state_with_derived(tmp_path / "derived")
    holder2, persist2 = memoryStore()
    controller = WorkflowController(
        derived_library, WorkflowRequest("merge", mergeIds=("f",)), persist=persist2,
    )
    controller.submit({"expId": "f", "connect": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    controller.submit({"questionTags": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    controller.submit({"noChange": True}, controller.task().taskId)
    assert controller.action == "edit_derived"
    candidate = deepcopy(holder2["checkpoint"])
    assert candidate["controller"]["derivedScope"] == ["d"]
    candidate["controller"]["derivedScope"] = ["d", "d2"]
    with pytest.raises(WorkflowError, match="derived scope"):
        WorkflowController.recover(
            KnowledgeLibrary(derived_library.root),
            WorkflowRequest("merge", mergeIds=("f",)), candidate,
        )

    unknown = deepcopy(holder2["checkpoint"])
    unknown["controller"]["derivedScope"] = ["d", "missing"]
    with pytest.raises(WorkflowError, match="derived scope"):
        WorkflowController.recover(
            KnowledgeLibrary(derived_library.root),
            WorkflowRequest("merge", mergeIds=("f",)), unknown,
        )


@pytest.mark.parametrize("mutate", [
    lambda controller: controller.update({
        "finished": True, "stateComplete": True, "task": None,
    }),
    lambda controller: controller.update({
        "finished": True, "stateComplete": True, "task": None,
        "derivedVisible": True,
    }),
])
def test_recovery_rejects_early_finished_checkpoint(tmp_path, mutate):
    library = KnowledgeLibrary(tmp_path / "library")
    holder, persist = memoryStore()
    controller = WorkflowController(
        library, WorkflowRequest("add", text="raw"), persist=persist,
    )
    controller.submit({"facts": [FACT]}, controller.task().taskId)
    checkpoint = deepcopy(holder["checkpoint"])
    mutate(checkpoint["controller"])
    with pytest.raises(WorkflowError, match="finished|derived visibility"):
        WorkflowController.recover(
            KnowledgeLibrary(tmp_path / "library"),
            WorkflowRequest("add", text="raw"), checkpoint,
        )


def test_retag_detach_does_not_invalidate_historical_derived_scope(tmp_path):
    library = _question_state_with_derived(tmp_path)
    holder, persist = memoryStore()
    controller = WorkflowController(
        library, WorkflowRequest("merge", mergeIds=("f",)), persist=persist,
    )
    controller.submit({"expId": "f", "connect": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    controller.submit({"questionTags": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    controller.submit({"noChange": True}, controller.task().taskId)
    controller.submit({}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    assert controller.action == "tag_derived"
    controller.submit({"changes": [{
        "expId": "d", "detach": ["shared"], "connect": [], "revise": [],
    }]}, controller.task().taskId)
    assert controller.action == "tag_facts"
    checkpoint = holder["checkpoint"]
    assert checkpoint["controller"]["derivedScope"] == ["d"]
    recovered = WorkflowController.recover(
        KnowledgeLibrary(tmp_path / "library"),
        WorkflowRequest("merge", mergeIds=("f",)), checkpoint,
        persist=persist,
    )
    assert recovered._derivedScope == {"d"}
    assert "body" in recovered.query([
        {"command": "seek", "mode": "exp", "value": "d"},
    ])["experience"].desc
    legacy = deepcopy(checkpoint)
    legacy["controller"].pop("completedActions", None)
    legacyRecovered = WorkflowController.recover(
        KnowledgeLibrary(tmp_path / "library"),
        WorkflowRequest("merge", mergeIds=("f",)), legacy,
    )
    assert legacyRecovered._derivedScope == {"d"}


def test_invalid_submission_format_is_repairable_and_not_fatal(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("add", text="raw"))
    task = controller.task()
    with pytest.raises(ValueError):
        controller.submit({"wrong": []}, task.taskId)
    assert controller.faulted is False
    assert controller.task().taskId == task.taskId
    controller.submit({"facts": [FACT]}, task.taskId)
    assert controller.action == "tag_fact"


def test_three_file_journal_recovers_a_partial_tag_install_by_id(tmp_path, monkeypatch):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    library.save()
    holder, persist = memoryStore()
    request = WorkflowRequest("merge", mergeIds=("f",))
    controller = WorkflowController(library, request, persist=persist)
    task = controller.task()
    original = library.install

    def partial(contents):
        library.root.mkdir(parents=True, exist_ok=True)
        library._writeText(library.tagFile, contents["tag.jsonl"])
        raise OSError("crash after tag.jsonl")

    monkeypatch.setattr(library, "install", partial)
    with pytest.raises(OSError, match="crash after tag.jsonl"):
        controller.submit({
            "expId": "f",
            "connect": [{"tag": "共享", "relation": "Association", "reason": "r"}],
        }, task.taskId)

    checkpoint = holder["checkpoint"]
    assert checkpoint["pending"] is not None
    assert "共享" in (tmp_path / "library" / "tag.jsonl").read_text(encoding="utf-8")
    desired = checkpoint["pending"]["desiredKnowledge"]
    tagId = next(iter(json.loads(desired["tag.jsonl"])))
    assert f'"{tagId}"' in desired["tag.jsonl"]
    assert f'"tag": "{tagId}"' in desired["fact.jsonl"]

    monkeypatch.setattr(library, "install", original)
    recovered = WorkflowController.recover(
        KnowledgeLibrary(tmp_path / "library"), request, checkpoint,
        persist=memoryStore()[1],
    )
    tag = recovered.library.graph.findTag("共享")
    assert tag == Tag(tagId, "共享")
    assert recovered.library.graph.getExperience("f").tagAssociations[0].tag is tag
    assert recovered.checkpoint()["pending"] is None
    assert recovered.library.contents()["tag.jsonl"] == desired["tag.jsonl"]


def test_checkpoint_reserves_ids_deleted_during_the_run(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    addDerived(library, "derived-1")
    tag = Tag("tag-shared", "shared")
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(tag, RelationType.Association, "f"),
    ], [])
    library.graph.updateTagAssociations("derived-1", [], [
        TagAssociation(tag, RelationType.Association, "d"),
    ], [])
    library.save()
    holder, persist = memoryStore()
    request = WorkflowRequest("merge", mergeIds=("f",))
    controller = WorkflowController(library, request, persist=persist)
    task = controller.task()
    controller.submit({"expId": "f", "connect": []}, task.taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    task = controller.task()
    controller.submit({"questionTags": []}, task.taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    task = controller.task()
    controller.submit({"noChange": True}, task.taskId)
    task = controller.task()
    assert task.action == "edit_derived"
    controller.submit({"delete": ["derived-1"]}, task.taskId)

    checkpoint = holder["checkpoint"]
    assert "derived-1" in checkpoint["controller"]["reservedResourceIds"]
    recovered = WorkflowController.recover(
        KnowledgeLibrary(tmp_path / "library"), request, checkpoint,
        persist=memoryStore()[1],
    )
    assert all(
        experience.id != "derived-1"
        for experience in recovered.library.graph.getExperiences()
    )
    assert recovered.library.graph.isResourceIdTaken("derived-1")
    generated = recovered.library.graph.nextResourceId("exp", "D")
    assert not recovered.library.graph.isResourceIdTaken(generated)
    with pytest.raises(ValueError, match="reserved"):
        recovered.library.graph.createExperienceBuilder().createDerived(
            "derived-1",
            {"title": "D", "cue": "", "conclusion": "", "desc": ""},
        )


def test_workflow_finalize_persists_reserved_ids_in_message_trailer(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    addDerived(library, "derived-1")
    tag = Tag("tag-shared", "shared")
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(tag, RelationType.Association, "f"),
    ], [])
    library.graph.updateTagAssociations("derived-1", [], [
        TagAssociation(tag, RelationType.Association, "d"),
    ], [])
    library.save()
    holder, persist = memoryStore()
    request = WorkflowRequest("merge", mergeIds=("f",))
    controller = WorkflowController(library, request, persist=persist)

    task = controller.task()
    controller.submit({"expId": "f", "connect": []}, task.taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    task = controller.task()
    controller.submit({"questionTags": []}, task.taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    task = controller.task()
    controller.submit({"noChange": True}, task.taskId)
    task = controller.task()
    controller.submit({"delete": ["derived-1"]}, task.taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    task = controller.task()
    controller.submit({"changes": []}, task.taskId)
    task = controller.task()
    controller.submit({"changes": []}, task.taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    task = controller.task()
    controller.submit({"changes": []}, task.taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    assert controller.finished

    created = library.graph.nextResourceId("exp", "Temporary")
    library.graph.createExperienceBuilder().createDerived(created, {
        "title": "Temporary", "cue": "", "conclusion": "", "desc": "",
    })
    library.graph.removeExperience(created)

    controller.prepareFinalize({"status": "succeeded"})
    finalize = holder["checkpoint"]["finalize"]
    reserved = sorted(["derived-1", created])
    assert finalize["reservedResourceIds"] == reserved
    marker = library.finalizeIteration(finalize)
    assert marker["commit"]

    fresh = KnowledgeLibrary(tmp_path / "library")
    assert fresh.finalizeIteration(finalize) == marker
    message = fresh._git(["log", "-1", "--format=%B"]).stdout
    assert (
        f'OpenLibr-Reserved-Resource-Ids: {json.dumps(reserved, separators=(",", ":"))}'
        in message
    )
    generated = fresh.graph.nextResourceId("exp", "Another")
    assert not fresh.graph.isResourceIdTaken(generated)


def test_checkpoint_only_failures_roll_back_without_faulting(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    holder, state, persist = failingStore()
    controller = WorkflowController(
        library, WorkflowRequest("add", text="raw"), persist=persist,
    )
    controller.submit({"facts": [FACT]}, controller.task().taskId)
    controller.submit(
        {"expId": controller.task().itemId, "connect": []},
        controller.task().taskId,
    )
    assert controller.stateComplete
    before = deepcopy(holder["checkpoint"])

    state["fail"] = True
    with pytest.raises(OSError, match="state unavailable"):
        controller.confirmStateEnd()
    assert controller.stateEndConfirmed is False
    assert controller.faulted is False
    assert holder["checkpoint"] == before

    state["fail"] = False
    controller.confirmStateEnd()
    before = deepcopy(holder["checkpoint"])
    state["fail"] = True
    with pytest.raises(OSError, match="state unavailable"):
        controller.advanceState()
    assert controller.activity == "initialize_experience"
    assert controller.stateComplete and controller.stateEndConfirmed
    assert controller.task() is None
    assert controller.faulted is False
    assert holder["checkpoint"] == before

    state["fail"] = False
    assert controller.advanceState()
    assert controller.activity == "question_experiences"


def test_finalize_and_commit_failures_roll_back_without_faulting(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    library.save()
    holder, state, persist = failingStore()
    controller = finishMerge(library, persist)
    before = deepcopy(holder["checkpoint"])

    state["fail"] = True
    with pytest.raises(OSError, match="state unavailable"):
        controller.prepareFinalize({"status": "succeeded"})
    assert controller.checkpoint()["finalize"] is None
    assert controller.faulted is False
    assert holder["checkpoint"] == before

    state["fail"] = False
    controller.prepareFinalize({"status": "succeeded"})
    assert controller.checkpoint()["finalize"]["result"] == {"status": "succeeded"}
    before = deepcopy(holder["checkpoint"])

    marker = {"commit": "deadbeef", "message": "openlibr add: test"}
    state["fail"] = True
    with pytest.raises(OSError, match="state unavailable"):
        controller.recordCommit(marker)
    assert controller.checkpoint()["commit"] is None
    assert controller.faulted is False
    assert holder["checkpoint"] == before

    state["fail"] = False
    controller.recordCommit(marker)
    assert controller.checkpoint()["commit"] == {**marker, "committed": True}


def test_recovery_rejects_scope_snapshot_with_unknown_tag(tmp_path):
    library = _question_state_with_derived(tmp_path)
    holder, persist = memoryStore()
    request = WorkflowRequest("merge", mergeIds=("f",))
    controller = WorkflowController(library, request, persist=persist)
    controller.submit({"expId": "f", "connect": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    controller.submit({"questionTags": []}, controller.task().taskId)
    controller.confirmStateEnd()
    controller.advanceState()
    controller.submit({"noChange": True}, controller.task().taskId)
    assert controller.action == "edit_derived"

    checkpoint = deepcopy(holder["checkpoint"])
    records = json.loads(checkpoint["knowledge"]["fact.jsonl"])
    records["f"]["tagAsso"].append({
        "tag": "tag-missing", "relation": "Association", "reason": "forged scope",
    })
    checkpoint["knowledge"]["fact.jsonl"] = json.dumps(records) + "\n"
    with pytest.raises(WorkflowError, match="knowledge snapshot is invalid"):
        WorkflowController.recover(
            KnowledgeLibrary(library.root), request, checkpoint,
        )


@pytest.mark.parametrize("baseKnowledge", [
    {
        "tag.jsonl": '{"tag-a": {"name": "a"}}\n'
                     '{"tag-a": {"name": "duplicate"}}\n',
        "fact.jsonl": "",
        "deriv.jsonl": "",
    },
    None,
    ["not", "a", "snapshot"],
])
def test_recovery_rejects_invalid_snapshot_while_reserving_ids(
    tmp_path, baseKnowledge,
):
    library = KnowledgeLibrary(tmp_path / "library")
    holder, persist = memoryStore()
    request = WorkflowRequest("add", text="raw")
    controller = WorkflowController(library, request, persist=persist)
    controller.submit({"facts": [FACT]}, controller.task().taskId)
    checkpoint = deepcopy(holder["checkpoint"])
    checkpoint["baseKnowledge"] = deepcopy(baseKnowledge)
    with pytest.raises(WorkflowError, match="knowledge snapshot is invalid"):
        WorkflowController.recover(
            KnowledgeLibrary(library.root), request, checkpoint,
        )
