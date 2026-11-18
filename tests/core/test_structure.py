"""Core knowledge model: shared fields, fixed facts and graph operations."""

from hashlib import sha256

import pytest

from openlibr.core import (
    DerivedExperience,
    Experience,
    ExperienceBuilder,
    FactualExperience,
    GraphExperienceBuilder,
    KnowledgeGraph,
    RelationType,
    Tag,
    TagAssociation,
    parseAssociations,
)


pytestmark = pytest.mark.unit


def test_relation_type_keeps_its_name_and_has_two_scope_levels():
    assert RelationType.__name__ == "RelationType"
    assert set(RelationType.__members__) == {"Primary", "Related"}
    assert list(RelationType) == [RelationType.Primary, RelationType.Related]


def test_tag_and_association_values_own_their_invariants():
    with pytest.raises(ValueError, match="nonempty"):
        Tag("", "name")
    with pytest.raises(ValueError, match="nonempty"):
        Tag("tag-id", "")
    tag = Tag("tag-stable", "before")
    assert tag.renamed("after") == Tag("tag-stable", "after")
    assert tag.name == "before"
    with pytest.raises(TypeError, match="Tag"):
        TagAssociation("tag-stable", RelationType.Primary, "reason")
    with pytest.raises(TypeError, match="RelationType"):
        TagAssociation(tag, "Primary", "reason")
    with pytest.raises(TypeError, match="reason"):
        TagAssociation(tag, RelationType.Primary, None)


@pytest.mark.parametrize(
    "legacyRelation",
    ["Dependency", "Association", "Aggregation", "Composition", "Generalization", "Realization"],
)
def test_removed_relation_types_are_rejected(legacyRelation):
    with pytest.raises(ValueError, match=f"Unknown relation type: {legacyRelation}"):
        parseAssociations(
            [{"tag": "example", "relation": legacyRelation, "reason": "legacy"}],
            lambda name: Tag("tag-example", name),
        )


@pytest.fixture
def description():
    return {
        "id": "example",
        "title": "Example",
        "cue": "A structural test example",
        "conclusion": "No experimental conclusion",
    }


@pytest.fixture
def facts():
    return {
        "environment": ["test"],
        "background": "Construct a typed experience",
        "process": "Initialize fields",
        "results": [("Initialized", [{"source": "run.log", "content": "ok"}])],
    }


@pytest.mark.parametrize("abstract_type", [Experience, ExperienceBuilder])
def test_abstract_contract_cannot_be_instantiated(abstract_type):
    with pytest.raises(TypeError):
        abstract_type()


def test_graph_factory_registers_both_products(description, facts):
    graph = KnowledgeGraph()
    builder = graph.createExperienceBuilder()
    desc = {key: value for key, value in description.items() if key != "id"}
    assert isinstance(builder, GraphExperienceBuilder)
    factual = builder.createFactual("f", facts, desc)
    derived = builder.createDerived("d", {**desc, "desc": "explanation"})
    assert graph.getExperience("f") is factual
    assert graph.getExperience("d") is derived
    assert isinstance(factual, FactualExperience)
    assert isinstance(derived, DerivedExperience)
    with pytest.raises(ValueError, match="already exists"):
        builder.createDerived("d", {**desc, "desc": "duplicate"})


def test_experiences_have_no_further_thoughts_and_share_editable_fields(description):
    derived = DerivedExperience(**description, desc="text")
    factual = FactualExperience(
        **description,
        environment=["test"],
        background="Background",
        process="Process",
        results=[],
    )
    for experience in (derived, factual):
        assert not hasattr(experience, "furtherThoughts")
        assert experience.title == "Example"
        assert experience.tagAssociations == []
        with pytest.raises(AttributeError):
            experience.id = "replacement"
        with pytest.raises(AttributeError):
            experience.title = "bypasses updateEditable"
        experience.updateEditable({"title": "Replacement", "cue": "New cue"})
        assert experience.title == "Replacement"
        with pytest.raises(ValueError, match="Unknown or fixed"):
            experience.updateEditable({"facts": {}})


