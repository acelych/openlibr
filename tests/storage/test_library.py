"""Three-file storage: round trip, cross-file identity and malformed input."""

import json
import os
import socket
import subprocess

import pytest

from openlibr.core import DerivedExperience, FactualExperience, RelationType, Tag, TagAssociation
from openlibr.storage.library import KnowledgeLibrary, LibraryGitError


pytestmark = pytest.mark.unit


def test_library_round_trip_uses_only_three_jsonl_files(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    builder = library.graph.createExperienceBuilder()
    tag = Tag("tag-condition", "condition")
    factual = builder.createFactual("f", {
        "environment": ["host"],
        "background": "bg",
        "process": "p",
        "results": [["statement", [{"source": "run.log", "lines": [1, 2], "content": "observed"}]]],
    }, {"title": "Fact", "cue": "cue", "conclusion": "conclusion"})
    library.graph.updateTagAssociations(
        "f", [], [TagAssociation(tag, RelationType.Primary, "reason")], []
    )
    builder.createDerived("d", {
        "title": "Derived", "cue": "dc", "conclusion": "conditional", "desc": "## Body",
        "tagAsso": [{"tag": "condition", "relation": "Primary", "reason": "same tag"}],
    })
    library.save()
    assert {path.name for path in library.root.iterdir()} == {
        "tag.jsonl", "fact.jsonl", "deriv.jsonl",
    }

    tagLines = (library.root / "tag.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in tagLines] == [
        {"tag-condition": {"name": "condition"}}
    ]
    factBody = json.loads((library.root / "fact.jsonl").read_text(encoding="utf-8"))
    assert factBody["f"]["tagAsso"][0]["tag"] == "tag-condition"

    loaded = KnowledgeLibrary(library.root)
    assert [type(experience) for experience in loaded.graph.getExperiences()] == [
        FactualExperience, DerivedExperience
    ]
    assert loaded.graph.getExperience("f").results == [
        ("statement", [{"source": "run.log", "lines": [1, 2], "content": "observed"}])
    ]
    assert loaded.graph.getExperience("d").desc == "## Body"
    tags = loaded.graph.getAllTags()
    assert {(tag.id, tag.name) for tag in tags} == {("tag-condition", "condition")}
    canonical = loaded.graph.getTag("tag-condition")
    assert loaded.graph.findTag("condition") is canonical
    assert loaded.graph.getExperience("f").tagAssociations[0].tag is canonical
    assert loaded.graph.getExperience("d").tagAssociations[0].tag is canonical
    assert {
        experience.id
        for experience in loaded.graph.findExperiences(canonical)
    } == {"f", "d"}


def test_primary_and_related_associations_persist_with_reason(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    library.graph.createExperienceBuilder().createFactual("f", {
        "environment": [], "background": "", "process": "", "results": [],
    }, {"title": "T", "cue": "", "conclusion": ""})
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("tag-primary", "primary"), RelationType.Primary, "belongs to the scope"),
        TagAssociation(Tag("tag-related", "related"), RelationType.Related, "context only"),
    ], [])
    library.save()

    loaded = KnowledgeLibrary(library.root)
    associations = {
        association.tag.name: (association.relation, association.reason)
        for association in loaded.graph.getExperience("f").tagAssociations
    }
    assert associations == {
        "primary": (RelationType.Primary, "belongs to the scope"),
        "related": (RelationType.Related, "context only"),
    }


