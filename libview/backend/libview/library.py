"""Read-only knowledge graph, change, resource and library Git views."""

from __future__ import annotations

from dataclasses import dataclass
import difflib
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import threading

from openlibr.core.derived import DerivedExperience
from openlibr.core.experience import Experience
from openlibr.core.factual import FactualExperience
from openlibr.core.graph import KnowledgeGraph
from openlibr.core.tag import Tag
from openlibr.storage.library import KnowledgeLibrary, LibraryGitError

from .runs import ConfigBinding


KNOWLEDGE_FILES = ("tag.jsonl", "fact.jsonl", "deriv.jsonl")
EXPERIENCE_FIELD_ORDER = (
    "title", "cue", "conclusion", "tagAsso", "environment", "background",
    "process", "results", "desc",
)
TAG_FIELD_ORDER = ("name", "members", "relations")
CHANGE_KINDS = {"created": "added", "updated": "updated", "deleted": "deleted"}


class GitUnavailable(Exception):
    """A bounded, read-only Git metadata command could not be completed."""


@dataclass
class DiskState:
    """One sampled working copy and whether it may be reused as a cache."""

    contents: dict[str, str]
    graph: KnowledgeGraph | None
    issues: list[str]
    consistent: bool
    head: str | None
    statKey: tuple
    readable: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.contents, dict) or set(self.contents) != set(KNOWLEDGE_FILES):
            raise ValueError("Disk contents must contain exactly the knowledge files")
        if not all(isinstance(value, str) for value in self.contents.values()):
            raise TypeError("Disk contents must be text")
        if self.graph is not None and not isinstance(self.graph, KnowledgeGraph):
            raise TypeError("Disk graph must be a KnowledgeGraph or None")
        if not isinstance(self.issues, list) or not all(
            isinstance(issue, str) for issue in self.issues
        ):
            raise TypeError("Disk issues must be a list of strings")
        if not isinstance(self.consistent, bool) or not isinstance(self.readable, bool):
            raise TypeError("Disk consistency and readability must be booleans")
        if self.head is not None and not isinstance(self.head, str):
            raise TypeError("Disk head must be text or None")
        if not isinstance(self.statKey, tuple):
            raise TypeError("Disk statKey must be a tuple")

    @property
    def cacheable(self) -> bool:
        """A consistent, readable sample is safe to serve from the disk cache."""
        return self.consistent and self.readable


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _emptyContents() -> dict[str, str]:
    return {name: "" for name in KNOWLEDGE_FILES}


