"""Workflow control plane: queue, permissions, idempotency and persistence."""

import ast
import json
from pathlib import Path

import pytest

from openlibr.core import DerivedExperience, FactualExperience, RelationType, Tag, TagAssociation
from openlibr.storage.library import KnowledgeLibrary
from openlibr.workflows.controller import WorkflowController, WorkflowError, WorkflowRequest


pytestmark = pytest.mark.integration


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


def query(controller, *steps):
    return controller.query(list(steps))


def advance(controller):
    controller.confirmStateEnd()
    return controller.advanceState()


def test_question_queue_marks_only_facts_reached_from_new_tags(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "e1")
    addFacts(library, "e2")
    addFacts(library, "e3")
    library.graph.updateTagAssociations("e1", [], [
        TagAssociation(Tag("tag-a", "a"), RelationType.Primary, "a"),
        TagAssociation(Tag("tag-b", "b"), RelationType.Primary, "b"),
    ], [])
    library.graph.updateTagAssociations("e2", [], [
        TagAssociation(Tag("tag-b", "b"), RelationType.Primary, "b"),
        TagAssociation(Tag("tag-c", "c"), RelationType.Primary, "c"),
    ], [])
    library.graph.updateTagAssociations("e3", [], [
        TagAssociation(Tag("tag-c", "c"), RelationType.Primary, "c"),
    ], [])
    library.save()

    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("e1",)))
    submit(controller, {"expId": "e1", "connect": []})
    advance(controller)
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


def test_marked_tag_expands_only_primary_associations(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "e1")
    addFacts(library, "e2")
    addFacts(library, "e3")
    library.graph.updateTagAssociations("e2", [], [
        TagAssociation(Tag("tag-a", "a"), RelationType.Primary, "belongs to scope a"),
    ], [])
    library.graph.updateTagAssociations("e3", [], [
        TagAssociation(Tag("tag-a", "a"), RelationType.Related, "context for a only"),
    ], [])
    library.save()

    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("e1",)))
    submit(controller, {"expId": "e1", "connect": []})
    advance(controller)
    assert controller.task().itemId == "e1"
    submit(controller, {"questionTags": [{"tag": "a", "reason": "scope is mixed"}]})
    assert controller.task().itemId == "e2"
    submit(controller, {"questionTags": []})
    assert controller.stateComplete
    assert controller.counts()["checkedFactCount"] == 2
    assert "e3" not in controller.checkpoint()["controller"]["checked"]


def test_derived_content_is_hidden_until_reorganize_applies_and_then_readable(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f")
    addDerived(library, "d")
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Primary, "f"),
    ], [])
    library.graph.updateTagAssociations("d", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Primary, "d"),
    ], [])
    library.save()

    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f",)))
    tagged = query(controller, {"command": "seek", "mode": "tag", "value": "shared"})
    assert [experience.id for experience in tagged["experiences"]] == ["f"]
    with pytest.raises(WorkflowError, match="not visible"):
        query(controller, {"command": "seek", "mode": "exp", "value": "d"})

    submit(controller, {"expId": "f", "connect": []})
    advance(controller)
    submit(controller, {"questionTags": []})
    advance(controller)
    assert controller.action == "reorganize_tags"
    with pytest.raises(WorkflowError, match="not visible"):
        query(controller, {"command": "seek", "mode": "exp", "value": "d"})
    submit(controller, {"noChange": True})
    assert controller.action == "edit_derived" and controller.derivedVisible
    tagged = query(controller, {"command": "seek", "mode": "tag", "value": "shared"})
    assert {experience.id for experience in tagged["experiences"]} == {"d", "f"}
    experience = query(controller, {"command": "seek", "mode": "exp", "value": "d"})
    assert "text" in experience["experience"].desc


def test_no_change_false_does_not_confirm_reorganization_or_open_derived(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f")
    addDerived(library, "d")
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Primary, "f"),
    ], [])
    library.graph.updateTagAssociations("d", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Primary, "d"),
    ], [])
    library.save()

    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f",)))
    submit(controller, {"expId": "f", "connect": []})
    advance(controller)
    submit(controller, {"questionTags": []})
    advance(controller)

    reorganize = controller.task()
    with pytest.raises(ValueError, match="noChange:false"):
        controller.submit({"noChange": False}, reorganize.taskId)
    with pytest.raises(ValueError, match="changes 不能为空"):
        controller.submit({"changes": []}, reorganize.taskId)
    assert controller.action == "reorganize_tags"
    assert not controller.derivedVisible
    with pytest.raises(WorkflowError, match="not visible"):
        query(controller, {"command": "seek", "mode": "exp", "value": "d"})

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
    advance(controller)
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
    advance(controller)
    assert controller.finished
    assert controller.submit(payload, task.taskId) == result
    with pytest.raises(WorkflowError, match="different answer"):
        controller.submit({"abstract": "other", "reference": []}, task.taskId)


