"""In-memory workflow control plane with a durable business checkpoint.

The controller owns the current activity/action, task binding, queue, checked
set, completion record and stage permissions. Knowledge content remains in the
storage-backed graph. ``state.json`` carries an explicit business checkpoint;
the observation fields remain separate and never include the checkpoint or a
submission payload. A small write-ahead journal makes the three JSONL files and
the checkpoint recoverable without re-invoking the model.
"""

from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import os
import pathlib
import stat
from threading import RLock
from uuid import uuid4

from ..core.builder import parseAssociations
from ..core.derived import DerivedExperience
from ..core.factual import FactualExperience, parseFacts
from ..core.tag import RelationType, Tag
from ..storage.library import KnowledgeLibrary


INITIALIZE = "initialize_experience"
QUESTION = "question_experiences"
REORGANIZE = "reorganize_prior"
RETAG = "retag_experiences"
EDIT_FACTS = "edit_facts"
ANSWER = "answer_question"

_ACTIVITY_ORDER = (INITIALIZE, QUESTION, REORGANIZE, RETAG, EDIT_FACTS)

_ACTIONS_BY_ACTIVITY = {
    INITIALIZE: {"prepare_input", "tag_fact"},
    QUESTION: {"judge_current"},
    REORGANIZE: {"reorganize_tags", "edit_derived"},
    RETAG: {"tag_derived", "tag_facts"},
    EDIT_FACTS: {"edit_description"},
    ANSWER: {"compose_answer"},
}

_UNSET = object()


