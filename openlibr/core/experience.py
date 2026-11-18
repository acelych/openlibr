"""Abstract experience and shared editable fields."""

from abc import ABC, abstractmethod
from typing import TypeAlias

from .tag import TagAssociation

JsonValue: TypeAlias = str | int | float | bool | None | list["JsonValue"] | dict[str, "JsonValue"]
JsonObject: TypeAlias = dict[str, JsonValue]


class Experience(ABC):
    """Shared state; public views cannot bypass the mutation interfaces.

    Constructors accept typed, already prepared content. JSON validation and
    registration belong to the graph-bound factory. Association records and
    their Tag references are aggregated, not copied. There is no separate
    further-thoughts field: editable understanding lives in ``conclusion`` for
    both subclasses, and derived experiences may additionally use ``desc``.
    """

    _editableFields = frozenset({"title", "cue", "conclusion"})

    def __init__(
        self,
        *,
        id: str,
        title: str,
        cue: str,
        conclusion: str,
        tagAssociations: list[TagAssociation] | None = None,
    ) -> None:
        self._id = id
        self._title = title
        self._cue = cue
        self._conclusion = conclusion
        self._tag_associations = (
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
    def tagAssociations(self) -> list[TagAssociation]:
        return list(self._tag_associations)

    @property
    def editableFields(self) -> frozenset[str]:
        """Names accepted by ``updateEditable`` for this concrete experience."""
        return self._editableFields

    def _replaceEditable(self, field: str, value: str) -> None:
        if field == "title":
            self._title = value
        elif field == "cue":
            self._cue = value
        elif field == "conclusion":
            self._conclusion = value
        else:  # pragma: no cover - guarded by updateEditable
            raise ValueError(f"Unknown editable field: {field}")

    def _validatePatch(self, patch: JsonObject) -> dict[str, str]:
        if not isinstance(patch, dict):
            raise ValueError("Editable patch must be a JSON object")
        allowed = self._editableFields
        unknown = set(patch) - allowed
        if unknown:
            raise ValueError(f"Unknown or fixed field(s): {', '.join(sorted(unknown))}")
        values: dict[str, str] = {}
        for field, value in patch.items():
            if not isinstance(value, str):
                raise ValueError(f"{field} must be a string")
            values[field] = value
        return values

    def _commonText(self) -> list[str]:
        lines = [f"id: {self._id}", f"title: {self._title}", f"cue: {self._cue}"]
        lines.extend(self._associationLines())
        lines.append(f"conclusion: {self._conclusion}")
        return lines

    def _associationLines(self) -> list[str]:
        if not self._tag_associations:
            return ["tagAsso: []"]
        lines = ["tagAsso:"]
        for association in self._tag_associations:
            lines.append(
                f"- {association.tag.name} (id: {association.tag.id}) "
                f"({association.relation.value}): {association.reason}"
            )
        return lines

    def _applyEditable(self, patch: JsonObject) -> None:
        values = self._validatePatch(patch)
        for field, value in values.items():
            self._replaceEditable(field, value)

    def _replaceTagAssociations(self, associations: list[TagAssociation]) -> None:
        self._tag_associations = list(associations)

    @abstractmethod
    def toText(self) -> str:
        """Render structured content deterministically, preserving references."""
        raise NotImplementedError

    @abstractmethod
    def updateEditable(self, patch: JsonObject) -> None:
        """Validate the whole patch before replacing editable fields."""
        raise NotImplementedError