def _contentKey(contents: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for name in KNOWLEDGE_FILES:
        value = contents.get(name, "")
        digest.update(name.encode("utf-8") + b"\0")
        digest.update(str(len(value)).encode("ascii") + b"\0")
        digest.update(value.encode("utf-8"))
    return digest.hexdigest()


class GitMetadata:
    """Fixed read-only metadata commands for the library's own repository."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self._timeout = 5.0

    def _run(
        self, args: list[str], *, text: bool = True,
    ) -> subprocess.CompletedProcess:
        environment = {
            key: value for key, value in os.environ.items()
            if key not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY"}
        }
        environment["GIT_TERMINAL_PROMPT"] = "0"
        environment["GIT_OPTIONAL_LOCKS"] = "0"
        command = [
            "git", "-C", str(self.root),
            "-c", "core.fsmonitor=false",
            "-c", "color.ui=false",
            *args,
        ]
        options: dict = {
            "capture_output": True,
            "env": environment,
            "timeout": self._timeout,
        }
        if text:
            options["text"] = True
            options["encoding"] = "utf-8"
        try:
            return subprocess.run(command, **options)
        except subprocess.TimeoutExpired as error:
            raise GitUnavailable("Git metadata command timed out") from error
        except (OSError, UnicodeError) as error:
            raise GitUnavailable(f"Git is not available: {type(error).__name__}") from error

    def ownRoot(self) -> bool:
        if not self.root.is_dir() or not (self.root / ".git").exists():
            return False
        result = self._run(["rev-parse", "--show-toplevel"])
        if result.returncode != 0:
            return False
        try:
            top = Path(result.stdout.strip()).expanduser().resolve()
        except OSError:
            return False
        return top == self.root

    def head(self) -> str | None:
        if not self.ownRoot():
            return None
        result = self._run(["rev-parse", "--verify", "HEAD"])
        if result.returncode != 0:
            return None
        value = result.stdout.strip()
        return value or None

    def branch(self) -> str | None:
        if not self.ownRoot():
            return None
        result = self._run(["symbolic-ref", "--short", "-q", "HEAD"])
        if result.returncode != 0:
            return None
        value = result.stdout.strip()
        return value or None

    def dirty(self) -> bool | None:
        if not self.ownRoot():
            return None
        result = self._run([
            "status", "--porcelain", "--", *KNOWLEDGE_FILES,
        ])
        if result.returncode != 0:
            return None
        return bool(result.stdout.strip())

    def info(self) -> dict:
        try:
            if not self.root.is_dir() or not (self.root / ".git").exists():
                return {
                    "available": False, "head": None, "branch": None,
                    "dirty": None, "error": None,
                }
            if not self.ownRoot():
                return {
                    "available": False, "head": None, "branch": None,
                    "dirty": None, "error": "Library is not its own Git repository root",
                }
            head = self.head()
            return {
                "available": True,
                "head": head,
                "branch": self.branch(),
                "dirty": self.dirty(),
                "error": None,
            }
        except GitUnavailable as error:
            return {
                "available": False, "head": None, "branch": None,
                "dirty": None, "error": str(error),
            }

    def _requireOwn(self) -> None:
        if not self.ownRoot():
            raise GitUnavailable("Library is not its own Git repository root")

    def commitMeta(self, commit: str) -> dict:
        self._requireOwn()
        result = self._run([
            "show", "-s", "--no-patch",
            "--format=%H%x1f%P%x1f%aI%x1f%s", commit,
        ])
        if result.returncode != 0:
            raise GitUnavailable("Unable to read commit metadata")
        line = result.stdout.splitlines()[0] if result.stdout.splitlines() else ""
        fields = line.split("\x1f")
        if len(fields) != 4:
            raise GitUnavailable("Commit metadata has an unexpected shape")
        hashValue, parents, date, subject = fields
        parent = parents.split()[0] if parents.split() else None
        filesResult = self._run([
            "diff-tree", "--root", "--no-commit-id", "--name-only", "-r", hashValue,
        ])
        files = []
        if filesResult.returncode == 0:
            files = sorted({
                line for line in filesResult.stdout.splitlines()
                if line in KNOWLEDGE_FILES
            })
        return {
            "hash": hashValue,
            "shortHash": hashValue[:8],
            "parent": parent,
            "date": date,
            "subject": subject,
            "files": files,
        }

    def listCommits(self, offset: int, limit: int) -> tuple[list[dict], int, str | None]:
        if not self.ownRoot():
            return [], 0, None
        head = self.head()
        if head is None:
            return [], 0, None
        countResult = self._run(["rev-list", "--first-parent", "--count", "HEAD"])
        if countResult.returncode != 0:
            raise GitUnavailable("Unable to count library commits")
        try:
            total = int(countResult.stdout.strip())
        except ValueError as error:
            raise GitUnavailable("Git returned an invalid commit count") from error
        result = self._run([
            "log", "--first-parent", "--no-renames",
            f"--max-count={limit}", f"--skip={offset}",
            "--format=%x1e%H%x1f%P%x1f%aI%x1f%s", "--name-only", "HEAD",
        ])
        if result.returncode != 0:
            raise GitUnavailable("Unable to read library history")
        items = []
        for chunk in result.stdout.split("\x1e"):
            lines = [line for line in chunk.splitlines() if line]
            if not lines:
                continue
            fields = lines[0].split("\x1f")
            if len(fields) != 4:
                continue
            hashValue, parents, date, subject = fields
            files = sorted({
                line for line in lines[1:] if line in KNOWLEDGE_FILES
            })
            parent = parents.split()[0] if parents.split() else None
            items.append({
                "hash": hashValue,
                "shortHash": hashValue[:8],
                "parent": parent,
                "date": date,
                "subject": subject,
                "files": files,
            })
        return items, total, head

    def readKnowledgeAt(self, commit: str) -> dict[str, str]:
        self._requireOwn()
        contents: dict[str, str] = {}
        for name in KNOWLEDGE_FILES:
            entry = self._run(["ls-tree", "-z", commit, "--", name], text=False)
            if entry.returncode != 0:
                raise GitUnavailable(f"Unable to read {name} at {commit[:8]}")
            if not entry.stdout:
                contents[name] = ""
                continue
            metadata = entry.stdout.split(b"\t", 1)[0].decode("utf-8", "strict")
            parts = metadata.split()
            if len(parts) != 3:
                raise GitUnavailable(f"Unexpected Git tree entry for {name}")
            mode, kind, objectId = parts
            if kind != "blob" or mode not in {"100644", "100755"}:
                raise ValueError(f"{name} is not a regular file at {commit[:8]}")
            blob = self._run(["cat-file", "blob", objectId], text=False)
            if blob.returncode != 0:
                raise GitUnavailable(f"Unable to read {name} blob at {commit[:8]}")
            try:
                contents[name] = blob.stdout.decode("utf-8")
            except UnicodeError as error:
                raise ValueError(f"{name} at {commit[:8]} is not UTF-8") from error
        return contents


class LibraryReader:
    """Build immutable snapshots and projections from OpenLibr public reads."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._disk_cache: dict[Path, DiskState] = {}
        self._graph_cache: dict[str, tuple[KnowledgeGraph | None, str | None]] = {}
        self._change_count_cache: dict[tuple[str, str], dict[str, int]] = {}
        self._library_cache: dict[tuple[Path, str | None], KnowledgeLibrary] = {}

    def invalidate(self) -> None:
        """Drop every cached graph, disk read and historical reader."""
        with self._lock:
            self._disk_cache.clear()
            self._graph_cache.clear()
            self._change_count_cache.clear()
            self._library_cache.clear()

    @staticmethod
    def git(root: Path | None) -> GitMetadata | None:
        return None if root is None else GitMetadata(root)

    def diskFingerprint(self, binding: ConfigBinding) -> tuple:
        root = binding.libraryPath
        if root is None:
            return ("no-library",)
        stats = []
        for name in KNOWLEDGE_FILES:
            path = root / name
            try:
                info = path.lstat()
            except FileNotFoundError:
                stats.append(("missing",))
                continue
            except OSError as error:
                stats.append(("error", type(error).__name__))
                continue
            stats.append((
                info.st_dev, info.st_ino, info.st_mode, info.st_size,
                info.st_mtime_ns, info.st_ctime_ns,
            ))
        metadata = self.git(root)
        try:
            head = metadata.head() if metadata is not None else None
        except GitUnavailable:
            head = None
        return (str(root), tuple(stats), head)

    def diskInfo(self, binding: ConfigBinding) -> tuple[tuple, dict]:
        root = binding.libraryPath
        fingerprint = self.diskFingerprint(binding)
        head = fingerprint[2] if fingerprint and fingerprint[0] != "no-library" else None
        return fingerprint, LibraryReader.git(root).info() if root is not None else {
            "available": False, "head": None, "branch": None, "dirty": None, "error": None,
        }

    def graphForContents(self, contents: dict[str, str]) -> tuple[KnowledgeGraph | None, str | None]:
        key = _contentKey(contents)
        with self._lock:
            cached = self._graph_cache.get(key)
            if cached is not None:
                return cached
        try:
            graph = KnowledgeLibrary.parseContents(contents)
            result = (graph, None)
        except (ValueError, TypeError, KeyError, LibraryGitError) as error:
            result = (None, f"Invalid knowledge snapshot: {error}")
        with self._lock:
            if len(self._graph_cache) >= 16:
                self._graph_cache.pop(next(iter(self._graph_cache)))
            self._graph_cache[key] = result
        return result

    @staticmethod
    def _readFile(path: Path) -> tuple[str, list[str], bool, bool]:
        issues: list[str] = []
        try:
            before = path.lstat()
        except FileNotFoundError:
            return "", issues, False, True
        except OSError as error:
            return "", [f"Knowledge file is unreadable: {path}: {type(error).__name__}"], True, False
        if not stat.S_ISREG(before.st_mode):
            label = "symlink" if stat.S_ISLNK(before.st_mode) else "non-regular file"
            return "", [f"Knowledge path is a {label}, not a regular file: {path}"], True, False
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError as error:
            return "", [f"Knowledge file could not be opened: {path}: {type(error).__name__}"], True, False
        try:
            opened = os.fstat(fd)
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                issues.append(f"Knowledge file identity changed while opening: {path}")
            chunks = []
            while True:
                chunk = os.read(fd, 1024 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
            afterRead = os.fstat(fd)
        except OSError as error:
            return "", [f"Knowledge file could not be read: {path}: {type(error).__name__}"], True, False
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        data = b"".join(chunks)
        try:
            text = data.decode("utf-8")
        except UnicodeError:
            issues.append(f"Knowledge file is not valid UTF-8: {path}")
            return "", issues, True, False
        try:
            after = path.lstat()
        except FileNotFoundError:
            return text, [*issues, f"Knowledge file disappeared after reading: {path}"], True, True
        except OSError:
            return text, [*issues, f"Knowledge file could not be re-checked: {path}"], True, True
        beforeKey = (
            before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns,
        )
        afterKey = (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns,
        )
        readKey = (
            afterRead.st_dev, afterRead.st_ino, afterRead.st_size,
            afterRead.st_mtime_ns, afterRead.st_ctime_ns,
        )
        return text, issues, not (beforeKey == afterKey == readKey), True

    def readDisk(self, binding: ConfigBinding) -> DiskState:
        root = binding.libraryPath
        if root is None:
            return DiskState(_emptyContents(), KnowledgeGraph(), [], True, None, ("no-library",))
        fingerprint = self.diskFingerprint(binding)
        startHead = fingerprint[2] if isinstance(fingerprint, tuple) and len(fingerprint) > 2 else None
        with self._lock:
            cached = self._disk_cache.get(root)
            if cached is not None and cached.statKey == fingerprint:
                confirm = self.diskFingerprint(binding)
                if confirm == fingerprint:
                    return cached
        contents: dict[str, str] = {}
        issues: list[str] = []
        changed = False
        fatal = False
        for name in KNOWLEDGE_FILES:
            text, fileIssues, fileChanged, valid = self._readFile(root / name)
            contents[name] = text
            issues.extend(fileIssues)
            changed = changed or fileChanged
            fatal = fatal or not valid
        metadata = self.git(root)
        try:
            headBefore = metadata.head() if metadata is not None else None
        except GitUnavailable as error:
            headBefore = None
            issues.append(str(error))
        afterFingerprint = self.diskFingerprint(binding)
        headAfter = afterFingerprint[2] if isinstance(afterFingerprint, tuple) else None
        consistent = (
            not changed
            and fingerprint == afterFingerprint
            and startHead == headBefore == headAfter
        )
        if not consistent:
            issues.append("Knowledge files or Git HEAD changed during sampling; this snapshot is not claimed consistent")
        graph = None
        if fatal:
            issues.append("Knowledge cannot be parsed while a file is unreadable or not a regular UTF-8 file")
        else:
            graph, graphError = self.graphForContents(contents)
            if graphError is not None:
                issues.append(graphError)
        result = DiskState(
            contents=contents,
            graph=graph,
            issues=issues,
            consistent=consistent,
            head=headAfter,
            statKey=afterFingerprint,
            readable=not fatal,
        )
        if result.cacheable:
            with self._lock:
                if len(self._disk_cache) >= 8 and root not in self._disk_cache:
                    self._disk_cache.pop(next(iter(self._disk_cache)))
                self._disk_cache[root] = result
        return result

    def _library(self, binding: ConfigBinding) -> KnowledgeLibrary:
        root = binding.libraryPath
        if root is None:
            raise GitUnavailable("The configuration does not define a library path")
        metadata = self.git(root)
        head = metadata.head() if metadata is not None else None
        key = (root, head)
        with self._lock:
            cached = self._library_cache.get(key)
            if cached is not None:
                return cached
        library = KnowledgeLibrary(root)
        with self._lock:
            if len(self._library_cache) >= 4:
                self._library_cache.pop(next(iter(self._library_cache)))
            self._library_cache[key] = library
        return library

    def versionGraph(self, binding: ConfigBinding, commit: str) -> tuple[str, KnowledgeGraph]:
        library = self._library(binding)
        resolved = library.resolveCommit(commit)
        return resolved, library.readVersion(resolved)

    @staticmethod
    def _associationProjection(experience: Experience) -> list[dict]:
        values = [
            {
                "tag": association.tag.id,
                "name": association.tag.name,
                "relation": association.relation.value,
                "reason": association.reason,
            }
            for association in experience.tagAssociations
        ]
        values.sort(key=lambda item: (item["tag"], item["relation"], item["reason"]))
        return values

    @classmethod
    def projectResource(cls, graph: KnowledgeGraph, resource: Tag | Experience) -> dict:
        if isinstance(resource, Tag):
            experiences = graph.findExperiences(resource)
            members = sorted(item.id for item in experiences)
            relations = []
            for experience in experiences:
                for association in experience.tagAssociations:
                    if association.tag.id != resource.id:
                        continue
                    relations.append({
                        "experience": experience.id,
                        "relation": association.relation.value,
                        "reason": association.reason,
                    })
            relations.sort(key=lambda item: (
                item["experience"], item["relation"], item["reason"],
            ))
            return {
                "id": resource.id,
                "kind": "tag",
                "title": resource.name,
                "fields": {
                    "name": resource.name,
                    "members": members,
                    "relations": relations,
                },
            }
        fields: dict = {
            "title": resource.title,
            "cue": resource.cue,
            "conclusion": resource.conclusion,
            "tagAsso": cls._associationProjection(resource),
        }
        if isinstance(resource, FactualExperience):
            kind = "fact"
            fields["environment"] = resource.environment
            fields["background"] = resource.background
            fields["process"] = resource.process
            fields["results"] = [
                {
                    "statement": statement,
                    "references": [dict(reference) for reference in references],
                }
                for statement, references in resource.results
            ]
        elif isinstance(resource, DerivedExperience):
            kind = "derived"
            fields["desc"] = resource.desc
        else:
            raise TypeError(f"Unknown experience type: {type(resource).__name__}")
        return {
            "id": resource.id,
            "kind": kind,
            "title": resource.title,
            "fields": fields,
        }

    @staticmethod
    def _diffFields(before: dict | None, after: dict | None, change: str) -> list[str]:
        beforeFields = before["fields"] if before is not None else {}
        afterFields = after["fields"] if after is not None else {}
        if change == "added":
            keys = set(afterFields)
            order = EXPERIENCE_FIELD_ORDER if "desc" in afterFields or "environment" in afterFields else TAG_FIELD_ORDER
        elif change == "deleted":
            keys = set(beforeFields)
            order = EXPERIENCE_FIELD_ORDER if "desc" in beforeFields or "environment" in beforeFields else TAG_FIELD_ORDER
        else:
            keys = {key for key in beforeFields.keys() | afterFields.keys()
                    if beforeFields.get(key) != afterFields.get(key)}
            order = EXPERIENCE_FIELD_ORDER if (
                "desc" in beforeFields or "environment" in beforeFields
                or "desc" in afterFields or "environment" in afterFields
            ) else TAG_FIELD_ORDER
        ordered = [key for key in order if key in keys]
        ordered.extend(sorted(keys - set(ordered)))
        return ordered

    def changeCounts(self, before: dict[str, str], after: dict[str, str]) -> dict[str, int]:
        key = (_contentKey(before), _contentKey(after))
        with self._lock:
            cached = self._change_count_cache.get(key)
            if cached is not None:
                return dict(cached)
        canonical = KnowledgeLibrary.compareContents(before, after)
        counts = {"added": 0, "updated": 0, "deleted": 0}
        for item in canonical:
            change = CHANGE_KINDS.get(item.get("change")) if isinstance(item, dict) else None
            if change is not None:
                counts[change] += 1
        with self._lock:
            if len(self._change_count_cache) >= 16:
                self._change_count_cache.pop(next(iter(self._change_count_cache)))
            self._change_count_cache[key] = dict(counts)
        return counts

    def changes(
        self, before: dict[str, str], after: dict[str, str],
        beforeGraph: KnowledgeGraph | None = None,
        afterGraph: KnowledgeGraph | None = None,
    ) -> list[dict]:
        if beforeGraph is None:
            beforeGraph, error = self.graphForContents(before)
            if error is not None:
                raise ValueError(error)
        if afterGraph is None:
            afterGraph, error = self.graphForContents(after)
            if error is not None:
                raise ValueError(error)
        canonical = KnowledgeLibrary.compareContents(before, after)
        result = []
        for item in canonical:
            if not isinstance(item, dict):
                continue
            resourceId = item.get("id")
            if not isinstance(resourceId, str):
                continue
            rawKind = item.get("kind")
            rawChange = item.get("change")
            change = CHANGE_KINDS.get(rawChange)
            if change is None:
                continue
            beforeResource = None
            afterResource = None
            try:
                resource = beforeGraph.getResource(resourceId)
                beforeResource = self.projectResource(beforeGraph, resource)
            except KeyError:
                beforeResource = None
            try:
                resource = afterGraph.getResource(resourceId)
                afterResource = self.projectResource(afterGraph, resource)
            except KeyError:
                afterResource = None
            if rawKind == "tag":
                kind = "tag"
            else:
                chosen = afterGraph if afterResource is not None else beforeGraph
                kind = "fact"
                try:
                    resource = chosen.getResource(resourceId)
                except KeyError:
                    resource = None
                if isinstance(resource, DerivedExperience):
                    kind = "derived"
            reference = afterResource or beforeResource
            title = reference["title"] if reference is not None else (
                item.get("name") if isinstance(item.get("name"), str) else resourceId
            )
            result.append({
                "id": resourceId,
                "kind": kind,
                "change": change,
                "title": title,
                "fields": self._diffFields(beforeResource, afterResource, change),
                "before": beforeResource,
                "after": afterResource,
            })
        return result

    @staticmethod
    def _diffText(before: dict[str, str], after: dict[str, str]) -> str:
        chunks = []
        for name in KNOWLEDGE_FILES:
            old = before.get(name, "")
            new = after.get(name, "")
            if old == new:
                continue
            chunks.extend(difflib.unified_diff(
                old.splitlines(keepends=True),
                new.splitlines(keepends=True),
                fromfile=f"a/{name}",
                tofile=f"b/{name}",
            ))
        return "".join(chunks)

    def commitDetail(self, binding: ConfigBinding, value: str) -> dict:
        library = self._library(binding)
        resolved = library.resolveCommit(value)
        metadata = self.git(binding.libraryPath)
        commit = metadata.commitMeta(resolved)
        parent = commit["parent"]
        before = _emptyContents() if parent is None else metadata.readKnowledgeAt(parent)
        after = metadata.readKnowledgeAt(resolved)
        beforeGraph, error = self.graphForContents(before)
        if error is not None:
            raise ValueError(error)
        afterGraph = library.readVersion(resolved)
        changes = self.changes(before, after, beforeGraph, afterGraph)
        return {
            "commit": commit,
            "changes": changes,
            "patch": self._diffText(before, after),
        }
