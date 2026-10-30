"""Workflow control plane: queue, permissions, idempotency and persistence."""

import json

import pytest

from openlibr.core import DerivedExperience, FactualExperience, RelationType, Tag, TagAssociation
from openlibr.storage.library import KnowledgeLibrary
from openlibr.workflows.channel import formatTask
from openlibr.workflows.controller import WorkflowController, WorkflowError, WorkflowRequest


def addFacts(library, expId, title="T", cue="C"):
    builder = library.graph.createExperienceBuilder()
    if any(experience.id == expId for experience in library.graph.getExperiences()):
        return
    builder.createFactual(expId, {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": title, "cue": cue, "conclusion": "conclusion"})


def addDerived(library, expId, title="D", cue="DC"):
    library.graph.createExperienceBuilder().createDerived(expId, {
        "title": title, "cue": cue, "conclusion": "conditional", "desc": "text",
    })


def submit(controller, payload):
    task = controller.task()
    assert task is not None
    return controller.submit(payload, task.taskId)


def test_question_queue_marks_only_facts_reached_from_new_tags(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "e1")
    addFacts(library, "e2")
    addFacts(library, "e3")
    library.graph.updateTagAssociations("e1", [], [
        TagAssociation(Tag("a"), RelationType.Association, "a"),
        TagAssociation(Tag("b"), RelationType.Association, "b"),
    ], [])
    library.graph.updateTagAssociations("e2", [], [
        TagAssociation(Tag("b"), RelationType.Association, "b"),
        TagAssociation(Tag("c"), RelationType.Association, "c"),
    ], [])
    library.graph.updateTagAssociations("e3", [], [
        TagAssociation(Tag("c"), RelationType.Association, "c"),
    ], [])
    library.save()

    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("e1",)))
    submit(controller, {"expId": "e1", "connect": []})
    controller.advanceState()
    assert controller.task().itemId == "e1"
    submit(controller, {"questionTags": [{"tag": "a", "reason": "x"},
                                         {"tag": "b", "reason": "y"}]})
    assert controller.counts()["pendingFactCount"] == 0
    assert controller.task().itemId == "e2"
    submit(controller, {"questionTags": [{"tag": "c", "reason": "z"}]})
    assert controller.task().itemId == "e3"
    submit(controller, {"questionTags": [{"tag": "c", "reason": "already marked"}]})
    assert controller.stateComplete
    assert controller.counts()["checkedFactCount"] == 3
    assert controller.counts()["markedTagCount"] == 3


def test_derived_content_is_hidden_until_reorganize_applies_and_then_readable(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f")
    addDerived(library, "d")
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("shared"), RelationType.Association, "f"),
    ], [])
    library.graph.updateTagAssociations("d", [], [
        TagAssociation(Tag("shared"), RelationType.Association, "d"),
    ], [])
    library.save()

    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f",)))
    assert "d" not in controller.seekTag("shared")
    assert "f" in controller.seekTag("shared")
    with pytest.raises(WorkflowError, match="not visible"):
        controller.seekExperience("d")

    submit(controller, {"expId": "f", "connect": []})
    controller.advanceState()
    submit(controller, {"questionTags": []})
    controller.advanceState()
    assert controller.action == "reorganize_tags"
    with pytest.raises(WorkflowError, match="not visible"):
        controller.seekExperience("d")
    submit(controller, {"noChange": True})
    assert controller.action == "edit_derived" and controller.derivedVisible
    assert "d" in controller.seekTag("shared")
    assert "text" in controller.seekExperience("d")


def test_no_change_false_does_not_confirm_reorganization_or_open_derived(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f")
    addDerived(library, "d")
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("shared"), RelationType.Association, "f"),
    ], [])
    library.graph.updateTagAssociations("d", [], [
        TagAssociation(Tag("shared"), RelationType.Association, "d"),
    ], [])
    library.save()

    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f",)))
    submit(controller, {"expId": "f", "connect": []})
    controller.advanceState()
    submit(controller, {"questionTags": []})
    controller.advanceState()

    reorganize = controller.task()
    with pytest.raises(ValueError, match="noChange:false"):
        controller.submit({"noChange": False}, reorganize.taskId)
    with pytest.raises(ValueError, match="changes 不能为空"):
        controller.submit({"changes": []}, reorganize.taskId)
    assert controller.action == "reorganize_tags"
    assert not controller.derivedVisible
    with pytest.raises(WorkflowError, match="not visible"):
        controller.seekExperience("d")

    submit(controller, {"noChange": True})
    assert controller.action == "edit_derived" and controller.derivedVisible


