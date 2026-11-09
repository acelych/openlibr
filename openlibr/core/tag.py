"""Tag resources and their association records."""

from dataclasses import dataclass
from enum import Enum


@dataclass(frozen=True)
class Tag:
    """A stable resource id and a unique, human-readable name.

    The id is the resource identity used by persisted associations; the name is
    an independent, unique lookup key of at most 32 non-whitespace Unicode
    characters.
    """

    id: str
    name: str


class RelationType(Enum):
    Primary = "Primary"
    Related = "Related"


@dataclass(frozen=True)
class TagAssociation:
    tag: Tag
    relation: RelationType
    reason: str