def test_loading_never_generates_tag_ids_and_keeps_orphans(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    (root / "tag.jsonl").write_text(
        json.dumps({"tag-42": {"name": "条件"}}) + "\n",
        encoding="utf-8",
    )
    library = KnowledgeLibrary(root)
    tag = library.graph.getTag("tag-42")
    assert tag == Tag("tag-42", "条件")
    assert library.graph.findTag("条件") == tag
    assert library.graph.findExperiences(tag) == []
    library.save()
    assert json.loads((root / "tag.jsonl").read_text(encoding="utf-8")) == {
        "tag-42": {"name": "条件"}
    }


def test_rename_preserves_id_and_associations_across_reload(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    library.graph.createExperienceBuilder().createFactual("f", {
        "environment": [], "background": "", "process": "", "results": [],
    }, {"title": "T", "cue": "", "conclusion": ""})
    original = library.graph.createTag("旧名称")
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(original, RelationType.Related, "reason"),
    ], [])
    renamed = library.graph.renameTag(original.id, "新名称")
    assert renamed.id == original.id
    assert library.graph.findTag("旧名称") is None
    assert library.graph.findTag("新名称") is renamed
    assert library.graph.getExperience("f").tagAssociations[0].tag is renamed
    library.save()

    loaded = KnowledgeLibrary(library.root)
    tag = loaded.graph.getTag(original.id)
    assert tag.name == "新名称"
    assert loaded.graph.getExperience("f").tagAssociations[0].tag is tag