def test_patch_is_validated_before_any_field_changes(description):
    derived = DerivedExperience(**description, desc="original")
    with pytest.raises(ValueError, match="Unknown or fixed"):
        derived.updateEditable({"title": "changed", "tagAsso": []})
    assert derived.title == "Example"
    derived.updateEditable({"desc": "revised"})
    assert derived.desc == "revised"


def test_fixed_facts_cannot_be_changed_through_input_or_read_views(description):
    environment = ["test"]
    results = [("Observed", [{"source": "results/run.log", "lines": [1, 2], "content": "x"}])]
    factual = FactualExperience(
        **description,
        environment=environment,
        background="Background",
        process="Process",
        results=results,
    )
    environment.clear()
    results[0][1][0]["lines"].clear()
    factual.environment.clear()
    factual.results[0][1][0]["lines"].append(99)
    assert factual.environment == ["test"]
    assert factual.results == [
        ("Observed", [{"source": "results/run.log", "lines": [1, 2], "content": "x"}])
    ]
    for name in ("environment", "background", "process", "results"):
        with pytest.raises(AttributeError):
            setattr(factual, name, None)


def test_associations_aggregate_existing_objects_without_exposing_list(description):
    tag = Tag("tag-example", "example")
    association = TagAssociation(tag, RelationType.Primary, "Test relationship")
    associations = [association]
    derived = DerivedExperience(**description, tagAssociations=associations)
    associations.clear()
    assert derived.tagAssociations[0] is association
    assert derived.tagAssociations[0].tag is tag
    derived.tagAssociations.clear()
    assert derived.tagAssociations == [association]


def test_graph_association_changes_are_atomic_and_return_old_tags(description, facts):
    graph = KnowledgeGraph()
    builder = graph.createExperienceBuilder()
    factual = builder.createFactual("f", facts, {key: value for key, value in description.items() if key != "id"})
    builder.createDerived("c-holder", {
        "title": "C holder", "cue": "", "conclusion": "", "desc": "",
        "tagAsso": [{"tag": "C", "relation": "Primary", "reason": "c"}],
    })
    graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("tag-A", "A"), RelationType.Primary, "a"),
        TagAssociation(Tag("tag-B", "B"), RelationType.Related, "b"),
    ], [])
    c = graph.findTag("C")
    assert c is not None
    old = graph.updateTagAssociations("f", ["A"], [
        TagAssociation(c, RelationType.Primary, "c"),
        TagAssociation(Tag("tag-N", "N"), RelationType.Primary, "n"),
    ], [TagAssociation(Tag("tag-B", "B"), RelationType.Related, "revised")])
    assert {tag.name for tag in old} == {"A", "B", "C"}
    assert {association.tag.name for association in factual.tagAssociations} == {"B", "C", "N"}
    with pytest.raises(ValueError, match="not connected"):
        graph.updateTagAssociations("f", ["missing"], [], [])
    assert {association.tag.name for association in factual.tagAssociations} == {"B", "C", "N"}


def test_derived_can_be_deleted_but_factual_experience_cannot(description, facts):
    graph = KnowledgeGraph()
    builder = graph.createExperienceBuilder()
    desc = {key: value for key, value in description.items() if key != "id"}
    builder.createFactual("f", facts, desc)
    builder.createDerived("d", {**desc, "desc": "text"})
    graph.removeExperience("d")
    assert all(experience.id != "d" for experience in graph.getExperiences())
    with pytest.raises(ValueError, match="cannot be deleted"):
        graph.removeExperience("f")


def test_to_text_is_deterministic_and_preserves_result_references(description, facts):
    factual = FactualExperience(**description, environment=facts["environment"],
                                background=facts["background"], process=facts["process"],
                                results=facts["results"])
    text = factual.toText()
    assert "id: example" in text and "results:" in text
    assert "[run.log] ok" in text
    assert factual.toText() == text