def test_idempotency_is_per_task_and_does_not_swallow_adjacent_equal_answers(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "e1")
    addFacts(library, "e2")
    library.save()
    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("e1", "e2")))
    submit(controller, {"expId": "e1", "connect": []})
    submit(controller, {"expId": "e2", "connect": []})
    controller.advanceState()
    first = controller.task()
    payload = {"questionTags": []}
    response = controller.submit(payload, first.taskId)
    assert controller.counts()["checkedFactCount"] == 1
    second = controller.task()
    with pytest.raises(WorkflowError, match="not bound"):
        controller.submit(payload, "unknown-task")
    cached = controller.submit(payload, first.taskId)
    assert cached == response
    assert controller.counts()["checkedFactCount"] == 1
    assert controller.task().taskId == second.taskId
    controller.submit(payload, second.taskId)
    assert controller.counts()["checkedFactCount"] == 2


def test_unbound_or_none_task_id_cannot_submit(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("add", text="material"))
    task = controller.task()
    with pytest.raises(WorkflowError, match="not bound"):
        controller.submit({"wrong": []}, None)
    with pytest.raises(WorkflowError, match="not bound"):
        controller.submit({"wrong": []}, "old-task")
    assert controller.task().taskId == task.taskId


def test_final_task_retry_returns_original_result_after_finish(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("ask", question="what applies?"))
    task = controller.task()
    assert task.action == "compose_answer"
    payload = {"abstract": "Only under the recorded condition.", "reference": []}
    result = controller.submit(payload, task.taskId)
    assert result.stateComplete
    controller.advanceState()
    assert controller.finished
    assert controller.submit(payload, task.taskId) == result
    with pytest.raises(WorkflowError, match="different answer"):
        controller.submit({"abstract": "other", "reference": []}, task.taskId)


def test_ask_accepts_only_the_final_answer_not_intermediate_exploration(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("ask", question="what applies?"))
    task = controller.task()
    text = formatTask(task)
    assert "compose_answer" in text
    assert "locate_entry" in text and "explore" in text
    with pytest.raises(ValueError, match="abstract"):
        controller.submit({"entry": "factual-1"}, task.taskId)
    result = controller.submit({"abstract": "Answer.", "reference": []}, task.taskId)
    assert result.stateComplete
    assert controller.answer == {"abstract": "Answer.", "reference": []}