def test_tag_and_experience_ids_share_one_global_space(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    tag = library.graph.createTag("first")
    with pytest.raises(ValueError, match="id already exists"):
        library.graph.createExperienceBuilder().createFactual(tag.id, {
            "environment": [], "background": "", "process": "", "results": [],
        }, {"title": "T", "cue": "", "conclusion": ""})
    with pytest.raises(ValueError, match="Resource id already exists"):
        library.graph.createTag("second", id=tag.id)


def test_unknown_tag_reference_in_stored_association_is_rejected(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    (root / "tag.jsonl").write_text("", encoding="utf-8")
    (root / "fact.jsonl").write_text(json.dumps({"f": {
        "title": "T", "cue": "", "conclusion": "",
        "tagAsso": [{"tag": "tag-missing", "relation": "Primary", "reason": "r"}],
        "facts": {"environment": [], "background": "", "process": "", "results": []},
    }}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unknown tag id: tag-missing"):
        KnowledgeLibrary(root)


def test_cross_file_duplicate_ids_are_rejected(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    body = {
        "title": "T", "cue": "", "conclusion": "", "tagAsso": [],
        "desc": "",
    }
    (root / "tag.jsonl").write_text(json.dumps({"same": {"name": "tag"}}) + "\n")
    (root / "fact.jsonl").write_text(json.dumps({"same": {
        "title": "T", "cue": "", "conclusion": "", "tagAsso": [],
        "facts": {"environment": [], "background": "", "process": "", "results": []},
    }}) + "\n")
    (root / "deriv.jsonl").write_text(json.dumps({"same": body}) + "\n")
    with pytest.raises(ValueError, match="Duplicate"):
        KnowledgeLibrary(root)


@pytest.mark.parametrize("line,message", [
    ("not JSON", "Invalid JSON"),
    ('{"a": {}, "b": {}}', "exactly one"),
])
def test_malformed_jsonl_reports_location(tmp_path, line, message):
    root = tmp_path / "library"
    root.mkdir()
    (root / "fact.jsonl").write_text(line + "\n")
    with pytest.raises(ValueError, match=message):
        KnowledgeLibrary(root)


def test_malformed_tag_record_is_rejected(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    (root / "tag.jsonl").write_text('{"tag-1": {"title": "wrong"}}\n')
    with pytest.raises(ValueError, match="exactly name"):
        KnowledgeLibrary(root)


@pytest.mark.parametrize("name,message", [
    ("invalid name", "whitespace"),
    ("x" * 33, "at most 32"),
])
def test_loading_rejects_invalid_tag_name(tmp_path, name, message):
    root = tmp_path / "library"
    root.mkdir()
    (root / "tag.jsonl").write_text(
        json.dumps({"tag-1": {"name": name}}) + "\n", encoding="utf-8",
    )
    with pytest.raises(ValueError, match=message):
        KnowledgeLibrary(root)


def _commit(library, message):
    library.save()
    marker = library.finalizeIteration({
        "baseVersion": library.version(),
        "snapshot": library.serialize(),
        "message": message,
    })
    assert marker["commit"]
    return marker["commit"]


@pytest.mark.integration
def test_committed_deleted_and_cross_kind_ids_are_reserved_across_reload(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    builder = library.graph.createExperienceBuilder()
    fields = {"title": "D", "cue": "", "conclusion": "", "desc": ""}
    builder.createDerived("derived-5", dict(fields))
    _commit(library, "derived-5")
    library.graph.removeExperience("derived-5")
    _commit(library, "delete derived-5")

    builder.createDerived("tag-7", dict(fields))
    _commit(library, "tag-7 as experience")
    library.graph.removeExperience("tag-7")
    _commit(library, "delete tag-7 experience")

    reloaded = KnowledgeLibrary(library.root)
    assert reloaded.graph.isResourceIdTaken("derived-5")
    assert reloaded.graph.isResourceIdTaken("tag-7")
    generated = reloaded.graph.nextResourceId("exp", "D")
    assert not reloaded.graph.isResourceIdTaken(generated)
    with pytest.raises(ValueError, match="reserved"):
        reloaded.graph.createExperienceBuilder().createDerived("derived-5", dict(fields))


def _write_knowledge(root, tags, facts, derived):
    root.mkdir()
    (root / "tag.jsonl").write_text(
        "".join(json.dumps(record) + "\n" for record in tags), encoding="utf-8",
    )
    (root / "fact.jsonl").write_text(
        "".join(json.dumps(record) + "\n" for record in facts), encoding="utf-8",
    )
    (root / "deriv.jsonl").write_text(
        "".join(json.dumps(record) + "\n" for record in derived), encoding="utf-8",
    )


def _fact_body(title):
    return {
        "title": title, "cue": "", "conclusion": "", "tagAsso": [],
        "facts": {"environment": [], "background": "", "process": "", "results": []},
    }


def _derived_body(title):
    return {
        "title": title, "cue": "", "conclusion": "", "tagAsso": [], "desc": "",
    }


def test_loading_rejects_tag_name_equal_to_a_later_experience_id(tmp_path):
    root = tmp_path / "library"
    _write_knowledge(
        root,
        [{"tag-x": {"name": "f"}}],
        [{"f": _fact_body("T")}],
        [],
    )
    with pytest.raises(ValueError, match="current name/title"):
        KnowledgeLibrary(root)


def test_loading_rejects_experience_title_equal_to_a_resource_id(tmp_path):
    root = tmp_path / "library"
    _write_knowledge(
        root,
        [{"tag-x": {"name": "标签"}}],
        [{"f": _fact_body("tag-x")}],
        [],
    )
    with pytest.raises(ValueError, match="must not equal a resource id"):
        KnowledgeLibrary(root)


@pytest.mark.parametrize("factId,factTitle,derivedId,derivedTitle", [
    ("a", "later", "later", "D"),
    ("later", "T", "b", "later"),
])
def test_loading_rejects_future_id_label_matches_in_both_directions(
    tmp_path, factId, factTitle, derivedId, derivedTitle,
):
    root = tmp_path / "library"
    _write_knowledge(
        root,
        [],
        [{factId: _fact_body(factTitle)}],
        [{derivedId: _derived_body(derivedTitle)}],
    )
    with pytest.raises(ValueError):
        KnowledgeLibrary(root)


def _associated_fact_body(title="T", tagAsso=None):
    body = _fact_body(title)
    body["tagAsso"] = tagAsso or []
    return body


def _snapshot(tagBody=None, factBody=None, derivedBody=None):
    return {
        "tag.jsonl": (
            "".join(json.dumps(record) + "\n" for record in tagBody or [])
        ),
        "fact.jsonl": (
            "".join(json.dumps(record) + "\n" for record in factBody or [])
        ),
        "deriv.jsonl": (
            "".join(json.dumps(record) + "\n" for record in derivedBody or [])
        ),
    }


def test_parse_contents_builds_read_only_graph_without_io_or_current_graph(tmp_path):
    """Unit: snapshot parsing is pure and never touches the live library."""
    library = KnowledgeLibrary(tmp_path / "absent")
    contents = _snapshot(
        [{"tag-1": {"name": "条件"}}],
        [{"f": _associated_fact_body("F", [
            {"tag": "tag-1", "relation": "Primary", "reason": "same"},
        ])}],
        [{"d": _derived_body("D")}],
    )
    graph = library.parseContents(contents)

    assert [type(experience) for experience in graph.getExperiences()] == [
        FactualExperience, DerivedExperience,
    ]
    tag = graph.getTag("tag-1")
    assert tag.name == "条件"
    assert graph.getExperience("f").tagAssociations[0].tag is tag
    assert graph.getExperience("d").tagAssociations == []
    assert library.graph.getAllTags() == []
    assert library.graph.getExperiences() == []
    assert not (tmp_path / "absent").exists()


def test_resource_ids_uses_the_same_strict_parse_as_reload(tmp_path):
    """Unit: resourceIds mirrors the ids produced by parseContents/reload."""
    library = KnowledgeLibrary(tmp_path / "library")
    contents = _snapshot(
        [{"tag-1": {"name": "tag"}}],
        [{"f": _associated_fact_body("F")}],
        [{"d": _derived_body("D")}],
    )
    assert library.resourceIds(contents) == {"tag-1", "f", "d"}

    library.install(contents)
    reloaded = KnowledgeLibrary(library.root)
    assert library.resourceIds(reloaded.contents()) == {"tag-1", "f", "d"}


def test_compare_contents_reports_created_updated_deleted_and_tag_changes():
    """Unit: snapshot comparison uses the same change definitions as history."""
    before = _snapshot(
        [{"tag-1": {"name": "旧名"}}],
        [{"f": _associated_fact_body("F", [
            {"tag": "tag-1", "relation": "Primary", "reason": "r"},
        ])}],
        [{"d": _derived_body("D")}],
    )
    after = _snapshot(
        [{"tag-1": {"name": "新名"}}, {"tag-2": {"name": "new"}}],
        [{"f": _associated_fact_body("F", [
            {"tag": "tag-2", "relation": "Related", "reason": "r2"},
        ])}, {"f2": _associated_fact_body("F2")}],
        [],
    )

    assert KnowledgeLibrary.compareContents(before, after) == [
        {"kind": "experience", "id": "d", "change": "deleted"},
        {"kind": "experience", "id": "f", "change": "updated"},
        {"kind": "experience", "id": "f2", "change": "created"},
        {"kind": "tag", "id": "tag-1", "name": "新名", "change": "updated"},
        {"kind": "tag", "id": "tag-2", "name": "new", "change": "created"},
    ]
    assert KnowledgeLibrary.compareContents(after, after) == []


def test_compare_contents_honors_visible_and_rejects_invalid_input():
    """Unit: comparison reuses strict parsing, visibility and input checks."""
    before = _snapshot(
        [{"tag-shared": {"name": "shared"}}],
        [],
        [{"secret": {**_derived_body("Secret"), "tagAsso": [
            {"tag": "tag-shared", "relation": "Primary", "reason": "hidden"},
        ]}}],
    )
    after = _snapshot(
        [{"tag-shared": {"name": "renamed"}}],
        [],
        [{"secret": {**_derived_body("Secret 2"), "tagAsso": [
            {"tag": "tag-shared", "relation": "Primary", "reason": "hidden"},
        ]}}],
    )
    visible = lambda experience: experience.id != "secret"
    assert KnowledgeLibrary.compareContents(before, after, visible=visible) == []

    with pytest.raises(TypeError, match="callable"):
        KnowledgeLibrary.compareContents(before, after, visible=True)
    with pytest.raises(ValueError, match="exactly the three"):
        KnowledgeLibrary.compareContents({"tag.jsonl": ""}, after)
    with pytest.raises(ValueError, match="Invalid JSON"):
        KnowledgeLibrary.compareContents(
            after, {**after, "fact.jsonl": "not JSON\n"},
        )


@pytest.mark.parametrize("contents,message", [
    ({"tag.jsonl": "", "fact.jsonl": ""}, "exactly the three"),
    ({**{"tag.jsonl": "", "fact.jsonl": "", "deriv.jsonl": ""}, "extra": ""},
     "exactly the three"),
    ({"tag.jsonl": "", "fact.jsonl": "", "deriv.jsonl": b""}, "must be text"),
    (None, "exactly the three"),
])
def test_parse_contents_rejects_invalid_snapshot_shape(tmp_path, contents, message):
    """Unit: exactly three text-valued JSONL snapshots are required."""
    library = KnowledgeLibrary(tmp_path / "library")
    with pytest.raises(ValueError, match=message):
        library.parseContents(contents)


@pytest.mark.parametrize("contents,message", [
    (_snapshot(factBody=[{"f": "not a record"}]), "must be a JSON object"),
    ({"tag.jsonl": "", "fact.jsonl": "not JSON\n", "deriv.jsonl": ""},
     "Invalid JSON"),
    (_snapshot(
        [{"tag-1": {"name": "tag"}}],
        [{"tag-1": _associated_fact_body("T")}],
    ), "Duplicate"),
    (_snapshot(factBody=[{"f": _associated_fact_body("T", [
        {"tag": "tag-missing", "relation": "Primary", "reason": "r"},
    ])}]), "unknown tag id"),
])
def test_resource_ids_rejects_invalid_snapshots_instead_of_skipping(
    tmp_path, contents, message,
):
    """Unit: id extraction applies the strict parse and never skips a record."""
    library = KnowledgeLibrary(tmp_path / "library")
    with pytest.raises(ValueError, match=message):
        library.resourceIds(contents)


@pytest.mark.integration
def test_historical_id_extraction_rejects_invalid_committed_record(tmp_path):
    """Integration: history scanning reuses the strict snapshot parse."""
    root = tmp_path / "library"
    root.mkdir()
    (root / "tag.jsonl").write_text("", encoding="utf-8")
    (root / "fact.jsonl").write_text('{"f": {}}\n', encoding="utf-8")
    (root / "deriv.jsonl").write_text("", encoding="utf-8")
    environment = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    for args in (
        ("init", "--quiet"),
        ("add", "--", "tag.jsonl", "fact.jsonl", "deriv.jsonl"),
        ("commit", "--quiet", "-m", "invalid", "--",
         "tag.jsonl", "fact.jsonl", "deriv.jsonl"),
    ):
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, env=environment,
        )
        assert result.returncode == 0, result.stderr
    (root / "fact.jsonl").write_text("", encoding="utf-8")

    with pytest.raises(ValueError, match="must contain"):
        KnowledgeLibrary(root)


def _committed_fact_library(tmp_path, expId="f"):
    library = KnowledgeLibrary(tmp_path / "library")
    library.graph.createExperienceBuilder().createFactual(expId, {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": f"Title {expId}", "cue": "C", "conclusion": "X"})
    _commit(library, "c1")
    return library


@pytest.mark.integration
def test_worktree_symlink_is_rejected_without_reading_or_writing_target(tmp_path):
    library = _committed_fact_library(tmp_path)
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


@pytest.mark.integration
def test_dangling_worktree_symlink_is_rejected_instead_of_empty(tmp_path):
    library = _committed_fact_library(tmp_path)
    missing = library.root / "missing.jsonl"
    target = library.root / "fact.jsonl"
    target.unlink()
    target.symlink_to(missing)

    with pytest.raises(LibraryGitError, match="symlink, not a regular file"):
        KnowledgeLibrary(library.root)
    assert not missing.exists()
    assert target.is_symlink()


def test_worktree_fifo_is_rejected_without_opening_it(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    os.mkfifo(root / "fact.jsonl")

    with pytest.raises(LibraryGitError, match="FIFO, not a regular file"):
        KnowledgeLibrary(root)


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