def test_get_experiences_returns_shallow_copy(description, facts):
    graph = KnowledgeGraph()
    builder = graph.createExperienceBuilder()
    desc = {key: value for key, value in description.items() if key != "id"}
    factual = builder.createFactual("f", facts, desc)
    derived = builder.createDerived("d", {**desc, "desc": "text"})

    listed = graph.getExperiences()
    assert listed == [factual, derived]
    assert listed[0] is graph.getExperience("f")
    listed.clear()
    assert graph.getExperiences() == [factual, derived]


def test_register_experience_is_atomic_and_uses_canonical_tag_objects(description):
    graph = KnowledgeGraph()
    shared = Tag("tag-shared", "shared")
    fields = {key: value for key, value in description.items() if key != "id"}
    derived = DerivedExperience(
        **fields,
        id="registered",
        desc="text",
        tagAssociations=[TagAssociation(shared, RelationType.Primary, "reason")],
    )

    assert graph.registerExperience(derived) is derived
    assert graph.getExperience("registered") is derived
    tag = graph.getAllTags()[0]
    assert tag.name == "shared"
    assert derived.tagAssociations[0].tag is tag
    assert graph.findExperiences(Tag("tag-shared", "shared")) == [derived]

    duplicate = DerivedExperience(**fields, id="registered", desc="other")
    with pytest.raises(ValueError, match="already exists"):
        graph.registerExperience(duplicate)
    assert graph.getExperiences() == [derived]

    bad = DerivedExperience(
        **fields,
        id="bad",
        desc="text",
        tagAssociations=[
            TagAssociation(Tag("tag-dupe", "dupe"), RelationType.Primary, "a"),
            TagAssociation(Tag("tag-dupe", "dupe"), RelationType.Related, "b"),
        ],
    )
    with pytest.raises(ValueError, match="Duplicate tag association"):
        graph.registerExperience(bad)
    assert all(experience.id != "bad" for experience in graph.getExperiences())
    assert all(tag.name != "dupe" for tag in graph.getAllTags())


def test_graph_allocates_globally_unique_resource_ids(description, facts):
    def expected(prefix, source):
        return f"{prefix}-{sha256(source.encode('utf-8')).hexdigest()[:8]}"

    graph = KnowledgeGraph()
    builder = graph.createExperienceBuilder()
    desc = {key: value for key, value in description.items() if key != "id"}
    first = graph.createTag("条件")
    assert first.id == expected("tag", "条件")
    builder.createFactual("factual-1", facts, desc)
    builder.createDerived("derived-1", {**desc, "desc": "text"})
    builder.createFactual("tag-2", facts, desc)
    second = graph.createTag("第二条件")
    assert second.id == expected("tag", "第二条件")
    assert second.id != first.id
    assert graph.nextResourceId("tag", "第三条件") == expected("tag", "第三条件")


def test_tag_name_is_unique_unicode_and_separate_from_identity(description):
    graph = KnowledgeGraph()
    tag = graph.createTag("条件：中文名称")
    assert tag.name == "条件：中文名称"
    assert graph.findTag("条件：中文名称") is tag
    assert graph.getTag(tag.id) is tag
    assert graph.getResource(tag.id) is tag
    with pytest.raises(ValueError, match="name already exists"):
        graph.createTag("条件：中文名称")
    other = graph.createTag("another")
    with pytest.raises(ValueError, match="name already exists"):
        graph.renameTag(other.id, "条件：中文名称")
    assert graph.getTag(other.id).name == "another"


@pytest.mark.parametrize("name,message", [
    ("two words", "whitespace"),
    ("tab\tseparated", "whitespace"),
    ("line\nbreak", "whitespace"),
    ("全角　空白", "whitespace"),
    ("标" * 33, "at most 32"),
])
def test_tag_name_format_is_validated_at_graph_boundaries(name, message):
    graph = KnowledgeGraph()
    with pytest.raises(ValueError, match=message):
        graph.createTag(name)
    with pytest.raises(ValueError, match=message):
        graph.resolveTagName(name, {})
    with pytest.raises(ValueError, match=message):
        graph.registerTag(Tag("tag-explicit", name))
    assert graph.getAllTags() == []