def test_ask_accepts_only_the_final_answer_not_intermediate_exploration(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("ask", question="what applies?"))
    task = controller.task()
    assert task.action == "compose_answer"
    assert "locate_entry" in task.instruction and "explore" in task.instruction
    with pytest.raises(ValueError, match="abstract"):
        controller.submit({"entry": "factual-1"}, task.taskId)
    result = controller.submit({"abstract": "Answer.", "reference": []}, task.taskId)
    assert result.stateComplete
    assert result.text == "已形成回答，引用 0 条经验。"
    assert "Answer." not in result.text
    assert controller.answer == {"abstract": "Answer.", "reference": []}


def test_reorganize_and_fact_maintenance_reject_out_of_scope_targets(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f1")
    addFacts(library, "f2")
    addDerived(library, "d1")
    addDerived(library, "d2")
    library.graph.updateTagAssociations("f1", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Primary, "f1"),
    ], [])
    library.graph.updateTagAssociations("d1", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Primary, "d1"),
    ], [])
    library.save()

    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f1",)))
    submit(controller, {"expId": "f1", "connect": []})
    advance(controller)
    submit(controller, {"questionTags": [
        {"tag": "shared", "reason": "共享条件"},
        {"tag": "shared", "reason": "另一个理由"},
    ]})
    advance(controller)

    text = " ".join(controller.task().details)
    assert "shared" in text and "共享条件" in text and "另一个理由" in text
    assert "f1" in text and "f2" not in text

    with pytest.raises(ValueError, match="范围"):
        submit(controller, {"changes": [{
            "expId": "f2", "detach": [], "connect": [], "revise": [],
        }]})

    submit(controller, {"noChange": True})
    assert controller.action == "edit_derived"
    text = " ".join(controller.task().details)
    assert "d1" in text and "d2" not in text
    with pytest.raises(ValueError, match="范围"):
        submit(controller, {"delete": ["d2"]})
    with pytest.raises(ValueError, match="范围"):
        submit(controller, {"update": [{"expId": "d2", "patch": {"desc": "x"}}]})
    submit(controller, {"update": [{"expId": "d1", "patch": {"desc": "updated"}}]})
    assert library.graph.getExperience("d1").desc == "updated"

    advance(controller)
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
    advance(controller)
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
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Primary, "f1"),
    ], [])
    library.graph.updateTagAssociations("d1", [], [
        TagAssociation(Tag("tag-shared", "shared"), RelationType.Primary, "d1"),
    ], [])
    library.save()

    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f1",)))
    submit(controller, {"expId": "f1", "connect": []})
    advance(controller)
    submit(controller, {"questionTags": []})
    advance(controller)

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


