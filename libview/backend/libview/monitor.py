"""One consistent observation of runs, knowledge, changes and system state."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import threading

from openlibr.core.derived import DerivedExperience
from openlibr.core.factual import FactualExperience
from openlibr.core.graph import KnowledgeGraph
from openlibr.core.tag import Tag
from openlibr.storage.library import LibraryGitError

from .library import (
    GitMetadata, GitUnavailable, KNOWLEDGE_FILES, LibraryReader,
)
from .runs import (
    ConfigBinding, RunReader, StateObservation, loadConfig, utcNow,
)
from .system import SystemProbe


class ApiError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


class SnapshotExpired(ApiError):
    def __init__(self, snapshotId: str) -> None:
        super().__init__(409, f"Snapshot expired or unknown: {snapshotId}")


def _contentsDigest(contents: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for name in KNOWLEDGE_FILES:
        value = contents.get(name, "")
        digest.update(name.encode("utf-8") + b"\0")
        digest.update(str(len(value)).encode("ascii") + b"\0")
        digest.update(value.encode("utf-8"))
    return digest.hexdigest()


def _snapshotId(parts: object) -> str:
    encoded = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "snap-" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:20]


@dataclass(frozen=True)
class Snapshot:
    """One fixed observation that later reads must resolve unchanged."""

    id: str
    origin: str
    graph: KnowledgeGraph | None
    contents: dict[str, str]
    baseContents: dict[str, str] | None
    diskContents: dict[str, str] | None
    headContents: dict[str, str] | None
    head: str | None
    runId: str | None
    revision: int | None
    checkpointPresent: bool
    pending: bool
    issues: list[str]
    consistent: bool
    observedAt: str
    changeCounts: dict[str, int] | None
    gitInfo: dict
    statKey: tuple | None = None
    version: str | None = None
    metadata: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("Snapshot id must be a nonempty string")
        if self.origin not in {"checkpoint", "disk", "commit"}:
            raise ValueError(f"Unknown snapshot origin: {self.origin}")
        if self.graph is not None and not isinstance(self.graph, KnowledgeGraph):
            raise TypeError("Snapshot graph must be a KnowledgeGraph or None")
        for label, contents in (
            ("contents", self.contents),
            ("baseContents", self.baseContents),
            ("diskContents", self.diskContents),
            ("headContents", self.headContents),
        ):
            if contents is not None and (
                not isinstance(contents, dict)
                or not all(isinstance(value, str) for value in contents.values())
            ):
                raise TypeError(f"Snapshot {label} must be a text mapping or None")
        for label, value in (("head", self.head), ("runId", self.runId),
                             ("version", self.version)):
            if value is not None and not isinstance(value, str):
                raise TypeError(f"Snapshot {label} must be text or None")
        if self.revision is not None and type(self.revision) is not int:
            raise TypeError("Snapshot revision must be an integer or None")
        for label, value in (
            ("checkpointPresent", self.checkpointPresent),
            ("pending", self.pending), ("consistent", self.consistent),
        ):
            if not isinstance(value, bool):
                raise TypeError(f"Snapshot {label} must be a boolean")
        if not isinstance(self.issues, list) or not all(
            isinstance(issue, str) for issue in self.issues
        ):
            raise TypeError("Snapshot issues must be a list of strings")
        if not isinstance(self.observedAt, str) or not self.observedAt:
            raise ValueError("Snapshot observedAt must be a nonempty string")
        if self.changeCounts is not None and (
            not isinstance(self.changeCounts, dict)
            or not all(
                isinstance(name, str) and type(count) is int
                for name, count in self.changeCounts.items()
            )
        ):
            raise TypeError("Snapshot changeCounts must map names to integers")
        if not isinstance(self.gitInfo, dict) or not isinstance(self.metadata, dict):
            raise TypeError("Snapshot gitInfo and metadata must be objects")
        if self.statKey is not None and not isinstance(self.statKey, tuple):
            raise TypeError("Snapshot statKey must be a tuple or None")


class SnapshotStore:
    def __init__(self, capacity: int = 16) -> None:
        self._capacity = capacity
        self._lock = threading.RLock()
        self._items: OrderedDict[str, Snapshot] = OrderedDict()

    def put(self, snapshot: Snapshot) -> Snapshot:
        with self._lock:
            existing = self._items.get(snapshot.id)
            if existing is not None:
                self._items.move_to_end(snapshot.id)
                return existing
            self._items[snapshot.id] = snapshot
            while len(self._items) > self._capacity:
                self._items.popitem(last=False)
            return snapshot

    def get(self, snapshotId: str) -> Snapshot:
        with self._lock:
            snapshot = self._items.get(snapshotId)
            if snapshot is None:
                raise SnapshotExpired(snapshotId)
            self._items.move_to_end(snapshotId)
            return snapshot

    def latest(self) -> Snapshot | None:
        with self._lock:
            if not self._items:
                return None
            return next(reversed(self._items.values()))

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


class MonitorService:
    def __init__(
        self, config_path: str | Path | None = None, snapshotLimit: int = 16,
        *, implementations: Mapping[str, type] | None = None,
    ) -> None:
        self._config_path = config_path
        self._implementations = (
            None if implementations is None else dict(implementations)
        )
        self._binding = loadConfig(
            config_path, implementations=self._implementations,
        )
        self._runs = RunReader()
        self._library = LibraryReader()
        self._probe = SystemProbe()
        self._snapshots = SnapshotStore(snapshotLimit)
        self._observe_lock = threading.RLock()
        self._state_observation: StateObservation | None = None
        self._head_contents_cache: OrderedDict[tuple[Path, str], tuple[dict[str, str] | None, str | None]] = OrderedDict()
        self._last_source_key: tuple | None = None
        self._last_snapshot: Snapshot | None = None
        self._last_issues: list[str] = []
        self._last_consistent = False
        self._last_ready = False
        self._live_snapshot_key: tuple | None = None
        self._live_snapshot: Snapshot | None = None

    @staticmethod
    def _liveKey(binding: ConfigBinding) -> tuple:
        return (
            str(binding.path),
            None if binding.libraryPath is None else str(binding.libraryPath),
        )

    def _fallbackLive(self, liveKey: tuple) -> Snapshot | None:
        if self._live_snapshot_key != liveKey:
            return None
        return self._live_snapshot

    @property
    def implementations(self) -> dict[str, type] | None:
        return (
            None if self._implementations is None
            else dict(self._implementations)
        )

    def binding(self) -> ConfigBinding:
        with self._observe_lock:
            self._binding = loadConfig(
                self._config_path, self._binding,
                implementations=self._implementations,
            )
            return self._binding

    def invalidateAll(self) -> None:
        """Forget the previous configuration, graph and history sources.

        Management writes call this after a successful save or library
        lifecycle operation. Old snapshot ids must never resolve to a graph
        belonging to a different configuration or library.
        """
        with self._observe_lock:
            self._binding = loadConfig(
                self._config_path, implementations=self._implementations,
            )
            self._snapshots.clear()
            self._library.invalidate()
            self._state_observation = None
            self._head_contents_cache.clear()
            self._last_source_key = None
            self._last_snapshot = None
            self._last_issues = []
            self._last_consistent = False
            self._last_ready = False
            self._live_snapshot_key = None
            self._live_snapshot = None

    def libraryCounts(self, binding: ConfigBinding) -> dict | None:
        """Return counts for the configured library using the shared reader."""
        with self._observe_lock:
            if binding.libraryPath is None:
                return None
            disk = self._library.readDisk(binding)
            if disk.graph is None:
                return None
            return self._counts(disk.graph)

    def snapshot(self, snapshotId: str) -> Snapshot:
        return self._snapshots.get(snapshotId)

    def _state(self, binding: ConfigBinding) -> StateObservation:
        observation = self._runs.readState(binding, self._state_observation)
        self._state_observation = observation
        return observation

    def _headContents(self, binding: ConfigBinding, head: str | None) -> tuple[dict[str, str] | None, str | None]:
        if head is None or binding.libraryPath is None:
            return None, None
        key = (binding.libraryPath, head)
        with self._observe_lock:
            if key in self._head_contents_cache:
                self._head_contents_cache.move_to_end(key)
                return self._head_contents_cache[key]
        try:
            contents = GitMetadata(binding.libraryPath).readKnowledgeAt(head)
            result = (contents, None)
        except (GitUnavailable, ValueError) as error:
            result = (None, f"Unable to read knowledge at Git HEAD: {error}")
        if result[0] is not None:
            with self._observe_lock:
                self._head_contents_cache[key] = result
                while len(self._head_contents_cache) > 8:
                    self._head_contents_cache.popitem(last=False)
        return result

    def _gitInfo(self, binding: ConfigBinding) -> dict:
        if binding.libraryPath is None:
            return {
                "available": False, "head": None, "branch": None,
                "dirty": None, "error": "Library path is not configured",
            }
        return GitMetadata(binding.libraryPath).info()

    def _newSnapshot(
        self, *, origin: str, graph: KnowledgeGraph | None, contents: dict[str, str],
        baseContents: dict[str, str] | None, diskContents: dict[str, str] | None,
        headContents: dict[str, str] | None, head: str | None,
        state: StateObservation, checkpointPresent: bool, pending: bool,
        issues: list[str], consistent: bool, changeCounts: dict[str, int] | None,
        gitInfo: dict, statKey: tuple | None,
    ) -> Snapshot:
        checkpoint = state.snapshot.get("checkpoint") if state.snapshot else None
        checkpointDigest = state.snapshot.get("checkpointDigest") if state.snapshot else None
        descriptor = [
            origin,
            str(self._binding.libraryPath),
            head,
            _contentsDigest(contents),
            None if baseContents is None else _contentsDigest(baseContents),
            None if diskContents is None else _contentsDigest(diskContents),
            state.runId,
            state.snapshot.get("revision") if state.snapshot else None,
            checkpointDigest,
        ]
        return Snapshot(
            id=_snapshotId(descriptor),
            origin=origin,
            graph=graph,
            contents=contents,
            baseContents=baseContents,
            diskContents=diskContents,
            headContents=headContents,
            head=head,
            runId=state.runId,
            revision=state.snapshot.get("revision") if state.snapshot and isinstance(state.snapshot.get("revision"), int) else None,
            checkpointPresent=checkpointPresent,
            pending=pending,
            issues=list(issues),
            consistent=consistent,
            observedAt=utcNow(),
            changeCounts=changeCounts,
            gitInfo=gitInfo,
            statKey=statKey,
            metadata={"checkpointDigest": checkpointDigest} if checkpoint is not None else {},
        )

    @staticmethod
    def _checkpointProblem(checkpoint: dict, binding: ConfigBinding) -> str | None:
        version = checkpoint.get("schemaVersion")
        if type(version) is not int or version != 1:
            return "Checkpoint schemaVersion is unsupported; its knowledge is not used"
        libraryRoot = checkpoint.get("libraryRoot")
        if not isinstance(libraryRoot, str) or not libraryRoot:
            return "Checkpoint libraryRoot is missing; its knowledge is not used"
        if binding.config is None or binding.libraryPath is None:
            return "Checkpoint libraryRoot cannot be matched to the configured library"
        try:
            configured = binding.resolvedLibraryPath
            actual = Path(libraryRoot).expanduser()
            if configured is None or not actual.is_absolute():
                raise ValueError("library root must be absolute")
            actual = actual.resolve()
        except (OSError, TypeError, ValueError):
            return "Checkpoint libraryRoot is invalid; its knowledge is not used"
        if actual != configured:
            return "Checkpoint belongs to a different library root; its knowledge is not used"
        return None

    def _buildSnapshot(
        self, binding: ConfigBinding, state: StateObservation,
    ) -> tuple[Snapshot | None, list[str], bool]:
        issues: list[str] = []
        if binding.libraryPath is None:
            return None, ["The configuration does not define a library path"], False
        gitInfo = self._gitInfo(binding)
        checkpoint = state.snapshot.get("checkpoint") if state.snapshot else None
        if isinstance(checkpoint, dict):
            problem = self._checkpointProblem(checkpoint, binding)
            if problem is not None:
                issues.append(problem)
                checkpoint = None
        if isinstance(checkpoint, dict):
            knowledge = checkpoint.get("knowledge")
            if (
                not isinstance(knowledge, dict)
                or set(knowledge) != set(KNOWLEDGE_FILES)
                or any(not isinstance(value, str) for value in knowledge.values())
            ):
                issues.append("Checkpoint knowledge is missing or malformed; the checkpoint graph is not used")
                checkpoint = None
        if isinstance(checkpoint, dict):
            knowledge = checkpoint["knowledge"]
            base = checkpoint.get("baseKnowledge")
            if (
                not isinstance(base, dict)
                or set(base) != set(KNOWLEDGE_FILES)
                or any(not isinstance(value, str) for value in base.values())
            ):
                if base is not None:
                    issues.append("Checkpoint base knowledge is malformed; iteration changes are unavailable")
                base = None
            pendingValue = checkpoint.get("pending")
            pending = pendingValue not in (None, {}, [], "")
            graph, graphError = self._library.graphForContents(knowledge)
            if graphError is not None:
                issues.append(graphError)
                snapshot = None
            else:
                disk = self._library.readDisk(binding)
                issues.extend(disk.issues)
                if not disk.readable:
                    issues.append("The disk working copy is not readable; working changes are unavailable")
                elif disk.graph is not None and disk.contents != knowledge:
                    issues.append(
                        "Knowledge files on disk differ from the checkpoint's confirmed snapshot; "
                        "the checkpoint snapshot is displayed"
                    )
                if pending:
                    issues.append("Commit installation or confirmation is pending; pending candidates are not shown as applied")
                headContents, headError = self._headContents(binding, disk.head)
                if headError is not None:
                    issues.append(headError)
                changeCounts = None
                if base is not None:
                    try:
                        changeCounts = self._library.changeCounts(base, knowledge)
                    except (ValueError, TypeError, KeyError, LibraryGitError) as error:
                        issues.append(f"Iteration change summary is unavailable: {error}")
                consistent = disk.consistent
                if not consistent:
                    issues.append("The disk working copy changed during sampling; detail is marked inconsistent")
                snapshot = self._newSnapshot(
                    origin="checkpoint",
                    graph=graph,
                    contents=knowledge,
                    baseContents=base,
                    diskContents=disk.contents if disk.readable else None,
                    headContents=headContents,
                    head=disk.head,
                    state=state,
                    checkpointPresent=True,
                    pending=pending,
                    issues=issues,
                    consistent=consistent,
                    changeCounts=changeCounts,
                    gitInfo=gitInfo,
                    statKey=disk.statKey,
                )
        else:
            disk = self._library.readDisk(binding)
            issues.extend(disk.issues)
            if disk.graph is None:
                snapshot = None
            else:
                headContents, headError = self._headContents(binding, disk.head)
                if headError is not None:
                    issues.append(headError)
                snapshot = self._newSnapshot(
                    origin="disk",
                    graph=disk.graph,
                    contents=disk.contents,
                    baseContents=None,
                    diskContents=disk.contents,
                    headContents=headContents,
                    head=disk.head,
                    state=state,
                    checkpointPresent=isinstance(checkpoint, dict),
                    pending=False,
                    issues=issues,
                    consistent=disk.consistent,
                    changeCounts=None,
                    gitInfo=gitInfo,
                    statKey=disk.statKey,
                )
        return snapshot, issues, snapshot is not None and snapshot.consistent

    @staticmethod
    def _counts(graph: KnowledgeGraph | None) -> dict | None:
        if graph is None:
            return None
        tags = graph.getAllTags()
        experiences = graph.getExperiences()
        facts = sum(1 for item in experiences if isinstance(item, FactualExperience))
        derived = sum(1 for item in experiences if isinstance(item, DerivedExperience))
        return {"facts": facts, "derived": derived, "tags": len(tags)}

    def _emptyOverview(self, binding: ConfigBinding, issues: list[str]) -> dict:
        return {
            "observedAt": utcNow(),
            "snapshotId": None,
            "source": binding.source(),
            "configuration": "missing" if binding.missing else "invalid",
            "issues": issues,
            "consistent": binding.missing,
            "liveness": {
                "status": "unknown",
                "pid": None,
                "evidence": "暂无 OpenLibr 配置或运行记录" if binding.missing else "Configuration is invalid",
                "lockHeld": None,
            },
            "run": None,
            "stages": [],
            "events": [],
            "counts": None,
            "changes": None,
            "git": {
                "available": False, "head": None, "branch": None,
                "dirty": None, "error": None if binding.missing else "Configuration invalid",
            },
        }

    def observe(self) -> dict:
        with self._observe_lock:
            binding = self.binding()
            if not binding.available:
                return self._emptyOverview(binding, [] if binding.error is None else [binding.error])
            issues: list[str] = []
            state = self._state(binding)
            if state.error is not None:
                issues.append(f"Run state checkpoint is invalid: {state.error}")
            liveKey = self._liveKey(binding)
            if liveKey != self._live_snapshot_key:
                self._live_snapshot_key = liveKey
                self._live_snapshot = None
                self._last_source_key = None
                self._last_snapshot = None
                self._last_issues = []
                self._last_consistent = False
                self._last_ready = False
            diskFingerprint = self._library.diskFingerprint(binding)
            sourceKey = (
                binding.fingerprint,
                state.fingerprint,
                state.error,
                None if state.snapshot is None else (
                    state.snapshot.get("runId"),
                    state.snapshot.get("revision"),
                    state.snapshot.get("checkpointDigest"),
                    state.snapshot.get("status"),
                ),
                diskFingerprint,
            )
            if self._last_ready and self._last_source_key == sourceKey:
                snapshot = self._last_snapshot
                issues = list(self._last_issues)
                consistent = self._last_consistent
            else:
                snapshot, buildIssues, consistent = self._buildSnapshot(binding, state)
                issues = [*issues, *buildIssues]
                self._last_source_key = sourceKey
                self._last_issues = list(issues)
                self._last_consistent = consistent
                self._last_ready = True
            afterFingerprint = self._runs.stateFingerprint(binding)
            if afterFingerprint != state.fingerprint:
                consistent = False
                issues.append("Run state changed during sampling; the previous confirmed snapshot is kept")
                snapshot = self._fallbackLive(liveKey)
            if consistent:
                if snapshot is not None:
                    snapshot = self._snapshots.put(snapshot)
                    self._live_snapshot = snapshot
            else:
                snapshot = self._fallbackLive(liveKey)
                if snapshot is not None:
                    snapshot = self._snapshots.put(snapshot)
            self._last_snapshot = snapshot if consistent else None
            self._last_consistent = consistent
            liveness = self._probe.observeOwner(binding.statePath, state.snapshot, binding)
            run = self._runs.latestRun(binding, state)
            index = None
            stages = []
            events = []
            if run is not None and run.get("runId"):
                _, index = self._runs.findRun(binding, run["runId"], state)
                liveStatus = liveness["status"] if run.get("runId") == state.runId else "stopped"
                stages = self._runs.stages(
                    [] if index is None else index.events, run, liveStatus,
                )
                events = self._runs.events(index, 200, workOnly=True)
                issues.extend(self._runs.issues(index))
            graph = snapshot.graph if snapshot is not None else None
            gitInfo = self._gitInfo(binding)
            return {
                "observedAt": utcNow(),
                "snapshotId": snapshot.id if snapshot is not None else None,
                "source": binding.source(),
                "configuration": "ready",
                "issues": issues,
                "consistent": consistent,
                "liveness": liveness,
                "run": run,
                "stages": stages,
                "events": events,
                "counts": self._counts(graph) if consistent else None,
                "changes": snapshot.changeCounts if snapshot is not None and consistent else None,
                "git": gitInfo,
            }

    def listRuns(self, offset: int, limit: int) -> dict:
        with self._observe_lock:
            binding = self.binding()
            if not binding.available:
                return {"items": [], "total": 0, "offset": offset, "limit": limit}
            state = self._state(binding)
            runs = self._runs.listRuns(binding, state)
            return {
                "items": runs[offset:offset + limit],
                "total": len(runs),
                "offset": offset,
                "limit": limit,
            }

    def readRun(self, runId: str) -> dict:
        with self._observe_lock:
            binding = self.binding()
            if not binding.available:
                raise ApiError(404, f"Run not found: {runId}")
            state = self._state(binding)
            run, index = self._runs.findRun(binding, runId, state)
            if run is None:
                raise ApiError(404, f"Run not found: {runId}")
            liveness = self._probe.observeOwner(binding.statePath, state.snapshot, binding)
            liveStatus = liveness["status"] if runId == state.runId else "stopped"
            issues = list(self._runs.issues(index))
            events = [] if index is None else index.events
            return {
                "run": run,
                "stages": self._runs.stages(events, run, liveStatus),
                "events": self._runs.events(index, 200, workOnly=True),
                "issues": issues,
            }

    def _versionSnapshot(self, binding: ConfigBinding, commit: str) -> Snapshot:
        try:
            resolved, graph = self._library.versionGraph(binding, commit)
        except GitUnavailable as error:
            raise ApiError(503, str(error)) from error
        except ValueError as error:
            message = str(error)
            status = 404 if "does not exist" in message.lower() else 400
            raise ApiError(status, message) from error
        except LibraryGitError as error:
            message = str(error)
            if "resolve commit" in message.lower():
                raise ApiError(404, message) from error
            raise ApiError(503, message) from error
        idValue = _snapshotId(["commit", str(binding.libraryPath), resolved])
        existing = None
        try:
            existing = self._snapshots.get(idValue)
        except SnapshotExpired:
            existing = None
        if existing is not None:
            return existing
        snapshot = Snapshot(
            id=idValue,
            origin="commit",
            graph=graph,
            contents={},
            baseContents=None,
            diskContents=None,
            headContents=None,
            head=resolved,
            runId=None,
            revision=None,
            checkpointPresent=False,
            pending=False,
            issues=[],
            consistent=True,
            observedAt=utcNow(),
            changeCounts=None,
            gitInfo=self._gitInfo(binding),
            version=resolved,
        )
        return self._snapshots.put(snapshot)

    def _snapshotFor(self, snapshotId: str | None, version: str | None) -> Snapshot:
        if version is not None:
            if snapshotId is not None:
                raise ApiError(400, "Provide either snapshot or version, not both")
            binding = self.binding()
            if not binding.available:
                raise ApiError(404, "Configuration is unavailable")
            return self._versionSnapshot(binding, version)
        if snapshotId is None:
            raise ApiError(400, "A snapshot id or commit version is required")
        return self._snapshots.get(snapshotId)

    def readChanges(
        self, snapshotId: str, basis: str, kind: str | None, offset: int, limit: int,
    ) -> dict:
        snapshot = self._snapshots.get(snapshotId)
        if basis not in {"iteration", "working"}:
            raise ApiError(400, f"Unknown change basis: {basis}")
        if kind not in {None, "", "fact", "derived", "tag"}:
            raise ApiError(400, f"Unknown resource kind: {kind}")
        if basis == "iteration":
            before = snapshot.baseContents
            after = snapshot.contents
            label = "本轮已确认修改"
            reason = "No iteration baseline is available for this snapshot"
        else:
            before = snapshot.headContents
            after = snapshot.diskContents
            label = "库工作区未提交差异"
            reason = "Git HEAD or a stable working snapshot is unavailable"
        if before is None or after is None:
            return {
                "snapshotId": snapshot.id,
                "basis": basis,
                "label": label,
                "available": False,
                "reason": reason,
                "counts": {"added": 0, "updated": 0, "deleted": 0},
                "items": [],
                "total": 0,
                "offset": offset,
                "limit": limit,
                "patch": "",
            }
        try:
            items = self._library.changes(before, after)
        except (ValueError, TypeError, KeyError, LibraryGitError) as error:
            return {
                "snapshotId": snapshot.id,
                "basis": basis,
                "label": label,
                "available": False,
                "reason": str(error),
                "counts": {"added": 0, "updated": 0, "deleted": 0},
                "items": [],
                "total": 0,
                "offset": offset,
                "limit": limit,
                "patch": "",
            }
        if kind:
            items = [item for item in items if item["kind"] == kind]
        counts = {"added": 0, "updated": 0, "deleted": 0}
        for item in items:
            counts[item["change"]] += 1
        return {
            "snapshotId": snapshot.id,
            "basis": basis,
            "label": label,
            "available": True,
            "reason": None,
            "counts": counts,
            "items": items[offset:offset + limit],
            "total": len(items),
            "offset": offset,
            "limit": limit,
            "patch": "",
        }

    @staticmethod
    def _orderedGraphResources(resources: list, focus: str | None) -> list:
        tags = sorted(
            (resource for resource in resources if isinstance(resource, Tag)),
            key=lambda resource: resource.id,
        )
        experiences = sorted(
            (resource for resource in resources if not isinstance(resource, Tag)),
            key=lambda resource: resource.id,
        )
        ordered = []
        if focus is not None:
            target = next((resource for resource in resources if resource.id == focus), None)
            if target is not None:
                ordered.append(target)
                if isinstance(target, Tag):
                    tags = [resource for resource in tags if resource.id != focus]
                else:
                    experiences = [resource for resource in experiences if resource.id != focus]
        for index in range(max(len(tags), len(experiences))):
            if index < len(tags):
                ordered.append(tags[index])
            if index < len(experiences):
                ordered.append(experiences[index])
        return ordered

    def readGraph(
        self, snapshotId: str | None, version: str | None, focus: str | None,
        offset: int, limit: int,
    ) -> dict:
        snapshot = self._snapshotFor(snapshotId, version)
        graph = snapshot.graph
        if graph is None:
            raise ApiError(409, "This snapshot has no readable knowledge graph")
        resources = [*graph.getAllTags(), *graph.getExperiences()]
        byId = {resource.id: resource for resource in resources}
        if focus is not None:
            try:
                target = graph.getResource(focus)
            except KeyError:
                raise ApiError(404, f"Resource not found: {focus}") from None
            ids = {focus}
            if isinstance(target, Tag):
                ids.update(item.id for item in graph.findExperiences(target))
            else:
                ids.update(association.tag.id for association in target.tagAssociations)
            resources = [byId[resourceId] for resourceId in ids if resourceId in byId]
        ordered = self._orderedGraphResources(resources, focus)
        positions = {resource.id: index for index, resource in enumerate(ordered)}
        total = len(ordered)
        page = ordered[offset:offset + limit]
        pageStart = offset
        pageEnd = offset + len(page)
        nodes = []
        for resource in page:
            if isinstance(resource, Tag):
                kind = "tag"
                title = resource.name
            elif isinstance(resource, FactualExperience):
                kind = "fact"
                title = resource.title
            elif isinstance(resource, DerivedExperience):
                kind = "derived"
                title = resource.title
            else:
                continue
            nodes.append({"id": resource.id, "kind": kind, "title": title})
        links = []
        seen = set()
        memberships = []
        for resource in page:
            if isinstance(resource, Tag):
                continue
            if not isinstance(resource, (FactualExperience, DerivedExperience)):
                continue
            associations = []
            associationKeys = set()
            for association in resource.tagAssociations:
                key = (
                    association.tag.id,
                    association.relation.value,
                    association.reason,
                )
                if key in associationKeys:
                    continue
                associationKeys.add(key)
                associations.append({
                    "tag": {
                        "id": association.tag.id,
                        "kind": "tag",
                        "title": association.tag.name,
                    },
                    "relation": association.relation.value,
                    "reason": association.reason,
                })
            associations.sort(key=lambda item: (
                item["tag"]["id"], item["relation"], item["reason"] or "",
            ))
            kind = "fact" if isinstance(resource, FactualExperience) else "derived"
            memberships.append({
                "experience": {
                    "id": resource.id,
                    "kind": kind,
                    "title": resource.title,
                },
                "associations": associations,
            })
        for resource in ordered:
            if not isinstance(resource, (FactualExperience, DerivedExperience)):
                continue
            sourcePosition = positions.get(resource.id)
            if sourcePosition is None:
                continue
            for association in resource.tagAssociations:
                targetPosition = positions.get(association.tag.id)
                if targetPosition is None:
                    continue
                owner = min(sourcePosition, targetPosition)
                if owner < pageStart or owner >= pageEnd:
                    continue
                key = (
                    resource.id,
                    association.tag.id,
                    association.relation.value,
                    association.reason,
                )
                if key in seen:
                    continue
                seen.add(key)
                links.append({
                    "source": resource.id,
                    "target": association.tag.id,
                    "relation": association.relation.value,
                    "reason": association.reason,
                })
        links.sort(key=lambda item: (item["source"], item["target"], item["relation"], item["reason"]))
        return {
            "snapshotId": snapshot.id,
            "nodes": nodes,
            "links": links,
            "memberships": memberships,
            "total": total,
            "truncated": pageEnd < total,
        }

    def readResource(self, resourceId: str, snapshotId: str | None, version: str | None) -> dict:
        snapshot = self._snapshotFor(snapshotId, version)
        if snapshot.graph is None:
            raise ApiError(409, "This snapshot has no readable knowledge graph")
        try:
            resource = snapshot.graph.getResource(resourceId)
        except KeyError:
            raise ApiError(404, f"Resource not found: {resourceId}") from None
        return {
            "snapshotId": snapshot.id,
            "resource": self._library.projectResource(snapshot.graph, resource),
        }

    def readHistory(self, offset: int, limit: int) -> dict:
        binding = self.binding()
        if not binding.available or binding.libraryPath is None:
            return {"items": [], "total": 0, "offset": offset, "limit": limit, "head": None}
        try:
            items, total, head = GitMetadata(binding.libraryPath).listCommits(offset, limit)
        except GitUnavailable as error:
            raise ApiError(503, str(error)) from error
        return {
            "items": items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "head": head,
        }

    def readCommit(self, value: str) -> dict:
        binding = self.binding()
        if not binding.available or binding.libraryPath is None:
            raise ApiError(404, "No knowledge library is configured")
        try:
            return self._library.commitDetail(binding, value)
        except GitUnavailable as error:
            raise ApiError(503, str(error)) from error
        except LibraryGitError as error:
            message = str(error)
            status = 404 if "resolve commit" in message.lower() else 503
            raise ApiError(status, message) from error
        except ValueError as error:
            message = str(error)
            status = 404 if "does not exist" in message.lower() else 400
            raise ApiError(status, message) from error

    def readNetwork(self) -> dict:
        with self._observe_lock:
            binding = self.binding()
            if binding.missing:
                return {
                    "observedAt": utcNow(), "status": "idle", "label": "暂无 OpenLibr 数据",
                    "liveness": {"status": "unknown", "pid": None,
                                 "evidence": "尚无配置，暂无可关联的进程", "lockHeld": None},
                    "processes": [], "connections": [], "interfaces": [], "issues": [],
                    "note": "等待 OpenLibr 配置出现后自动开始观测。",
                }
            if not binding.available:
                liveness = {
                    "status": "unknown",
                    "pid": None,
                    "evidence": "Configuration is unavailable",
                    "lockHeld": None,
                }
            else:
                state = self._state(binding)
                liveness = self._probe.observeOwner(binding.statePath, state.snapshot, binding)
            return self._probe.observeConnections(liveness, binding.statePath)
