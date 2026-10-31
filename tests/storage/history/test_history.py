"""Read-only history over the library's own Git repository."""

import json
import os
import socket
import subprocess

import pytest

from openlibr.core import (
    DerivedExperience,
    RelationType,
    Tag,
    TagAssociation,
)
from openlibr.storage.library import KnowledgeLibrary, LibraryGitError


pytestmark = pytest.mark.integration


def git(root, *args, input=None):
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, input=input,
    )


def addFact(library, expId, title=None, tag=None):
    library.graph.createExperienceBuilder().createFactual(expId, {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": title or f"Title {expId}", "cue": "C", "conclusion": "X"})
    if tag is not None:
        library.graph.updateTagAssociations(expId, [], [tag], [])


def addDerived(library, expId, title=None, tag=None):
    library.graph.createExperienceBuilder().createDerived(expId, {
        "title": title or f"Title {expId}", "cue": "C", "conclusion": "X", "desc": "D",
    })
    if tag is not None:
        library.graph.updateTagAssociations(expId, [], [tag], [])


def commit(library, message):
    library.save()
    marker = library.finalizeIteration({
        "baseVersion": library.version(),
        "snapshot": library.serialize(),
        "message": message,
    })
    assert marker["commit"]
    return marker["commit"]


def commitRaw(library, snapshot, message):
    library.install(snapshot)
    marker = library.finalizeIteration({
        "baseVersion": library.version(),
        "snapshot": snapshot,
        "message": message,
    })
    assert marker["commit"]
    return marker["commit"]


def test_history_counts_relevant_commits_and_filters_target(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    addDerived(library, "d")
    c1 = commit(library, "c1")

    library.graph.updateExperience("d", {"title": "d-2"})
    c2 = commit(library, "c2")
    library.graph.updateExperience("f", {"title": "f-2"})
    c3 = commit(library, "c3")
    library.graph.updateExperience("d", {"title": "d-3"})
    c4 = commit(library, "c4")

    assert [record["commit"] for record in library.history(limit=10)] == [
        c4[:8], c3[:8], c2[:8], c1[:8],
    ]
    assert library.history(limit=2)[0]["commit"] == c4[:8]
    assert library.history(limit=2)[1]["commit"] == c3[:8]

    factual = library.graph.getExperience("f")
    records = library.history(factual, limit=2)
    assert [record["commit"] for record in records] == [c3[:8], c1[:8]]
    assert records[0]["changes"] == [
        {"kind": "experience", "id": "f", "change": "updated"}
    ]
    assert records[1]["changes"] == [
        {"kind": "experience", "id": "f", "change": "created"}
    ]


def test_whitespace_only_commit_does_not_create_object_events(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    c1 = commit(library, "c1")
    formatted = {
        name: text.replace("\n", "\n\n")
        for name, text in library.contents().items()
    }
    formattedCommit = commitRaw(library, formatted, "formatting")

    assert library.history(limit=1)[0]["commit"] == c1[:8]
    assert library.history(limit=10)[0]["commit"] == c1[:8]
    assert all(
        record["commit"] != formattedCommit[:8]
        for record in library.history(limit=10)
    )


def test_deleted_record_names_deletion_commit_and_parent(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addDerived(library, "d")
    c1 = commit(library, "c1")
    library.graph.removeExperience("d")
    c2 = commit(library, "c2")

    records = library.history(limit=5)
    assert records[0]["commit"] == c2[:8]
    assert records[0]["parent"] == c1[:8]
    assert records[0]["changes"] == [
        {"kind": "experience", "id": "d", "change": "deleted"}
    ]
    with pytest.raises(KeyError):
        library.graph.getExperience("d")

    previous = library.readVersion(c1)
    assert previous.getExperience("d").title == "Title d"
    assert not library.readVersion(c2).getExperiences()

    fromPrevious = library.history(startCommit=c1, limit=5)
    assert [record["commit"] for record in fromPrevious] == [c1[:8]]
    assert fromPrevious[0]["parent"] is None


def test_tag_history_uses_members_relation_and_reason_not_member_text(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    pack = TagAssociation(Tag("tag-pack", "pack"), RelationType.Association, "reason")
    addFact(library, "f1", tag=pack)
    c1 = commit(library, "c1")

    library.graph.updateExperience("f1", {"title": "f1-title"})
    c2 = commit(library, "c2")
    library.graph.updateTagAssociations("f1", [], [], [
        TagAssociation(Tag("tag-pack", "pack"), RelationType.Dependency, "reason")
    ])
    c3 = commit(library, "c3")
    addFact(
        library, "f2",
        tag=TagAssociation(Tag("tag-pack", "pack"), RelationType.Association, "reason"),
    )
    c4 = commit(library, "c4")

    records = library.history(Tag("tag-pack", "pack"), limit=10)
    assert [record["commit"] for record in records] == [
        c4[:8], c3[:8], c1[:8],
    ]
    assert records[1]["changes"] == [
        {"kind": "tag", "id": "tag-pack", "name": "pack", "change": "updated"}
    ]

    factual = library.graph.getExperience("f1")
    assert [record["commit"] for record in library.history(factual, limit=10)] == [
        c3[:8], c2[:8], c1[:8],
    ]


def test_hidden_derived_never_leaks_nor_consumes_limit(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addDerived(
        library, "secret",
        tag=TagAssociation(Tag("tag-secret-tag", "secret-tag"), RelationType.Association, "hidden"),
    )
    addDerived(
        library, "public",
        tag=TagAssociation(Tag("tag-mixed", "mixed"), RelationType.Association, "shown"),
    )
    library.graph.updateTagAssociations("secret", [], [
        TagAssociation(Tag("tag-mixed", "mixed"), RelationType.Association, "also hidden"),
    ], [])
    c1 = commit(library, "c1")

    library.graph.updateExperience("secret", {"title": "secret-title"})
    c2 = commit(library, "c2")
    library.graph.updateExperience("public", {"title": "public-title"})
    c3 = commit(library, "c3")

    def visible(experience):
        return not (
            isinstance(experience, DerivedExperience) and experience.id == "secret"
        )

    assert [record["commit"] for record in library.history(
        limit=1, visible=visible,
    )] == [c3[:8]]
    assert [record["commit"] for record in library.history(
        limit=10, visible=visible,
    )] == [c3[:8], c1[:8]]
    rendered = json.dumps(library.history(limit=10, visible=visible))
    assert "secret" not in rendered
    assert "secret-tag" not in rendered

    assert library.history(library.graph.getExperience("secret"), visible=visible) == []
    assert library.history(Tag("tag-secret-tag", "secret-tag"), visible=visible) == []
    mixed = library.history(Tag("tag-mixed", "mixed"), limit=10, visible=visible)
    assert [record["commit"] for record in mixed] == [c1[:8]]
    assert all(
        change["name"] == "mixed"
        for record in mixed for change in record["changes"]
    )


def test_history_and_read_version_are_read_only_and_ignore_dirty_view(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    c1 = commit(library, "c1")
    addDerived(library, "d")
    c2 = commit(library, "c2")

    library.graph.updateExperience("d", {"title": "dirty"})
    library.save()

    root = library.root
    files = {
        name: (root / name).read_bytes()
        for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl")
    }
    head = library.version()
    index = (root / ".git" / "index").read_bytes()
    graph = library.graph

    records = library.history(limit=10)
    old = library.readVersion(c2)

    assert [record["commit"] for record in records] == [c2[:8], c1[:8]]
    assert library.graph is graph
    assert library.version() == head
    assert {
        name: (root / name).read_bytes()
        for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl")
    } == files
    assert (root / ".git" / "index").read_bytes() == index
    assert not (root / ".openlibr.lock").exists()
    assert old.getExperience("d").title == "Title d"
    assert library.readVersion(c1).getExperience("f").title == "Title f"


def test_resolve_commit_accepts_hashes_and_rejects_revspecs_and_non_commits(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    c1 = commit(library, "c1")

    assert library.resolveCommit(c1) == c1
    assert library.resolveCommit(c1[:8]) == c1

    tree = git(library.root, "rev-parse", "HEAD^{tree}").stdout.strip()
    blob = git(library.root, "hash-object", "-w", "--stdin", input="blob").stdout.strip()
    assert git(library.root, "tag", "-a", "v1", "-m", "tag", c1).returncode == 0
    tagObject = git(library.root, "rev-parse", "v1").stdout.strip()
    for value in (
        f"#{c1}", "HEAD", "HEAD~1", "main^{tree}", "v1", "--help",
        "abc def", "abc", tree, blob, tagObject, "0" * 40,
    ):
        with pytest.raises(ValueError) as error:
            library.resolveCommit(value)
        assert not isinstance(error.value, OSError)


def test_failed_hash_lookup_is_recoverable_and_read_only(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    c1 = commit(library, "c1")
    root = library.root
    head = library.version()
    files = {
        name: (root / name).read_bytes()
        for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl")
    }
    index = (root / ".git" / "index").read_bytes()

    for value in ("#" + c1[:8], "0" * 40, "HEAD"):
        with pytest.raises(ValueError) as error:
            library.resolveCommit(value)
        assert not isinstance(error.value, OSError)
    with pytest.raises(ValueError):
        library.history(startCommit="0" * 40)

    assert library.resolveCommit(c1[:8]) == c1
    assert library.version() == head
    assert {
        name: (root / name).read_bytes()
        for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl")
    } == files
    assert (root / ".git" / "index").read_bytes() == index


def test_tree_at_a_knowledge_path_is_a_query_value_error(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    commit(library, "c1")
    root = library.root
    (root / "fact.jsonl").unlink()
    (root / "fact.jsonl").mkdir()
    (root / "fact.jsonl" / "inner").write_text("not knowledge", encoding="utf-8")
    assert git(root, "add", "-A").returncode == 0
    assert git(
        root, "-c", "user.name=Test", "-c", "user.email=test@example.com",
        "commit", "-m", "tree",
    ).returncode == 0
    treeCommit = git(root, "rev-parse", "HEAD").stdout.strip()

    with pytest.raises(ValueError, match="is a tree .*not a regular file") as error:
        library.readVersion(treeCommit)
    assert not isinstance(error.value, OSError)
    with pytest.raises(ValueError, match="is a tree .*not a regular file"):
        library.history(limit=1)


@pytest.mark.parametrize("name", ["tag.jsonl", "fact.jsonl", "deriv.jsonl"])
def test_committed_symlink_entry_is_not_read_as_jsonl(tmp_path, name):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    addDerived(library, "d")
    commit(library, "c1")
    root = library.root
    payload = library.contents()[name]
    oid = git(root, "hash-object", "-w", "--stdin", input=payload).stdout.strip()
    assert git(
        root, "update-index", "--add", "--cacheinfo", "120000", oid, name,
    ).returncode == 0
    assert git(
        root, "-c", "user.name=Test", "-c", "user.email=test@example.com",
        "commit", "-m", "symlink",
    ).returncode == 0
    symlinkCommit = git(root, "rev-parse", "HEAD").stdout.strip()

    with pytest.raises(
        ValueError, match="is a symlink .*not a regular file",
    ) as error:
        library.readVersion(symlinkCommit)
    assert not isinstance(error.value, OSError)
    with pytest.raises(ValueError, match="is a symlink .*not a regular file"):
        library.history(limit=1)


def test_worktree_symlink_is_rejected_without_reading_or_writing_target(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    commit(library, "c1")
    outside = tmp_path / "outside.jsonl"
    outside.write_text(library.contents()["fact.jsonl"], encoding="utf-8")
    target = library.root / "fact.jsonl"
    target.unlink()
    target.symlink_to(outside)
    before = outside.read_bytes()

    with pytest.raises(LibraryGitError, match="symlink, not a regular file"):
        library.reload()
    assert outside.read_bytes() == before
    assert target.is_symlink()


def test_dangling_worktree_symlink_is_rejected_instead_of_empty(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    commit(library, "c1")
    missing = library.root / "missing.jsonl"
    target = library.root / "fact.jsonl"
    target.unlink()
    target.symlink_to(missing)

    with pytest.raises(LibraryGitError, match="symlink, not a regular file"):
        KnowledgeLibrary(library.root)
    assert not missing.exists()
    assert target.is_symlink()


@pytest.mark.unit
def test_worktree_fifo_is_rejected_without_opening_it(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    os.mkfifo(root / "fact.jsonl")

    with pytest.raises(LibraryGitError, match="FIFO, not a regular file"):
        KnowledgeLibrary(root)


@pytest.mark.unit
def test_worktree_socket_is_rejected_without_opening_it(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(str(root / "fact.jsonl"))
        with pytest.raises(LibraryGitError, match="socket, not a regular file"):
            KnowledgeLibrary(root)
    finally:
        server.close()


def test_git_process_failure_remains_a_fatal_oserror(tmp_path, monkeypatch):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    c1 = commit(library, "c1")

    def unavailable(*args, **kwargs):
        raise OSError("Git is not available")

    monkeypatch.setattr("openlibr.storage.library.subprocess.run", unavailable)
    with pytest.raises(LibraryGitError) as error:
        library.resolveCommit(c1[:8])
    assert isinstance(error.value, OSError)


def test_resolve_commit_rejects_an_ambiguous_abbreviation(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    commit(library, "c1")

    seen = {}
    prefix = None
    for number in range(4000):
        result = git(library.root, "hash-object", "-w", "--stdin", input=f"x{number}")
        oid = result.stdout.strip()
        candidate = oid[:4]
        if candidate in seen and seen[candidate] != oid:
            prefix = candidate
            break
        seen[candidate] = oid
    assert prefix is not None
    with pytest.raises(ValueError, match="ambiguous") as error:
        library.resolveCommit(prefix)
    assert not isinstance(error.value, OSError)


def test_missing_repository_has_empty_history_but_resolution_errors(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    assert library.history() == []
    with pytest.raises(ValueError, match="not a Git repository") as error:
        library.resolveCommit("abcd")
    assert not isinstance(error.value, OSError)
    with pytest.raises(ValueError):
        library.readVersion("abcd")

    library.root.mkdir()
    assert git(library.root, "init", "--quiet").returncode == 0
    assert library.history() == []

    parent = tmp_path / "parent"
    parent.mkdir()
    assert git(parent, "init", "--quiet").returncode == 0
    (parent / "root.txt").write_text("root", encoding="utf-8")
    assert git(parent, "add", "root.txt").returncode == 0
    assert git(
        parent, "-c", "user.name=Test", "-c", "user.email=test@example.com",
        "commit", "-m", "root",
    ).returncode == 0
    child = KnowledgeLibrary(parent / "library")
    assert child.history() == []
    assert not (child.root / ".git").exists()


@pytest.mark.parametrize("limit", [True, "1", 1.0, None])
@pytest.mark.unit
def test_history_rejects_non_integer_limits(tmp_path, limit):
    library = KnowledgeLibrary(tmp_path / "library")
    with pytest.raises(TypeError):
        library.history(limit=limit)


@pytest.mark.parametrize("limit", [0, -1])
@pytest.mark.unit
def test_history_rejects_non_positive_limits(tmp_path, limit):
    library = KnowledgeLibrary(tmp_path / "library")
    with pytest.raises(ValueError):
        library.history(limit=limit)


def test_history_rejects_malformed_historical_jsonl_instead_of_falling_back(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addFact(library, "f")
    commit(library, "c1")
    good = library.serialize()
    bad = {"tag.jsonl": "", "fact.jsonl": "not json\n", "deriv.jsonl": ""}
    badCommit = commitRaw(library, bad, "bad")
    commitRaw(library, good, "good")

    with pytest.raises(ValueError, match="Invalid JSON"):
        library.history(limit=5)
    with pytest.raises(ValueError, match="Invalid JSON"):
        library.readVersion(badCommit)


def test_commit_without_one_jsonl_is_read_as_an_empty_side(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    assert git(root, "init", "--quiet").returncode == 0
    body = {
        "title": "D", "cue": "", "conclusion": "", "tagAsso": [], "desc": "",
    }
    (root / "deriv.jsonl").write_text(json.dumps({"d": body}) + "\n", encoding="utf-8")
    assert git(root, "add", "deriv.jsonl").returncode == 0
    assert git(
        root, "-c", "user.name=Test", "-c", "user.email=test@example.com",
        "commit", "-m", "only deriv",
    ).returncode == 0

    library = KnowledgeLibrary(root)
    graph = library.readVersion(git(root, "rev-parse", "HEAD").stdout.strip())
    assert [experience.id for experience in graph.getExperiences()] == ["d"]
    records = library.history(limit=5)
    assert records[0]["changes"] == [
        {"kind": "experience", "id": "d", "change": "created"}
    ]


def test_tag_history_follows_stable_id_across_rename(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    tag = library.graph.createTag("旧名字")
    addFact(
        library, "f",
        tag=TagAssociation(tag, RelationType.Association, "reason"),
    )
    c1 = commit(library, "c1")
    current = library.graph.renameTag(tag.id, "新名字")
    c2 = commit(library, "c2")

    records = library.history(current, limit=10)
    assert [record["commit"] for record in records] == [c2[:8], c1[:8]]
    assert records[0]["changes"] == [{
        "kind": "tag", "id": tag.id, "name": "新名字", "change": "updated",
    }]
    assert records[1]["changes"] == [{
        "kind": "tag", "id": tag.id, "name": "旧名字", "change": "created",
    }]
    # The id, not a stale name, is the history identity.
    assert library.history(Tag(tag.id, "旧名字"), limit=10) == records


def test_orphan_tags_appear_in_history_without_experiences(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    orphan = library.graph.createTag("孤立")
    c1 = commit(library, "c1")
    later = library.graph.createTag("后来")
    c2 = commit(library, "c2")

    full = library.history(limit=10)
    assert [record["commit"] for record in full] == [c2[:8], c1[:8]]
    assert full[1]["changes"] == [{
        "kind": "tag", "id": orphan.id, "name": "孤立", "change": "created",
    }]
    assert full[0]["changes"] == [{
        "kind": "tag", "id": later.id, "name": "后来", "change": "created",
    }]
    assert library.history(orphan, limit=10) == [full[1]]


def test_tag_history_does_not_leak_hidden_derived_membership(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addDerived(
        library, "secret",
        tag=TagAssociation(Tag("tag-secret", "hidden"), RelationType.Association, "hidden"),
    )
    commit(library, "c1")

    def visible(experience):
        return not (
            isinstance(experience, DerivedExperience) and experience.id == "secret"
        )

    assert library.history(Tag("tag-secret", "hidden"), visible=visible) == []
    assert "secret" not in json.dumps(library.history(limit=10, visible=visible))


def test_attaching_a_fact_to_a_hidden_only_tag_is_updated_not_created(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    addDerived(
        library, "secret",
        tag=TagAssociation(
            Tag("tag-shared", "shared"), RelationType.Association, "hidden"
        ),
    )
    c1 = commit(library, "hidden tag")
    addFact(
        library, "f",
        tag=TagAssociation(
            Tag("tag-shared", "shared"), RelationType.Association, "visible"
        ),
    )
    c2 = commit(library, "fact attaches")

    def visible(experience):
        return not (
            isinstance(experience, DerivedExperience) and experience.id == "secret"
        )

    records = library.history(Tag("tag-shared", "shared"), limit=10, visible=visible)
    assert [record["commit"] for record in records] == [c2[:8]]
    assert records[0]["changes"] == [{
        "kind": "tag", "id": "tag-shared", "name": "shared", "change": "updated",
    }]


def test_orphan_becoming_hidden_only_is_updated_not_deleted(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    orphan = library.graph.createTag("shared")
    c1 = commit(library, "orphan")
    addDerived(
        library, "secret",
        tag=TagAssociation(orphan, RelationType.Association, "hidden"),
    )
    c2 = commit(library, "hidden only")

    def visible(experience):
        return not (
            isinstance(experience, DerivedExperience) and experience.id == "secret"
        )

    records = library.history(orphan, limit=10, visible=visible)
    assert [record["commit"] for record in records] == [c2[:8], c1[:8]]
    assert records[0]["changes"] == [{
        "kind": "tag", "id": orphan.id, "name": "shared", "change": "updated",
    }]
    assert records[1]["changes"] == [{
        "kind": "tag", "id": orphan.id, "name": "shared", "change": "created",
    }]


def test_compare_contents_matches_history_for_the_same_transition(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    tag = library.graph.createTag("旧名")
    addFact(
        library, "f",
        tag=TagAssociation(tag, RelationType.Association, "r"),
    )
    commit(library, "c1")
    before = library.contents()

    library.graph.renameTag(tag.id, "新名")
    addDerived(library, "d")
    library.save()
    after = library.contents()
    commit(library, "c2")

    expected = library.history(limit=1)[0]["changes"]
    assert expected == [
        {"kind": "experience", "id": "d", "change": "created"},
        {"kind": "tag", "id": tag.id, "name": "新名", "change": "updated"},
    ]
    assert KnowledgeLibrary.compareContents(before, after) == expected