def test_checkpoint_failure_before_install_rolls_back_and_does_not_consume(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f")
    library.save()

    def fail(checkpoint):
        raise OSError("disk full")

    controller = WorkflowController(
        library, WorkflowRequest("merge", mergeIds=("f",)), persist=fail,
    )
    task = controller.task()
    with pytest.raises(OSError, match="disk full"):
        controller.submit({"expId": "f", "connect": [
            {"tag": "new", "relation": "Primary", "reason": "r"}
        ]}, task.taskId)
    assert controller.task().taskId == task.taskId
    assert controller.counts()["checkedFactCount"] == 0
    assert library.graph.getExperience("f").tagAssociations == []
    assert library.graph.getAllTags() == []


def test_full_update_lifecycle_persists_facts_derived_and_description(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("add", text="raw material"))
    prepared = submit(controller, {"facts": [{
        "title": "T", "cue": "C", "conclusion": "X",
        "facts": {"environment": ["e"], "background": "b", "process": "p",
                  "results": [["s", [{"source": "log", "content": "observed"}]]]},
    }]})
    factId = controller.task().itemId
    assert factId is not None
    assert prepared.text == f"已创建 1 条事实：《T》（{factId}）。"
    tagged = submit(controller, {"expId": factId, "connect": [
        {"tag": "a", "relation": "Primary", "reason": "r"}
    ]})
    assert tagged.text == f"已为 《T》（{factId}） 应用暂定标签：a。"
    advance(controller)
    judged = submit(controller, {"questionTags": [{"tag": "a", "reason": "r"}]})
    assert f"已检查 《T》（{factId}）" in judged.text
    assert "标记问题标签：a" in judged.text and "新增待查 0 条事实" in judged.text
    advance(controller)
    reorganized = submit(controller, {"noChange": True})
    assert "标签组织保持不变" in reorganized.text
    created = submit(controller, {"create": [{
        "title": "D", "cue": "dc", "conclusion": "conditional", "desc": "body",
    }]})
    derivedId = next(
        experience.id for experience in library.graph.getExperiences()
        if isinstance(experience, DerivedExperience)
    )
    assert created.text == f"新建 1 条派生：《D》（{derivedId}）。"
    advance(controller)
    taggedDerived = submit(controller, {"changes": [{
        "expId": derivedId, "detach": [],
        "connect": [{"tag": "a", "relation": "Primary", "reason": "r"}], "revise": [],
    }]})
    assert "1 个派生经验应用标签关联变更" in taggedDerived.text
    taggedFacts = submit(controller, {"changes": [{
        "expId": factId, "detach": [], "connect": [], "revise": [],
    }]})
    assert taggedFacts.text == "未修改事实标签关联。"
    advance(controller)
    described = submit(controller, {"changes": [{"expId": factId, "patch": {"title": "T2"}}]})
    assert described.text == f"已应用 1 条事实描述变更：《T2》（{factId}）。"
    assert advance(controller) is False
    assert controller.finished

    loaded = KnowledgeLibrary(library.root)
    factual = loaded.graph.getExperience(factId)
    derived = loaded.graph.getExperience(derivedId)
    assert isinstance(factual, FactualExperience) and factual.title == "T2"
    assert factual.results[0][1][0]["content"] == "observed"
    assert isinstance(derived, DerivedExperience) and derived.desc == "body"
    records = (library.root / "fact.jsonl").read_text().splitlines()
    assert json.loads(records[0])[factId]["facts"]["results"][0][1][0]["content"] == "observed"


@pytest.mark.parametrize("patch", [{}, {"title": "T"}])
def test_summaries_report_only_actual_content_and_association_changes(tmp_path, patch):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f", title="T", cue="C")
    addDerived(library, "d", title="D", cue="DC")
    addDerived(library, "d2", title="D2", cue="DC2")
    shared = TagAssociation(Tag("tag-shared", "shared"), RelationType.Primary, "r")
    for expId in ("f", "d", "d2"):
        library.graph.updateTagAssociations(expId, [], [shared], [])
    library.save()

    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f",)))
    retained = submit(controller, {"expId": "f", "connect": []})
    assert "保留原有暂定标签：shared" in retained.text
    advance(controller)
    submit(controller, {"questionTags": []})
    advance(controller)
    reorganized = submit(controller, {"noChange": True})
    assert "标签组织保持不变" in reorganized.text
    assert "派生维护阶段已开放" not in reorganized.text

    derived = submit(controller, {"update": [
        {"expId": "d", "patch": {
            "title": "D", "cue": "DC", "conclusion": "conditional", "desc": "text",
        }},
        {"expId": "d2", "patch": {"desc": "changed"}},
    ]})
    assert derived.text == "修改 1 条派生：《D2》（d2）。"
    advance(controller)
    derivedTags = submit(controller, {"changes": [{
        "expId": "d", "detach": [], "connect": [], "revise": [],
    }]})
    assert derivedTags.text == "未修改派生标签关联。"
    factTags = submit(controller, {"changes": [{
        "expId": "f", "detach": [], "connect": [], "revise": [],
    }]})
    assert factTags.text == "未修改事实标签关联。"
    advance(controller)
    description = submit(controller, {"changes": [{"expId": "f", "patch": patch}]})
    assert description.text == "未修改事实描述。"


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
            "tagAsso": [{"tag": "a", "relation": "Primary", "reason": "r"}],
        }]}, task.taskId)
    assert controller.task().taskId == task.taskId
    assert library.graph.getExperiences() == []

    submit(controller, {"facts": [{**fact, "tagAsso": []}]})
    created = library.graph.getExperiences()[0]
    assert created.tagAssociations == []
    assert controller.action == "tag_fact"


