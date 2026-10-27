"""Abstract factory and its graph-bound implementation."""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from .derived import DerivedExperience
from .experience import JsonObject
from .factual import FactualExperience

if TYPE_CHECKING:
    from .graph import KnowledgeGraph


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
    """Implements the factory interface and references exactly one target graph.

    Creation must eventually validate and register all graph connections before
    publishing a product. These methods do not yet implement that operation.
    """

    _targetGraph: "KnowledgeGraph"

    def __init__(self, targetGraph: "KnowledgeGraph") -> None:
        self._targetGraph = targetGraph

    def createFactual(
        self, id: str, facts: JsonObject, desc: JsonObject
    ) -> FactualExperience:
        raise NotImplementedError

    def createDerived(self, id: str, content: JsonObject) -> DerivedExperience:
        raise NotImplementedError
