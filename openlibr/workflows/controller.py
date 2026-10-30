"""In-memory workflow control plane for update/organize and retrieval.

The controller owns the current activity/action, task binding, queue, checked
set, completion record and stage permissions. Knowledge content remains in the
storage-backed graph. Nothing here is reconstructed from a model's prose, and
``state.json`` is not used as a recovery source (v1 does not resume).
"""

from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import dataclass
import json
from threading import RLock
from uuid import uuid4

from ..core.builder import parseAssociations
from ..core.derived import DerivedExperience
from ..core.factual import FactualExperience, parseFacts
from ..core.tag import Tag
from ..storage.library import KnowledgeLibrary


INITIALIZE = "initialize_experience"
QUESTION = "question_experiences"
REORGANIZE = "reorganize_prior"
RETAG = "retag_experiences"
EDIT_FACTS = "edit_facts"
ANSWER = "answer_question"

_ACTIVITY_ORDER = (INITIALIZE, QUESTION, REORGANIZE, RETAG, EDIT_FACTS)


class WorkflowError(Exception):
    """A workflow request cannot be completed under the current state."""


@dataclass(frozen=True)
class WorkflowRequest:
    operation: str
    text: str | None = None
    materials: tuple[str, ...] = ()
    mergeIds: tuple[str, ...] = ()
    question: str | None = None

    def __post_init__(self):
        if self.operation not in {"add", "merge", "ask"}:
            raise ValueError("operation must be add, merge or ask")
        if self.operation == "add" and not (self.text or "").strip():
            raise ValueError("add requires nonempty text")
        if self.operation == "merge" and not self.mergeIds:
            raise ValueError("merge requires at least one experience id")
        if self.operation == "merge" and self.text:
            raise ValueError("merge does not accept material text")
        if self.operation == "ask" and not (self.question or "").strip():
            raise ValueError("ask requires a nonempty question")


@dataclass(frozen=True)
class WorkflowTask:
    taskId: str
    activity: str
    action: str
    itemId: str | None
    instruction: str
    example: dict | None = None
    details: tuple[str, ...] = ()


@dataclass(frozen=True)
class SubmissionResult:
    """One consumed submission; it never announces workflow completion.

    ``stateComplete`` means this business state's work is done. ``finished``
    is reserved for a caller that has already crossed the final state boundary;
    a cached replay returns the original receipt verbatim and must not merge in
    the controller's later ``finished`` value.
    """

    text: str
    stateComplete: bool = False
    finished: bool = False
    nextTaskId: str | None = None