def test_submission_receipt_leaves_next_task_rendering_to_the_channel(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("add", text="material"))
    result = submit(controller, {"facts": [{
        "title": "T",
        "facts": {"environment": [], "background": "", "process": "", "results": []},
    }]})
    createdId = controller.task().itemId
    assert createdId is not None
    assert result.text == f"已创建 1 条事实：《T》（{createdId}）。"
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
    submit(controller, {"expId": controller.task().itemId, "connect": []})
    advance(controller)
    submit(controller, {"questionTags": []})
    advance(controller)
    submit(controller, {"noChange": True})
    assert controller.action == "edit_derived"

    with pytest.raises(ValueError, match="非空 tagAsso"):
        submit(controller, {"create": [{
            "title": "D", "desc": "body",
            "tagAsso": [{"tag": "a", "relation": "Primary", "reason": "r"}],
        }]})
    assert not any(isinstance(experience, DerivedExperience)
                   for experience in library.graph.getExperiences())

    submit(controller, {"create": [{"title": "D", "desc": "body", "tagAsso": []}]})
    created = next(
        experience for experience in library.graph.getExperiences()
        if isinstance(experience, DerivedExperience)
    )
    assert created.desc == "body"
    assert created.tagAssociations == []


def test_edit_derived_reads_only_related_derived_scope(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f")
    addDerived(library, "d1")
    addDerived(library, "d2")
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
    submit(controller, {"expId": "f", "connect": []})
    advance(controller)
    submit(controller, {"questionTags": []})
    advance(controller)
    submit(controller, {"noChange": True})
    assert controller.action == "edit_derived"

    tagged = query(controller, {"command": "seek", "mode": "tag", "value": "shared"})
    ids = {experience.id for experience in tagged["experiences"]}
    assert "d1" in ids and "d2" not in ids
    other = query(controller, {"command": "seek", "mode": "tag", "value": "other"})
    assert other["experiences"] == []
    assert "text" in query(
        controller, {"command": "seek", "mode": "exp", "value": "d1"},
    )["experience"].desc
    with pytest.raises(WorkflowError, match="not visible"):
        query(controller, {"command": "seek", "mode": "exp", "value": "d2"})

    submit(controller, {})
    advance(controller)
    assert controller.action == "tag_derived"
    assert [experience.id for experience in query(
        controller, {"command": "seek", "mode": "tag", "value": "other"},
    )["experiences"]] == ["d2"]
    assert "text" in query(
        controller, {"command": "seek", "mode": "exp", "value": "d2"},
    )["experience"].desc


def test_scope_iteration_counts_only_consumed_judge_submissions(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "e1")
    addFacts(library, "e2")
    library.save()
    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("e1", "e2")))

    assert controller.counts()["scopeIteration"] == 0
    submit(controller, {"expId": "e1", "connect": []})
    submit(controller, {"expId": "e2", "connect": []})
    advance(controller)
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


def test_cli_tag_names_resolve_to_allocated_tag_resources(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFacts(library, "f")
    library.save()
    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f",)))
    submit(controller, {
        "expId": "f",
        "connect": [{
            "tag": "共享条件", "relation": "Primary", "reason": "r",
        }],
    })
    tag = library.graph.findTag("共享条件")
    assert tag is not None
    assert library.graph.getExperience("f").tagAssociations[0].tag is tag
    assert f'"tag": "{tag.id}"' in library.contents()["fact.jsonl"]
    assert f'"{tag.id}": {{"name": "共享条件"}}' in library.contents()["tag.jsonl"]
    renamed = library.graph.renameTag(tag.id, "新名称")
    assert library.graph.findTag("共享条件") is None
    assert library.graph.findTag("新名称") is renamed
    assert library.graph.getExperience("f").tagAssociations[0].tag is renamed


@pytest.mark.unit
def test_workflow_layer_delegates_resource_identity_to_the_factory():
    import openlibr.workflows.controller as controller_module

    source = Path(controller_module.__file__).read_text(encoding="utf-8")
    assert "nextResourceId" not in source
    assert '"exp-' not in source
    assert '"tag-' not in source
    assert "_parseKnowledge" not in source
    assert "parseContents" in source
    assert ".resourceIds(" in source
    tree = ast.parse(source)
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert "time" not in imported
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef):
            continue
        if node.name not in {"_prepareInput", "_editDerived"}:
            continue
        body = ast.get_source_segment(source, node) or ""
        assert "nextResourceId" not in body
        assert "hashlib" not in body
        assert "time" not in body
