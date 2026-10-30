"""Core knowledge model: shared fields, fixed facts and graph operations."""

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
        builder.createDerived("d", {**description, "desc": "duplicate"})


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
    tag = Tag("example")
    association = TagAssociation(tag, RelationType.Association, "Test relationship")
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
        "tagAsso": [{"tag": "C", "relation": "Association", "reason": "c"}],
    })
    graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("A"), RelationType.Association, "a"),
        TagAssociation(Tag("B"), RelationType.Dependency, "b"),
    ], [])
    old = graph.updateTagAssociations("f", ["A"], [
        TagAssociation(Tag("C"), RelationType.Association, "c"),
        TagAssociation(Tag("N"), RelationType.Association, "n"),
    ], [TagAssociation(Tag("B"), RelationType.Generalization, "revised")])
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
    shared = Tag("shared")
    fields = {key: value for key, value in description.items() if key != "id"}
    derived = DerivedExperience(
        **fields,
        id="registered",
        desc="text",
        tagAssociations=[TagAssociation(shared, RelationType.Association, "reason")],
    )

    assert graph.registerExperience(derived) is derived
    assert graph.getExperience("registered") is derived
    tag = graph.getAllTags()[0]
    assert tag.name == "shared"
    assert derived.tagAssociations[0].tag is tag
    assert graph.findExperiences(Tag("shared")) == [derived]

    duplicate = DerivedExperience(**fields, id="registered", desc="other")
    with pytest.raises(ValueError, match="already exists"):
        graph.registerExperience(duplicate)
    assert graph.getExperiences() == [derived]

    bad = DerivedExperience(
        **fields,
        id="bad",
        desc="text",
        tagAssociations=[
            TagAssociation(Tag("dupe"), RelationType.Association, "a"),
            TagAssociation(Tag("dupe"), RelationType.Dependency, "b"),
        ],
    )
    with pytest.raises(ValueError, match="Duplicate tag association"):
        graph.registerExperience(bad)
    assert all(experience.id != "bad" for experience in graph.getExperiences())
    assert all(tag.name != "dupe" for tag in graph.getAllTags())