def test_tag_name_accepts_thirty_two_characters_and_invalid_rename_is_atomic():
    graph = KnowledgeGraph()
    name = "标" * 32
    tag = graph.createTag(name)
    assert graph.findTag(name) is tag

    with pytest.raises(ValueError, match="whitespace"):
        graph.renameTag(tag.id, "invalid name")
    assert graph.getTag(tag.id) is tag
    assert graph.findTag(name) is tag


def test_rename_preserves_identity_and_associations(description, facts):
    graph = KnowledgeGraph()
    tag = graph.createTag("before")
    derived = DerivedExperience(
        **{key: value for key, value in description.items() if key != "id"},
        id="d",
        desc="text",
        tagAssociations=[TagAssociation(tag, RelationType.Primary, "reason")],
    )
    graph.registerExperience(derived)
    renamed = graph.renameTag(tag.id, "after")
    assert renamed.id == tag.id
    assert graph.findTag("before") is None
    assert graph.findTag("after") is renamed
    assert graph.getExperience("d").tagAssociations[0].tag is renamed
    assert graph.findExperiences(tag) == [derived]
    assert graph.getResource(tag.id) is renamed


def test_experience_id_cannot_collide_with_a_tag_created_in_the_same_registration(description):
    graph = KnowledgeGraph()
    fields = {key: value for key, value in description.items() if key != "id"}
    conflict = DerivedExperience(
        **fields,
        id="tag-1",
        desc="",
        tagAssociations=[
            TagAssociation(Tag("tag-1", "new"), RelationType.Primary, "r"),
        ],
    )
    with pytest.raises(ValueError, match="Resource id already exists"):
        graph.registerExperience(conflict)
    assert graph.getExperiences() == []
    assert graph.getAllTags() == []


def test_associations_reject_two_ids_claiming_one_name(description):
    graph = KnowledgeGraph()
    fields = {key: value for key, value in description.items() if key != "id"}
    derived = DerivedExperience(
        **fields,
        id="d",
        desc="",
        tagAssociations=[
            TagAssociation(Tag("id-a", "same"), RelationType.Primary, "a"),
            TagAssociation(Tag("id-b", "same"), RelationType.Related, "b"),
        ],
    )
    with pytest.raises(ValueError, match="cannot identify two resources"):
        graph.registerExperience(derived)
    assert graph.getAllTags() == []
    assert graph.getExperiences() == []


def test_deleted_resource_ids_are_reserved_and_never_reused(description):
    graph = KnowledgeGraph()
    builder = graph.createExperienceBuilder()
    fields = {key: value for key, value in description.items() if key != "id"}
    title = "Temporary derived"
    generated = graph.nextResourceId("exp", title)
    builder.createDerived(generated, {**fields, "title": title, "desc": ""})
    graph.removeExperience(generated)
    assert graph.isResourceIdTaken(generated)
    assert graph.nextResourceId("exp", title) != generated
    with pytest.raises(ValueError, match="reserved"):
        builder.createDerived(generated, {**fields, "title": title, "desc": ""})

    builder.createDerived("tag-7", {**fields, "desc": ""})
    graph.removeExperience("tag-7")
    assert graph.isResourceIdTaken("tag-7")
    with pytest.raises(ValueError, match="reserved"):
        builder.createDerived("tag-7", {**fields, "desc": ""})


def test_pre_rename_tag_handle_detaches_by_id_and_forged_handles_do_not(description):
    graph = KnowledgeGraph()
    fields = {key: value for key, value in description.items() if key != "id"}
    tag = graph.createTag("old")
    derived = DerivedExperience(
        **fields,
        id="d",
        desc="",
        tagAssociations=[TagAssociation(tag, RelationType.Primary, "r")],
    )
    graph.registerExperience(derived)
    graph.renameTag(tag.id, "new")
    graph.updateTagAssociations("d", [Tag(tag.id, "old")], [], [])
    assert derived.tagAssociations == []

    keep = graph.createTag("keep")
    other = graph.createTag("other")
    graph.updateTagAssociations("d", [], [
        TagAssociation(keep, RelationType.Primary, "r"),
    ], [])
    with pytest.raises(ValueError, match="Unknown tag id"):
        graph.updateTagAssociations("d", [Tag("missing-id", "keep")], [], [])
    assert [item.tag for item in derived.tagAssociations] == [keep]
    with pytest.raises(ValueError, match="not connected"):
        graph.updateTagAssociations("d", [Tag(other.id, "keep")], [], [])
    assert [item.tag for item in derived.tagAssociations] == [keep]