def test_reorganize_and_fact_maintenance_reject_out_of_scope_targets(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f1")
    addFacts(library, "f2")
    addDerived(library, "d1")
    addDerived(library, "d2")
    library.graph.updateTagAssociations("f1", [], [
        TagAssociation(Tag("shared"), RelationType.Association, "f1"),
    ], [])
    library.graph.updateTagAssociations("d1", [], [
        TagAssociation(Tag("shared"), RelationType.Association, "d1"),
    ], [])
    library.save()

    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f1",)))
    submit(controller, {"expId": "f1", "connect": []})
    controller.advanceState()
    submit(controller, {"questionTags": [
        {"tag": "shared", "reason": "共享条件"},
        {"tag": "shared", "reason": "另一个理由"},
    ]})
    controller.advanceState()

    text = formatTask(controller.task())
    assert "shared" in text and "共享条件" in text and "另一个理由" in text
    assert "f1" in text and "f2" not in text

    with pytest.raises(ValueError, match="范围"):
        submit(controller, {"changes": [{
            "expId": "f2", "detach": [], "connect": [], "revise": [],
        }]})

    submit(controller, {"noChange": True})
    assert controller.action == "edit_derived"
    text = formatTask(controller.task())
    assert "d1" in text and "d2" not in text
    with pytest.raises(ValueError, match="范围"):
        submit(controller, {"delete": ["d2"]})
    with pytest.raises(ValueError, match="范围"):
        submit(controller, {"update": [{"expId": "d2", "patch": {"desc": "x"}}]})
    submit(controller, {"update": [{"expId": "d1", "patch": {"desc": "updated"}}]})
    assert library.graph.getExperience("d1").desc == "updated"

    controller.advanceState()
    assert controller.action == "tag_derived"
    with pytest.raises(ValueError, match="范围"):
        submit(controller, {"changes": [{
            "expId": "d2", "detach": [], "connect": [], "revise": [],
        }]})
    submit(controller, {"changes": []})
    assert controller.action == "tag_facts"
    with pytest.raises(ValueError, match="范围"):
        submit(controller, {"changes": [{
            "expId": "f2", "detach": [], "connect": [], "revise": [],
        }]})
    submit(controller, {"changes": []})
    controller.advanceState()
    assert controller.action == "edit_description"
    with pytest.raises(ValueError, match="范围"):
        submit(controller, {"changes": [{"expId": "f2", "patch": {"title": "x"}}]})
    submit(controller, {"changes": [{"expId": "f1", "patch": {"title": "updated"}}]})
    assert library.graph.getExperience("f1").title == "updated"


def test_batch_changes_prevalidate_every_item_before_applying(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f1")
    addDerived(library, "d1")
    library.graph.updateTagAssociations("f1", [], [
        TagAssociation(Tag("shared"), RelationType.Association, "f1"),
    ], [])
    library.graph.updateTagAssociations("d1", [], [
        TagAssociation(Tag("shared"), RelationType.Association, "d1"),
    ], [])
    library.save()

    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f1",)))
    submit(controller, {"expId": "f1", "connect": []})
    controller.advanceState()
    submit(controller, {"questionTags": []})
    controller.advanceState()

    before = [(item.tag.name, item.relation, item.reason)
              for item in library.graph.getExperience("f1").tagAssociations]
    with pytest.raises(ValueError, match="未连接"):
        submit(controller, {"changes": [
            {"expId": "f1", "detach": ["shared"], "connect": [], "revise": []},
            {"expId": "f1", "detach": ["absent"], "connect": [], "revise": []},
        ]})
    after = [(item.tag.name, item.relation, item.reason)
             for item in library.graph.getExperience("f1").tagAssociations]
    assert after == before

    submit(controller, {"noChange": True})
    with pytest.raises(KeyError, match="missing"):
        submit(controller, {
            "update": [{"expId": "d1", "patch": {"desc": "changed"}}],
            "delete": ["missing"],
        })
    assert library.graph.getExperience("d1").desc == "text"


def test_invalid_submission_does_not_consume_or_advance(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("add", text="material"))
    task = controller.task()
    with pytest.raises(ValueError, match="facts"):
        controller.submit({"wrong": []}, task.taskId)
    assert controller.task().taskId == task.taskId
    assert controller.counts()["checkedFactCount"] == 0


def test_prepare_input_prevalidates_all_facts_before_creating_any(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("add", text="material"))
    task = controller.task()
    with pytest.raises(ValueError, match="facts"):
        controller.submit({"facts": [
            {"title": "T", "facts": {
                "environment": [], "background": "", "process": "", "results": [],
            }},
            {"title": "T2", "facts": {"environment": [], "results": []}},
        ]}, task.taskId)
    assert library.graph.getExperiences() == []
    assert controller.task().taskId == task.taskId


def test_storage_failure_rolls_back_in_memory_graph_and_keeps_task(tmp_path, monkeypatch):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f")
    library.save()
    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f",)))
    task = controller.task()

    def fail():
        raise OSError("disk full")

    monkeypatch.setattr(library, "save", fail)
    with pytest.raises(OSError, match="disk full"):
        controller.submit({"expId": "f", "connect": [
            {"tag": "new", "relation": "Association", "reason": "r"}
        ]}, task.taskId)
    assert controller.task().taskId == task.taskId
    assert library.graph.getExperience("f").tagAssociations == []
    assert library.graph.getAllTags() == []


def test_full_update_lifecycle_persists_facts_derived_and_description(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("add", text="raw material"))
    submit(controller, {"facts": [{
        "title": "T", "cue": "C", "conclusion": "X",
        "facts": {"environment": ["e"], "background": "b", "process": "p",
                  "results": [["s", [{"source": "log", "content": "observed"}]]]},
    }]})
    submit(controller, {"expId": "factual-1", "connect": [
        {"tag": "a", "relation": "Association", "reason": "r"}
    ]})
    controller.advanceState()
    submit(controller, {"questionTags": [{"tag": "a", "reason": "r"}]})
    controller.advanceState()
    submit(controller, {"noChange": True})
    submit(controller, {"create": [{
        "title": "D", "cue": "dc", "conclusion": "conditional", "desc": "body",
    }]})
    controller.advanceState()
    submit(controller, {"changes": [{
        "expId": "derived-1", "detach": [],
        "connect": [{"tag": "a", "relation": "Association", "reason": "r"}], "revise": [],
    }]})
    submit(controller, {"changes": []})
    controller.advanceState()
    submit(controller, {"changes": [{"expId": "factual-1", "patch": {"title": "T2"}}]})
    assert controller.advanceState() is False
    assert controller.finished

    loaded = KnowledgeLibrary(library.root)
    factual = loaded.graph.getExperience("factual-1")
    derived = loaded.graph.getExperience("derived-1")
    assert isinstance(factual, FactualExperience) and factual.title == "T2"
    assert factual.results[0][1][0]["content"] == "observed"
    assert isinstance(derived, DerivedExperience) and derived.desc == "body"
    records = (library.root / "fact.jsonl").read_text().splitlines()
    assert json.loads(records[0])["factual-1"]["facts"]["results"][0][1][0]["content"] == "observed"


def test_prepare_input_accepts_empty_tag_asso_but_rejects_nonempty(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("add", text="material"))
    task = controller.task()
    fact = {
        "title": "T",
        "facts": {"environment": [], "background": "", "process": "", "results": []},
    }
    with pytest.raises(ValueError, match="tagAsso"):
        controller.submit({"facts": [{
            **fact,
            "tagAsso": [{"tag": "a", "relation": "Association", "reason": "r"}],
        }]}, task.taskId)
    assert controller.task().taskId == task.taskId
    assert library.graph.getExperiences() == []

    submit(controller, {"facts": [{**fact, "tagAsso": []}]})
    created = library.graph.getExperience("factual-1")
    assert created.tagAssociations == []
    assert controller.action == "tag_fact"


def test_submission_receipt_leaves_next_task_rendering_to_the_channel(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("add", text="material"))
    result = submit(controller, {"facts": [{
        "title": "T",
        "facts": {"environment": [], "background": "", "process": "", "results": []},
    }]})
    assert result.text == "事实已创建：factual-1"
    assert result.nextTaskId == controller.task().taskId
    assert "任务" not in result.text and "tag_fact" not in result.text


def test_edit_derived_create_accepts_empty_tag_asso_but_rejects_nonempty(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("add", text="material"))
    submit(controller, {"facts": [{
        "title": "T", "facts": {
            "environment": [], "background": "", "process": "", "results": [],
        },
    }]})
    submit(controller, {"expId": "factual-1", "connect": []})
    controller.advanceState()
    submit(controller, {"questionTags": []})
    controller.advanceState()
    submit(controller, {"noChange": True})
    assert controller.action == "edit_derived"

    with pytest.raises(ValueError, match="非空 tagAsso"):
        submit(controller, {"create": [{
            "title": "D", "desc": "body",
            "tagAsso": [{"tag": "a", "relation": "Association", "reason": "r"}],
        }]})
    assert not any(experience.id == "derived-1"
                   for experience in library.graph.getExperiences())

    submit(controller, {"create": [{"title": "D", "desc": "body", "tagAsso": []}]})
    created = library.graph.getExperience("derived-1")
    assert created.desc == "body"
    assert created.tagAssociations == []


def test_edit_derived_reads_only_related_derived_scope(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f")
    addDerived(library, "d1")
    addDerived(library, "d2")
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
    submit(controller, {"expId": "f", "connect": []})
    controller.advanceState()
    submit(controller, {"questionTags": []})
    controller.advanceState()
    submit(controller, {"noChange": True})
    assert controller.action == "edit_derived"

    tagText = controller.seekTag("shared")
    assert "d1" in tagText and "d2" not in tagText
    assert controller.seekTag("other") == ""
    assert "text" in controller.seekExperience("d1")
    with pytest.raises(WorkflowError, match="not visible"):
        controller.seekExperience("d2")

    submit(controller, {})
    controller.advanceState()
    assert controller.action == "tag_derived"
    assert "d2" in controller.seekTag("other")
    assert "text" in controller.seekExperience("d2")


def test_scope_iteration_counts_only_consumed_judge_submissions(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "e1")
    addFacts(library, "e2")
    library.save()
    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("e1", "e2")))

    assert controller.counts()["scopeIteration"] == 0
    submit(controller, {"expId": "e1", "connect": []})
    submit(controller, {"expId": "e2", "connect": []})
    controller.advanceState()
    assert controller.counts()["scopeIteration"] == 0

    first = controller.task()
    with pytest.raises(ValueError):
        controller.submit({"wrong": []}, first.taskId)
    assert controller.counts()["scopeIteration"] == 0

    payload = {"questionTags": []}
    result = controller.submit(payload, first.taskId)
    assert controller.counts()["scopeIteration"] == 1
    second = controller.task()
    assert controller.submit(payload, first.taskId) == result
    assert controller.counts()["scopeIteration"] == 1

    with pytest.raises(ValueError):
        controller.submit({"wrong": []}, second.taskId)
    assert controller.counts()["scopeIteration"] == 1
    controller.submit(payload, second.taskId)
    assert controller.counts()["scopeIteration"] == 2
    assert controller.counts()["scopeIteration"] == controller.counts()["checkedFactCount"]
    assert controller.stateComplete
