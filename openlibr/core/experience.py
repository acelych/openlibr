"""Abstract experience and shared structured fields."""

from abc import ABC, abstractmethod
from typing import TypeAlias

from .tag import TagAssociation

JsonValue: TypeAlias = (
    str | int | float | bool | None | list["JsonValue"] | dict[str, "JsonValue"]
)
JsonObject: TypeAlias = dict[str, JsonValue]


class Experience(ABC):
    """Shared state; public views cannot bypass the mutation interfaces.

    Constructors accept typed, already prepared content. JSON validation and
    registration belong to the graph-bound factory and are not implemented yet.
    Association records and their Tag references are aggregated, not copied.
    """

    def __init__(
        self,
        *,
        id: str,
        title: str,
        cue: str,
        conclusion: str,
        furtherThoughts: str,
        tagAssociations: list[TagAssociation] | None = None,
    ) -> None:
        self._id = id
        self._title = title
        self._cue = cue
        self._conclusion = conclusion
        self._furtherThoughts = furtherThoughts
        self._tagAssociations = (
            list(tagAssociations) if tagAssociations is not None else []
        )

    @property
    def id(self) -> str:
        return self._id

    @property
    def title(self) -> str:
        return self._title

    @property
    def cue(self) -> str:
        return self._cue

    @property
    def conclusion(self) -> str:
        return self._conclusion

    @property
    def furtherThoughts(self) -> str:
        return self._furtherThoughts

    @property
    def tagAssociations(self) -> list[TagAssociation]:
        return list(self._tagAssociations)

    @abstractmethod
    def toText(self) -> str:
        """Render structured content deterministically, preserving references."""
        raise NotImplementedError

    @abstractmethod
    def updateEditable(self, patch: JsonObject) -> None:
        """Validate the whole patch before replacing editable fields."""
        raise NotImplementedError
