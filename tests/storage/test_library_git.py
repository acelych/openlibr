"""Library-owned Git: explicit files, one commit per real iteration."""

from pathlib import Path
import json
import os
import sys
import subprocess

import pytest

from openlibr.core import RelationType, Tag, TagAssociation
from openlibr.storage.library import KnowledgeLibrary, LibraryGitError


pytestmark = pytest.mark.integration


def addFact(library, expId):
    library.graph.createExperienceBuilder().createFactual(expId, {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": f"Title {expId}", "cue": "C", "conclusion": "X"})


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
    )


def countCommits(root):
    result = git(root, "rev-list", "--count", "HEAD")
    return int(result.stdout.strip()) if result.returncode == 0 else 0


def test_successful_iterations_commit_only_the_three_jsonl_files(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f1")
    library.save()
    finalize = {
        "baseVersion": library.version(),
        "snapshot": library.serialize(),
        "message": "openlibr add: one",
    }
    marker = library.finalizeIteration(finalize)
    assert marker["commit"] and marker["parent"] is None
    assert countCommits(library.root) == 1
    configText = (library.root / ".git" / "config").read_text(encoding="utf-8")
    assert "user" not in configText and "email" not in configText
    files = git(library.root, "show", "--pretty=format:", "--name-only", "HEAD").stdout.split()
    assert sorted(files) == ["deriv.jsonl", "fact.jsonl", "tag.jsonl"]
    assert git(library.root, "status", "--porcelain").stdout == ""

    addFact(library, "f2")
    library.save()
    second = library.finalizeIteration({
        "baseVersion": library.version(),
        "snapshot": library.serialize(),
        "message": "openlibr add: two",
    })
    assert second["commit"] and second["parent"] == marker["commit"]
    assert countCommits(library.root) == 2
    assert git(library.root, "status", "--porcelain").stdout == ""


def test_no_content_change_makes_no_commit_and_an_empty_first_repo_is_unborn(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    finalize = {
        "baseVersion": None,
        "snapshot": library.serialize(),
        "message": "openlibr add: empty",
    }
    marker = library.finalizeIteration(finalize)
    assert marker["commit"] is None
    assert library.version() is None
    assert countCommits(library.root) == 0

    addFact(library, "f")
    library.save()
    first = library.finalizeIteration({
        "baseVersion": None, "snapshot": library.serialize(), "message": "first",
    })
    assert first["commit"] and first["parent"] is None
    repeated = library.finalizeIteration({
        "baseVersion": first["commit"],
        "snapshot": library.serialize(),
        "message": "repeated",
    })
    assert repeated["commit"] is None
    assert countCommits(library.root) == 1


def test_retry_after_commit_verifies_existing_commit_instead_of_creating_another(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    library.save()
    finalize = {
        "baseVersion": None, "snapshot": library.serialize(), "message": "first",
    }
    first = library.finalizeIteration(finalize)
    again = library.finalizeIteration(finalize)
    assert again == first
    assert countCommits(library.root) == 1


def test_dirty_knowledge_without_checkpoint_cannot_start_a_new_iteration(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    library.save()
    library.finalizeIteration({
        "baseVersion": None, "snapshot": library.serialize(), "message": "first",
    })
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("tag-x", "x"), RelationType.Association, "x"),
    ], [])
    library.save()
    with pytest.raises(LibraryGitError, match="without a recovery checkpoint"):
        library.assertIterationStart()


def test_foreign_staged_files_are_never_committed(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    library.save()
    first = library.finalizeIteration({
        "baseVersion": None, "snapshot": library.serialize(), "message": "baseline",
    })
    (library.root / "other.txt").write_text("changed", encoding="utf-8")
    assert git(library.root, "add", "other.txt").returncode == 0
    library.graph.createExperienceBuilder().createFactual("g", {
        "environment": [], "background": "", "process": "", "results": [],
    }, {"title": "G", "cue": "", "conclusion": ""})
    library.save()
    with pytest.raises(LibraryGitError, match="staged by another writer"):
        library.finalizeIteration({
            "baseVersion": first["commit"],
            "snapshot": library.serialize(),
            "message": "next",
        })
    assert git(library.root, "status", "--porcelain", "other.txt").stdout.strip()


def test_commit_failure_keeps_working_tree_and_index_and_can_be_retried(tmp_path, monkeypatch):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    library.save()
    finalize = {
        "baseVersion": None, "snapshot": library.serialize(), "message": "first",
    }
    original = library._git
    failed = {"once": False}

    def failCommit(args, *, check=True):
        if args and args[0] == "commit" and not failed["once"]:
            failed["once"] = True
            return subprocess.CompletedProcess(args, 1, "", "simulated commit failure")
        return original(args, check=check)

    monkeypatch.setattr(library, "_git", failCommit)
    with pytest.raises(LibraryGitError, match="simulated commit failure"):
        library.finalizeIteration(finalize)
    assert library.version() is None
    staged = git(library.root, "diff", "--cached", "--name-only").stdout.split()
    assert sorted(staged) == ["deriv.jsonl", "fact.jsonl", "tag.jsonl"]
    monkeypatch.setattr(library, "_git", original)
    marker = library.finalizeIteration(finalize)
    assert marker["commit"] and countCommits(library.root) == 1


def test_external_working_tree_change_is_rejected_without_reset(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    library.save()
    finalize = {
        "baseVersion": None, "snapshot": library.serialize(), "message": "first",
    }
    (library.root / "fact.jsonl").write_text("external\n", encoding="utf-8")
    with pytest.raises(LibraryGitError, match="changed outside"):
        library.finalizeIteration(finalize)
    assert (library.root / "fact.jsonl").read_text() == "external\n"


def test_unchanged_legacy_library_gets_no_baseline_commit_from_a_noop_iteration(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "legacy")
    library.save()
    contents = library.serialize()
    marker = library.finalizeIteration({
        "baseVersion": None,
        "baseKnowledge": contents,
        "snapshot": contents,
        "message": "openlibr merge: noop",
    })
    assert marker["commit"] is None
    assert library.version() is None
    assert countCommits(library.root) == 0


def test_noop_iteration_on_legacy_library_does_not_create_a_repository(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "legacy")
    library.save()
    contents = library.serialize()
    marker = library.finalizeIteration({
        "baseVersion": None,
        "baseKnowledge": contents,
        "snapshot": contents,
        "message": "openlibr merge: noop",
    })
    assert marker["commit"] is None
    assert not (library.root / ".git").exists()

    addFact(library, "later")
    library.save()
    later = library.finalizeIteration({
        "baseVersion": None,
        "baseKnowledge": contents,
        "snapshot": library.serialize(),
        "message": "openlibr add: later",
    })
    assert later["commit"] and countCommits(library.root) == 1
    assert (library.root / ".git").exists()


def test_exact_crlf_text_survives_noop_finalization_and_commit_retry(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    fact = (
        '{"factual-1": {"title": "T", "cue": "C", "tagAsso": [], '
        '"conclusion": "X", "facts": {"environment": [], "background": "", '
        '"process": "", "results": []}}}'
    )
    (root / "fact.jsonl").write_bytes((fact + "\r\n\r\n").encode("utf-8"))
    (root / "deriv.jsonl").write_bytes(b"\r\n")
    library = KnowledgeLibrary(root)
    raw = library.contents()
    assert raw["fact.jsonl"].endswith("\r\n\r\n")
    assert raw["deriv.jsonl"] == "\r\n"

    noop = library.finalizeIteration({
        "baseVersion": None,
        "baseKnowledge": raw,
        "snapshot": raw,
        "message": "openlibr merge: raw noop",
    })
    assert noop["commit"] is None
    assert not (root / ".git").exists()
    assert library.contents() == raw

    changed = library.serialize()
    library.install(changed)
    marker = library.finalizeIteration({
        "baseVersion": None,
        "baseKnowledge": raw,
        "snapshot": changed,
        "message": "openlibr add: canonical commit",
    })
    assert marker["commit"]
    retried = library.finalizeIteration({
        "baseVersion": None,
        "baseKnowledge": raw,
        "snapshot": changed,
        "message": "openlibr add: canonical commit",
    })
    assert retried == marker
    assert countCommits(root) == 1


def test_commit_after_another_config_is_found_in_bounded_history_without_rewriting(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f1")
    library.save()
    first = library.finalizeIteration({
        "baseVersion": None, "snapshot": library.serialize(), "message": "iteration one",
    })

    addFact(library, "f2")
    library.save()
    secondFinalize = {
        "baseVersion": first["commit"],
        "snapshot": library.serialize(),
        "message": "iteration two",
    }
    second = library.finalizeIteration(secondFinalize)
    assert second["commit"] and second["parent"] == first["commit"]

    addFact(library, "f3")
    library.save()
    third = library.finalizeIteration({
        "baseVersion": second["commit"],
        "snapshot": library.serialize(),
        "message": "iteration three",
    })
    assert third["commit"]
    current = library.contents()
    head = library.version()

    recovered = library.finalizeIteration(secondFinalize)
    assert recovered == second
    assert library.version() == head
    assert library.contents() == current
    assert countCommits(library.root) == 3


def test_external_head_move_without_matching_iteration_is_rejected(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f1")
    library.save()
    first = library.finalizeIteration({
        "baseVersion": None, "snapshot": library.serialize(), "message": "iteration one",
    })
    addFact(library, "f2")
    library.save()
    library.finalizeIteration({
        "baseVersion": first["commit"], "snapshot": library.serialize(),
        "message": "iteration two",
    })
    # A different commit on top with different message and content.
    addFact(library, "f3")
    library.save()
    third = library.finalizeIteration({
        "baseVersion": library.version(), "snapshot": library.serialize(),
        "message": "iteration three",
    })
    neverCommitted = {
        "baseVersion": first["commit"],
        "snapshot": library.contents(),
        "message": "never committed",
    }
    with pytest.raises(LibraryGitError, match="HEAD moved outside"):
        library.finalizeIteration(neverCommitted)
    assert library.version() == third["commit"]


def test_existing_head_with_an_untracked_jsonl_file_counts_as_a_change(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    (root / "tag.jsonl").write_text("")
    (root / "fact.jsonl").write_text("")
    (root / "deriv.jsonl").write_text("")
    library = KnowledgeLibrary(root)
    addFact(library, "f")
    library.save()
    assert git(root, "init", "--quiet").returncode == 0
    assert git(root, "add", "fact.jsonl").returncode == 0
    assert git(
        root, "-c", "user.name=T", "-c", "user.email=t@example.com",
        "commit", "-m", "only fact",
    ).returncode == 0
    base = library.version()
    assert base
    assert git(root, "ls-tree", "-r", "--name-only", "HEAD").stdout.split() == ["fact.jsonl"]

    marker = library.finalizeIteration({
        "baseVersion": base,
        "baseKnowledge": library.contents(),
        "snapshot": library.contents(),
        "message": "track deriv",
    })
    assert marker["commit"] and marker["parent"] == base
    assert set(git(root, "ls-tree", "-r", "--name-only", "HEAD").stdout.split()) == {
        "tag.jsonl", "fact.jsonl", "deriv.jsonl",
    }


def test_git_commands_keep_user_configuration_and_only_set_identity(tmp_path, monkeypatch):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    library.save()
    seen = []
    original = subprocess.run

    def capture(command, **kwargs):
        if command and command[0] == "git":
            seen.append((list(command), dict(kwargs.get("env", {}))))
        return original(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", capture)
    library.finalizeIteration({
        "baseVersion": None, "snapshot": library.serialize(), "message": "identity",
    })
    assert seen
    for command, environment in seen:
        assert "core.hooksPath=/dev/null" not in command
        assert "commit.gpgsign=false" not in command
        assert "GIT_CONFIG_NOSYSTEM" not in environment
        assert "GIT_CONFIG_GLOBAL" not in environment
        assert "user.name=OpenLibr" in command
        assert "user.email=openlibr@localhost" in command


def test_library_inside_a_parent_repository_gets_its_own_repository_root(tmp_path):
    parent = tmp_path / "code"
    parent.mkdir()
    assert git(parent, "init", "--quiet").returncode == 0
    library = KnowledgeLibrary(parent / "library")
    addFact(library, "f")
    library.save()
    library.finalizeIteration({
        "baseVersion": None, "snapshot": library.serialize(), "message": "own repo",
    })
    top = git(library.root, "rev-parse", "--show-toplevel").stdout.strip()
    assert Path(top) == library.root
    assert (library.root / ".git").is_dir()
    assert not (parent / "fact.jsonl").exists()


def test_repository_with_other_tracked_history_is_rejected(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    (root / "tag.jsonl").write_text("")
    (root / "fact.jsonl").write_text("")
    (root / "deriv.jsonl").write_text("")
    (root / "notes.txt").write_text("user notes")
    assert git(root, "init", "--quiet").returncode == 0
    assert git(root, "add", "tag.jsonl", "fact.jsonl", "deriv.jsonl", "notes.txt").returncode == 0
    assert git(
        root, "-c", "user.name=T", "-c", "user.email=t@example.com",
        "commit", "-m", "foreign history",
    ).returncode == 0
    library = KnowledgeLibrary(root)
    with pytest.raises(LibraryGitError, match="tracks files other than"):
        library.assertIterationStart()


def test_untracked_user_files_are_never_committed(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    library.save()
    (library.root / "user-notes.txt").write_text("keep me")
    marker = library.finalizeIteration({
        "baseVersion": None, "snapshot": library.serialize(), "message": "commit knowledge",
    })
    assert marker["commit"]
    assert set(git(library.root, "ls-tree", "-r", "--name-only", "HEAD").stdout.split()) == {
        "tag.jsonl", "fact.jsonl", "deriv.jsonl",
    }
    assert (library.root / "user-notes.txt").read_text() == "keep me"


def test_library_lock_is_nonblocking_and_reports_busy(tmp_path):
    from openlibr.storage.library import LibraryBusyError
    import fcntl
    import os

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


def test_git_commit_verification_compares_exact_crlf_bytes(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    fact = (
        '{"factual-1": {"title": "T", "cue": "C", "tagAsso": [], "conclusion": "X", '
        '"facts": {"environment": [], "background": "", "process": "", "results": []}}}\r\n'
    )
    deriv = (
        '{"derived-1": {"title": "D", "cue": "DC", "tagAsso": [], '
        '"conclusion": "C", "desc": "body"}}\r\n'
    )
    (root / "tag.jsonl").write_bytes(b"")
    (root / "fact.jsonl").write_bytes(fact.encode("utf-8"))
    (root / "deriv.jsonl").write_bytes(deriv.encode("utf-8"))
    library = KnowledgeLibrary(root)
    snapshot = library.contents()
    finalize = {
        "baseVersion": None,
        "baseKnowledge": {"tag.jsonl": "", "fact.jsonl": fact, "deriv.jsonl": ""},
        "snapshot": snapshot,
        "message": "crlf iteration",
    }
    marker = library.finalizeIteration(finalize)
    assert marker["commit"]
    assert library.finalizeIteration(finalize) == marker
    assert countCommits(root) == 1


def _raw_library(root, fact, deriv, tag=""):
    root.mkdir(exist_ok=True)
    (root / "tag.jsonl").write_bytes(tag.encode("utf-8"))
    (root / "fact.jsonl").write_bytes(fact.encode("utf-8"))
    (root / "deriv.jsonl").write_bytes(deriv.encode("utf-8"))
    return KnowledgeLibrary(root)


def test_core_autocrlf_true_is_verified_with_gits_own_filter_rules(tmp_path):
    root = tmp_path / "library"
    fact = (
        '{"factual-1": {"title": "T", "cue": "C", "tagAsso": [], "conclusion": "X", '
        '"facts": {"environment": [], "background": "", "process": "", "results": []}}}\r\n'
    )
    deriv = (
        '{"derived-1": {"title": "D", "cue": "DC", "tagAsso": [], '
        '"conclusion": "C", "desc": "body"}}\r\n'
    )
    library = _raw_library(root, fact, deriv)
    snapshot = library.contents()
    assert git(root, "init", "--quiet").returncode == 0
    assert git(root, "config", "core.autocrlf", "true").returncode == 0
    finalize = {
        "baseVersion": None,
        "baseKnowledge": {"tag.jsonl": "", "fact.jsonl": "", "deriv.jsonl": ""},
        "snapshot": snapshot,
        "message": "autocrlf iteration",
    }
    marker = library.finalizeIteration(finalize)
    assert marker["commit"]
    assert git(root, "cat-file", "blob", "HEAD:fact.jsonl").returncode == 0
    committed = subprocess.run(
        ["git", "-C", str(root), "cat-file", "blob", "HEAD:fact.jsonl"],
        capture_output=True,
    ).stdout
    assert b"\r\n" not in committed
    assert library.contents() == snapshot
    assert git(root, "status", "--porcelain", "--", "tag.jsonl", "fact.jsonl", "deriv.jsonl").stdout == ""
    assert set(git(root, "ls-tree", "-r", "--name-only", "HEAD").stdout.split()) == {
        "tag.jsonl", "fact.jsonl", "deriv.jsonl",
    }

    retried = library.finalizeIteration(finalize)
    assert retried == marker
    assert countCommits(root) == 1
    assert library.contents() == snapshot


def test_untracked_gitattributes_filters_jsonl_without_being_committed(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    (root / ".gitattributes").write_text("*.jsonl text eol=lf\n", encoding="utf-8")
    fact = (
        '{"factual-1": {"title": "T", "cue": "C", "tagAsso": [], "conclusion": "X", '
        '"facts": {"environment": [], "background": "", "process": "", "results": []}}}\r\n'
    )
    deriv = "\r\n"
    library = _raw_library(root, fact, deriv)
    snapshot = library.contents()
    finalize = {
        "baseVersion": None,
        "baseKnowledge": {"tag.jsonl": "", "fact.jsonl": "", "deriv.jsonl": ""},
        "snapshot": snapshot,
        "message": "attributes iteration",
    }
    marker = library.finalizeIteration(finalize)
    assert marker["commit"]
    assert set(git(root, "ls-tree", "-r", "--name-only", "HEAD").stdout.split()) == {
        "tag.jsonl", "fact.jsonl", "deriv.jsonl",
    }
    assert (root / ".gitattributes").read_text(encoding="utf-8") == "*.jsonl text eol=lf\n"
    assert library.contents() == snapshot

    retried = library.finalizeIteration(finalize)
    assert retried == marker
    assert countCommits(root) == 1


def test_filtered_snapshot_with_no_change_does_not_add_a_commit(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    library.save()
    first = library.finalizeIteration({
        "baseVersion": None, "snapshot": library.serialize(), "message": "first",
    })
    assert first["commit"]
    repeated = library.finalizeIteration({
        "baseVersion": first["commit"],
        "snapshot": library.serialize(),
        "message": "nothing changed",
    })
    assert repeated["commit"] is None
    assert countCommits(library.root) == 1
    assert library.contents() == library.serialize()


def test_tag_only_iteration_commits_the_third_jsonl_file(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    tag = library.graph.createTag("孤立标签")
    library.save()
    marker = library.finalizeIteration({
        "baseVersion": None,
        "snapshot": library.serialize(),
        "message": "tag only",
    })
    assert marker["commit"]
    assert marker["files"] == ["tag.jsonl", "fact.jsonl", "deriv.jsonl"]
    assert set(git(library.root, "ls-tree", "-r", "--name-only", "HEAD").stdout.split()) == {
        "tag.jsonl", "fact.jsonl", "deriv.jsonl",
    }
    committed = git(library.root, "show", "HEAD:tag.jsonl").stdout
    assert json.loads(committed) == {tag.id: {"name": "孤立标签"}}
    assert git(library.root, "status", "--porcelain").stdout == ""


def test_git_text_mode_reads_utf8_under_c_locale(tmp_path):
    root = Path(__file__).resolve().parents[2]
    library = KnowledgeLibrary(tmp_path / "library")
    tag = library.graph.createTag("中文标签")
    library.save()
    marker = library.finalizeIteration({
        "baseVersion": None,
        "snapshot": library.serialize(),
        "message": "utf8 under C locale",
    })
    assert marker["commit"]

    code = (
        "import sys\n"
        "from openlibr.storage.library import KnowledgeLibrary\n"
        "name = '\\u4e2d\\u6587\\u6807\\u7b7e'\n"
        "library = KnowledgeLibrary(sys.argv[1])\n"
        "tag = library.graph.findTag(name)\n"
        "assert tag is not None\n"
        "graph = library.readVersion(library.version())\n"
        "assert graph.getTag(tag.id).name == name\n"
        "records = library.history(limit=1)\n"
        "assert records[0]['changes'] == ["
        "{'kind': 'tag', 'id': tag.id, 'name': name, 'change': 'created'}]\n"
    )
    environment = {
        **os.environ,
        "LC_ALL": "C",
        "LANG": "C",
        "PYTHONUTF8": "0",
        "PYTHONPATH": str(root),
    }
    result = subprocess.run(
        [sys.executable, "-c", code, str(library.root)],
        capture_output=True, text=True, env=environment,
    )
    assert result.returncode == 0, result.stderr


def test_deleting_only_uncommitted_derived_before_first_commit_commits_and_reserves(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    library.graph.createExperienceBuilder().createDerived("derived-1", {
        "title": "D", "cue": "", "conclusion": "", "desc": "",
    })
    library.save()
    baseKnowledge = library.contents()
    assert not (library.root / ".git").exists()

    library.graph.removeExperience("derived-1")
    library.save()
    snapshot = library.serialize()
    assert all(value == "" for value in snapshot.values())
    marker = library.finalizeIteration({
        "baseVersion": None,
        "baseKnowledge": baseKnowledge,
        "snapshot": snapshot,
        "message": "delete before first commit",
    })
    assert marker["commit"]
    assert marker["files"] == ["tag.jsonl", "fact.jsonl", "deriv.jsonl"]
    assert set(git(library.root, "ls-tree", "-r", "--name-only", "HEAD").stdout.split()) == {
        "tag.jsonl", "fact.jsonl", "deriv.jsonl",
    }
    for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl"):
        assert git(library.root, "show", f"HEAD:{name}").stdout == ""

    message = git(library.root, "log", "-1", "--format=%B").stdout
    assert "OpenLibr-Reserved-Resource-Ids: [\"derived-1\"]" in message

    fresh = KnowledgeLibrary(library.root)
    assert fresh.graph.isResourceIdTaken("derived-1")
    generated = fresh.graph.nextResourceId("exp", "D")
    assert not fresh.graph.isResourceIdTaken(generated)
    with pytest.raises(ValueError, match="reserved"):
        fresh.graph.createExperienceBuilder().createDerived("derived-1", {
            "title": "D", "cue": "", "conclusion": "", "desc": "",
        })


def test_finalize_rejects_foreign_head_on_noop_and_checkpoint_retry_paths(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    library.save()
    first = library.finalizeIteration({
        "baseVersion": None,
        "snapshot": library.serialize(),
        "message": "first",
    })
    assert first["commit"]

    (library.root / "notes.txt").write_text("foreign", encoding="utf-8")
    assert git(library.root, "add", "notes.txt").returncode == 0
    assert git(
        library.root, "-c", "user.name=T", "-c", "user.email=t@example.com",
        "commit", "-m", "foreign file",
    ).returncode == 0
    foreignHead = library.version()
    assert foreignHead and foreignHead != first["commit"]
    commits = countCommits(library.root)

    with pytest.raises(LibraryGitError, match="tracks files other than"):
        library.finalizeIteration({
            "baseVersion": foreignHead,
            "snapshot": library.contents(),
            "message": "noop",
        })
    with pytest.raises(LibraryGitError, match="tracks files other than"):
        library.finalizeIteration({
            "baseVersion": None,
            "snapshot": library.serialize(),
            "message": "first",
        })
    assert countCommits(library.root) == commits


def test_checkpoint_retry_finds_trailer_commit_after_later_history(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    library.graph.createExperienceBuilder().createDerived("derived-1", {
        "title": "D", "cue": "", "conclusion": "", "desc": "",
    })
    library.save()
    baseKnowledge = library.contents()
    library.graph.removeExperience("derived-1")
    library.save()
    firstFinalize = {
        "baseVersion": None,
        "baseKnowledge": baseKnowledge,
        "snapshot": library.serialize(),
        "reservedResourceIds": ["derived-1"],
        "message": "delete before first commit",
    }
    first = library.finalizeIteration(firstFinalize)
    assert first["commit"]

    addFact(library, "f")
    library.save()
    later = library.finalizeIteration({
        "baseVersion": first["commit"],
        "snapshot": library.serialize(),
        "message": "later commit",
    })
    assert later["commit"] and later["commit"] != first["commit"]

    fresh = KnowledgeLibrary(library.root)
    retried = fresh.finalizeIteration(firstFinalize)
    assert retried == first
    firstMessage = fresh._git(["log", "-1", "--format=%B", first["commit"]]).stdout
    assert 'OpenLibr-Reserved-Resource-Ids: ["derived-1"]' in firstMessage


def test_reserved_trailer_ascii_roundtrips_unicode_ids_under_c_locale(tmp_path):
    root = Path(__file__).resolve().parents[2]
    library = KnowledgeLibrary(tmp_path / "library")
    firstId = "资源\u2028分段"
    secondId = "另一个\u2028标识"
    builder = library.graph.createExperienceBuilder()
    fields = {"title": "D", "cue": "", "conclusion": "", "desc": ""}
    builder.createDerived(firstId, dict(fields))
    builder.createDerived(secondId, dict(fields))
    library.graph.removeExperience(firstId)
    library.graph.removeExperience(secondId)
    addFact(library, "f")
    library.save()
    marker = library.finalizeIteration({
        "baseVersion": None,
        "baseKnowledge": {
            "tag.jsonl": "", "fact.jsonl": "", "deriv.jsonl": "",
        },
        "snapshot": library.serialize(),
        "reservedResourceIds": [firstId, secondId],
        "message": "unicode reservations",
    })
    assert marker["commit"]

    message = git(library.root, "log", "-1", "--format=%B").stdout
    assert "\u2028" not in message
    assert "资源" not in message
    assert "\\u2028" in message

    code = (
        "import sys\n"
        "from openlibr.storage.library import KnowledgeLibrary\n"
        "firstId = '\\u8d44\\u6e90\\u2028\\u5206\\u6bb5'\n"
        "secondId = '\\u53e6\\u4e00\\u4e2a\\u2028\\u6807\\u8bc6'\n"
        "library = KnowledgeLibrary(sys.argv[1])\n"
        "assert library.graph.isResourceIdTaken(firstId)\n"
        "assert library.graph.isResourceIdTaken(secondId)\n"
        "try:\n"
        "    library.graph.createExperienceBuilder().createDerived(\n"
        "        firstId, {'title': 'D', 'cue': '', 'conclusion': '', 'desc': ''})\n"
        "except ValueError as error:\n"
        "    assert 'reserved' in str(error)\n"
        "else:\n"
        "    raise AssertionError('reserved id was reused')\n"
    )
    environment = {
        **os.environ,
        "LC_ALL": "C",
        "LANG": "C",
        "PYTHONUTF8": "0",
        "PYTHONPATH": str(root),
    }
    result = subprocess.run(
        [sys.executable, "-c", code, str(library.root)],
        capture_output=True, text=True, env=environment,
    )
    assert result.returncode == 0, result.stderr
