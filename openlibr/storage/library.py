"""Library enumeration, graph initialization, coordinated JSONL saving and Git."""

from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
from tempfile import NamedTemporaryFile

from ..core.derived import DerivedExperience
from ..core.factual import FactualExperience
from ..core.graph import KnowledgeGraph
from ..core.experience import Experience, JsonObject
from ..core.tag import Tag
from .derived import decodeDerived, encodeDerived
from .factual import decodeFactual, encodeFactual
from .tag import decodeTag, encodeTag


_RESERVED_TRAILER = "OpenLibr-Reserved-Resource-Ids:"


class LibraryGitError(OSError):
    """The library repository cannot be advanced safely."""


class LibraryBusyError(LibraryGitError):
    """Another workflow owns this library's writer lock."""


class LibraryManagementError(ValueError):
    """The requested library lifecycle operation is not allowed."""


class LibraryOperationError(OSError):
    """A library lifecycle operation failed while changing files."""


class KnowledgeLibrary:
    """Holds one graph backed by ``tag.jsonl``, ``fact.jsonl`` and ``deriv.jsonl``.

    Opening a library is read-only: it neither creates the directory nor a Git
    repository. ``save`` only rewrites the three JSONL files; committing is an
    explicit end-of-iteration operation. A lock beside the JSONL files
    serializes writers that use different configuration/state locations.
    """

    _lockName = ".openlibr.lock"
    _knowledgeNames = ("tag.jsonl", "fact.jsonl", "deriv.jsonl")
    _allowedTopLevel = {*_knowledgeNames, ".git", _lockName}
    _historyLimit = 100

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.tag_file = self.root / "tag.jsonl"
        self.fact_file = self.root / "fact.jsonl"
        self.deriv_file = self.root / "deriv.jsonl"
        self.graph = KnowledgeGraph()
        self.reload()

    @classmethod
    def load(cls, source) -> "KnowledgeLibrary":
        if hasattr(source, "getPath"):
            path = source.getPath("library")
            if path is None:
                raise ValueError("paths.library must be configured")
            return cls(path)
        return cls(source)

    def reload(self) -> None:
        previousReserved = (
            self.graph.reservedResourceIds()
            if getattr(self, "graph", None) is not None else set()
        )
        self.graph = self.parseContents(self.contents())
        self.graph.reserveResourceIds(previousReserved)
        self._reserveHistoricalIds(self.graph)

    @staticmethod
    def _composeMessage(message: str, reservedIds) -> str:
        if not reservedIds:
            return message
        payload = json.dumps(
            sorted(reservedIds), ensure_ascii=True, separators=(",", ":"),
        )
        return f"{message}\n\n{_RESERVED_TRAILER} {payload}"

    @staticmethod
    def _reservedIdsFromMessage(message: str, commit: str) -> set[str]:
        reserved: set[str] = set()
        for line in message.splitlines():
            if not line.startswith(_RESERVED_TRAILER):
                continue
            raw = line[len(_RESERVED_TRAILER):].strip()
            try:
                value = json.loads(raw)
            except ValueError as error:
                raise ValueError(
                    f"Invalid reserved resource id trailer at {commit[:8]}: {error}"
                ) from error
            if not isinstance(value, list) or any(
                not isinstance(item, str) or not item for item in value
            ):
                raise ValueError(
                    f"Invalid reserved resource id trailer at {commit[:8]}"
                )
            reserved.update(value)
        return reserved

    def _reserveHistoricalIds(self, graph: KnowledgeGraph) -> None:
        """Keep every committed resource id unavailable for reuse."""
        if not (self.root / ".git").exists():
            return
        commits = self._git(["rev-list", "--all"], check=False)
        if commits.returncode != 0:
            raise LibraryGitError("Unable to inspect historical resource ids")
        for commit in commits.stdout.split():
            contents = {
                name: self._committedFile(commit, name)
                for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl")
            }
            graph.reserveResourceIds(self.resourceIds(contents))
            message = self._git(["log", "-1", "--format=%B", commit]).stdout
            graph.reserveResourceIds(self._reservedIdsFromMessage(message, commit))

    def contents(self) -> dict[str, str]:
        """Return the persisted JSONL text exactly as it is on disk."""
        return {
            "tag.jsonl": self._text(self.tag_file),
            "fact.jsonl": self._text(self.fact_file),
            "deriv.jsonl": self._text(self.deriv_file),
        }

    @classmethod
    def parseContents(cls, contents: dict) -> KnowledgeGraph:
        """Build an independent graph from one three-file snapshot without I/O.

        The snapshot is validated and parsed with exactly the same strict rules
        as :meth:`reload` and historical reads. The current graph is never
        changed and no id is ever generated while loading.
        """
        return cls._parseSnapshot(contents, {
            name: name for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl")
        })

    @classmethod
    def resourceIds(cls, contents: dict) -> set[str]:
        """Return every tag and experience id using the strict graph parse."""
        graph = cls.parseContents(contents)
        ids = {tag.id for tag in graph.getAllTags()}
        ids.update(experience.id for experience in graph.getExperiences())
        return ids

    @classmethod
    def compareContents(
        cls, before: dict, after: dict, *, visible=None,
    ) -> list[dict]:
        """Return visible domain changes between two JSONL snapshots.

        Both snapshots use the same strict parse as :meth:`reload`, and the
        change definitions match :meth:`history`. This is a pure read: it does
        not touch the current graph, generate ids or perform any I/O.
        """
        if visible is not None and not callable(visible):
            raise TypeError("visible must be callable")
        return cls._changesBetween(
            cls.parseContents(before), cls.parseContents(after), None, visible,
        )

    def serialize(self) -> dict[str, str]:
        """Render the in-memory graph as the three canonical JSONL files."""
        tags, facts, derived = [], [], []
        for tag in self.graph.getAllTags():
            tags.append(encodeTag(tag))
        for experience in self.graph.getExperiences():
            if isinstance(experience, FactualExperience):
                facts.append(encodeFactual(experience))
            elif isinstance(experience, DerivedExperience):
                derived.append(encodeDerived(experience))
            else:  # pragma: no cover - graph only holds the two subclasses
                raise TypeError(f"Unknown experience type: {type(experience).__name__}")
        return {
            "tag.jsonl": self._render(tags),
            "fact.jsonl": self._render(facts),
            "deriv.jsonl": self._render(derived),
        }

    def install(self, contents: dict[str, str]) -> None:
        """Install all three JSONL files from a checkpoint snapshot."""
        tagText, factText, derivText = self._snapshotText(contents)
        self.root.mkdir(parents=True, exist_ok=True)
        self._writeText(self.tag_file, tagText)
        self._writeText(self.fact_file, factText)
        self._writeText(self.deriv_file, derivText)

    def save(self) -> None:
        """Low-level save: rewrite all three files without staging or committing Git."""
        self.install(self.serialize())

    @classmethod
    @contextmanager
    def lockRoot(cls, root: str | Path):
        """Serialize writers for one library root without loading its graph."""
        path = Path(root).expanduser().resolve()
        path.mkdir(parents=True, exist_ok=True)
        lockFile = path / cls._lockName
        flags = os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(lockFile, flags, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LibraryBusyError(
                    "Knowledge library is busy in another workflow"
                ) from None
            yield path
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    @contextmanager
    def lock(self):
        """Serialize writers for this library, even across different configs."""
        with self.lockRoot(self.root):
            yield self

    @classmethod
    def initialize(cls, root: str | Path) -> dict:
        """Create an empty three-file library when no library exists yet.

        Only an absent directory or one containing just the shared lock file is
        accepted. The empty library has no Git repository and no empty commit;
        an existing knowledge library is rejected rather than overwritten.
        """
        target = cls._managementRoot(root)
        with cls.lockRoot(target) as lockedRoot:
            cls._assertManageableRoot(lockedRoot)
            names = {path.name for path in lockedRoot.iterdir()}
            if names & set(cls._knowledgeNames) or ".git" in names:
                raise LibraryManagementError(
                    f"Knowledge library already exists at {lockedRoot}"
                )
            unexpected = names - {cls._lockName}
            if unexpected:
                raise LibraryManagementError(
                    "Refusing to initialize a nonempty directory "
                    f"{lockedRoot}; found {sorted(unexpected)}"
                )
            cls._createEmptyKnowledge(lockedRoot)
        return cls._managementResult(lockedRoot, "initialized")

    @classmethod
    def reset(cls, root: str | Path) -> dict:
        """Delete the old knowledge JSONL and Git history, then recreate empty.

        The library root and its ``.openlibr.lock`` inode are preserved so the
        CLI and management operations keep sharing one lock. No archive or
        historical id reservation is retained. Failures report the actual
        remaining state instead of claiming a rollback.
        """
        target = cls._managementRoot(root)
        with cls.lockRoot(target) as lockedRoot:
            cls._assertManageableRoot(lockedRoot)
            names = {path.name for path in lockedRoot.iterdir()}
            if ".git" in names:
                cls._assertSafeGitRepository(lockedRoot)
            cls._deleteKnowledge(lockedRoot)
            cls._createEmptyKnowledge(lockedRoot)
        return cls._managementResult(lockedRoot, "reset")

    @staticmethod
    def _managementResult(root: Path, status: str) -> dict:
        return {
            "path": str(root),
            "status": status,
            "counts": {"facts": 0, "derived": 0, "tags": 0},
            "git": False,
        }

    @classmethod
    def _managementRoot(cls, root: str | Path) -> Path:
        raw = Path(os.path.abspath(Path(root).expanduser()))
        cls._rejectSymlinkAncestors(raw)
        resolved = raw.resolve()
        if resolved == Path(resolved.anchor):
            raise LibraryManagementError("Refusing to manage the filesystem root")
        try:
            home = Path.home().resolve()
        except (OSError, RuntimeError):
            home = None
        if home is not None and (resolved == home or resolved in home.parents):
            raise LibraryManagementError(
                "Refusing to manage the user home directory or its ancestors"
            )
        if raw.exists() and not raw.is_dir():
            raise LibraryManagementError(f"Library path is not a directory: {resolved}")
        return resolved

    @staticmethod
    def _rejectSymlinkAncestors(path: Path) -> None:
        for candidate in (path, *path.parents):
            try:
                info = candidate.lstat()
            except FileNotFoundError:
                continue
            except OSError as error:
                raise LibraryOperationError(
                    f"Unable to inspect library path {candidate}: {error}"
                ) from error
            if stat.S_ISLNK(info.st_mode):
                raise LibraryManagementError(
                    f"Library path uses a symlink: {candidate}"
                )

    @classmethod
    def _assertManageableRoot(cls, root: Path) -> None:
        info = root.lstat()
        if stat.S_ISLNK(info.st_mode):
            raise LibraryManagementError(f"Library path is a symlink: {root}")
        if not stat.S_ISDIR(info.st_mode):
            raise LibraryManagementError(f"Library path is not a directory: {root}")
        names = {path.name for path in root.iterdir()}
        unexpected = names - cls._allowedTopLevel
        if unexpected:
            raise LibraryManagementError(
                "Library directory contains resources other than the three JSONL "
                f"files, .git and the lock: {sorted(unexpected)}"
            )
        for name in names:
            path = root / name
            info = path.lstat()
            if name in cls._knowledgeNames:
                if not stat.S_ISREG(info.st_mode):
                    label = "symlink" if stat.S_ISLNK(info.st_mode) else "non-regular file"
                    raise LibraryManagementError(
                        f"Knowledge file is a {label}, not a regular file: {path}"
                    )
            elif name == ".git":
                if not stat.S_ISDIR(info.st_mode):
                    raise LibraryManagementError(
                        "Library .git is not a directory; external gitdir or "
                        "worktree layouts are not supported"
                    )
            elif name == cls._lockName and not stat.S_ISREG(info.st_mode):
                raise LibraryManagementError(
                    f"Library lock is not a regular file: {path}"
                )

    @classmethod
    def _createEmptyKnowledge(cls, root: Path) -> None:
        try:
            for name in cls._knowledgeNames:
                cls._writeText(root / name, "")
        except OSError as error:
            present = sorted(path.name for path in root.iterdir())
            raise LibraryOperationError(
                f"Unable to initialize an empty knowledge library at {root}: "
                f"{error}; current entries: {present}"
            ) from error

    @classmethod
    def _deleteKnowledge(cls, root: Path) -> None:
        gitPath = root / ".git"
        if gitPath.exists():
            try:
                shutil.rmtree(gitPath)
            except OSError as error:
                present = sorted(path.name for path in root.iterdir())
                raise LibraryOperationError(
                    f"Unable to delete library Git history {gitPath}: {error}; "
                    f"current entries: {present}"
                ) from error
        for name in cls._knowledgeNames:
            path = root / name
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError as error:
                present = sorted(entry.name for entry in root.iterdir())
                raise LibraryOperationError(
                    f"Unable to delete knowledge file {path}: {error}; "
                    f"current entries: {present}"
                ) from error

    @classmethod
    def _assertSafeGitRepository(cls, root: Path) -> None:
        def output(*args: str) -> str:
            result = cls._gitAt(root, list(args), check=False, text=True)
            if result.returncode != 0:
                detail = (result.stderr or result.stdout).strip().splitlines()
                raise LibraryOperationError(
                    "Unable to inspect the library Git repository: "
                    + (detail[-1] if detail else "unknown error")
                )
            return result.stdout

        def resolveGitPath(value: str) -> Path:
            path = Path(value.strip()).expanduser()
            if not path.is_absolute():
                path = root / path
            return path.resolve()

        top = resolveGitPath(output("rev-parse", "--show-toplevel"))
        if top != root:
            raise LibraryManagementError(
                "Library path is not the root of its own Git repository"
            )
        expectedGitDir = (root / ".git").resolve()
        gitDir = resolveGitPath(output("rev-parse", "--absolute-git-dir"))
        if gitDir != expectedGitDir:
            raise LibraryManagementError(
                "Library uses an external Git directory or worktree"
            )
        commonDir = resolveGitPath(output("rev-parse", "--git-common-dir"))
        if commonDir != expectedGitDir:
            raise LibraryManagementError(
                "Library Git common directory is outside its own .git"
            )
        try:
            registered = {path.name for path in (expectedGitDir / "worktrees").iterdir()}
        except FileNotFoundError:
            registered = set()
        except OSError as error:
            raise LibraryOperationError(
                f"Unable to inspect library Git worktree registrations: {error}"
            ) from error
        if registered:
            raise LibraryManagementError(
                "Library Git repository has linked worktrees outside the library"
            )
        worktrees = {
            resolveGitPath(line[len("worktree "):])
            for line in output("worktree", "list", "--porcelain").splitlines()
            if line.startswith("worktree ")
        }
        if worktrees - {root}:
            raise LibraryManagementError(
                "Library Git repository has linked worktrees outside the library"
            )
        tracked: set[str] = set()
        head = cls._gitAt(root, ["rev-parse", "--verify", "HEAD"], check=False, text=True)
        if head.returncode == 0:
            tracked.update(output("ls-tree", "-r", "--name-only", "HEAD").splitlines())
        tracked.update(output("ls-files").splitlines())
        names = {line for line in tracked if line}
        if names - set(cls._knowledgeNames):
            raise LibraryManagementError(
                "Library repository tracks files other than tag.jsonl, "
                "fact.jsonl and deriv.jsonl"
            )

    # ------------------------------------------------------------------- Git
    def version(self) -> str | None:
        """Return HEAD for the library's own repository, or None if unborn."""
        if not (self.root / ".git").exists():
            return None
        result = self._git(["rev-parse", "--verify", "HEAD"], check=False)
        if result.returncode != 0:
            return None
        value = result.stdout.strip()
        return value or None

    def assertIterationStart(self) -> None:
        """Reject dirty knowledge that has no checkpoint authorising an update."""
        if not (self.root / ".git").exists():
            return
        self._assertOwnRepository()
        self._assertOnlyKnowledgeTracked()
        result = self._git([
            "status", "--porcelain", "--", "tag.jsonl", "fact.jsonl", "deriv.jsonl",
        ])
        if result.returncode != 0:
            raise LibraryGitError("Unable to inspect the library repository")
        if result.stdout.strip():
            raise LibraryGitError(
                "Knowledge files have uncommitted changes without a recovery checkpoint"
            )
        self._assertNoForeignStagedChanges()

    def finalizeIteration(self, finalize: dict) -> dict:
        """Commit the final snapshot once, or verify that this already happened.

        ``finalize`` stores ``snapshot`` (the desired three files), ``baseVersion``
        and a stable ``message``. A retry after a crash before checkpoint
        cleanup must return the existing commit rather than create another one.
        """
        snapshot, base, baseKnowledge, message = self._finalizationInputs(finalize)
        head = self.version()
        if base is not None and head is None:
            raise LibraryGitError(
                "Library Git HEAD disappeared outside the checkpoint; refusing to commit"
            )
        if head is not None:
            self._assertOwnRepository()
            self._assertOnlyKnowledgeTracked()
        if head is not None and head != base:
            existing = self._findCommittedIteration(head, base, message, snapshot)
            if existing is not None:
                return existing
            raise LibraryGitError(
                "Library HEAD moved outside the checkpoint; refusing to commit"
            )
        current = self.contents()
        if current != snapshot:
            raise LibraryGitError(
                "Knowledge files changed outside the checkpoint; refusing to commit"
            )
        self._assertNoForeignStagedChanges()
        if not self._hasChanges(base, snapshot, baseKnowledge):
            return {"commit": None, "parent": head, "tree": self._headTree() if head else None,
                    "files": ["tag.jsonl", "fact.jsonl", "deriv.jsonl"]}
        self._ensureRepository()
        self._assertOwnRepository()
        self._assertOnlyKnowledgeTracked()
        self._git(["add", "--", "tag.jsonl", "fact.jsonl", "deriv.jsonl"])
        staged = self._git(["diff", "--cached", "--name-only"])
        names = {line for line in staged.stdout.splitlines() if line}
        if not names <= {"tag.jsonl", "fact.jsonl", "deriv.jsonl"}:
            raise LibraryGitError("Refusing to commit files staged by another writer")
        blobIds = {name: self._blobId(name, value) for name, value in snapshot.items()}
        for name, expected in blobIds.items():
            stagedId = self._git([
                "rev-parse", "--verify", f":{name}",
            ], check=False)
            if stagedId.returncode != 0 or stagedId.stdout.strip() != expected:
                raise LibraryGitError(
                    "Git attribute/filter rules cannot reproduce the checkpoint snapshot; "
                    "refusing to commit an unverifiable version"
                )
        result = self._git([
            "commit", "-m", message, "--", "tag.jsonl", "fact.jsonl", "deriv.jsonl",
        ], check=False)
        if result.returncode != 0:
            raise LibraryGitError(
                "Git commit failed: " + " ".join(result.stderr.strip().splitlines()[-1:])
            )
        sha = self.version()
        if sha is None:
            raise LibraryGitError("Git reported success but HEAD is unreadable")
        marker = self._matchingCommit(sha, base, message, snapshot, blobIds)
        if marker is None:
            raise LibraryGitError("Git commit could not be verified against the checkpoint")
        status = self._git([
            "status", "--porcelain", "--", "tag.jsonl", "fact.jsonl", "deriv.jsonl",
        ])
        if status.stdout.strip():
            raise LibraryGitError("Git commit left knowledge files uncommitted")
        if self.contents() != snapshot:
            raise LibraryGitError("Git commit changed knowledge files outside the checkpoint")
        self._assertOnlyKnowledgeTracked()
        return marker

    def _finalizationInputs(self, finalize: dict) -> tuple:
        if not isinstance(finalize, dict):
            raise LibraryGitError("Invalid finalization checkpoint")
        snapshot = finalize.get("snapshot")
        base = finalize.get("baseVersion")
        baseKnowledge = finalize.get("baseKnowledge")
        message = finalize.get("message")
        if not isinstance(snapshot, dict) or set(snapshot) != {
            "tag.jsonl", "fact.jsonl", "deriv.jsonl",
        }:
            raise LibraryGitError("Finalization checkpoint has no knowledge snapshot")
        if any(not isinstance(value, str) for value in snapshot.values()):
            raise LibraryGitError("Finalization snapshot must contain text")
        if base is not None and not isinstance(base, str):
            raise LibraryGitError("Finalization base version must be text or null")
        if baseKnowledge is not None and (
            not isinstance(baseKnowledge, dict)
            or set(baseKnowledge) != {"tag.jsonl", "fact.jsonl", "deriv.jsonl"}
            or any(not isinstance(value, str) for value in baseKnowledge.values())
        ):
            raise LibraryGitError("Finalization base knowledge snapshot is invalid")
        if not isinstance(message, str) or not message:
            raise LibraryGitError("Finalization message must be nonempty text")
        hasReservedMetadata = "reservedResourceIds" in finalize
        reserved = finalize.get("reservedResourceIds", [])
        if not isinstance(reserved, list) or any(
            not isinstance(item, str) or not item for item in reserved
        ):
            raise LibraryGitError("Finalization reserved ids must be a string array")
        if len(reserved) != len(set(reserved)):
            raise LibraryGitError("Finalization reserved ids must be unique")
        reservedIds = (
            set(reserved)
            if hasReservedMetadata
            else self.graph.reservedResourceIds()
        )
        return snapshot, base, baseKnowledge, self._composeMessage(message, reservedIds)

    def verifyCommittedIteration(self, finalize: dict, marker: dict) -> bool:
        """Read-only verification of an already recorded Git outcome."""
        snapshot, base, baseKnowledge, message = self._finalizationInputs(finalize)
        head = self.version()
        if self.contents() != snapshot:
            return False
        if head is not None:
            self._assertOwnRepository()
            self._assertOnlyKnowledgeTracked()
        expected = {key: value for key, value in marker.items() if key != "committed"}
        if marker.get("committed") is not True:
            return False
        if marker.get("commit") is None:
            if head != base or baseKnowledge is None:
                return False
            if base is None:
                unchanged = snapshot == baseKnowledge
            else:
                unchanged = all(
                    (result := self._git(["rev-parse", "--verify", f"{base}:{name}"], check=False)).returncode == 0
                    and result.stdout.strip() == self._blobId(name, value)
                    for name, value in snapshot.items()
                )
            actual = {"commit": None, "parent": base, "tree": self._headTree() if head else None,
                      "files": ["tag.jsonl", "fact.jsonl", "deriv.jsonl"]}
            return unchanged and expected == actual
        if head is None or head == base:
            return False
        actual = self._findCommittedIteration(head, base, message, snapshot)
        return actual is not None and expected == actual

    def _findCommittedIteration(
        self, head: str, base: str | None, message: str, snapshot: dict,
    ) -> dict | None:
        """Find this checkpoint's commit in bounded history after later work."""
        history = self._git([
            "rev-list", f"--max-count={self._historyLimit}", head,
        ]).stdout.split()
        for commit in history:
            marker = self._matchingCommit(commit, base, message, snapshot)
            if marker is not None:
                return marker
        return None

    def _matchingCommit(
        self, commit: str, base: str | None, message: str, snapshot: dict,
        blobIds: dict[str, str] | None = None,
    ) -> dict | None:
        parents = self._git(["rev-list", "--parents", "-n", "1", commit]).stdout.split()
        if not parents or parents[0] != commit:
            return None
        if base is None:
            if len(parents) != 1:
                return None
        elif len(parents) != 2 or parents[1] != base:
            return None
        actualMessage = self._git(["log", "-1", "--format=%B", commit], check=False)
        if actualMessage.returncode != 0 or actualMessage.stdout.rstrip("\n") != message:
            return None
        files = self._git(["ls-tree", "-r", "--name-only", commit], check=False)
        if (files.returncode != 0
                or set(files.stdout.splitlines()) != set(self._knowledgeNames)):
            return None
        if blobIds is None:
            blobIds = {name: self._blobId(name, value) for name, value in snapshot.items()}
        for name, expected in blobIds.items():
            result = self._git(["rev-parse", "--verify", f"{commit}:{name}"], check=False)
            if result.returncode != 0 or result.stdout.strip() != expected:
                return None
        tree = self._git(["rev-parse", f"{commit}^{{tree}}"]).stdout.strip()
        return {"commit": commit, "parent": base, "tree": tree,
                "files": ["tag.jsonl", "fact.jsonl", "deriv.jsonl"]}

    def _blobId(self, name: str, value: str) -> str:
        """Let Git's own clean/filter rules compute the committed blob id."""
        result = self._gitAt(
            self.root, ["hash-object", f"--path={name}", "--stdin"],
            check=True, text=False, input=value.encode("utf-8"),
        )
        return result.stdout.decode("utf-8").strip()

    def _hasChanges(
        self, base: str | None, snapshot: dict, baseKnowledge: dict | None,
    ) -> bool:
        if base is None:
            if baseKnowledge is not None:
                return snapshot != baseKnowledge
            return any(snapshot.values())
        tracked = self._git(["ls-tree", "-r", "--name-only", base], check=False)
        if tracked.returncode != 0:
            raise LibraryGitError("Unable to inspect knowledge files at the base version")
        trackedNames = set(tracked.stdout.splitlines())
        knowledgeNames = {"tag.jsonl", "fact.jsonl", "deriv.jsonl"}
        if not knowledgeNames <= trackedNames:
            return True
        result = self._git(["diff", "--quiet", base, "--", *sorted(knowledgeNames)],
                           check=False)
        if result.returncode not in (0, 1):
            raise LibraryGitError("Unable to compare knowledge files with HEAD")
        return result.returncode == 1

    def _headTree(self) -> str | None:
        result = self._git(["rev-parse", "HEAD^{tree}"], check=False)
        return result.stdout.strip() if result.returncode == 0 else None

    def _ensureRepository(self) -> None:
        if not (self.root / ".git").exists():
            self.root.mkdir(parents=True, exist_ok=True)
            result = self._git(["init", "--quiet"], check=False)
            if result.returncode != 0:
                raise LibraryGitError("Unable to initialize the library Git repository")
        self._assertOwnRepository()
        self._excludeLockFile()

    def _assertOwnRepository(self) -> None:
        result = self._git(["rev-parse", "--show-toplevel"], check=False)
        if result.returncode != 0:
            raise LibraryGitError("Unable to verify the library Git repository")
        top = Path(result.stdout.strip()).expanduser().resolve()
        if top != self.root:
            raise LibraryGitError(
                "Library path is not the root of its own Git repository"
            )

    def _assertOnlyKnowledgeTracked(self) -> None:
        head = self.version()
        if head is None:
            return
        result = self._git(["ls-tree", "-r", "--name-only", head], check=False)
        if result.returncode != 0:
            raise LibraryGitError("Unable to inspect tracked files in the library repository")
        names = {line for line in result.stdout.splitlines() if line}
        if names - {"tag.jsonl", "fact.jsonl", "deriv.jsonl"}:
            raise LibraryGitError(
                "Library repository tracks files other than tag.jsonl, "
                "fact.jsonl and deriv.jsonl"
            )

    def _excludeLockFile(self) -> None:
        # The lock is repository-local coordination, not knowledge. Keep it
        # out of ``git status`` without creating a tracked third file.
        path = self.root / ".git" / "info" / "exclude"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
            if self._lockName in lines:
                return
            lines.append(self._lockName)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError as error:
            raise LibraryGitError("Unable to update the library Git exclude file") from error

    def _assertNoForeignStagedChanges(self) -> None:
        if not (self.root / ".git").exists():
            return
        result = self._git(["diff", "--cached", "--name-only"], check=False)
        if result.returncode != 0:
            raise LibraryGitError("Unable to inspect the library Git index")
        names = {line for line in result.stdout.splitlines() if line}
        if names - {"tag.jsonl", "fact.jsonl", "deriv.jsonl"}:
            raise LibraryGitError(
                "Refusing to touch an index with files staged by another writer"
            )

    def _git(self, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
        return self._gitAt(self.root, args, check=check, text=True)

    @classmethod
    def _gitAt(
        cls, root: Path, args: list[str], *, check: bool, text: bool,
        input: bytes | str | None = None,
    ) -> subprocess.CompletedProcess:
        environment = {
            key: value for key, value in os.environ.items()
            if key not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY"}
        }
        environment["GIT_TERMINAL_PROMPT"] = "0"
        command = [
            "git", "-C", str(root),
            "-c", "user.name=OpenLibr",
            "-c", "user.email=openlibr@localhost",
            *args,
        ]
        options = {
            "capture_output": True,
            "text": text,
            "env": environment,
            "input": input,
        }
        if text:
            # Git emits UTF-8 for the JSONL content we read. Decode explicitly
            # instead of inheriting a locale such as LC_ALL=C.
            options["encoding"] = "utf-8"
        try:
            result = subprocess.run(command, **options)
        except OSError as error:
            raise LibraryGitError("Git is not available") from error
        if check and result.returncode != 0:
            stderr = result.stderr
            stdout = result.stdout
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", "replace")
                stdout = stdout.decode("utf-8", "replace")
            detail = stderr.strip() or stdout.strip() or "unknown error"
            raise LibraryGitError(f"Git command failed: {detail.splitlines()[-1]}")
        return result

    # --------------------------------------------------------------- reading
    def resolveCommit(self, value: str) -> str:
        """Resolve a display-safe hex hash to a full commit id.

        The input is an unambiguous abbreviated or full object id, never a
        revision expression. A leading ``#``, whitespace or any non-hex text is
        rejected before Git sees it; ``--end-of-options`` keeps the argument
        from being reinterpreted as an option or revspec.
        """
        if not isinstance(value, str):
            raise TypeError("Commit hash must be text")
        if not value or "#" in value or not re.fullmatch(r"[0-9a-fA-F]{4,64}", value):
            raise ValueError(f"Invalid commit hash: {value!r}")
        if not (self.root / ".git").exists():
            raise ValueError("Library is not a Git repository")
        self._assertOwnRepository()
        value = value.lower()
        candidates = self._git(
            ["rev-parse", f"--disambiguate={value}"], check=False,
        )
        if candidates.returncode != 0:
            detail = candidates.stderr.strip().splitlines()
            message = detail[-1] if detail else "Git command failed"
            raise LibraryGitError(f"Unable to resolve commit {value}: {message}")
        matches = candidates.stdout.split()
        if len(matches) > 1:
            raise ValueError(f"Abbreviated commit hash {value} is ambiguous")
        if not matches:
            raise ValueError(f"Commit does not exist: {value}")
        commit = matches[0]
        kind = self._git(["cat-file", "-t", commit], check=False)
        if kind.returncode != 0:
            detail = kind.stderr.strip().splitlines()
            message = detail[-1] if detail else "Git command failed"
            raise LibraryGitError(f"Unable to inspect commit {value}: {message}")
        name = kind.stdout.strip()
        if name != "commit":
            raise ValueError(f"Object {value} is a {name or 'unknown'}, not a commit")
        return commit

    def readVersion(self, commit: str) -> KnowledgeGraph:
        """Build a read-only graph from one commit without touching the checkout."""
        return self._graphAt(self.resolveCommit(commit))

    def history(
        self,
        target: Tag | Experience | None = None,
        limit: int = 1,
        startCommit: str | None = None,
        *,
        visible=None,
    ) -> list[dict]:
        """Return at most ``limit`` first-parent commits relevant to ``target``.

        A commit contributes one record carrying all visible changes. Commits
        whose visible content is unchanged do not consume the limit. Missing or
        unborn repositories simply have no ordinary history; an explicit start
        commit still has to resolve.
        """
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("History limit must be a positive integer")
        if limit < 1:
            raise ValueError("History limit must be a positive integer")
        if target is not None and not isinstance(target, (Tag, Experience)):
            raise TypeError("History target must be a Tag, an Experience or None")
        if visible is not None and not callable(visible):
            raise TypeError("visible must be callable")
        if startCommit is not None:
            start = self.resolveCommit(startCommit)
        else:
            if not (self.root / ".git").exists():
                return []
            self._assertOwnRepository()
            start = self.version()
            if start is None:
                return []
        if isinstance(target, Experience) and visible is not None and not visible(target):
            return []
        commits = self._git(["rev-list", "--first-parent", start]).stdout.split()
        if not commits:
            return []
        records: list[dict] = []
        current = self._graphAt(commits[0])
        for index, commit in enumerate(commits):
            parent = commits[index + 1] if index + 1 < len(commits) else None
            previous = self._graphAt(parent) if parent is not None else KnowledgeGraph()
            changes = self._changesBetween(previous, current, target, visible)
            if changes:
                records.append({
                    "commit": commit[:8],
                    "parent": parent[:8] if parent is not None else None,
                    "changes": changes,
                })
                if len(records) >= limit:
                    break
            current = previous
        return records

    def _graphAt(self, commit: str) -> KnowledgeGraph:
        label = commit[:8]
        contents = {
            name: self._committedFile(commit, name)
            for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl")
        }
        return self._parseSnapshot(contents, {
            name: f"{label}:{name}"
            for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl")
        })

    def _committedFile(self, commit: str, name: str) -> str:
        entry = self._git(["ls-tree", "-z", commit, "--", name], check=False)
        if entry.returncode != 0:
            detail = entry.stderr.strip()
            raise LibraryGitError(
                f"Unable to read {name} at {commit[:8]}: "
                f"{detail.splitlines()[-1] if detail else 'unknown error'}"
            )
        if not entry.stdout:
            return ""
        metadata = entry.stdout.split("\t", 1)[0].split()
        if len(metadata) != 3:
            raise LibraryGitError(
                f"Unexpected Git tree entry for {name} at {commit[:8]}"
            )
        mode, kind, objectId = metadata
        if kind != "blob" or mode not in {"100644", "100755"}:
            label = {
                "040000": "tree", "120000": "symlink", "160000": "submodule",
            }.get(mode, kind)
            raise ValueError(
                f"{name} is a {label} (mode {mode}), "
                f"not a regular file at {commit[:8]}"
            )
        return self._git(["cat-file", "blob", objectId]).stdout

    @classmethod
    def _changesBetween(
        cls, before: KnowledgeGraph, after: KnowledgeGraph,
        target: Tag | Experience | None, visible,
    ) -> list[dict]:
        beforeExperiences, beforeTags = cls._visibleSnapshot(before, visible)
        afterExperiences, afterTags = cls._visibleSnapshot(after, visible)
        changes: list[dict] = []
        if isinstance(target, Tag):
            kind = cls._tagChange(target.id, beforeTags, afterTags)
            if kind is not None:
                name = cls._tagName(target.id, beforeTags, afterTags)
                changes.append({
                    "kind": "tag", "id": target.id, "name": name, "change": kind,
                })
            return changes
        if isinstance(target, Experience):
            kind = cls._experienceChange(target.id, beforeExperiences, afterExperiences)
            if kind is not None:
                changes.append({
                    "kind": "experience", "id": target.id, "change": kind,
                })
            return changes
        for expId in sorted(set(beforeExperiences) | set(afterExperiences)):
            kind = cls._experienceChange(expId, beforeExperiences, afterExperiences)
            if kind is not None:
                changes.append({"kind": "experience", "id": expId, "change": kind})
        for tagId in sorted(set(beforeTags) | set(afterTags)):
            kind = cls._tagChange(tagId, beforeTags, afterTags)
            if kind is not None:
                changes.append({
                    "kind": "tag", "id": tagId,
                    "name": cls._tagName(tagId, beforeTags, afterTags),
                    "change": kind,
                })
        return changes

    @staticmethod
    def _experienceChange(
        expId: str, before: dict[str, str], after: dict[str, str],
    ) -> str | None:
        old = before.get(expId)
        new = after.get(expId)
        if old is None and new is None:
            return None
        if old is None:
            return "created"
        if new is None:
            return "deleted"
        return None if old == new else "updated"

    @staticmethod
    def _tagChange(
        tagId: str,
        before: dict[str, tuple[str, frozenset, bool]],
        after: dict[str, tuple[str, frozenset, bool]],
    ) -> str | None:
        old = before.get(tagId)
        new = after.get(tagId)
        if old is None and new is None:
            return None
        if old is None:
            return "created" if new is not None and new[2] else None
        if new is None:
            return "deleted" if old[2] else None
        if not old[2] and not new[2]:
            return None
        return None if old == new else "updated"

    @staticmethod
    def _tagName(
        tagId: str,
        before: dict[str, tuple[str, frozenset, bool]],
        after: dict[str, tuple[str, frozenset, bool]],
    ) -> str:
        value = after.get(tagId) or before.get(tagId)
        return value[0] if value is not None else tagId

    @classmethod
    def _visibleSnapshot(cls, graph: KnowledgeGraph, visible):
        experiences: dict[str, str] = {}
        tags: dict[str, tuple[str, int, set[tuple[str, str, str]]]] = {
            tag.id: (tag.name, 0, set()) for tag in graph.getAllTags()
        }
        for experience in graph.getExperiences():
            shown = visible is None or visible(experience)
            if shown:
                experiences[experience.id] = cls._experienceFingerprint(experience)
            for association in experience.tagAssociations:
                name, count, members = tags.setdefault(
                    association.tag.id, (association.tag.name, 0, set())
                )
                tags[association.tag.id] = (name, count + 1, members)
                if shown:
                    members.add((
                        experience.id,
                        association.relation.value,
                        association.reason,
                    ))
        return experiences, {
            tagId: (name, frozenset(members), count == 0 or bool(members))
            for tagId, (name, count, members) in tags.items()
        }

    @staticmethod
    def _experienceFingerprint(experience: Experience) -> str:
        if isinstance(experience, FactualExperience):
            body = encodeFactual(experience)[experience.id]
        elif isinstance(experience, DerivedExperience):
            body = encodeDerived(experience)[experience.id]
        else:  # pragma: no cover - graph only holds the two subclasses
            raise TypeError(f"Unknown experience type: {type(experience).__name__}")
        normalized = dict(body)
        normalized["tagAsso"] = sorted(
            body["tagAsso"],
            key=lambda item: (item["tag"], item["relation"], item["reason"]),
        )
        return json.dumps(
            normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )

    @staticmethod
    def _text(path: Path) -> str:
        try:
            info = path.lstat()
        except FileNotFoundError:
            return ""
        if not stat.S_ISREG(info.st_mode):
            if stat.S_ISLNK(info.st_mode):
                label = "symlink"
            elif stat.S_ISFIFO(info.st_mode):
                label = "FIFO"
            elif stat.S_ISSOCK(info.st_mode):
                label = "socket"
            elif stat.S_ISDIR(info.st_mode):
                label = "directory"
            else:
                label = "non-regular file"
            raise LibraryGitError(
                f"Knowledge path is a {label}, not a regular file: {path}"
            )
        try:
            with path.open("r", encoding="utf-8", newline="") as stream:
                return stream.read()
        except FileNotFoundError:
            return ""

    @classmethod
    def _parseSnapshot(cls, contents, labels: dict[str, str]) -> KnowledgeGraph:
        tagText, factText, derivText = cls._snapshotText(contents)
        return cls._buildGraph(
            tagText, factText, derivText,
            labels["tag.jsonl"], labels["fact.jsonl"], labels["deriv.jsonl"],
        )

    @staticmethod
    def _snapshotText(contents) -> tuple[str, str, str]:
        if (
            not isinstance(contents, dict)
            or set(contents) != {"tag.jsonl", "fact.jsonl", "deriv.jsonl"}
        ):
            raise ValueError(
                "A knowledge snapshot must contain exactly the three JSONL files"
            )
        for value in contents.values():
            if not isinstance(value, str):
                raise ValueError("Knowledge snapshot values must be text")
        return (
            contents["tag.jsonl"], contents["fact.jsonl"], contents["deriv.jsonl"],
        )

    @classmethod
    def _buildGraph(
        cls, tagText: str, factText: str, derivText: str,
        tagLabel, factLabel, derivLabel,
    ) -> KnowledgeGraph:
        graph = KnowledgeGraph()
        tagIds: set[str] = set()
        for record in cls._records(tagText, tagLabel):
            cls._addTag(graph, record, tagIds)
        seen: set[str] = set()
        for record in cls._records(factText, factLabel):
            cls._addFactual(graph, record, seen, tagIds)
        for record in cls._records(derivText, derivLabel):
            cls._addDerived(graph, record, seen, tagIds)
        return graph

    @staticmethod
    def _read(path: Path) -> list[tuple[str, object]]:
        return KnowledgeLibrary._records(KnowledgeLibrary._text(path), path)

    @staticmethod
    def _records(text: str, label) -> list[tuple[str, object]]:
        records = []
        for number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line, parse_constant=_invalid)
            except ValueError as error:
                raise ValueError(f"Invalid JSON in {label}:{number}: {error}") from error
            if not isinstance(value, dict) or len(value) != 1:
                raise ValueError(f"Each {label} line must contain exactly one record")
            records.append(next(iter(value.items())))
        return records

    @staticmethod
    def _addTag(graph: KnowledgeGraph, record, seen: set[str]) -> None:
        id, body = record
        if not isinstance(id, str) or not id:
            raise ValueError("Tag record ids must be nonempty strings")
        if id in seen:
            raise ValueError(f"Duplicate resource id: {id}")
        tag = decodeTag(id, body)
        graph.registerTag(tag)
        seen.add(id)

    @staticmethod
    def _tagResolver(graph: KnowledgeGraph, expId: str):
        def resolve(tagId: str):
            try:
                return graph.getTag(tagId)
            except KeyError:
                raise ValueError(
                    f"{expId}.tagAsso references unknown tag id: {tagId}"
                ) from None

        return resolve

    @staticmethod
    def _addFactual(
        graph: KnowledgeGraph, record, seen: set[str], tagIds: set[str],
    ) -> None:
        id, body = record
        if not isinstance(id, str) or not id:
            raise ValueError("Factual record ids must be nonempty strings")
        if id in seen:
            raise ValueError(f"Duplicate experience id: {id}")
        if id in tagIds:
            raise ValueError(f"Duplicate resource id: {id}")
        experience = decodeFactual(id, body, KnowledgeLibrary._tagResolver(graph, id))
        graph.registerExperience(experience)
        seen.add(id)

    @staticmethod
    def _addDerived(
        graph: KnowledgeGraph, record, seen: set[str], tagIds: set[str],
    ) -> None:
        id, body = record
        if not isinstance(id, str) or not id:
            raise ValueError("Derived record ids must be nonempty strings")
        if id in seen:
            raise ValueError(f"Duplicate experience id: {id}")
        if id in tagIds:
            raise ValueError(f"Duplicate resource id: {id}")
        experience = decodeDerived(id, body, KnowledgeLibrary._tagResolver(graph, id))
        graph.registerExperience(experience)
        seen.add(id)

    @staticmethod
    def _render(records: list[dict[str, JsonObject]]) -> str:
        lines = [
            json.dumps(record, ensure_ascii=False, allow_nan=False)
            for record in records
        ]
        return "".join(line + "\n" for line in lines)

    @staticmethod
    def _writeText(path: Path, text: str) -> None:
        temporary = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent, newline="",
                prefix=f".{path.name}.", delete=False,
            ) as stream:
                temporary = Path(stream.name)
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def _invalid(value: str):
    raise ValueError(f"Non-JSON numeric constant: {value}")
