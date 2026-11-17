"""Library lifecycle: empty initialization, destructive reset and safe refusals."""

import fcntl
import os
from pathlib import Path
import subprocess

import pytest

from openlibr.storage.library import (
    KnowledgeLibrary,
    LibraryBusyError,
    LibraryManagementError,
    LibraryOperationError,
)


pytestmark = pytest.mark.integration


def addFact(library, expId):
    library.graph.createExperienceBuilder().createFactual(expId, {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": f"Title {expId}", "cue": "C", "conclusion": "X"})


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
    )


def emptyResult(root, status):
    return {
        "path": str(root), "status": status,
        "counts": {"facts": 0, "derived": 0, "tags": 0}, "git": False,
    }


def test_initialize_creates_only_three_empty_jsonl_files(tmp_path):
    root = tmp_path / "library"
    assert KnowledgeLibrary.initialize(root) == emptyResult(root, "initialized")
    assert {path.name for path in root.iterdir()} == {
        ".openlibr.lock", "tag.jsonl", "fact.jsonl", "deriv.jsonl",
    }
    assert all((root / name).read_bytes() == b"" for name in
               ("tag.jsonl", "fact.jsonl", "deriv.jsonl"))
    assert not (root / ".git").exists()
    library = KnowledgeLibrary(root)
    assert library.graph.getExperiences() == []
    assert library.graph.getAllTags() == []


def test_initialize_accepts_an_empty_directory_with_only_the_lock(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    (root / ".openlibr.lock").write_bytes(b"")
    assert KnowledgeLibrary.initialize(root)["status"] == "initialized"
    assert (root / "tag.jsonl").exists()


def test_initialize_rejects_existing_or_nonempty_directories(tmp_path):
    root = tmp_path / "library"
    KnowledgeLibrary.initialize(root)
    with pytest.raises(LibraryManagementError, match="already exists"):
        KnowledgeLibrary.initialize(root)

    other = tmp_path / "other"
    other.mkdir()
    (other / "notes.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(LibraryManagementError, match="resources other"):
        KnowledgeLibrary.initialize(other)
    assert (other / "notes.txt").read_text(encoding="utf-8") == "keep"
    assert not (other / "tag.jsonl").exists()


def test_reset_deletes_knowledge_and_git_but_keeps_the_lock_inode(tmp_path):
    root = tmp_path / "library"
    KnowledgeLibrary.initialize(root)
    library = KnowledgeLibrary(root)
    addFact(library, "f")
    library.save()
    marker = library.finalizeIteration({
        "baseVersion": library.version(),
        "snapshot": library.serialize(),
        "message": "openlibr add: one",
    })
    assert marker["commit"] and (root / ".git").exists()
    lock = root / ".openlibr.lock"
    inode = lock.stat().st_ino

    result = KnowledgeLibrary.reset(root)
    assert result == emptyResult(root, "reset")
    assert root.is_dir()
    assert lock.stat().st_ino == inode
    assert not (root / ".git").exists()
    assert {path.name for path in root.iterdir()} == {
        ".openlibr.lock", "tag.jsonl", "fact.jsonl", "deriv.jsonl",
    }
    assert all((root / name).read_bytes() == b"" for name in
               ("tag.jsonl", "fact.jsonl", "deriv.jsonl"))
    assert git(root, "rev-parse", "--verify", "HEAD").returncode != 0


def test_reset_does_not_parse_damaged_jsonl(tmp_path):
    root = tmp_path / "library"
    KnowledgeLibrary.initialize(root)
    library = KnowledgeLibrary(root)
    addFact(library, "f")
    library.save()
    library.finalizeIteration({
        "baseVersion": library.version(),
        "snapshot": library.serialize(), "message": "commit",
    })
    (root / "fact.jsonl").write_text("not JSON\n", encoding="utf-8")
    with pytest.raises(ValueError):
        KnowledgeLibrary(root)
    assert KnowledgeLibrary.reset(root)["status"] == "reset"
    assert not (root / ".git").exists()
    assert (root / "fact.jsonl").read_bytes() == b""


def test_reset_refuses_foreign_top_level_resources_without_deleting(tmp_path):
    root = tmp_path / "library"
    KnowledgeLibrary.initialize(root)
    (root / "fact.jsonl").write_text('{"f": {}}\n', encoding="utf-8")
    (root / "user-notes.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(LibraryManagementError, match="user-notes.txt"):
        KnowledgeLibrary.reset(root)
    assert (root / "user-notes.txt").read_text(encoding="utf-8") == "keep"
    assert (root / "fact.jsonl").read_text(encoding="utf-8") == '{"f": {}}\n'


def test_management_rejects_symlink_ancestors_and_knowledge_files(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(LibraryManagementError, match="symlink"):
        KnowledgeLibrary.initialize(link / "library")

    root = tmp_path / "library"
    KnowledgeLibrary.initialize(root)
    target = tmp_path / "target.jsonl"
    target.write_text("", encoding="utf-8")
    (root / "fact.jsonl").unlink()
    (root / "fact.jsonl").symlink_to(target)
    with pytest.raises(LibraryManagementError, match="symlink"):
        KnowledgeLibrary.reset(root)
    assert target.exists()


def test_reset_rejects_external_gitdir_and_repositories_tracking_other_files(tmp_path):
    external = tmp_path / "external"
    KnowledgeLibrary.initialize(external)
    (external / ".git").write_text("gitdir: /tmp/elsewhere\n", encoding="utf-8")
    with pytest.raises(LibraryManagementError, match="external gitdir"):
        KnowledgeLibrary.reset(external)

    root = tmp_path / "tracked"
    KnowledgeLibrary.initialize(root)
    library = KnowledgeLibrary(root)
    addFact(library, "f")
    library.save()
    assert git(root, "init", "--quiet").returncode == 0
    (root / "README.md").write_text("keep", encoding="utf-8")
    assert git(root, "add", "--", "README.md").returncode == 0
    assert git(
        root, "-c", "user.name=Test", "-c", "user.email=test@example.com",
        "commit", "--quiet", "-m", "foreign",
    ).returncode == 0
    (root / "README.md").unlink()
    with pytest.raises(LibraryManagementError, match="tracks files other"):
        KnowledgeLibrary.reset(root)
    assert (root / "fact.jsonl").read_text(encoding="utf-8")


def test_management_refuses_dangerous_roots_and_busy_libraries(tmp_path):
    with pytest.raises(LibraryManagementError, match="filesystem root"):
        KnowledgeLibrary.initialize(Path("/"))
    root = tmp_path / "library"
    with KnowledgeLibrary.lockRoot(root):
        with pytest.raises(LibraryBusyError, match="busy"):
            KnowledgeLibrary.initialize(root)
    assert not (root / "tag.jsonl").exists()


def test_partial_initialization_failure_reports_the_actual_entries(tmp_path, monkeypatch):
    root = tmp_path / "library"
    realWrite = KnowledgeLibrary._writeText
    calls = 0

    def failAfterFirst(path, text):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("simulated write failure")
        return realWrite(path, text)

    monkeypatch.setattr(KnowledgeLibrary, "_writeText", staticmethod(failAfterFirst))
    with pytest.raises(LibraryOperationError, match="current entries"):
        KnowledgeLibrary.initialize(root)
    assert (root / "tag.jsonl").exists()
    assert not (root / "fact.jsonl").exists()


def test_reset_rejects_a_library_with_linked_worktrees_without_touching_them(tmp_path):
    root = tmp_path / "library"
    KnowledgeLibrary.initialize(root)
    library = KnowledgeLibrary(root)
    addFact(library, "f")
    library.save()
    library.finalizeIteration({
        "baseVersion": library.version(),
        "snapshot": library.serialize(), "message": "commit",
    })
    external = tmp_path / "external-worktree"
    result = git(root, "worktree", "add", "--detach", str(external), "HEAD")
    assert result.returncode == 0, result.stderr
    marker = external / "keep.txt"
    marker.write_text("keep", encoding="utf-8")
    registrations = sorted(path.name for path in (root / ".git" / "worktrees").iterdir())
    knowledge = (root / "fact.jsonl").read_text(encoding="utf-8")

    with pytest.raises(LibraryManagementError, match="linked worktrees"):
        KnowledgeLibrary.reset(root)

    assert marker.read_text(encoding="utf-8") == "keep"
    assert sorted(path.name for path in (root / ".git" / "worktrees").iterdir()) == registrations
    assert (root / "fact.jsonl").read_text(encoding="utf-8") == knowledge


def test_reset_rejects_an_external_git_common_directory(tmp_path):
    root = tmp_path / "library"
    KnowledgeLibrary.initialize(root)
    library = KnowledgeLibrary(root)
    addFact(library, "f")
    library.save()
    library.finalizeIteration({
        "baseVersion": library.version(),
        "snapshot": library.serialize(), "message": "commit",
    })
    external = tmp_path / "external-git"
    external.mkdir()
    (external / "keep.txt").write_text("keep", encoding="utf-8")
    (root / ".git" / "commondir").write_text(str(external) + "\n", encoding="utf-8")

    with pytest.raises((LibraryManagementError, LibraryOperationError)):
        KnowledgeLibrary.reset(root)

    assert (external / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert (root / ".git").is_dir()


def test_library_lock_is_nonblocking_and_reports_busy(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    library.root.mkdir(parents=True, exist_ok=True)
    lockPath = library.root / library._lockName
    fd = os.open(lockPath, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        with pytest.raises(LibraryBusyError, match="busy"):
            with library.lock():
                pytest.fail("must not enter a busy library")
    finally:
        os.close(fd)
