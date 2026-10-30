"""Abstract factory and its graph-bound implementation."""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from .derived import DerivedExperience
from .experience import JsonObject
from .factual import FactualExperience, parseFacts
from .tag import RelationType, Tag, TagAssociation

if TYPE_CHECKING:
    from .graph import KnowledgeGraph


def parseAssociations(value: object) -> list[TagAssociation]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("tagAsso must be an array")
    result = []
    names = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {"tag", "relation", "reason"}:
            raise ValueError("Each tagAsso item requires tag, relation and reason")
        name, relation, reason = item["tag"], item["relation"], item["reason"]
        if not isinstance(name, str) or not name:
            raise ValueError("tagAsso.tag must be a nonempty string")
        if name in names:
            raise ValueError(f"Duplicate tag association: {name}")
        names.add(name)
        if not isinstance(relation, str):
            raise ValueError("tagAsso.relation must be a relation name")
        try:
            parsedRelation = RelationType[relation]
        except KeyError:
            raise ValueError(f"Unknown relation type: {relation}") from None
        if not isinstance(reason, str):
            raise ValueError("tagAsso.reason must be a string")
        result.append(TagAssociation(Tag(name), parsedRelation, reason))
    return result


def _editable(desc: object, *, requireTitle: bool = True, allowDesc: bool = False) -> dict[str, str]:
    if not isinstance(desc, dict):
        raise ValueError("Editable description must be a JSON object")
    allowed = {"title", "cue", "conclusion", "tagAsso"} | ({"desc"} if allowDesc else set())
    unknown = set(desc) - allowed
    if unknown:
        raise ValueError(f"Unknown editable field(s): {', '.join(sorted(unknown))}")
    values = {}
    for field in ("title", "cue", "conclusion"):
        if field in desc:
            if not isinstance(desc[field], str):
                raise ValueError(f"{field} must be a string")
            values[field] = desc[field]
        elif requireTitle and field == "title":
            raise ValueError("title is required")
    return values


class ExperienceBuilder(ABC):
    """Two-product factory interface; no generic kind dispatch or build chain."""

    @abstractmethod
    def createFactual(
        self, id: str, facts: JsonObject, desc: JsonObject
    ) -> FactualExperience:
        raise NotImplementedError

    @abstractmethod
    def createDerived(self, id: str, content: JsonObject) -> DerivedExperience:
        raise NotImplementedError


class GraphExperienceBuilder(ExperienceBuilder):
    """Implements the factory interface and references exactly one target graph."""

    _targetGraph: "KnowledgeGraph"

    def __init__(self, targetGraph: "KnowledgeGraph") -> None:
        self._targetGraph = targetGraph

    def createFactual(
        self, id: str, facts: JsonObject, desc: JsonObject
    ) -> FactualExperience:
        graph = self._targetGraph
        self._validateId(id, graph)
        parsedFacts = parseFacts(facts)
        values = _editable(desc)
        associations = parseAssociations(desc.get("tagAsso"))
        experience = FactualExperience(
            id=id,
            title=values["title"],
            cue=values.get("cue", ""),
            conclusion=values.get("conclusion", ""),
            environment=parsedFacts["environment"],
            background=parsedFacts["background"],
            process=parsedFacts["process"],
            results=parsedFacts["results"],
        )
        return self._register(graph, experience, associations)

    def createDerived(self, id: str, content: JsonObject) -> DerivedExperience:
        graph = self._targetGraph
        self._validateId(id, graph)
        if not isinstance(content, dict):
            raise ValueError("Derived content must be a JSON object")
        values = _editable(content, allowDesc=True)
        desc = content.get("desc", "")
        if not isinstance(desc, str):
            raise ValueError("desc must be a string")
        associations = parseAssociations(content.get("tagAsso"))
        experience = DerivedExperience(
            id=id,
            title=values["title"],
            cue=values.get("cue", ""),
            conclusion=values.get("conclusion", ""),
            desc=desc,
        )
        return self._register(graph, experience, associations)

    @staticmethod
    def _validateId(id: str, graph: "KnowledgeGraph") -> None:
        if not isinstance(id, str) or not id:
            raise ValueError("A nonempty experience id is required")
        if any(experience.id == id for experience in graph.getExperiences()):
            raise ValueError(f"Experience id already exists: {id}")

    @staticmethod
    def _register(graph, experience, associations):
        return graph.registerExperience(experience, associations)
