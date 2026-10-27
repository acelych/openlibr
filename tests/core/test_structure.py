"""Check UML construction boundaries rather than pretending stubs work."""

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
        "furtherThoughts": "No specialized derived schema assumed",
    }


@pytest.mark.parametrize("abstract_type", [Experience, ExperienceBuilder])
def test_abstract_contract_cannot_be_instantiated(abstract_type):
    with pytest.raises(TypeError):
        abstract_type()


def test_graph_factory_returns_graph_bound_product():
    graph = KnowledgeGraph()
    builder = graph.createExperienceBuilder()
    assert isinstance(builder, GraphExperienceBuilder)
    assert builder._targetGraph is graph
    with pytest.raises(NotImplementedError):
        builder.createDerived("example", {})


def test_concrete_experiences_inherit_shared_state(description):
    derived = DerivedExperience(**description)
    factual = FactualExperience(
        **description,
        environment=["test"],
        background="Construct a typed experience",
        process="Initialize fields",
        results=[("Initialized", [{"script": "scripts/check.py"}])],
    )
    for experience in (derived, factual):
        assert isinstance(experience, Experience)
        for field, value in description.items():
            assert getattr(experience, field) == value
        assert experience.tagAssociations == []
        with pytest.raises(AttributeError):
            experience.id = "replacement"
        with pytest.raises(AttributeError):
            experience.title = "bypasses updateEditable"
        with pytest.raises(NotImplementedError):
            experience.toText()
        with pytest.raises(NotImplementedError):
            experience.updateEditable({"title": "replacement"})


def test_fixed_facts_cannot_be_changed_through_input_or_read_views(description):
    environment = ["test"]
    results = [("Observed", [{"file": "results/run.log", "lines": [1, 2]}])]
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
        ("Observed", [{"file": "results/run.log", "lines": [1, 2]}])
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


def test_graph_containers_share_nodes_but_not_list_instances(description):
    graph = KnowledgeGraph()
    other = KnowledgeGraph()
    tag = Tag("example")
    derived = DerivedExperience(**description)
    # Populate the structural fixture directly: factory registration is not
    # implemented. This checks ownership, not a working graph-write API.
    graph._tags.append(tag)
    graph._experiences.append(derived)
    graph._tagToExperiences[tag] = [derived]
    assert graph._experiences is not graph._tagToExperiences[tag]
    assert graph.findExperiences(Tag("example"))[0] is derived
    graph.findExperiences(tag).clear()
    graph.getAllTags().clear()
    assert graph.getAllTags() == [tag]
    assert graph.findExperiences(tag) == [derived]
    assert other.getAllTags() == []
    assert other._experiences == []
    assert other._tagToExperiences == {}
    with pytest.raises(KeyError):
        other.findExperiences(tag)