def test_hash_ids_use_utf8_first_eight_and_share_the_exp_prefix(description, facts):
    graph = KnowledgeGraph()
    builder = graph.createExperienceBuilder()
    fields = {key: value for key, value in description.items() if key != "id"}

    tag = graph.createTag("中文条件")
    assert tag.id == f"tag-{sha256('中文条件'.encode('utf-8')).hexdigest()[:8]}"

    title = "中文标题"
    factualId = graph.nextResourceId("exp", title)
    assert factualId == f"exp-{sha256(title.encode('utf-8')).hexdigest()[:8]}"
    builder.createFactual(factualId, facts, {**fields, "title": title})

    derivedId = graph.nextResourceId("exp", title, reserved={factualId})
    assert derivedId.startswith("exp-") and derivedId != factualId
    builder.createDerived(derivedId, {**fields, "title": title, "desc": "body"})
    assert graph.getExperience(factualId).title == title
    assert graph.getExperience(derivedId).title == title


def test_hash_collision_retries_with_fresh_timestamp_and_reserved_ids(monkeypatch):
    graph = KnowledgeGraph()
    source = "碰撞标题"
    base = f"exp-{sha256(source.encode('utf-8')).hexdigest()[:8]}"
    graph.reserveResourceId(base)
    monkeypatch.setattr("openlibr.core.graph.time.time_ns", lambda: 123456789)
    expected = f"exp-{sha256((source + '123456789').encode('utf-8')).hexdigest()[:8]}"
    assert graph.nextResourceId("exp", source) == expected
    assert base != expected


def test_hash_ids_avoid_current_labels(monkeypatch, description, facts):
    graph = KnowledgeGraph()
    builder = graph.createExperienceBuilder()
    fields = {key: value for key, value in description.items() if key != "id"}
    source = "标签占位"
    base = f"exp-{sha256(source.encode('utf-8')).hexdigest()[:8]}"
    builder.createFactual("f", facts, {**fields, "title": base})
    monkeypatch.setattr("openlibr.core.graph.time.time_ns", lambda: 7)
    expected = f"exp-{sha256((source + '7').encode('utf-8')).hexdigest()[:8]}"
    assert graph.nextResourceId("exp", source) == expected

    tagSource = "标签名称占位"
    tagBase = f"tag-{sha256(tagSource.encode('utf-8')).hexdigest()[:8]}"
    graph.createTag(tagBase, id="tag-holder")
    assert graph.nextResourceId("tag", tagSource) == (
        f"tag-{sha256((tagSource + '7').encode('utf-8')).hexdigest()[:8]}"
    )


def test_rename_and_title_update_never_regenerate_ids(description, facts):
    graph = KnowledgeGraph()
    builder = graph.createExperienceBuilder()
    fields = {key: value for key, value in description.items() if key != "id"}

    tag = graph.createTag("旧名称")
    originalTagId = tag.id
    renamed = graph.renameTag(tag.id, "新名称")
    assert renamed.id == originalTagId
    assert renamed.name == "新名称"

    builder.createDerived("exp-existing", {**fields, "title": "Old title", "desc": ""})
    graph.updateExperience("exp-existing", {"title": "New title"})
    experience = graph.getExperience("exp-existing")
    assert experience.id == "exp-existing"
    assert experience.title == "New title"


