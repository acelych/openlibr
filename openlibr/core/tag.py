"""Tag resources and their association records."""

from dataclasses import dataclass
from enum import Enum


@dataclass(frozen=True)
class Tag:
    """A stable resource id and a unique, human-readable name.

    The id is the resource identity used by persisted associations; the name is
    an independent, unique lookup key of at most 32 non-whitespace Unicode
    characters. Name formatting and cross-resource uniqueness remain graph
    validations; this value only owns its identity invariant.
    """

    id: str
    name: str

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("Tag ids must be nonempty strings")
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("Tag names must be nonempty strings")

    def renamed(self, name: str) -> "Tag":
        """Return the same resource identity with a replacement name."""
        return Tag(self.id, name)


class RelationType(Enum):
    Primary = "Primary"
    Related = "Related"


@dataclass(frozen=True)
class TagAssociation:
    """One canonical tag reference, relation and justification."""

    tag: Tag
    relation: RelationType
    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.tag, Tag):
            raise TypeError("A tag association requires a Tag")
        if not isinstance(self.relation, RelationType):
            raise TypeError("A tag association requires a RelationType")
        if not isinstance(self.reason, str):
            raise TypeError("A tag association reason must be a string")