class _RequestIdentity:
    """Material manifest and stable request key computed from one request."""

    def __init__(self, request: "WorkflowRequest") -> None:
        self.manifest = self._manifest(request)
        self.key = self._key(request, self.manifest)

    @staticmethod
    def _hashFile(path: pathlib.Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
        return digest.hexdigest()

    def _manifest(self, request: "WorkflowRequest") -> list[dict]:
        """Hash every regular material file without following symlinks."""
        manifests: list[dict] = []
        for value in request.materials:
            root = pathlib.Path(value)
            if not root.is_absolute():
                raise ValueError(f"Material path must be absolute: {value}")
            try:
                metadata = root.lstat()
                for index in range(1, len(root.parts)):
                    parent = pathlib.Path(*root.parts[:index])
                    if stat.S_ISLNK(parent.lstat().st_mode):
                        raise ValueError(
                            f"Material path traverses a symbolic link: {parent}"
                        )
            except FileNotFoundError as error:
                raise ValueError(f"Material path does not exist: {value}") from error
            if stat.S_ISLNK(metadata.st_mode):
                raise ValueError(f"Material path must not be a symbolic link: {value}")
            if stat.S_ISREG(metadata.st_mode):
                manifests.append({
                    "path": str(value), "size": metadata.st_size,
                    "sha256": self._hashFile(root),
                })
                continue
            if not stat.S_ISDIR(metadata.st_mode):
                raise ValueError(f"Material path must be a regular file or directory: {value}")
            entries: list[dict] = []

            def walk(directory: pathlib.Path, relative: pathlib.PurePosixPath) -> None:
                with os.scandir(directory) as iterator:
                    children = sorted(iterator, key=lambda item: item.name)
                for child in children:
                    childPath = directory / child.name
                    relativePath = relative / child.name
                    childMetadata = childPath.lstat()
                    if stat.S_ISLNK(childMetadata.st_mode):
                        raise ValueError(
                            f"Material contains a symbolic link, refusing to read it: {childPath}"
                        )
                    if stat.S_ISDIR(childMetadata.st_mode):
                        walk(childPath, relativePath)
                    elif stat.S_ISREG(childMetadata.st_mode):
                        entries.append({
                            "path": relativePath.as_posix(),
                            "size": childMetadata.st_size,
                            "sha256": self._hashFile(childPath),
                        })
                    else:
                        raise ValueError(
                            f"Material contains an unsupported non-file entry: {childPath}"
                        )

            walk(root, pathlib.PurePosixPath())
            manifests.append({"path": str(value), "entries": entries})
        return manifests

    @staticmethod
    def _key(request: "WorkflowRequest", manifest: list[dict]) -> str:
        payload = {
            "operation": request.operation,
            "text": request.text,
            "materials": manifest,
            "mergeIds": list(request.mergeIds),
            "question": request.question,
        }
        canonical = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class WorkflowError(Exception):
    """A workflow request cannot be completed under the current state.

    ``stage`` and ``command`` locate a read-only query segment when the error
    crossed the loopback channel; ordinary workflow errors leave them unset.
    """

    def __init__(
        self, problem: str, *, stage: int | None = None, command: str | None = None,
    ) -> None:
        super().__init__(problem)
        self.stage = stage
        self.command = command


def requestKey(request: "WorkflowRequest") -> str:
    """Stable identity for "the same request" across a crash/retry."""
    return _RequestIdentity(request).key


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
        if self.operation == "merge" and self.materials:
            raise ValueError("merge does not accept material paths")
        if self.operation == "ask" and not (self.question or "").strip():
            raise ValueError("ask requires a nonempty question")

    def toDict(self) -> dict:
        return {
            "operation": self.operation,
            "text": self.text,
            "materials": list(self.materials),
            "mergeIds": list(self.mergeIds),
            "question": self.question,
        }


@dataclass(frozen=True)
class WorkflowTask:
    taskId: str
    activity: str
    action: str
    itemId: str | None
    instruction: str
    example: dict | None = None
    details: tuple[str, ...] = ()

    def toDict(self) -> dict:
        return {
            "taskId": self.taskId, "activity": self.activity, "action": self.action,
            "itemId": self.itemId, "instruction": self.instruction,
            "example": deepcopy(self.example), "details": list(self.details),
        }

    @classmethod
    def fromDict(cls, value: dict) -> "WorkflowTask":
        return cls(
            value["taskId"], value["activity"], value["action"], value.get("itemId"),
            value["instruction"], value.get("example"), tuple(value.get("details", ())),
        )


@dataclass(frozen=True)
class SubmissionResult:
    """One consumed submission; it never announces workflow completion.

    ``stateComplete`` means this business state's work is done. ``finished``
    is reserved for a caller that has already crossed the final state boundary;
    a cached replay returns the original receipt verbatim and must not merge in
    the controller's later ``finished`` value. ``nextTask`` is the actual task
    snapshot selected when this submission was consumed, so a replay is not
    affected by later task changes and survives checkpoint recovery.
    """

    text: str
    stateComplete: bool = False
    finished: bool = False
    nextTask: WorkflowTask | None = None

    @property
    def nextTaskId(self) -> str | None:
        return self.nextTask.taskId if self.nextTask is not None else None

    def toDict(self) -> dict:
        return {
            "text": self.text, "stateComplete": self.stateComplete,
            "finished": self.finished,
            "nextTask": self.nextTask.toDict() if self.nextTask is not None else None,
        }

    @classmethod
    def fromDict(cls, value: dict) -> "SubmissionResult":
        nextTask = value.get("nextTask")
        if nextTask is not None and not isinstance(nextTask, dict):
            raise WorkflowError("Checkpoint receipt.nextTask must be an object or null")
        return cls(
            value["text"], value.get("stateComplete", False),
            value.get("finished", False),
            WorkflowTask.fromDict(nextTask) if nextTask is not None else None,
        )


class _RestoredState:
    """Validated in-memory checkpoint state, independent of live services."""

    def __init__(
        self, request: WorkflowRequest, state: dict,
        baseKnowledge: dict, knowledge: dict,
    ) -> None:
        self.request = request
        try:
            self._base_graph = KnowledgeLibrary.parseContents(baseKnowledge)
            self._current_graph = KnowledgeLibrary.parseContents(knowledge)
        except (KeyError, TypeError, ValueError) as error:
            raise WorkflowError("Checkpoint knowledge snapshot is invalid") from error
        if not isinstance(state, dict):
            raise WorkflowError("Checkpoint controller state is invalid")

        def requireBool(name: str) -> bool:
            value = state.get(name, False)
            if not isinstance(value, bool):
                raise WorkflowError(f"Checkpoint field {name} must be a boolean")
            return value

        def requireStrings(name: str) -> list[str]:
            value = state.get(name, [])
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise WorkflowError(f"Checkpoint field {name} must be a string array")
            return list(value)

        def optionalString(name: str) -> str | None:
            value = state.get(name)
            if value is not None and not isinstance(value, str):
                raise WorkflowError(f"Checkpoint field {name} must be text or null")
            return value

        task = state.get("task")
        if task is not None:
            if not isinstance(task, dict):
                raise WorkflowError("Checkpoint task must be an object or null")
            for name in ("taskId", "activity", "action", "instruction"):
                if not isinstance(task.get(name), str) or not task[name]:
                    raise WorkflowError(f"Checkpoint task.{name} must be nonempty text")
            itemId = task.get("itemId")
            if itemId is not None and not isinstance(itemId, str):
                raise WorkflowError("Checkpoint task.itemId must be text or null")
            if task.get("example") is not None and not isinstance(task.get("example"), dict):
                raise WorkflowError("Checkpoint task.example must be an object or null")
            details = task.get("details", [])
            if not isinstance(details, list) or any(not isinstance(item, str) for item in details):
                raise WorkflowError("Checkpoint task.details must be a string array")
            self._task = WorkflowTask.fromDict(task)
        else:
            self._task = None

        completed = state.get("completed", {})
        if not isinstance(completed, dict):
            raise WorkflowError("Checkpoint completed receipts must be an object")
        restored: dict[str, SubmissionResult] = {}
        for taskId, value in completed.items():
            if not isinstance(taskId, str) or not isinstance(value, dict):
                raise WorkflowError("Checkpoint receipt is invalid")
            text = value.get("text")
            if not isinstance(text, str):
                raise WorkflowError("Checkpoint receipt.text must be text")
            stateComplete = value.get("stateComplete", False)
            finished = value.get("finished", False)
            if not isinstance(stateComplete, bool) or not isinstance(finished, bool):
                raise WorkflowError("Checkpoint receipt flags must be booleans")
            if "nextTask" not in value and "nextTaskId" in value:
                raise WorkflowError(
                    "Checkpoint receipt has no next task snapshot; run task --get again"
                )
            restored[taskId] = SubmissionResult.fromDict(value)
        self._completed = restored

        payloads = state.get("completedPayloads", {})
        if not isinstance(payloads, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in payloads.items()
        ):
            raise WorkflowError("Checkpoint canonical payloads are invalid")
        self._completed_payloads = dict(payloads)
        actions = state.get("completedActions", {})
        if not isinstance(actions, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in actions.items()
        ):
            raise WorkflowError("Checkpoint completed actions are invalid")
        if set(actions) - set(restored):
            raise WorkflowError("Checkpoint completed actions reference unknown tasks")
        self._completed_actions = dict(actions)

        counter = state.get("counter", 0)
        if type(counter) is not int or counter < 0:
            raise WorkflowError("Checkpoint counter must be a nonnegative integer")
        self._counter = counter
        self._state_complete = requireBool("stateComplete")
        self._state_end_confirmed = requireBool("stateEndConfirmed")
        self._finished = requireBool("finished")
        self._entry_queue = deque(requireStrings("entryQueue"))
        self._entry_ids = requireStrings("entryIds")
        self._pending = deque(requireStrings("pending"))
        self._pending_members = set(requireStrings("pendingMembers"))
        self._checked = set(requireStrings("checked"))
        self._marked = requireStrings("marked")
        self._marked_set = set(requireStrings("markedSet"))
        reasons = state.get("markedReasons", {})
        if not isinstance(reasons, dict) or any(
            not isinstance(key, str)
            or not isinstance(value, list)
            or any(not isinstance(item, str) for item in value)
            for key, value in reasons.items()
        ):
            raise WorkflowError("Checkpoint marked reasons are invalid")
        self._marked_reasons = {key: list(value) for key, value in reasons.items()}
        self._affected_facts = set(requireStrings("affectedFacts"))
        self._derived_scope = set(requireStrings("derivedScope"))
        self._reserved_resource_ids = requireStrings("reservedResourceIds")
        self._current_graph.reserveResourceIds(self._reserved_resource_ids)
        self._current_item = optionalString("currentItem")
        self._derived_visible = requireBool("derivedVisible")
        self._answer = deepcopy(state.get("answer"))
        if self._answer is not None and not isinstance(self._answer, dict):
            raise WorkflowError("Checkpoint answer must be an object or null")
        self._activity = optionalString("activity")
        self._action = optionalString("action")
        self._validateRestoredState()

    def _validateRestoredState(self) -> None:
        activity, action = self._activity, self._action
        if activity not in _ACTIONS_BY_ACTIVITY:
            raise WorkflowError("Checkpoint activity is invalid")
        if action not in _ACTIONS_BY_ACTIVITY[activity]:
            raise WorkflowError("Checkpoint activity/action pair is invalid")
        if self._task is not None:
            if self._task.activity != activity or self._task.action != action:
                raise WorkflowError("Checkpoint task does not match activity/action")
            if self._state_complete or self._finished:
                raise WorkflowError("Checkpoint completed state must not have a task")
        elif not self._state_complete and not self._finished:
            raise WorkflowError("Checkpoint has no current task and no completion record")
        if self._finished and not self._state_complete:
            raise WorkflowError("Checkpoint finished state must also be complete")
        if self._state_end_confirmed and not self._state_complete:
            raise WorkflowError("Checkpoint end confirmation requires state completion")
        if activity == QUESTION and self._task is not None:
            if self._current_item != self._task.itemId:
                raise WorkflowError("Checkpoint current question item does not match task")
        if self._derived_visible != WorkflowController.expectedDerivedVisible(activity, action):
            raise WorkflowError(
                "Checkpoint derived visibility does not match activity/action"
            )
        if self._marked_set != set(self._marked):
            raise WorkflowError("Checkpoint marked tags are inconsistent")
        self._validateFinishedState()
        self._validateScopes()

    def _validateFinishedState(self) -> None:
        if self._finished:
            if self._activity == EDIT_FACTS:
                if self._action != "edit_description":
                    raise WorkflowError(
                        "Checkpoint finished before final fact description maintenance"
                    )
            elif self._activity == ANSWER:
                if self._action != "compose_answer":
                    raise WorkflowError(
                        "Checkpoint finished before compose_answer"
                    )
            else:
                raise WorkflowError("Checkpoint finished before its final state")
        if self._activity == ANSWER and self._state_complete:
            self._validateAnswer()

    def _validateAnswer(self) -> None:
        answer = self._answer
        if not isinstance(answer, dict) or set(answer) != {"abstract", "reference"}:
            raise WorkflowError("Checkpoint answer is invalid")
        if not isinstance(answer["abstract"], str) or not isinstance(answer["reference"], list):
            raise WorkflowError("Checkpoint answer is invalid")
        for item in answer["reference"]:
            if (
                not isinstance(item, dict)
                or set(item) != {"id", "title", "cue"}
                or any(not isinstance(item[key], str) for key in ("id", "title", "cue"))
            ):
                raise WorkflowError("Checkpoint answer reference is invalid")

    def _validateScopes(self) -> None:
        entry = set(self._entry_ids)
        checked = set(self._checked)
        if self._activity in {INITIALIZE, ANSWER}:
            expectedAffected = set()
        elif self._activity == QUESTION:
            expectedAffected = entry
        else:
            expectedAffected = entry | checked
        if set(self._affected_facts) != expectedAffected:
            raise WorkflowError("Checkpoint affected facts are inconsistent")
        if (
            self._activity in {INITIALIZE, QUESTION, ANSWER}
            or (self._activity == REORGANIZE and self._action == "reorganize_tags")
        ):
            if self._derived_scope:
                raise WorkflowError("Checkpoint derived scope is not open in this stage")
            return
        baseGraph = self._base_graph
        currentGraph = self._current_graph
        baseDerived = {
            experience.id for experience in baseGraph.getExperiences()
            if isinstance(experience, DerivedExperience)
        }
        currentDerived = {
            experience.id for experience in currentGraph.getExperiences()
            if isinstance(experience, DerivedExperience)
        }
        currentKnown = {
            experience.id for experience in currentGraph.getExperiences()
        }
        baseAssociations = {
            experience.id: {
                association.tag.id for association in experience.tagAssociations
            }
            for experience in baseGraph.getExperiences()
        }
        currentTags = {
            tag.id: tag.name for tag in currentGraph.getAllTags()
        }
        if not entry | checked <= currentKnown:
            raise WorkflowError("Checkpoint fact scope references unknown experiences")
        if set(self._affected_facts) - currentKnown:
            raise WorkflowError("Checkpoint affected facts reference unknown experiences")
        payloadTags: dict[str, set[str]] = {}
        for taskId in self._completed:
            action = self._completed_actions.get(taskId)
            payload = self._completed_payloads.get(taskId)
            if payload is None:
                continue
            try:
                body = json.loads(payload)
            except ValueError as error:
                raise WorkflowError("Checkpoint completed payload is invalid") from error
            if not isinstance(body, dict):
                raise WorkflowError("Checkpoint completed payload is invalid")
            if action is None:
                # Older checkpoints may not record the action. Reconstruct
                # conservatively from shape; this can only widen the allowed
                # historical scope, never grant it to an unknown derived id.
                if isinstance(body.get("expId"), str) and "connect" in body:
                    self._applyTagFact(payloadTags, body)
                elif isinstance(body.get("changes"), list):
                    self._applyReorganize(payloadTags, body)
            elif action == "tag_fact":
                self._applyTagFact(payloadTags, body)
            elif action == "reorganize_tags":
                self._applyReorganize(payloadTags, body)
        namesToIds = {name: tagId for tagId, name in currentTags.items()}
        allowedTagIds = {
            namesToIds[name] for name in self._marked if name in namesToIds
        }
        for expId in self._affected_facts:
            allowedTagIds.update(baseAssociations.get(expId, set()))
            allowedTagIds.update(
                namesToIds[name]
                for name in payloadTags.get(expId, set())
                if name in namesToIds
            )
        allowed = {
            expId for expId in baseDerived
            if baseAssociations.get(expId, set()) & allowedTagIds
        }
        allowed.update(currentDerived - baseDerived)
        if not set(self._derived_scope) <= currentDerived:
            raise WorkflowError("Checkpoint derived scope references unknown experiences")
        if not set(self._derived_scope) <= allowed:
            raise WorkflowError("Checkpoint derived scope exceeds the current round")

    @staticmethod
    def _applyTagFact(factTags: dict[str, set[str]], body: dict) -> None:
        expId = body.get("expId")
        if not isinstance(expId, str):
            return
        current = factTags.setdefault(expId, set())
        connect = body.get("connect", [])
        if isinstance(connect, list):
            for item in connect:
                if isinstance(item, dict) and isinstance(item.get("tag"), str):
                    current.add(item["tag"])

    @staticmethod
    def _applyReorganize(factTags: dict[str, set[str]], body: dict) -> None:
        changes = body.get("changes", [])
        if not isinstance(changes, list):
            return
        for change in changes:
            if not isinstance(change, dict) or not isinstance(change.get("expId"), str):
                continue
            current = factTags.setdefault(change["expId"], set())
            detach = change.get("detach", [])
            if isinstance(detach, list):
                current.difference_update(name for name in detach if isinstance(name, str))
            for key in ("connect", "revise"):
                items = change.get(key, [])
                if not isinstance(items, list):
                    continue
                for item in items:
                    if isinstance(item, dict) and isinstance(item.get("tag"), str):
                        current.add(item["tag"])

    def applyTo(self, controller: "WorkflowController") -> None:
        controller._task = self._task
        controller._completed = self._completed
        controller._completed_payloads = self._completed_payloads
        controller._completed_actions = self._completed_actions
        controller._counter = self._counter
        controller._state_complete = self._state_complete
        controller._state_end_confirmed = self._state_end_confirmed
        controller._finished = self._finished
        controller._entry_queue = self._entry_queue
        controller._entry_ids = self._entry_ids
        controller._pending = self._pending
        controller._pending_members = self._pending_members
        controller._checked = self._checked
        controller._marked = self._marked
        controller._marked_set = self._marked_set
        controller._marked_reasons = self._marked_reasons
        controller._affected_facts = self._affected_facts
        controller._derived_scope = self._derived_scope
        controller._reserved_resource_ids = self._reserved_resource_ids
        controller._current_item = self._current_item
        controller._derived_visible = self._derived_visible
        controller._answer = self._answer
        controller._activity = self._activity
        controller._action = self._action


class WorkflowController:
    def __init__(
        self, library: KnowledgeLibrary, request: WorkflowRequest, *,
        persist=None, baseVersion: str | None | object = _UNSET,
        checkpointKey: str | None = None, _restored: tuple | None = None,
    ) -> None:
        self.library = library
        self.request = request
        self._lock = RLock()
        if _restored is not None:
            checkpoint, identity, restoreKnowledge = _restored
            self._persist = persist if persist is not None else (lambda value: None)
            self._base_version = checkpoint.get("baseVersion")
            self._base_knowledge = deepcopy(checkpoint["baseKnowledge"])
            self._known_knowledge = deepcopy(checkpoint["knowledge"])
            self._material_manifest = deepcopy(identity.manifest)
            self._key = identity.key
            self._commit = deepcopy(checkpoint.get("commit"))
            self._finalize = deepcopy(checkpoint.get("finalize"))
            self._faulted = False
            self._restoreController(
                checkpoint.get("controller"), self._base_knowledge, restoreKnowledge,
            )
            return
        self._task: WorkflowTask | None = None
        self._completed: dict[str, SubmissionResult] = {}
        self._completed_payloads: dict[str, str] = {}
        self._completed_actions: dict[str, str] = {}
        self._counter = 0
        self._state_complete = False
        self._state_end_confirmed = False
        self._finished = False
        self._entry_queue: deque[str] = deque()
        self._entry_ids: list[str] = []
        self._pending: deque[str] = deque()
        self._pending_members: set[str] = set()
        self._checked: set[str] = set()
        self._marked: list[str] = []
        self._marked_set: set[str] = set()
        self._marked_reasons: dict[str, list[str]] = {}
        self._affected_facts: set[str] = set()
        self._derived_scope: set[str] = set()
        self._current_item: str | None = None
        self._derived_visible = False
        self._reserved_resource_ids: list[str] = []
        self._answer: dict | None = None
        self._activity: str | None = None
        self._action: str | None = None
        self._persist = persist if persist is not None else (lambda checkpoint: None)
        self._base_version = (
            library.version() if baseVersion is _UNSET else baseVersion
        )
        self._known_knowledge = library.contents()
        self._base_knowledge = deepcopy(self._known_knowledge)
        identity = _RequestIdentity(request)
        self._material_manifest = identity.manifest
        self._key = identity.key
        if checkpointKey is not None and checkpointKey != self._key:
            raise WorkflowError(
                "Material inputs changed after the request identity was computed"
            )
        self._commit: dict | None = None
        self._finalize: dict | None = None
        self._faulted = False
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
        return self._state_complete

    @property
    def stateEndConfirmed(self) -> bool:
        return self._state_end_confirmed

    @property
    def faulted(self) -> bool:
        with self._lock:
            return self._faulted

    @property
    def finished(self) -> bool:
        return self._finished

    @property
    def derivedVisible(self) -> bool:
        return self._derived_visible

    @property
    def answer(self) -> dict | None:
        return deepcopy(self._answer)

    @property
    def baseVersion(self) -> str | None:
        return self._base_version

    @property
    def checkpointKey(self) -> str:
        return self._key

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
            self._derived_visible = True
            self._task = self._newTask(
                "compose_answer", None,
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
                if expId in self._entry_ids:
                    continue
                self._entry_queue.append(expId)
                self._entry_ids.append(expId)
            self._action = "tag_fact"
            self._setNextTagFact()
            return
        self._action = "prepare_input"
        self._task = self._newTask(
            "prepare_input", None,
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

    # ------------------------------------------------------------- checkpoint
    def _controllerState(self) -> dict:
        return {
            "activity": self._activity,
            "action": self._action,
            "task": self._task.toDict() if self._task is not None else None,
            "completed": {
                taskId: result.toDict() for taskId, result in self._completed.items()
            },
            "completedPayloads": dict(self._completed_payloads),
            "completedActions": dict(self._completed_actions),
            "counter": self._counter,
            "stateComplete": self._state_complete,
            "stateEndConfirmed": self._state_end_confirmed,
            "finished": self._finished,
            "entryQueue": list(self._entry_queue),
            "entryIds": list(self._entry_ids),
            "pending": list(self._pending),
            "pendingMembers": sorted(self._pending_members),
            "checked": sorted(self._checked),
            "marked": list(self._marked),
            "markedSet": sorted(self._marked_set),
            "markedReasons": {key: list(value) for key, value in self._marked_reasons.items()},
            "affectedFacts": sorted(self._affected_facts),
            "derivedScope": sorted(self._derived_scope),
            "reservedResourceIds": sorted(self.library.graph.reservedResourceIds()),
            "currentItem": self._current_item,
            "derivedVisible": self._derived_visible,
            "answer": deepcopy(self._answer),
        }

    def _restoreController(self, state: dict, baseKnowledge: dict, knowledge: dict) -> None:
        _RestoredState(self.request, state, baseKnowledge, knowledge).applyTo(self)
        self._applyReservations()

    def _checkpointData(
        self, pending=_UNSET, *, controller=_UNSET, knowledge=_UNSET,
    ) -> dict:
        if pending is _UNSET:
            pendingValue = None
            pendingKnowledge = self._known_knowledge
        else:
            pendingValue = deepcopy(pending)
            pendingKnowledge = (
                pendingValue["beforeKnowledge"] if pendingValue is not None
                else self._known_knowledge
            )
        return {
            "schemaVersion": 1,
            "key": self._key,
            "libraryRoot": str(self.library.root),
            "request": self.request.toDict(),
            "materialManifest": deepcopy(self._material_manifest),
            "baseVersion": self._base_version,
            "baseKnowledge": deepcopy(self._base_knowledge),
            "knowledge": deepcopy(
                pendingKnowledge if knowledge is _UNSET else knowledge
            ),
            "controller": (
                self._controllerState() if controller is _UNSET else deepcopy(controller)
            ),
            "pending": pendingValue,
            "finalize": deepcopy(self._finalize),
            "commit": deepcopy(self._commit),
        }

    def checkpoint(self) -> dict:
        with self._lock:
            return self._checkpointData()

    def _persistCheckpoint(self, pending=_UNSET, *, controller=_UNSET, knowledge=_UNSET) -> None:
        if self._faulted:
            raise WorkflowError("Checkpoint can no longer be persisted in this process")
        checkpoint = self._checkpointData(
            pending, controller=controller, knowledge=knowledge,
        )
        self._persist(checkpoint)

    def _applyReservations(self) -> None:
        self.library.graph.reserveResourceIds(
            self._reserved_resource_ids
        )

    def _reserveKnowledgeIds(self, snapshot) -> None:
        try:
            ids = self.library.resourceIds(snapshot)
        except (KeyError, TypeError, ValueError) as error:
            raise WorkflowError("Checkpoint knowledge snapshot is invalid") from error
        self.library.graph.reserveResourceIds(ids)

    def _ensureUsable(self) -> None:
        if self._faulted:
            raise WorkflowError(
                "Workflow checkpoint is incomplete; retry after recovery"
            )

    def _assertKnownKnowledge(self) -> None:
        if self.library.contents() != self._known_knowledge:
            raise WorkflowError(
                "Knowledge files changed outside this checkpoint; refusing to continue"
            )

    @classmethod
    def validateCheckpointStructure(cls, checkpoint: dict, libraryRoot: str | pathlib.Path) -> None:
        """Validate checkpoint-owned data in memory, without attempting recovery.

        Materials, the working tree and Git are checked only by actual recovery.
        """
        try:
            if not isinstance(checkpoint, dict) or type(checkpoint.get("schemaVersion")) is not int or checkpoint["schemaVersion"] != 1:
                raise WorkflowError("Unsupported workflow checkpoint version")
            if checkpoint.get("libraryRoot") != str(libraryRoot):
                raise WorkflowError("Checkpoint belongs to a different knowledge library")
            data = checkpoint.get("request")
            if not isinstance(data, dict) or set(data) != {"operation", "text", "materials", "mergeIds", "question"}:
                raise WorkflowError("Workflow checkpoint request is invalid")
            if (data["operation"] not in ("add", "merge")
                    or not isinstance(data["materials"], list)
                    or not isinstance(data["mergeIds"], list)
                    or any(not isinstance(item, str) for item in data["materials"] + data["mergeIds"])
                    or any(value is not None and not isinstance(value, str) for value in (data["text"], data["question"]))):
                raise WorkflowError("Workflow checkpoint request is invalid")
            request = WorkflowRequest(data["operation"], data["text"], tuple(data["materials"]), tuple(data["mergeIds"]), data["question"])
            manifest = checkpoint.get("materialManifest")
            if not isinstance(manifest, list) or checkpoint.get("key") != _RequestIdentity._key(request, manifest):
                raise WorkflowError("Workflow checkpoint identity is invalid")
            if len(manifest) != len(request.materials):
                raise WorkflowError("Workflow checkpoint material manifest is invalid")
            for path, entry in zip(request.materials, manifest):
                if not isinstance(entry, dict) or entry.get("path") != path:
                    raise WorkflowError("Workflow checkpoint material manifest is invalid")
                records = entry.get("entries") if "entries" in entry else [entry]
                if (not isinstance(records, list) or
                        ("entries" in entry and set(entry) != {"path", "entries"})):
                    raise WorkflowError("Workflow checkpoint material manifest is invalid")
                for record in records:
                    if (not isinstance(record, dict) or set(record) != {"path", "size", "sha256"}
                            or not isinstance(record["path"], str) or not record["path"]
                            or type(record["size"]) is not int or record["size"] < 0
                            or not isinstance(record["sha256"], str) or len(record["sha256"]) != 64
                            or any(c not in "0123456789abcdef" for c in record["sha256"])):
                        raise WorkflowError("Workflow checkpoint material manifest is invalid")
            cls.validateFinalization(checkpoint)
            base = checkpoint.get("baseKnowledge")
            knowledge = checkpoint.get("knowledge")
            pending = checkpoint.get("pending")
            states = [(checkpoint.get("controller"), knowledge)]
            if pending is not None:
                if (not isinstance(pending, dict) or not isinstance(pending.get("taskId"), str)
                        or not pending["taskId"] or not isinstance(pending.get("payload"), str)
                        or pending.get("beforeKnowledge") != knowledge):
                    raise WorkflowError("Workflow checkpoint journal is invalid")
                desired = pending.get("desiredKnowledge")
                beforeState, desiredState = pending.get("before"), pending.get("desired")
                if (not isinstance(beforeState, dict) or not isinstance(desiredState, dict)
                        or not isinstance(beforeState.get("task"), dict)
                        or beforeState["task"].get("taskId") != pending["taskId"]
                        or not isinstance(desiredState.get("completedPayloads"), dict)
                        or desiredState["completedPayloads"].get(pending["taskId"]) != pending["payload"]
                        or not isinstance(desiredState.get("completed"), dict)
                        or pending["taskId"] not in desiredState["completed"]):
                    raise WorkflowError("Workflow checkpoint journal is invalid")
                states = [(pending.get("before"), knowledge),
                          (checkpoint.get("controller"), desired),
                          (pending.get("desired"), desired)]
            for state, snapshot in states:
                _RestoredState(request, state, base, snapshot)
        except WorkflowError:
            raise
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise WorkflowError("Workflow checkpoint structure is invalid") from error

    @classmethod
    def recover(
        cls, library: KnowledgeLibrary, request: WorkflowRequest, checkpoint: dict, *,
        persist=None, checkpointKey: str | None = None,
    ) -> "WorkflowController":
        cls.validateCheckpointStructure(checkpoint, library.root)
        expectedKnowledge = checkpoint.get("knowledge")
        if checkpoint.get("request") != request.toDict():
            raise WorkflowError(
                "A different request has an unfinished checkpoint; refusing to overwrite it"
            )
        try:
            identity = _RequestIdentity(request)
        except (OSError, ValueError) as error:
            raise WorkflowError(
                "Checkpoint input materials are unavailable or invalid"
            ) from error
        manifest = identity.manifest
        currentKey = identity.key
        if checkpoint.get("key") != currentKey:
            raise WorkflowError(
                "Checkpoint material inputs changed; refusing to recover"
            )
        if checkpoint.get("materialManifest") != manifest:
            raise WorkflowError(
                "Checkpoint material manifest changed; refusing to recover"
            )
        if checkpointKey is not None and checkpointKey != currentKey:
            raise WorkflowError("Checkpoint belongs to a different request identity")
        if checkpoint.get("baseVersion") != library.version():
            raise WorkflowError(
                "Knowledge library Git version changed outside the checkpoint"
            )

        pending = checkpoint.get("pending")
        restoreKnowledge = expectedKnowledge
        if isinstance(pending, dict) and isinstance(pending.get("desiredKnowledge"), dict):
            restoreKnowledge = pending["desiredKnowledge"]
        try:
            controller = cls(library, request, persist=persist,
                             _restored=(checkpoint, identity, restoreKnowledge))
        except (KeyError, TypeError, ValueError) as error:
            raise WorkflowError("Workflow checkpoint controller state is invalid") from error
        if controller._task is not None:
            controller.validateTaskPrompt(controller._task)

        if pending is not None:
            controller._recoverPending(pending)
        else:
            expected = checkpoint.get("knowledge")
            if expected != library.contents():
                raise WorkflowError(
                    "Knowledge files changed outside the checkpoint; refusing to recover"
                )
            controller._known_knowledge = deepcopy(expected)
        # The caller may have opened the library before acquiring its writer
        # lock; recovery must expose the current persisted graph.
        library.reload()
        controller._applyReservations()
        controller._reserveKnowledgeIds(controller._base_knowledge)
        controller._reserveKnowledgeIds(expectedKnowledge)
        for key in ("beforeKnowledge", "desiredKnowledge"):
            if isinstance(pending, dict):
                controller._reserveKnowledgeIds(pending.get(key))
        return controller

    def _recoverPending(self, pending: dict) -> None:
        if not isinstance(pending, dict):
            raise WorkflowError("Checkpoint journal is invalid")
        before = pending.get("beforeKnowledge")
        desired = pending.get("desiredKnowledge")
        if not isinstance(before, dict) or not isinstance(desired, dict):
            raise WorkflowError("Checkpoint journal has no knowledge snapshots")
        knowledgeFiles = {"tag.jsonl", "fact.jsonl", "deriv.jsonl"}
        if set(before) != knowledgeFiles or set(desired) != knowledgeFiles:
            raise WorkflowError("Checkpoint journal knowledge snapshot is invalid")
        current = self.library.contents()
        for name in before:
            if current[name] not in (before[name], desired[name]):
                raise WorkflowError(
                    "Knowledge files changed outside the checkpoint; refusing to recover"
                )
        if current != desired:
            self.library.install(desired)
            self.library.reload()
        self._restoreController(pending["desired"], self._base_knowledge, desired)
        self._known_knowledge = deepcopy(desired)
        self._faulted = False
        self._persistCheckpoint(None)

    @classmethod
    def validateFinalization(cls, checkpoint: dict) -> None:
        """Check the self-contained finalization evidence without Git or I/O."""
        finalize, marker = checkpoint.get("finalize"), checkpoint.get("commit")
        if finalize is None:
            if marker is not None:
                raise WorkflowError("Commit marker requires finalization")
            return
        if not isinstance(finalize, dict) or set(finalize) != {
            "baseVersion", "baseKnowledge", "snapshot", "reservedResourceIds", "message", "result",
        }:
            raise WorkflowError("Finalization checkpoint is invalid")
        state = checkpoint.get("controller")
        if (not isinstance(state, dict) or checkpoint.get("pending") is not None
                or state.get("finished") is not True or state.get("stateComplete") is not True
                or state.get("stateEndConfirmed") is not False or state.get("task") is not None
                or state.get("activity") != "edit_facts" or state.get("action") != "edit_description"
                or state.get("pending") != [] or state.get("pendingMembers") != []
                or state.get("entryQueue") != []):
            raise WorkflowError("Finalization requires a completed workflow")
        base = checkpoint.get("baseVersion")
        def oid(value):
            return isinstance(value, str) and len(value) in (40, 64) and all(c in "0123456789abcdef" for c in value)
        if (base is not None and not oid(base)) or finalize["baseVersion"] != base:
            raise WorkflowError("Finalization base version is invalid")
        if (finalize["baseKnowledge"] != checkpoint.get("baseKnowledge")
                or finalize["snapshot"] != checkpoint.get("knowledge")):
            raise WorkflowError("Finalization knowledge does not match checkpoint")
        reserved = state.get("reservedResourceIds")
        if (not isinstance(reserved, list) or any(not isinstance(x, str) or not x for x in reserved)
                or reserved != sorted(set(reserved)) or finalize["reservedResourceIds"] != reserved):
            raise WorkflowError("Finalization reserved ids are invalid")
        request, key = checkpoint.get("request"), checkpoint.get("key")
        if (not isinstance(request, dict) or not isinstance(key, str)
                or finalize["message"] != f"openlibr {request.get('operation')}: {key[:12]}"):
            raise WorkflowError("Finalization message is invalid")
        marked, checked = state.get("marked"), state.get("checked")
        if not isinstance(marked, list) or not isinstance(checked, list):
            raise WorkflowError("Finalization progress is invalid")
        counts = {"markedTagCount": len(marked), "pendingFactCount": 0,
                  "checkedFactCount": len(checked), "scopeIteration": len(checked)}
        result = finalize["result"]
        expected = {"status": "succeeded", "activity": state["activity"], "action": state["action"],
                    "answer": state.get("answer"), "counts": counts, "reason": None}
        if (not isinstance(result, dict) or result != expected
                or not isinstance(result.get("counts"), dict)
                or any(type(value) is not int for value in result["counts"].values())):
            raise WorkflowError("Finalization result is invalid")
        if marker is None:
            return
        if (not isinstance(marker, dict) or set(marker) != {"commit", "parent", "tree", "files", "committed"}
                or marker["committed"] is not True or marker["parent"] != base
                or marker["files"] != ["tag.jsonl", "fact.jsonl", "deriv.jsonl"]):
            raise WorkflowError("Commit marker is invalid")
        commit, tree = marker["commit"], marker["tree"]
        if commit is None:
            if (base is None and tree is not None) or (base is not None and not oid(tree)):
                raise WorkflowError("No-change commit marker is invalid")
            if base is None and finalize["snapshot"] != finalize["baseKnowledge"]:
                raise WorkflowError("No-change commit marker contradicts knowledge")
        elif not oid(commit) or not oid(tree) or commit == base:
            raise WorkflowError("Commit marker version is invalid")

    def prepareFinalize(self, result: dict) -> None:
        with self._lock:
            self._ensureUsable()
            self._assertKnownKnowledge()
            if not self._finished:
                raise WorkflowError("Workflow is not finished")
            previous = self._finalize
            self._finalize = {
                "baseVersion": self._base_version,
                "baseKnowledge": deepcopy(self._base_knowledge),
                "snapshot": deepcopy(self._known_knowledge),
                "reservedResourceIds": sorted(
                    self.library.graph.reservedResourceIds()
                ),
                "message": f"openlibr {self.request.operation}: {self._key[:12]}",
                "result": deepcopy(result),
            }
            try:
                self._persistCheckpoint()
            except BaseException:
                self._finalize = previous
                raise

    def recordCommit(self, marker: dict) -> None:
        with self._lock:
            self._ensureUsable()
            previous = self._commit
            self._commit = {**deepcopy(marker), "committed": True}
            try:
                self._persistCheckpoint()
            except BaseException:
                self._commit = previous
                raise

    # --------------------------------------------------------------- task I/O
    def task(self) -> WorkflowTask | None:
        with self._lock:
            self._ensureUsable()
            if self._task is not None:
                self.validateTaskPrompt(self._task)
            return self._task

    def submit(self, payload: object, taskId: str | None = None) -> SubmissionResult:
        with self._lock:
            self._ensureUsable()
            self._assertKnownKnowledge()
            if not isinstance(payload, dict):
                raise ValueError("任务答案必须是 JSON 对象")
            canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False)
            if not isinstance(taskId, str) or not taskId:
                raise WorkflowError("Submission is not bound to a task; call task --get first")
            cached = self._completed.get(taskId)
            if cached is not None:
                if self._completed_payloads.get(taskId) != canonical:
                    raise WorkflowError(
                        "The task was already completed with a different answer; "
                        "run task --get to bind the next task"
                    )
                return cached
            if self._finished:
                raise WorkflowError("Workflow is already complete")
            if self._state_complete or self._task is None:
                raise WorkflowError("No current task; the state is complete")
            task = self._task
            if taskId != task.taskId:
                raise WorkflowError(
                    "Submission is not bound to the current task; run task --get"
                )
            self.validateTaskPrompt(task)
            return self._transaction(task, payload, canonical)

    def _transaction(self, task: WorkflowTask, payload: dict, canonical: str) -> SubmissionResult:
        self._assertKnownKnowledge()
        before = self._checkpointData()
        beforeKnowledge = before["knowledge"]
        beforeCanonical = self.library.serialize()
        try:
            result = self._apply(task, payload)
        except BaseException:
            try:
                self.library.reload()
                self._restoreController(before["controller"], self._base_knowledge, beforeKnowledge)
                self._known_knowledge = deepcopy(beforeKnowledge)
            except BaseException:
                self._faulted = True
            raise
        try:
            afterCanonical = self.library.serialize()
            # Preserve untouched raw files exactly. Canonical text is installed
            # only for files whose graph representation actually changed.
            desiredKnowledge = {
                name: (
                    afterCanonical[name]
                    if afterCanonical[name] != beforeCanonical[name]
                    else beforeKnowledge[name]
                )
                for name in beforeKnowledge
            }
            desiredController = self._controllerState()
            desiredController["completed"] = {
                **desiredController["completed"], task.taskId: result.toDict(),
            }
            desiredController["completedPayloads"] = {
                **desiredController["completedPayloads"], task.taskId: canonical,
            }
            desiredController["completedActions"] = {
                **desiredController["completedActions"], task.taskId: task.action,
            }
            journal = {
                "taskId": task.taskId,
                "payload": canonical,
                "before": before["controller"],
                "beforeKnowledge": deepcopy(beforeKnowledge),
                "desired": desiredController,
                "desiredKnowledge": deepcopy(desiredKnowledge),
            }
            self._persistCheckpoint(journal)
        except BaseException:
            try:
                self.library.reload()
                self._restoreController(before["controller"], self._base_knowledge, beforeKnowledge)
                self._known_knowledge = deepcopy(beforeKnowledge)
            except BaseException:
                self._faulted = True
            raise
        try:
            current = self.library.contents()
        except BaseException:
            self._faulted = True
            raise
        if current != journal["beforeKnowledge"]:
            self._faulted = True
            raise WorkflowError(
                "Knowledge files changed outside this checkpoint; refusing to install"
            )
        try:
            if journal["desiredKnowledge"] != journal["beforeKnowledge"]:
                self.library.install(journal["desiredKnowledge"])
        except BaseException:
            self._faulted = True
            raise
        try:
            # Persist the post-install checkpoint from the desired value, not
            # from a receipt that has already entered live controller memory.
            self._persistCheckpoint(
                None, controller=desiredController, knowledge=desiredKnowledge,
            )
        except BaseException:
            self._faulted = True
            raise
        try:
            self._known_knowledge = deepcopy(desiredKnowledge)
            self._completed[task.taskId] = result
            self._completed_payloads[task.taskId] = canonical
            self._completed_actions[task.taskId] = task.action
        except BaseException:
            self._faulted = True
            raise
        return result

    def confirmStateEnd(self) -> None:
        """Record that the Agent for a completed state ended normally."""
        with self._lock:
            self._ensureUsable()
            self._assertKnownKnowledge()
            if not self._state_complete:
                raise WorkflowError("Current state has no completion record")
            if self._finished:
                return
            previous = self._state_end_confirmed
            self._state_end_confirmed = True
            try:
                self._persistCheckpoint()
            except BaseException:
                self._state_end_confirmed = previous
                raise

    def advanceState(self) -> bool:
        """Cross a state boundary after its work and normal Agent end agree."""
        with self._lock:
            self._ensureUsable()
            self._assertKnownKnowledge()
            if not self._state_complete:
                raise WorkflowError("Current state has no completion record")
            if not self._state_end_confirmed:
                raise WorkflowError(
                    "Current state completion is not confirmed by a normal Agent end"
                )
            if self._finished:
                return False
            before = self._checkpointData()
            try:
                if self._activity == ANSWER:
                    self._finished = True
                    self._task = None
                    self._state_end_confirmed = False
                    self._persistCheckpoint()
                    return False
                index = _ACTIVITY_ORDER.index(self._activity)
                if index + 1 >= len(_ACTIVITY_ORDER):
                    self._finished = True
                    self._task = None
                    self._state_end_confirmed = False
                    self._persistCheckpoint()
                    return False
                self._activity = _ACTIVITY_ORDER[index + 1]
                self._state_complete = False
                self._state_end_confirmed = False
                if self._activity == QUESTION:
                    self._beginQuestion()
                elif self._activity == REORGANIZE:
                    self._action = "reorganize_tags"
                    self._derived_visible = False
                    self._affected_facts = set(self._checked) | set(self._entry_ids)
                    self._derived_scope = set()
                    self._task = self._newTask(
                        "reorganize_tags", None,
                        {"changes": [{"expId": "factual-example", "detach": [],
                                      "connect": [{"tag": "split", "relation": "Primary",
                                                   "reason": "The fact belongs to a narrower class."}],
                                      "revise": []}]},
                        self._scopeDetails(),
                    )
                elif self._activity == RETAG:
                    self._action = "tag_derived"
                    self._derived_visible = True
                    self._task = self._newTask(
                        "tag_derived", None,
                        {"changes": [{"expId": "derived-example", "detach": [], "connect": [], "revise": []}]},
                        self._scopeDetails(derived=True),
                    )
                elif self._activity == EDIT_FACTS:
                    self._action = "edit_description"
                    self._derived_visible = True
                    self._task = self._newTask(
                        "edit_description", None,
                        {"changes": [{"expId": "factual-example", "patch": {"title": "Updated title"}}]},
                        self._scopeDetails(),
                    )
                self._persistCheckpoint()
                return True
            except BaseException:
                try:
                    self._restoreController(before["controller"], self._base_knowledge, self._known_knowledge)
                except BaseException:
                    self._faulted = True
                raise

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
        prepared: list[tuple[str | None, dict, dict]] = []
        submittedIds: set[str] = set()
        for fact in facts:
            if not isinstance(fact, dict):
                raise ValueError("facts 数组每项必须是 JSON 对象")
            body = dict(fact)
            expId = body.pop("id", None)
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
            if expId is not None:
                if not isinstance(expId, str) or not expId:
                    raise ValueError("fact id must be a nonempty string")
                if expId in submittedIds:
                    raise ValueError(f"Duplicate fact id: {expId}")
                submittedIds.add(expId)
            prepared.append((expId, body["facts"], {
                key: body[key]
                for key in ("title", "cue", "conclusion", "tagAsso") if key in body
            }))
        created: list[str] = []

        def apply():
            builder = self.library.graph.createExperienceBuilder()
            for expId, factBody, description in prepared:
                experience = builder.createFactual(expId, factBody, description)
                created.append(experience.id)

        self._mutate(apply)
        self._entry_queue.extend(created)
        self._entry_ids.extend(created)
        self._action = "tag_fact"
        self._setNextTagFact()
        return SubmissionResult(
            f"已创建 {len(created)} 条事实："
            f"{'、'.join(self._experienceLabel(expId) for expId in created)}。",
            nextTask=self._task,
        )

    def _tagFact(self, task: WorkflowTask, payload: dict) -> SubmissionResult:
        if set(payload) - {"expId", "connect"}:
            raise ValueError("tag_fact 接受 expId 与 connect 数组")
        expId = payload.get("expId")
        if expId != task.itemId:
            raise ValueError(f"当前对象是 {task.itemId}，提交的 expId 不符")
        pending: dict[str, Tag] = {}
        connect = parseAssociations(
            payload.get("connect", []),
            lambda name: self.library.graph.resolveTagName(name, pending),
        )
        self._mutate(lambda: self.library.graph.updateTagAssociations(expId, [], connect, []))
        label = self._experienceLabel(expId)
        tags = list(dict.fromkeys(
            association.tag.name for association in connect
        ))
        if tags:
            summary = f"已为 {label} 应用暂定标签：{'、'.join(tags)}。"
        else:
            retained = list(dict.fromkeys(
                association.tag.name
                for association in self.library.graph.getExperience(expId).tagAssociations
            ))
            if retained:
                summary = f"已确认 {label} 保留原有暂定标签：{'、'.join(retained)}。"
            else:
                summary = f"已确认 {label} 暂无暂定标签。"
        self._setNextTagFact()
        if self._task is None:
            self._state_complete = True
            return SubmissionResult(summary, stateComplete=True)
        return SubmissionResult(summary, nextTask=self._task)

    def _beginQuestion(self) -> None:
        self._action = "judge_current"
        entries = list(self._entry_ids)
        if not entries:
            self._state_complete = True
            self._task = None
            return
        self._current_item = entries[0]
        self._pending = deque(entries[1:])
        self._pending_members = set(entries[1:])
        self._checked = set()
        self._marked = []
        self._marked_set = set()
        self._marked_reasons = {}
        self._affected_facts = set(entries)
        self._derived_scope = set()
        self._task = self._newTask(
            "judge_current", self._current_item,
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
        submittedTags: list[str] = []
        added = 0
        for tag, reason in parsed:
            if tag not in submittedTags:
                submittedTags.append(tag)
            self._marked_reasons.setdefault(tag, []).append(reason)
            if tag in self._marked_set:
                continue
            self._marked.append(tag)
            self._marked_set.add(tag)
            canonical = self.library.graph.findTag(tag)
            related = (
                self.library.graph.findExperiences(canonical)
                if canonical is not None else []
            )
            for experience in related:
                if not isinstance(experience, FactualExperience):
                    continue
                applicable = any(
                    association.tag.id == canonical.id
                    and association.relation is RelationType.Primary
                    for association in experience.tagAssociations
                )
                if not applicable:
                    continue
                expId = experience.id
                if expId in self._checked or expId in self._pending_members:
                    continue
                self._pending.append(expId)
                self._pending_members.add(expId)
                added += 1
        label = self._experienceLabel(current)
        if submittedTags:
            summary = (
                f"已检查 {label}，标记问题标签：{'、'.join(submittedTags)}；"
                f"新增待查 {added} 条事实"
            )
        else:
            summary = f"已检查 {label}，未标记问题标签；新增待查 {added} 条事实"
        if self._pending:
            nextId = self._pending.popleft()
            self._pending_members.discard(nextId)
            self._current_item = nextId
            self._task = self._newTask(
                "judge_current", nextId,
                {"questionTags": [{"tag": "packing", "reason": "The fact involves packing conditions."}]},
            )
            return SubmissionResult(
                f"{summary}。",
                nextTask=self._task,
            )
        self._state_complete = True
        self._task = None
        return SubmissionResult(
            f"{summary}，待查队列已清空。", stateComplete=True,
        )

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
        changedIds = (
            self._applyChanges(
                changes, FactualExperience, allowedIds=self._affected_facts
            )
            if changes else []
        )
        if changedIds:
            summary = (
                f"已对 {len(changedIds)} 个经验应用标签重组："
                f"{'、'.join(self._experienceLabel(expId) for expId in changedIds)}。"
            )
        else:
            summary = "已确认标签组织保持不变，无需重组。"
        scopeTags |= self._scopeTagNames()
        self._derived_scope = self._collectRelatedDerived(scopeTags)
        self._derived_visible = True
        self._action = "edit_derived"
        self._task = self._newTask(
            "edit_derived", None,
            {
                "create": [{"title": "An explanatory model", "cue": "A possible relationship.",
                            "conclusion": "Conditional.", "desc": "## Interpretation\n..."}],
                "update": [{"expId": "derived-example", "patch": {"desc": "Revised explanation."}}],
                "delete": [],
            },
            self._scopeDetails(derived=True),
        )
        return SubmissionResult(summary, nextTask=self._task)

    def _editDerived(self, payload: dict) -> SubmissionResult:
        if set(payload) - {"create", "update", "delete"}:
            raise ValueError("edit_derived 只接受 create、update、delete")
        creates = payload.get("create", [])
        updates = payload.get("update", [])
        deletes = payload.get("delete", [])
        if not isinstance(creates, list) or not isinstance(updates, list) or not isinstance(deletes, list):
            raise ValueError("create、update、delete 必须是数组")
        graph = self.library.graph
        deletedIds: list[str] = []
        deletedSet: set[str] = set()
        for expId in deletes:
            if not isinstance(expId, str) or not expId:
                raise ValueError("delete 每项必须是经验 id")
            experience = graph.getExperience(expId)
            if not isinstance(experience, DerivedExperience):
                raise ValueError("delete 只能删除派生经验")
            if expId not in self._derived_scope:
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
            if expId not in self._derived_scope:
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
        preparedCreates: list[tuple[str | None, dict]] = []
        submittedIds: set[str] = set()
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
            if expId is not None:
                if not isinstance(expId, str) or not expId:
                    raise ValueError("create.id 必须是非空字符串")
                if expId in submittedIds:
                    raise ValueError(f"Duplicate create id: {expId}")
                submittedIds.add(expId)
            preparedCreates.append((expId, content))

        deletedLabels = {expId: self._experienceLabel(expId) for expId in deletedIds}
        updateOrder = list(dict.fromkeys(expId for expId, _ in preparedUpdates))
        beforeEditable = {}
        for expId in updateOrder:
            experience = graph.getExperience(expId)
            beforeEditable[expId] = {
                field: getattr(experience, field) for field in experience.editableFields
            }
        createdIds: list[str] = []

        def apply():
            builder = graph.createExperienceBuilder()
            for expId in deletedIds:
                graph.removeExperience(expId)
            for expId, patch in preparedUpdates:
                graph.updateExperience(expId, patch)
            for expId, content in preparedCreates:
                experience = builder.createDerived(expId, content)
                createdIds.append(experience.id)

        self._mutate(apply)
        self._derived_scope.difference_update(deletedSet)
        self._derived_scope.update(createdIds)
        updatedIds = [
            expId for expId in updateOrder
            if any(
                getattr(graph.getExperience(expId), field) != value
                for field, value in beforeEditable[expId].items()
            )
        ]
        parts: list[str] = []
        if createdIds:
            parts.append(
                f"新建 {len(createdIds)} 条派生："
                f"{'、'.join(self._experienceLabel(expId) for expId in createdIds)}"
            )
        if updatedIds:
            parts.append(
                f"修改 {len(updatedIds)} 条派生："
                f"{'、'.join(self._experienceLabel(expId) for expId in updatedIds)}"
            )
        if deletedIds:
            parts.append(
                f"删除 {len(deletedIds)} 条派生："
                f"{'、'.join(deletedLabels[expId] for expId in deletedIds)}"
            )
        summary = "；".join(parts) + "。" if parts else "未修改派生经验。"
        self._state_complete = True
        self._task = None
        return SubmissionResult(summary, stateComplete=True)

    def _tagChanges(self, payload: dict, expectedType, *, phase: str | None = None, complete: bool = False) -> SubmissionResult:
        if set(payload) != {"changes"} or not isinstance(payload["changes"], list):
            raise ValueError("提交必须是只含 changes 数组的对象")
        if expectedType is DerivedExperience:
            allowed = self._derived_scope
            noun = "派生"
        else:
            allowed = self._affected_facts
            noun = "事实"
        changedIds = self._applyChanges(
            payload["changes"], expectedType, allowedIds=allowed
        )
        if changedIds:
            summary = (
                f"已为 {len(changedIds)} 个{noun}经验应用标签关联变更："
                f"{'、'.join(self._experienceLabel(expId) for expId in changedIds)}。"
            )
        else:
            summary = f"未修改{noun}标签关联。"
        if complete:
            self._state_complete = True
            self._task = None
            return SubmissionResult(summary, stateComplete=True)
        self._action = phase or "tag_facts"
        self._task = self._newTask(
            "tag_facts", None,
            {"changes": [{"expId": "factual-example", "detach": [], "connect": [], "revise": []}]},
            self._scopeDetails(),
        )
        return SubmissionResult(summary, nextTask=self._task)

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
            if expId not in self._affected_facts:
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

        changeOrder = list(dict.fromkeys(expId for expId, _ in prepared))
        beforeEditable = {}
        for expId in changeOrder:
            experience = graph.getExperience(expId)
            beforeEditable[expId] = {
                field: getattr(experience, field) for field in experience.editableFields
            }

        def apply():
            for expId, patch in prepared:
                graph.updateExperience(expId, patch)

        self._mutate(apply)
        changedIds = [
            expId for expId in changeOrder
            if any(
                getattr(graph.getExperience(expId), field) != value
                for field, value in beforeEditable[expId].items()
            )
        ]
        if changedIds:
            summary = (
                f"已应用 {len(changedIds)} 条事实描述变更："
                f"{'、'.join(self._experienceLabel(expId) for expId in changedIds)}。"
            )
        else:
            summary = "未修改事实描述。"
        self._state_complete = True
        self._task = None
        return SubmissionResult(summary, stateComplete=True)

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
            if isinstance(experience, DerivedExperience) and not self._derived_visible:
                raise ValueError(f"引用经验不存在: {item['id']}")
            if item["title"] != experience.title or item["cue"] != experience.cue:
                raise ValueError(f"引用条目与当前经验不一致: {item['id']}")
            parsed.append({"id": experience.id, "title": experience.title, "cue": experience.cue})
        self._answer = {"abstract": abstract, "reference": parsed}
        self._activity, self._action = ANSWER, "compose_answer"
        self._state_complete = True
        self._task = None
        return SubmissionResult(
            f"已形成回答，引用 {len(parsed)} 条经验。", stateComplete=True,
        )

    # ----------------------------------------------------------- read queries
    def query(self, steps: list[dict]) -> dict:
        """Execute one read-only query chain with instances kept in memory.

        ``steps`` are already parsed command descriptions. The whole chain
        runs under the controller lock; intermediate Tag/Experience/Knowledge
        graph objects never become text or ids between segments. The terminal
        object is returned to the loopback boundary for structured encoding.
        """
        with self._lock:
            self._ensureUsable()
            if not isinstance(steps, list) or not steps:
                raise WorkflowError("查询链不能为空", command="query")
            self._validateQuerySteps(steps)
            graph = self.library.graph
            version: str | None = None
            target = None
            output: str | None = None
            source = self._workingSource()
            for index, step in enumerate(steps, start=1):
                command = step.get("command") if isinstance(step, dict) else None
                try:
                    if command == "trace":
                        if index != 1 or output is not None:
                            raise ValueError("trace 只能位于查询链首段")
                        value = step.get("hash")
                        if not isinstance(value, str) or not value:
                            raise ValueError("trace 需要提交哈希")
                        if "#" in value:
                            raise ValueError("trace 提交哈希不带 #")
                        resolve = getattr(self.library, "resolveCommit", None)
                        read = getattr(self.library, "readVersion", None)
                        if not callable(resolve) or not callable(read):
                            raise WorkflowError(
                                "History queries are not available in this knowledge library"
                            )
                        full = resolve(value)
                        if not isinstance(full, str) or not full:
                            raise WorkflowError("提交哈希未解析为完整提交")
                        graph = read(full)
                        version = full
                        source = {"kind": "commit", "short": full[:8]}
                        output = "version"
                        if index == len(steps):
                            raise ValueError("trace 后必须接 seek 或 hist")
                        continue
                    if command == "seek":
                        if output not in (None, "version"):
                            raise ValueError("seek 只能接在 trace 之后或作为首段")
                        mode = step.get("mode")
                        if mode == "tags":
                            if set(step) != {"command", "mode"}:
                                raise ValueError("seek --tag 不接受其他参数")
                            if index != len(steps):
                                raise ValueError("标签列表只能作为查询链末段")
                            return {
                                "kind": "tags", "source": source,
                                "tags": graph.getAllTags(),
                            }
                        if mode == "tag":
                            if set(step) != {"command", "mode", "value"}:
                                raise ValueError("seek --tag 参数无效")
                            name = step.get("value")
                            if not isinstance(name, str) or not name:
                                raise ValueError("Tag 名称必须非空")
                            tag = graph.findTag(name)
                            if tag is None:
                                raise WorkflowError(f"Unknown tag: {name}")
                            experiences = graph.findExperiences(tag)
                            target = tag
                            output = "tag"
                            if index == len(steps):
                                return {
                                    "kind": "tag", "source": source, "tag": tag,
                                    "experiences": [
                                        experience for experience in experiences
                                        if self._experienceVisible(experience)
                                    ],
                                }
                            continue
                        if mode == "exp":
                            if set(step) != {"command", "mode", "value"}:
                                raise ValueError("seek --exp 参数无效")
                            expId = step.get("value")
                            if not isinstance(expId, str) or not expId:
                                raise ValueError("经验 id 必须非空")
                            try:
                                experience = graph.getExperience(expId)
                            except KeyError:
                                raise WorkflowError(f"Unknown experience: {expId}") from None
                            if not self._experienceVisible(experience):
                                raise WorkflowError(
                                    f"Experience is not visible in this stage: {expId}"
                                )
                            target = experience
                            output = "experience"
                            if index == len(steps):
                                return {
                                    "kind": "experience", "source": source,
                                    "experience": experience,
                                }
                            continue
                        raise ValueError("seek 需要 --tag 或 --exp")
                    if command == "hist":
                        if output not in (None, "tag", "experience", "version"):
                            raise ValueError("hist 只能接在 seek 或 trace 之后或作为首段")
                        if index != len(steps):
                            raise ValueError("hist 只能作为查询链末段")
                        if set(step) != {"command", "limit"}:
                            raise ValueError("hist 参数无效")
                        limit = step.get("limit")
                        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
                            raise ValueError("hist 的 N 必须是正整数")
                        records = self._historyRecords(target, limit, version)
                        return {
                            "kind": "history",
                            "source": source if version is not None else self._historySource(),
                            "records": records,
                        }
                    raise ValueError(f"未知查询命令: {command}")
                except WorkflowError as error:
                    if error.stage is not None:
                        raise
                    raise WorkflowError(
                        str(error), stage=index, command=str(command),
                    ) from error
                except (ValueError, KeyError, TypeError) as error:
                    raise WorkflowError(
                        str(error), stage=index, command=str(command),
                    ) from error
                except Exception as error:
                    raise WorkflowError(
                        str(error) or type(error).__name__,
                        stage=index, command=str(command),
                    ) from error
            raise WorkflowError("查询链没有末端结果", command="query")

    @staticmethod
    def _validateQuerySteps(steps: list[dict]) -> None:
        """Check the whole chain before any repository read or query.

        The loopback client already validates, but the server cannot trust a
        request body; a later malformed segment must not let earlier segments
        touch Git or the graph.
        """
        output: str | None = None
        total = len(steps)
        for index, step in enumerate(steps, start=1):
            command = step.get("command") if isinstance(step, dict) else None
            try:
                if command == "trace":
                    if set(step) != {"command", "hash"}:
                        raise ValueError("trace 参数无效")
                    value = step.get("hash")
                    if not isinstance(value, str) or not value:
                        raise ValueError("trace 需要提交哈希")
                    if "#" in value:
                        raise ValueError("trace 提交哈希不带 #")
                    if index != 1 or output is not None:
                        raise ValueError("trace 只能位于查询链首段")
                    if index == total:
                        raise ValueError("trace 后必须接 seek 或 hist")
                    output = "version"
                elif command == "seek":
                    mode = step.get("mode")
                    if mode == "tags":
                        if set(step) != {"command", "mode"}:
                            raise ValueError("seek --tag 不接受其他参数")
                    elif mode in {"tag", "exp"}:
                        if set(step) != {"command", "mode", "value"}:
                            raise ValueError(f"seek --{mode} 参数无效")
                        value = step.get("value")
                        if not isinstance(value, str) or not value:
                            raise ValueError("查询目标必须非空")
                    else:
                        raise ValueError("seek 需要 --tag 或 --exp")
                    if output not in (None, "version"):
                        raise ValueError("seek 只能接在 trace 之后或作为首段")
                    output = {"tags": "tags", "tag": "tag", "exp": "experience"}[mode]
                    if output == "tags" and index != total:
                        raise ValueError("标签列表只能作为查询链末段")
                elif command == "hist":
                    if set(step) != {"command", "limit"}:
                        raise ValueError("hist 参数无效")
                    limit = step.get("limit")
                    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
                        raise ValueError("hist 的 N 必须是正整数")
                    if output not in (None, "tag", "experience", "version"):
                        raise ValueError("hist 只能接在 seek 或 trace 之后或作为首段")
                    if index != total:
                        raise ValueError("hist 只能作为查询链末段")
                    output = "history"
                else:
                    raise ValueError(f"未知查询命令: {command}")
            except (ValueError, TypeError) as error:
                raise WorkflowError(
                    str(error), stage=index, command=str(command),
                ) from error

    def _historyRecords(self, target, limit: int, startCommit: str | None) -> list[dict]:
        history = getattr(self.library, "history", None)
        if not callable(history):
            raise WorkflowError(
                "History queries are not available in this knowledge library"
            )
        records = history(
            target, limit=limit, startCommit=startCommit,
            visible=self._experienceVisible,
        )
        if not isinstance(records, list) or any(not isinstance(record, dict) for record in records):
            raise WorkflowError("History result is invalid")
        return records

    def _workingSource(self) -> dict:
        source = {"kind": "working", "label": "当前工作区（可能包含未提交改动）"}
        head = self.library.version()
        if head:
            source["head"] = head[:8]
        return source

    def _historySource(self) -> dict:
        head = self.library.version()
        if head:
            return {"kind": "commit", "short": head[:8]}
        return {"kind": "working", "label": "当前工作区（尚无已提交历史）"}

    def _experienceVisible(self, experience) -> bool:
        if not isinstance(experience, DerivedExperience):
            return True
        if not self._derived_visible:
            return False
        if self._activity == REORGANIZE and experience.id not in self._derived_scope:
            return False
        return True

    # -------------------------------------------------------------- utilities
    def _experienceLabel(self, expId: str) -> str:
        try:
            experience = self.library.graph.getExperience(expId)
        except KeyError:
            return expId
        title = getattr(experience, "title", None)
        if isinstance(title, str) and title:
            return f"《{title}》（{expId}）"
        return expId

    def _setNextTagFact(self) -> None:
        if not self._entry_queue:
            self._task = None
            return
        expId = self._entry_queue.popleft()
        self._task = self._newTask(
            "tag_fact", expId,
            {"expId": expId, "connect": [
                {"tag": "condition", "relation": "Primary", "reason": "Why this tag applies."}
            ]},
        )

    def _applyChanges(self, changes: list, expectedType, *, allowedIds: set[str] | None = None) -> list[str]:
        graph = self.library.graph
        prepared: list[tuple[str, list[str], list, list]] = []
        connectedByExp: dict[str, set[str]] = {}
        pendingTags: dict[str, Tag] = {}
        resolveTag = lambda name: graph.resolveTagName(name, pendingTags)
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
            connect = parseAssociations(change.get("connect", []), resolveTag)
            revise = parseAssociations(change.get("revise", []), resolveTag)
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

        changeOrder = list(dict.fromkeys(expId for expId, *_ in prepared))

        def associationState(expId: str):
            return tuple(
                (association.tag.id, association.relation, association.reason)
                for association in graph.getExperience(expId).tagAssociations
            )

        beforeAssociations = {
            expId: associationState(expId) for expId in changeOrder
        }

        def apply():
            for expId, detach, connect, revise in prepared:
                graph.updateTagAssociations(expId, detach, connect, revise)

        self._mutate(apply)
        return [
            expId for expId in changeOrder
            if beforeAssociations[expId] != associationState(expId)
        ]

    def _mutate(self, callback) -> None:
        callback()

    def _scopeTagNames(self) -> set[str]:
        names = set(self._marked)
        for expId in self._affected_facts:
            try:
                experience = self.library.graph.getExperience(expId)
            except KeyError:
                continue
            names.update(association.tag.name for association in experience.tagAssociations)
        return names

    def _collectRelatedDerived(self, tagNames: set[str]) -> set[str]:
        related: set[str] = set()
        for name in tagNames:
            tag = self.library.graph.findTag(name)
            if tag is None:
                continue
            for experience in self.library.graph.findExperiences(tag):
                if isinstance(experience, DerivedExperience):
                    related.add(experience.id)
        return related

    @staticmethod
    def expectedDerivedVisible(activity: str, action: str) -> bool:
        """Authoritative derived-read permission for a validated stage pair."""
        if activity == REORGANIZE:
            return action == "edit_derived"
        return activity in {RETAG, EDIT_FACTS, ANSWER}

    def validateStagePermissions(
        self, activity: str, action: str, derivedVisible: bool,
    ) -> None:
        """Validate a stage pair and derived bit against controller authority."""
        if (
            not isinstance(activity, str)
            or not isinstance(action, str)
            or type(derivedVisible) is not bool
        ):
            raise WorkflowError(
                "Stage permissions require text activity/action and an explicit boolean"
            )
        legal = _ACTIONS_BY_ACTIVITY.get(activity)
        if legal is None or action not in legal:
            raise WorkflowError(f"Unknown activity/action pair: {activity}/{action}")
        expected = self.expectedDerivedVisible(activity, action)
        if derivedVisible is not expected:
            raise WorkflowError(
                "Derived visibility is inconsistent with the controller stage: "
                f"{activity}/{action} expects {expected}, got {derivedVisible}"
            )

    def validateTaskPrompt(self, task: WorkflowTask) -> None:
        """Require an active task's frozen instruction to match current resources."""
        if not isinstance(task, WorkflowTask):
            raise WorkflowError("Active task prompt validation requires a WorkflowTask")
        self.validateStagePermissions(task.activity, task.action, self._derived_visible)
        from ..prompts import PromptError, taskInstruction

        try:
            instruction = taskInstruction(
                task.activity, task.action, self._derived_visible,
            )
        except PromptError as error:
            raise WorkflowError(f"Prompt composition failed: {error}") from error
        if task.instruction != instruction:
            raise WorkflowError(
                "Active task instruction is missing or does not match "
                "current prompt sources"
            )

    def _permissionDetail(self, action: str, itemId: str | None) -> str:
        readAccess = "allowed" if self._derived_visible else "denied"
        item = itemId if itemId is not None else "(none)"
        return (
            f"Stage permissions: activity={self._activity}, action={action}, "
            f"item={item}, derivedRead={readAccess}"
        )

    def _scopeDetails(self, *, derived: bool = False) -> tuple[str, ...]:
        lines: list[str] = []
        if self._marked:
            parts = []
            for tag in self._marked:
                reasons = self._marked_reasons.get(tag, [])
                parts.append(f"{tag} ({'; '.join(reasons)})" if reasons else tag)
            lines.append("Marked tags: " + ", ".join(parts))
        if self._checked:
            lines.append("Checked facts: " + ", ".join(sorted(self._checked)))
        if self._affected_facts:
            lines.append("Affected facts: " + ", ".join(sorted(self._affected_facts)))
        if derived:
            pending = ", ".join(sorted(self._derived_scope)) if self._derived_scope else "(none)"
            lines.append("Affected derived: " + pending)
        return tuple(lines)

    def _newTask(
        self, action: str, itemId: str | None,
        example: dict | None, details: tuple[str, ...] = (),
    ) -> WorkflowTask:
        from ..prompts import PromptError, taskInstruction

        self.validateStagePermissions(self._activity, action, self._derived_visible)
        try:
            instruction = taskInstruction(
                self._activity, action, self._derived_visible,
            )
        except PromptError as error:
            raise WorkflowError(f"Prompt composition failed: {error}") from error
        self._counter += 1
        self._action = action
        return WorkflowTask(
            f"task-{self._counter}-{uuid4().hex[:8]}",
            self._activity, action, itemId, instruction, example,
            (self._permissionDetail(action, itemId), *details),
        )
