"""Tag association objects from DATA.md's core UML model."""

from dataclasses import dataclass
from enum import Enum


@dataclass(frozen=True)
class Tag:
    name: str


class RelationType(Enum):
    Dependency = "Dependency"
    Association = "Association"
    Aggregation = "Aggregation"
    Composition = "Composition"
    Generalization = "Generalization"
    Realization = "Realization"


@dataclass(frozen=True)
class TagAssociation:
    tag: Tag
    relation: RelationType
    reason: str
