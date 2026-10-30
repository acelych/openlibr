"""Two-file storage: round trip, cross-file identity and malformed input."""

import json

import pytest

from openlibr.core import DerivedExperience, FactualExperience, RelationType, Tag, TagAssociation
from openlibr.storage.library import KnowledgeLibrary


def test_library_round_trip_uses_only_two_jsonl_files(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    builder = library.graph.createExperienceBuilder()
    tag = Tag("condition")
    factual = builder.createFactual("f", {
        "environment": ["host"],
        "background": "bg",
        "process": "p",
        "results": [["statement", [{"source": "run.log", "lines": [1, 2], "content": "observed"}]]],
    }, {"title": "Fact", "cue": "cue", "conclusion": "conclusion"})
    library.graph.updateTagAssociations(
        "f", [], [TagAssociation(tag, RelationType.Association, "reason")], []
    )
    builder.createDerived("d", {
        "title": "Derived", "cue": "dc", "conclusion": "conditional", "desc": "## Body",
        "tagAsso": [{"tag": "condition", "relation": "Association", "reason": "same tag"}],
    })
    library.save()
    assert {path.name for path in library.root.iterdir()} == {"fact.jsonl", "deriv.jsonl"}

    loaded = KnowledgeLibrary(library.root)
    assert [type(experience) for experience in loaded.graph.getExperiences()] == [
        FactualExperience, DerivedExperience
    ]
    assert loaded.graph.getExperience("f").results == [
        ("statement", [{"source": "run.log", "lines": [1, 2], "content": "observed"}])
    ]
    assert loaded.graph.getExperience("d").desc == "## Body"
    tags = loaded.graph.getAllTags()
    assert {tag.name for tag in tags} == {"condition"}
    canonical = next(tag for tag in tags if tag.name == "condition")
    assert loaded.graph.getExperience("f").tagAssociations[0].tag is canonical
    assert loaded.graph.getExperience("d").tagAssociations[0].tag is canonical
    assert {experience.id for experience in loaded.graph.findExperiences(Tag("condition"))} == {"f", "d"}


def test_cross_file_duplicate_ids_are_rejected(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    body = {
        "title": "T", "cue": "", "conclusion": "", "tagAsso": [],
        "desc": "",
    }
    (root / "fact.jsonl").write_text(json.dumps({"same": {
        "title": "T", "cue": "", "conclusion": "", "tagAsso": [],
        "facts": {"environment": [], "background": "", "process": "", "results": []},
    }}) + "\n")
    (root / "deriv.jsonl").write_text(json.dumps({"same": body}) + "\n")
    with pytest.raises(ValueError, match="Duplicate experience id"):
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