def test_name_title_and_id_collisions_are_rejected_without_mutation(description, facts):
    graph = KnowledgeGraph()
    builder = graph.createExperienceBuilder()
    fields = {key: value for key, value in description.items() if key != "id"}
    builder.createFactual("f", facts, {**fields, "title": "T"})

    with pytest.raises(ValueError, match="resource id"):
        graph.createTag("f")
    assert graph.findTag("f") is None

    with pytest.raises(ValueError, match="current name/title"):
        builder.createFactual("T", facts, {**fields, "title": "Another"})
    assert all(experience.id != "T" for experience in graph.getExperiences())

    graph.createTag("name-label")
    with pytest.raises(ValueError, match="current name/title"):
        builder.createDerived("name-label", {**fields, "title": "Unique", "desc": ""})
    with pytest.raises(ValueError, match="current name/title"):
        graph.createTag("another", id="T")
    assert graph.findTag("another") is None

    tag = graph.createTag("ok")
    with pytest.raises(ValueError, match="resource id"):
        graph.renameTag(tag.id, "f")
    with pytest.raises(ValueError, match="resource id"):
        graph.renameTag(tag.id, tag.id)
    assert graph.getTag(tag.id).name == "ok"

    with pytest.raises(ValueError, match="resource id"):
        graph.updateExperience("f", {"title": "f"})
    assert graph.getExperience("f").title == "T"


def test_pending_association_registration_is_atomic(description):
    fields = {key: value for key, value in description.items() if key != "id"}
    cases = [
        ("exp-one", "Title", Tag("tag-x", "exp-one")),
        ("exp-one", "Title", Tag("Title", "new")),
    ]
    for expId, title, tag in cases:
        graph = KnowledgeGraph()
        experience = DerivedExperience(
            **{**fields, "title": title},
            id=expId,
            desc="",
            tagAssociations=[TagAssociation(tag, RelationType.Primary, "r")],
        )
        with pytest.raises(ValueError):
            graph.registerExperience(experience)
        assert graph.getExperiences() == []
        assert graph.getAllTags() == []


def test_pending_association_update_is_atomic(description, facts):
    graph = KnowledgeGraph()
    builder = graph.createExperienceBuilder()
    fields = {key: value for key, value in description.items() if key != "id"}
    builder.createFactual("f", facts, {**fields, "title": "T"})

    with pytest.raises(ValueError, match="resource id"):
        graph.updateTagAssociations(
            "f", [], [TagAssociation(Tag("tag-new", "f"), RelationType.Primary, "r")], [],
        )
    assert graph.findTag("f") is None
    assert graph.getExperience("f").tagAssociations == []

    with pytest.raises(ValueError, match="current name/title"):
        graph.updateTagAssociations(
            "f", [], [TagAssociation(Tag("T", "new"), RelationType.Primary, "r")], [],
        )
    assert graph.findTag("new") is None
    assert graph.getExperience("f").tagAssociations == []


def test_graph_factory_allocates_experience_ids_when_none(description, facts):
    graph = KnowledgeGraph()
    builder = graph.createExperienceBuilder()
    fields = {key: value for key, value in description.items() if key != "id"}
    title = "工厂生成标题"
    factual = builder.createFactual(None, facts, {**fields, "title": title})
    assert factual.id == f"exp-{sha256(title.encode('utf-8')).hexdigest()[:8]}"

    derived = builder.createDerived(
        None, {**fields, "title": title, "desc": "body"},
    )
    assert derived.id.startswith("exp-") and derived.id != factual.id
    assert graph.getExperience(derived.id) is derived

    explicit = builder.createDerived(
        "explicit-id", {**fields, "title": "Explicit", "desc": ""},
    )
    assert explicit.id == "explicit-id"
    assert graph.getExperience("explicit-id") is explicit


def test_factory_reserves_explicit_experience_id_for_pending_tags(description):
    graph = KnowledgeGraph()
    builder = graph.createExperienceBuilder()
    fields = {key: value for key, value in description.items() if key != "id"}
    tagName = "new-tag"
    expId = f"tag-{sha256(tagName.encode('utf-8')).hexdigest()[:8]}"
    derived = builder.createDerived(expId, {
        **fields, "title": "D", "desc": "",
        "tagAsso": [{"tag": tagName, "relation": "Primary", "reason": "r"}],
    })
    tag = graph.findTag(tagName)
    assert derived.id == expId
    assert tag is not None
    assert tag.id != expId