class WorkflowController:
    def __init__(self, library: KnowledgeLibrary, request: WorkflowRequest) -> None:
        self.library = library
        self.request = request
        self._lock = RLock()
        self._task: WorkflowTask | None = None
        self._completed: dict[str, SubmissionResult] = {}
        self._completedPayloads: dict[str, str] = {}
        self._counter = 0
        self._stateComplete = False
        self._finished = False
        self._entryQueue: deque[str] = deque()
        self._entryIds: list[str] = []
        self._pending: deque[str] = deque()
        self._pendingMembers: set[str] = set()
        self._checked: set[str] = set()
        self._marked: list[str] = []
        self._markedSet: set[str] = set()
        self._markedReasons: dict[str, list[str]] = {}
        self._affectedFacts: set[str] = set()
        self._derivedScope: set[str] = set()
        self._currentItem: str | None = None
        self._derivedVisible = False
        self._answer: dict | None = None
        self._start()

    # ------------------------------------------------------------------ state
    @property
    def activity(self) -> str | None:
        return self._task.activity if self._task is not None else self._activity

    @property
    def action(self) -> str | None:
        return self._task.action if self._task is not None else self._action

    @property
    def stateComplete(self) -> bool:
        return self._stateComplete

    @property
    def finished(self) -> bool:
        return self._finished

    @property
    def derivedVisible(self) -> bool:
        return self._derivedVisible

    @property
    def answer(self) -> dict | None:
        return deepcopy(self._answer)

    def counts(self) -> dict[str, int]:
        return {
            "markedTagCount": len(self._marked),
            "pendingFactCount": len(self._pending),
            "checkedFactCount": len(self._checked),
            "scopeIteration": len(self._checked),
        }

    def _start(self) -> None:
        if self.request.operation == "ask":
            self._activity, self._action = ANSWER, "compose_answer"
            self._derivedVisible = True
            self._task = self._newTask(
                "compose_answer", None,
                "选择入口并沿经验与标签探索；locate_entry、explore 与 compose_answer 是同一会话内的"
                "方法，不需要分别提交中间入口或探索 JSON。只提交一次最终回答。",
                {"abstract": "Findings, applicability and gaps.", "reference": [
                    {"id": "factual-example", "title": "A recorded check", "cue": "Conditions."}
                ]},
            )
            return
        self._activity = INITIALIZE
        if self.request.operation == "merge":
            for expId in self.request.mergeIds:
                experience = self.library.graph.getExperience(expId)
                if not isinstance(experience, FactualExperience):
                    raise WorkflowError(f"merge target is not a factual experience: {expId}")
                if expId in self._entryIds:
                    continue
                self._entryQueue.append(expId)
                self._entryIds.append(expId)
            self._action = "tag_fact"
            self._setNextTagFact()
            return
        self._action = "prepare_input"
        self._task = self._newTask(
            "prepare_input", None,
            "把文字素材整理为事实记录；固定事实与依据内嵌，不读取派生经验。",
            {
                "facts": [{
                    "title": "A recorded observation",
                    "cue": "Conditions and observations from one check.",
                    "conclusion": "Limited to the recorded conditions.",
                    "facts": {
                        "environment": ["condition"],
                        "background": "What was being done.",
                        "process": "What actually happened.",
                        "results": [["A concrete result.", [
                            {"source": "run.log", "lines": [1, 2], "content": "Observed text."}
                        ]]],
                    },
                }]
            },
        )

    # --------------------------------------------------------------- task I/O
    def task(self) -> WorkflowTask | None:
        with self._lock:
            return self._task

    def submit(self, payload: object, taskId: str | None = None) -> SubmissionResult:
        with self._lock:
            if not isinstance(payload, dict):
                raise ValueError("任务答案必须是 JSON 对象")
            canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False)
            if not isinstance(taskId, str) or not taskId:
                raise WorkflowError("Submission is not bound to a task; call task --get first")
            cached = self._completed.get(taskId)
            if cached is not None:
                if self._completedPayloads.get(taskId) != canonical:
                    raise WorkflowError(
                        "The task was already completed with a different answer; "
                        "run task --get to bind the next task"
                    )
                return cached
            if self._finished:
                raise WorkflowError("Workflow is already complete")
            if self._stateComplete or self._task is None:
                raise WorkflowError("No current task; the state is complete")
            task = self._task
            if taskId != task.taskId:
                raise WorkflowError(
                    "Submission is not bound to the current task; run task --get"
                )
            result = self._apply(task, payload)
            self._completed[task.taskId] = result
            self._completedPayloads[task.taskId] = canonical
            return result

    def advanceState(self) -> bool:
        """Cross a state boundary after its work record and agent end agree."""
        with self._lock:
            if not self._stateComplete:
                raise WorkflowError("Current state has no completion record")
            if self._finished:
                return False
            if self._activity == ANSWER:
                self._finished = True
                self._task = None
                return False
            index = _ACTIVITY_ORDER.index(self._activity)
            if index + 1 >= len(_ACTIVITY_ORDER):
                self._finished = True
                self._task = None
                return False
            self._activity = _ACTIVITY_ORDER[index + 1]
            self._stateComplete = False
            if self._activity == QUESTION:
                self._beginQuestion()
            elif self._activity == REORGANIZE:
                self._action = "reorganize_tags"
                self._derivedVisible = False
                self._affectedFacts = set(self._checked) | set(self._entryIds)
                self._derivedScope = set()
                self._task = self._newTask(
                    "reorganize_tags", None,
                    "范围检查已完成；根据标记与受影响事实重组标签，或提交 noChange:true 确认无需改组。"
                    "不得修改范围外事实，此阶段仍不得读取派生经验。",
                    {"changes": [{"expId": "factual-example", "detach": [],
                                  "connect": [{"tag": "split", "relation": "Association",
                                               "reason": "The fact belongs to a narrower class."}],
                                  "revise": []}]},
                    self._scopeDetails(),
                )
            elif self._activity == RETAG:
                self._action = "tag_derived"
                self._derivedVisible = True
                self._task = self._newTask(
                    "tag_derived", None,
                    "先为相关派生经验贴更新后的标签；只提交范围内的派生 changes 数组。",
                    {"changes": [{"expId": "derived-example", "detach": [], "connect": [], "revise": []}]},
                    self._scopeDetails(derived=True),
                )
            elif self._activity == EDIT_FACTS:
                self._action = "edit_description"
                self._derivedVisible = True
                self._task = self._newTask(
                    "edit_description", None,
                    "最后修改受影响事实经验的共有可编辑字段 title、cue、conclusion；固定事实与依据不变。",
                    {"changes": [{"expId": "factual-example", "patch": {"title": "Updated title"}}]},
                    self._scopeDetails(),
                )
            return True

    # ------------------------------------------------------------- submissions
    def _apply(self, task: WorkflowTask, payload: dict) -> SubmissionResult:
        action = task.action
        if action == "prepare_input":
            return self._prepareInput(payload)
        if action == "tag_fact":
            return self._tagFact(task, payload)
        if action == "judge_current":
            return self._judge(task, payload)
        if action == "reorganize_tags":
            return self._reorganize(payload)
        if action == "edit_derived":
            return self._editDerived(payload)
        if action == "tag_derived":
            return self._tagChanges(payload, DerivedExperience, phase="tag_facts")
        if action == "tag_facts":
            return self._tagChanges(payload, FactualExperience, complete=True)
        if action == "edit_description":
            return self._editDescriptions(payload)
        if action == "compose_answer":
            return self._compose(payload)
        raise WorkflowError(f"Unknown action: {action}")

    def _prepareInput(self, payload: dict) -> SubmissionResult:
        facts = payload.get("facts")
        if set(payload) != {"facts"}:
            raise ValueError("prepare_input 只接受 facts 数组")
        if not isinstance(facts, list) or not facts:
            raise ValueError("facts 必须是非空数组")
        graph = self.library.graph
        existing = {experience.id for experience in graph.getExperiences()}
        prepared: list[tuple[str, dict, dict]] = []
        for index, fact in enumerate(facts, start=1):
            if not isinstance(fact, dict):
                raise ValueError("facts 数组每项必须是 JSON 对象")
            body = dict(fact)
            expId = body.pop("id", None)
            if expId is None:
                expId = self._nextFactId(index, existing)
            if not isinstance(expId, str) or not expId:
                raise ValueError("fact id must be a nonempty string")
            if expId in existing:
                raise ValueError(f"Experience id already exists: {expId}")
            if set(body) - {"title", "cue", "conclusion", "tagAsso", "facts"}:
                raise ValueError("prepare_input 的事实项包含未知字段")
            if "title" not in body or not isinstance(body["title"], str):
                raise ValueError("每个事实项必须包含字符串 title")
            if any(
                not isinstance(body[key], str)
                for key in ("cue", "conclusion") if key in body
            ):
                raise ValueError("事实项的 cue、conclusion 必须是字符串")
            if "tagAsso" in body:
                if not isinstance(body["tagAsso"], list):
                    raise ValueError("tagAsso 必须是数组")
                if body["tagAsso"]:
                    raise ValueError("新事实只能提交空 tagAsso；暂定标签在 tag_fact 阶段提交")
            parseFacts(body.get("facts"))
            prepared.append((expId, body["facts"], {
                key: body[key]
                for key in ("title", "cue", "conclusion", "tagAsso") if key in body
            }))
            existing.add(expId)
        created: list[str] = []
        try:
            builder = graph.createExperienceBuilder()
            for expId, factBody, description in prepared:
                builder.createFactual(expId, factBody, description)
                created.append(expId)
            self.library.save()
        except BaseException:
            self.library.reload()
            raise
        self._entryQueue.extend(created)
        self._entryIds.extend(created)
        self._action = "tag_fact"
        self._setNextTagFact()
        return SubmissionResult(
            "事实已创建：" + ", ".join(created),
            nextTaskId=self._task.taskId if self._task else None,
        )

    def _tagFact(self, task: WorkflowTask, payload: dict) -> SubmissionResult:
        if set(payload) - {"expId", "connect"}:
            raise ValueError("tag_fact 接受 expId 与 connect 数组")
        expId = payload.get("expId")
        if expId != task.itemId:
            raise ValueError(f"当前对象是 {task.itemId}，提交的 expId 不符")
        connect = parseAssociations(payload.get("connect", []))
        self._mutate(lambda: self.library.graph.updateTagAssociations(expId, [], connect, []))
        self._setNextTagFact()
        if self._task is None:
            self._stateComplete = True
            return SubmissionResult("初始化经验工作完成。", stateComplete=True)
        return SubmissionResult(
            "暂定标签已应用。",
            nextTaskId=self._task.taskId,
        )

    def _beginQuestion(self) -> None:
        self._action = "judge_current"
        entries = list(self._entryIds)
        if not entries:
            self._stateComplete = True
            self._task = None
            return
        self._currentItem = entries[0]
        self._pending = deque(entries[1:])
        self._pendingMembers = set(entries[1:])
        self._checked = set()
        self._marked = []
        self._markedSet = set()
        self._markedReasons = {}
        self._affectedFacts = set(entries)
        self._derivedScope = set()
        self._task = self._newTask(
            "judge_current", self._currentItem,
            "判断当前事实是否需要新增问题 tag；只提交标记，不改写经验或重组标签。空数组表示不新增。",
            {"questionTags": [{"tag": "packing", "reason": "The fact involves packing conditions."}]},
        )

    def _judge(self, task: WorkflowTask, payload: dict) -> SubmissionResult:
        if set(payload) != {"questionTags"}:
            raise ValueError("judge_current 只接受 questionTags 数组")
        questionTags = payload["questionTags"]
        if not isinstance(questionTags, list):
            raise ValueError("questionTags 必须是数组")
        parsed: list[tuple[str, str]] = []
        for item in questionTags:
            if not isinstance(item, dict) or set(item) != {"tag", "reason"}:
                raise ValueError("questionTags 每项必须包含 tag 与 reason")
            tag, reason = item["tag"], item["reason"]
            if not isinstance(tag, str) or not tag:
                raise ValueError("questionTags.tag 必须是非空字符串")
            if not isinstance(reason, str):
                raise ValueError("questionTags.reason 必须是字符串")
            parsed.append((tag, reason))
        current = task.itemId
        assert current is not None
        self._checked.add(current)
        for tag, reason in parsed:
            self._markedReasons.setdefault(tag, []).append(reason)
            if tag in self._markedSet:
                continue
            self._marked.append(tag)
            self._markedSet.add(tag)
            try:
                related = self.library.graph.findExperiences(Tag(tag))
            except KeyError:
                related = []
            for experience in related:
                if not isinstance(experience, FactualExperience):
                    continue
                expId = experience.id
                if expId in self._checked or expId in self._pendingMembers:
                    continue
                self._pending.append(expId)
                self._pendingMembers.add(expId)
        if self._pending:
            nextId = self._pending.popleft()
            self._pendingMembers.discard(nextId)
            self._currentItem = nextId
            self._task = self._newTask(
                "judge_current", nextId,
                "判断当前事实是否需要新增问题 tag；只提交标记，不改写经验或重组标签。空数组表示不新增。",
                {"questionTags": [{"tag": "packing", "reason": "The fact involves packing conditions."}]},
            )
            return SubmissionResult(
                "当前判断已消费。",
                nextTaskId=self._task.taskId,
            )
        self._stateComplete = True
        self._task = None
        return SubmissionResult("本轮经验质疑完成，所有待查事实均已检查。", stateComplete=True)

    def _reorganize(self, payload: dict) -> SubmissionResult:
        noChange = payload.get("noChange")
        changes = payload.get("changes")
        if noChange is not None:
            if set(payload) != {"noChange"} or not isinstance(noChange, bool):
                raise ValueError("reorganize_tags 的 noChange 必须是布尔值且单独提交")
            if not noChange:
                raise ValueError(
                    "noChange:false 不能确认无需改组；请提交 changes，或用 noChange:true 确认组织不变"
                )
        elif changes is not None:
            if set(payload) != {"changes"} or not isinstance(changes, list):
                raise ValueError("reorganize_tags 的 changes 必须是数组")
            if not changes:
                raise ValueError(
                    "reorganize_tags 的 changes 不能为空；无需改组时提交 noChange:true"
                )
        else:
            raise ValueError("reorganize_tags 需要 noChange 或 changes")
        scopeTags = self._scopeTagNames()
        if changes:
            self._applyChanges(
                changes, FactualExperience, allowedIds=self._affectedFacts
            )
        scopeTags |= self._scopeTagNames()
        self._derivedScope = self._collectRelatedDerived(scopeTags)
        self._derivedVisible = True
        self._action = "edit_derived"
        self._task = self._newTask(
            "edit_derived", None,
            "标签重组已应用或确认无需改组。现在首次允许读取相关派生经验；先维护派生内容，"
            "提交 create、update、delete，只可改相关工作派生。",
            {
                "create": [{"title": "An explanatory model", "cue": "A possible relationship.",
                            "conclusion": "Conditional.", "desc": "## Interpretation\n..."}],
                "update": [{"expId": "derived-example", "patch": {"desc": "Revised explanation."}}],
                "delete": [],
            },
            self._scopeDetails(derived=True),
        )
        return SubmissionResult(
            "标签重组已应用；派生读取已开放。",
            nextTaskId=self._task.taskId,
        )

    def _editDerived(self, payload: dict) -> SubmissionResult:
        if set(payload) - {"create", "update", "delete"}:
            raise ValueError("edit_derived 只接受 create、update、delete")
        creates = payload.get("create", [])
        updates = payload.get("update", [])
        deletes = payload.get("delete", [])
        if not isinstance(creates, list) or not isinstance(updates, list) or not isinstance(deletes, list):
            raise ValueError("create、update、delete 必须是数组")
        graph = self.library.graph
        existing = {experience.id for experience in graph.getExperiences()}
        deletedIds: list[str] = []
        deletedSet: set[str] = set()
        for expId in deletes:
            if not isinstance(expId, str) or not expId:
                raise ValueError("delete 每项必须是经验 id")
            experience = graph.getExperience(expId)
            if not isinstance(experience, DerivedExperience):
                raise ValueError("delete 只能删除派生经验")
            if expId not in self._derivedScope:
                raise ValueError(f"派生维护范围外: {expId}")
            if expId in deletedSet:
                raise ValueError(f"delete 重复经验 id: {expId}")
            deletedIds.append(expId)
            deletedSet.add(expId)
        preparedUpdates: list[tuple[str, dict]] = []
        for item in updates:
            if not isinstance(item, dict) or set(item) != {"expId", "patch"}:
                raise ValueError("update 每项必须包含 expId 与 patch")
            expId = item["expId"]
            if not isinstance(expId, str) or not expId:
                raise ValueError("update.expId 必须是非空字符串")
            if expId in deletedSet:
                raise ValueError(f"update 不能修改同一批中删除的经验: {expId}")
            experience = graph.getExperience(expId)
            if not isinstance(experience, DerivedExperience):
                raise ValueError("update 只能修改派生经验")
            if expId not in self._derivedScope:
                raise ValueError(f"派生维护范围外: {expId}")
            patch = item["patch"]
            if not isinstance(patch, dict):
                raise ValueError("update.patch 必须是 JSON 对象")
            unknown = set(patch) - {"title", "cue", "conclusion", "desc"}
            if unknown:
                raise ValueError(f"update.patch 包含未知字段: {', '.join(sorted(unknown))}")
            if any(not isinstance(value, str) for value in patch.values()):
                raise ValueError("update.patch 的值必须是字符串")
            preparedUpdates.append((expId, patch))
        preparedCreates: list[tuple[str, dict]] = []
        reserved = set(existing)
        for item in creates:
            if not isinstance(item, dict):
                raise ValueError("create 每项必须是 JSON 对象")
            content = dict(item)
            if "tagAsso" in content:
                if not isinstance(content["tagAsso"], list):
                    raise ValueError("create.tagAsso 必须是数组")
                if content["tagAsso"]:
                    raise ValueError("派生内容维护阶段先修改内容，不能同时提交非空 tagAsso")
            expId = content.pop("id", None)
            if expId is None:
                expId = self._nextDerivedId(reserved)
            if not isinstance(expId, str) or not expId:
                raise ValueError("create.id 必须是非空字符串")
            if expId in reserved:
                raise ValueError(f"Experience id already exists: {expId}")
            unknown = set(content) - {"title", "cue", "conclusion", "desc", "tagAsso"}
            if unknown:
                raise ValueError(f"create 包含未知字段: {', '.join(sorted(unknown))}")
            if not isinstance(content.get("title"), str):
                raise ValueError("create.title 必须是字符串")
            if any(
                not isinstance(content[key], str)
                for key in ("cue", "conclusion", "desc") if key in content
            ):
                raise ValueError("create 的 cue、conclusion、desc 必须是字符串")
            preparedCreates.append((expId, content))
            reserved.add(expId)

        def apply():
            builder = graph.createExperienceBuilder()
            for expId in deletedIds:
                graph.removeExperience(expId)
            for expId, patch in preparedUpdates:
                graph.updateExperience(expId, patch)
            for expId, content in preparedCreates:
                builder.createDerived(expId, content)

        self._mutate(apply)
        self._derivedScope.difference_update(deletedSet)
        self._derivedScope.update(expId for expId, _content in preparedCreates)
        self._stateComplete = True
        self._task = None
        return SubmissionResult("先验知识重组工作完成。", stateComplete=True)

    def _tagChanges(self, payload: dict, expectedType, *, phase: str | None = None, complete: bool = False) -> SubmissionResult:
        if set(payload) != {"changes"} or not isinstance(payload["changes"], list):
            raise ValueError("提交必须是只含 changes 数组的对象")
        if expectedType is DerivedExperience:
            allowed = self._derivedScope
        else:
            allowed = self._affectedFacts
        self._applyChanges(payload["changes"], expectedType, allowedIds=allowed)
        if complete:
            self._stateComplete = True
            self._task = None
            return SubmissionResult("经验再标签化工作完成。", stateComplete=True)
        self._action = phase or "tag_facts"
        self._task = self._newTask(
            "tag_facts", None,
            "派生关联已应用；现在为受影响的事实经验提交新标签关联，不得修改范围外事实。",
            {"changes": [{"expId": "factual-example", "detach": [], "connect": [], "revise": []}]},
            self._scopeDetails(),
        )
        return SubmissionResult(
            "派生关联已应用。",
            nextTaskId=self._task.taskId,
        )

    def _editDescriptions(self, payload: dict) -> SubmissionResult:
        if set(payload) != {"changes"} or not isinstance(payload["changes"], list):
            raise ValueError("edit_description 只接受 changes 数组")
        graph = self.library.graph
        prepared: list[tuple[str, dict]] = []
        for item in payload["changes"]:
            if not isinstance(item, dict) or set(item) != {"expId", "patch"}:
                raise ValueError("changes 每项必须包含 expId 与 patch")
            expId = item["expId"]
            if not isinstance(expId, str) or not expId:
                raise ValueError("changes.expId 必须是非空字符串")
            experience = graph.getExperience(expId)
            if not isinstance(experience, FactualExperience):
                raise ValueError("edit_description 只能修改事实经验")
            if expId not in self._affectedFacts:
                raise ValueError(f"事实描述维护范围外: {expId}")
            patch = item["patch"]
            if not isinstance(patch, dict):
                raise ValueError("patch 必须是 JSON 对象")
            unknown = set(patch) - {"title", "cue", "conclusion"}
            if unknown:
                raise ValueError(f"patch 包含未知字段: {', '.join(sorted(unknown))}")
            if any(not isinstance(value, str) for value in patch.values()):
                raise ValueError("patch 的值必须是字符串")
            prepared.append((expId, patch))

        def apply():
            for expId, patch in prepared:
                graph.updateExperience(expId, patch)

        self._mutate(apply)
        self._stateComplete = True
        self._task = None
        return SubmissionResult("事实描述维护工作完成。", stateComplete=True)

    def _compose(self, payload: dict) -> SubmissionResult:
        if set(payload) != {"abstract", "reference"}:
            raise ValueError("compose_answer 只接受 abstract 与 reference")
        abstract = payload["abstract"]
        references = payload["reference"]
        if not isinstance(abstract, str):
            raise ValueError("abstract 必须是字符串")
        if not isinstance(references, list):
            raise ValueError("reference 必须是数组")
        graph = self.library.graph
        parsed = []
        for item in references:
            if not isinstance(item, dict) or set(item) != {"id", "title", "cue"}:
                raise ValueError("reference 每项必须包含 id、title、cue")
            if not all(isinstance(item[key], str) for key in ("id", "title", "cue")):
                raise ValueError("reference 的 id、title、cue 必须是字符串")
            try:
                experience = graph.getExperience(item["id"])
            except KeyError:
                raise ValueError(f"引用经验不存在: {item['id']}") from None
            if isinstance(experience, DerivedExperience) and not self._derivedVisible:
                raise ValueError(f"引用经验不存在: {item['id']}")
            if item["title"] != experience.title or item["cue"] != experience.cue:
                raise ValueError(f"引用条目与当前经验不一致: {item['id']}")
            parsed.append({"id": experience.id, "title": experience.title, "cue": experience.cue})
        self._answer = {"abstract": abstract, "reference": parsed}
        self._activity, self._action = ANSWER, "compose_answer"
        self._stateComplete = True
        self._task = None
        return SubmissionResult("检索任务完成。", stateComplete=True)

    # ------------------------------------------------------------------ seek
    def seekTags(self) -> str:
        with self._lock:
            return "\n".join(tag.name for tag in self.library.graph.getAllTags()) + (
                "\n" if self.library.graph.getAllTags() else ""
            )

    def seekTag(self, name: str) -> str:
        with self._lock:
            if not isinstance(name, str) or not name:
                raise ValueError("Tag name must be nonempty")
            try:
                experiences = self.library.graph.findExperiences(Tag(name))
            except KeyError:
                return ""
            lines = []
            for experience in experiences:
                if not self._experienceVisible(experience):
                    continue
                lines.append(f"{experience.id}\t{experience.title}\t{experience.cue}")
            return "\n".join(lines) + ("\n" if lines else "")

    def seekExperience(self, expId: str) -> str:
        with self._lock:
            try:
                experience = self.library.graph.getExperience(expId)
            except KeyError:
                raise WorkflowError(f"Unknown experience: {expId}") from None
            if not self._experienceVisible(experience):
                raise WorkflowError(f"Experience is not visible in this stage: {expId}")
            return experience.toText()

    def _experienceVisible(self, experience) -> bool:
        if not isinstance(experience, DerivedExperience):
            return True
        if not self._derivedVisible:
            return False
        if self._activity == REORGANIZE and experience.id not in self._derivedScope:
            return False
        return True

    # -------------------------------------------------------------- utilities
    def _setNextTagFact(self) -> None:
        if not self._entryQueue:
            self._task = None
            return
        expId = self._entryQueue.popleft()
        self._task = self._newTask(
            "tag_fact", expId,
            "为入口事实提出暂定标签关联；提交 expId 与 connect 数组。派生经验仍不可见。",
            {"expId": expId, "connect": [
                {"tag": "condition", "relation": "Association", "reason": "Why this tag applies."}
            ]},
        )

    def _applyChanges(self, changes: list, expectedType, *, allowedIds: set[str] | None = None) -> None:
        graph = self.library.graph
        prepared: list[tuple[str, list[str], list, list]] = []
        connectedByExp: dict[str, set[str]] = {}
        for change in changes:
            if not isinstance(change, dict):
                raise ValueError("changes 每项必须是 JSON 对象")
            if set(change) - {"expId", "detach", "connect", "revise"}:
                raise ValueError("changes 每项只接受 expId、detach、connect、revise")
            expId = change.get("expId")
            if not isinstance(expId, str) or not expId:
                raise ValueError("changes.expId 必须是非空字符串")
            if allowedIds is not None and expId not in allowedIds:
                raise ValueError(f"变更超出当前范围: {expId}")
            experience = graph.getExperience(expId)
            if expectedType is not None and not isinstance(experience, expectedType):
                raise ValueError(f"经验类型不符: {expId}")
            detach = change.get("detach", [])
            if not isinstance(detach, list) or any(not isinstance(name, str) or not name for name in detach):
                raise ValueError("detach 必须是标签名称数组")
            connect = parseAssociations(change.get("connect", []))
            revise = parseAssociations(change.get("revise", []))
            names = detach + [item.tag.name for item in connect] + [item.tag.name for item in revise]
            if len(names) != len(set(names)):
                raise ValueError("同一标签不能出现在多个关联分组中")
            current = connectedByExp.get(expId)
            if current is None:
                current = {association.tag.name for association in experience.tagAssociations}
                connectedByExp[expId] = current
            for name in detach:
                if name not in current:
                    raise ValueError(f"标签未连接: {name}")
            for item in connect:
                if item.tag.name in current:
                    raise ValueError(f"标签已连接: {item.tag.name}")
            for item in revise:
                if item.tag.name not in current:
                    raise ValueError(f"标签未连接: {item.tag.name}")
            current.difference_update(detach)
            current.update(item.tag.name for item in connect)
            prepared.append((expId, detach, connect, revise))

        def apply():
            for expId, detach, connect, revise in prepared:
                graph.updateTagAssociations(expId, detach, connect, revise)

        self._mutate(apply)

    def _mutate(self, callback) -> None:
        try:
            callback()
            self.library.save()
        except BaseException:
            self.library.reload()
            raise

    def _nextFactId(self, hint: int, reserved: set[str] | None = None) -> str:
        graph = self.library.graph
        existing = reserved if reserved is not None else {
            experience.id for experience in graph.getExperiences()
        }
        index = hint
        while f"factual-{index}" in existing:
            index += 1
        return f"factual-{index}"

    def _nextDerivedId(self, reserved: set[str] | None = None) -> str:
        existing = reserved if reserved is not None else {
            experience.id for experience in self.library.graph.getExperiences()
        }
        index = 1
        while f"derived-{index}" in existing:
            index += 1
        return f"derived-{index}"

    def _scopeTagNames(self) -> set[str]:
        names = set(self._marked)
        for expId in self._affectedFacts:
            try:
                experience = self.library.graph.getExperience(expId)
            except KeyError:
                continue
            names.update(association.tag.name for association in experience.tagAssociations)
        return names

    def _collectRelatedDerived(self, tagNames: set[str]) -> set[str]:
        related: set[str] = set()
        for name in tagNames:
            try:
                experiences = self.library.graph.findExperiences(Tag(name))
            except KeyError:
                continue
            for experience in experiences:
                if isinstance(experience, DerivedExperience):
                    related.add(experience.id)
        return related

    def _scopeDetails(self, *, derived: bool = False) -> tuple[str, ...]:
        lines: list[str] = []
        if self._marked:
            parts = []
            for tag in self._marked:
                reasons = self._markedReasons.get(tag, [])
                parts.append(f"{tag}（{'；'.join(reasons)}）" if reasons else tag)
            lines.append("标记 tag：" + ", ".join(parts))
        if self._checked:
            lines.append("已查事实：" + ", ".join(sorted(self._checked)))
        if self._affectedFacts:
            lines.append("待处理事实：" + ", ".join(sorted(self._affectedFacts)))
        if derived:
            pending = ", ".join(sorted(self._derivedScope)) if self._derivedScope else "（无）"
            lines.append("待处理派生：" + pending)
        return tuple(lines)

    def _newTask(
        self, action: str, itemId: str | None, instruction: str,
        example: dict | None, details: tuple[str, ...] = (),
    ) -> WorkflowTask:
        self._counter += 1
        self._action = action
        return WorkflowTask(
            f"task-{self._counter}-{uuid4().hex[:8]}",
            self._activity, action, itemId, instruction, example, details,
        )
