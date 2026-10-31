from __future__ import annotations

from pathlib import Path

import pytest

from openlibr.storage.library import KnowledgeLibrary
from libview.library import GitMetadata, LibraryReader
from libview.runs import loadConfig
from .conftest import buildContents, git, initLibraryGit, writeConfig, writeLibrary


@pytest.mark.unit
def test_tag_rename_is_updated_name_field(tmp_path):
    before, after, tagId, expIds = buildContents()
    reader = LibraryReader()
    changes = reader.changes(before, after)
    byId = {item["id"]: item for item in changes}
    assert tagId in byId
    change = byId[tagId]
    assert change["kind"] == "tag"
    assert change["change"] == "updated"
    assert change["fields"] == ["name"]
    assert change["before"]["title"] == "alpha"
    assert change["after"]["title"] == "beta"
    assert change["before"]["fields"]["name"] == "alpha"
    assert change["after"]["fields"]["name"] == "beta"


@pytest.mark.unit
def test_strict_jsonl_is_not_silently_skipped(tmp_path):
    before, after, _, _ = buildContents()
    broken = dict(after)
    broken["fact.jsonl"] = "{not-json}\n"
    reader = LibraryReader()
    graph, error = reader.graphForContents(broken)
    assert graph is None
    assert error is not None
    assert "Invalid" in error


@pytest.mark.unit
def test_disk_sampling_compares_global_metadata_and_does_not_cache_transition(tmp_path, monkeypatch):
    before, after, tagId, _ = buildContents()
    library = tmp_path / "library"
    writeLibrary(library, before)
    config = writeConfig(tmp_path, library)
    binding = loadConfig(config.configFile)
    reader = LibraryReader()
    first = reader.readDisk(binding)
    assert first.consistent is True
    assert first.graph is not None
    assert first.graph.getTag(tagId).name == "alpha"

    (library / "fact.jsonl").write_text(after["fact.jsonl"], encoding="utf-8")
    original = LibraryReader._readFile

    def readAndChangeTag(path):
        text, issues, changed, valid = original(path)
        if path.name == "tag.jsonl":
            (library / "tag.jsonl").write_text(after["tag.jsonl"], encoding="utf-8")
        return text, issues, changed, valid

    monkeypatch.setattr(LibraryReader, "_readFile", staticmethod(readAndChangeTag))
    transition = reader.readDisk(binding)
    assert transition.consistent is False
    assert any("changed during sampling" in issue for issue in transition.issues)

    monkeypatch.setattr(LibraryReader, "_readFile", staticmethod(original))
    settled = reader.readDisk(binding)
    assert settled.consistent is True
    assert settled.graph is not None
    assert settled.graph.getTag(tagId).name == "beta"


@pytest.mark.unit
def test_tag_relation_change_is_visible_in_relations_field(tmp_path):
    from openlibr.core.tag import TagAssociation

    library = KnowledgeLibrary(tmp_path / "seed")
    tag = library.graph.createTag("alpha")
    experience = library.graph.createExperienceBuilder().createDerived(
        None,
        {
            "title": "derived one",
            "cue": "cue",
            "conclusion": "conclusion",
            "desc": "description",
            "tagAsso": [{"tag": "alpha", "relation": "Association", "reason": "old reason"}],
        },
    )
    before = library.serialize()
    association = library.graph.getExperience(experience.id).tagAssociations[0]
    library.graph.updateTagAssociations(
        experience.id, [], [],
        [TagAssociation(tag, association.relation, "new reason")],
    )
    after = library.serialize()
    changes = LibraryReader().changes(before, after)
    tagChange = next(
        item for item in changes if item["kind"] == "tag" and item["id"] == tag.id
    )
    assert tagChange["change"] == "updated"
    assert "relations" in tagChange["fields"]
    assert tagChange["before"]["fields"]["members"] == [experience.id]
    assert tagChange["after"]["fields"]["members"] == [experience.id]
    assert tagChange["before"]["fields"]["relations"][0]["reason"] == "old reason"
    assert tagChange["after"]["fields"]["relations"][0]["reason"] == "new reason"
    assert all(item["fields"] for item in changes if item["change"] == "updated")


@pytest.mark.integration
def test_working_changes_compare_head_to_disk(tmp_path):
    before, after, _, _ = buildContents()
    library = tmp_path / "library"
    writeLibrary(library, before)
    initLibraryGit(library)
    writeLibrary(library, after)
    config = writeConfig(tmp_path, library)
    reader = LibraryReader()
    binding = loadConfig(config.configFile)
    disk = reader.readDisk(binding)
    assert disk.consistent
    assert disk.head is not None
    headContents = GitMetadata(library).readKnowledgeAt(disk.head)
    changes = reader.changes(headContents, disk.contents)
    assert any(item["kind"] == "tag" and item["fields"] == ["name"] for item in changes)


@pytest.mark.integration
def test_history_root_commit_and_own_repository(tmp_path):
    before, after, _, _ = buildContents()
    library = tmp_path / "library"
    writeLibrary(library, before)
    initLibraryGit(library)
    writeLibrary(library, after)
    git(library, "add", "--", "tag.jsonl", "fact.jsonl", "deriv.jsonl")
    git(library, "commit", "--quiet", "-m", "second")
    config = writeConfig(tmp_path, library)
    binding = loadConfig(config.configFile)
    reader = LibraryReader()
    items, total, head = GitMetadata(library).listCommits(0, 10)
    assert total == 2
    assert items[0]["parent"] == items[1]["hash"]
    rootCommit = items[1]
    assert rootCommit["parent"] is None
    rootDetail = reader.commitDetail(binding, rootCommit["hash"])
    assert rootDetail["commit"]["parent"] is None
    assert rootDetail["changes"]
    assert all(item["change"] == "added" for item in rootDetail["changes"])
    assert rootDetail["patch"]
    latest = reader.commitDetail(binding, head)
    assert any(item["kind"] == "tag" and item["fields"] == ["name"] for item in latest["changes"])


@pytest.mark.integration
def test_nested_library_does_not_read_parent_git_history(tmp_path):
    parent = tmp_path / "parent"
    parent.mkdir()
    git(parent, "init", "--quiet")
    (parent / "README").write_text("parent\n", encoding="utf-8")
    git(parent, "add", "--", "README")
    git(parent, "commit", "--quiet", "-m", "parent commit")
    library = parent / "library"
    before, _, _, _ = buildContents()
    writeLibrary(library, before)
    config = writeConfig(tmp_path, library)
    binding = loadConfig(config.configFile)
    info = GitMetadata(library).info()
    assert info["available"] is False
    assert info["head"] is None
    items, total, head = GitMetadata(library).listCommits(0, 10)
    assert items == []
    assert total == 0
    assert head is None
    disk = LibraryReader().readDisk(binding)
    assert disk.head is None
    assert disk.graph is not None
