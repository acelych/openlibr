"""Derived experience: shared fields plus a freely written ``desc`` body."""

from .experience import Experience, JsonObject


class DerivedExperience(Experience):
    """Inherits common state and adds the free-form explanatory description."""

    _editableFields = frozenset({"title", "cue", "conclusion", "desc"})

    def __init__(
        self,
        *,
        id: str,
        title: str,
        cue: str,
        conclusion: str,
        desc: str = "",
        tagAssociations=None,
    ) -> None:
        super().__init__(
            id=id,
            title=title,
            cue=cue,
            conclusion=conclusion,
            tagAssociations=tagAssociations,
        )
        self._desc = desc

    @property
    def desc(self) -> str:
        return self._desc

    def _replaceEditable(self, field: str, value: str) -> None:
        if field == "desc":
            self._desc = value
        else:
            super()._replaceEditable(field, value)

    def toText(self) -> str:
        lines = self._commonText()
        lines.append("desc:")
        lines.append(self._desc)
        return "\n".join(lines)

    def updateEditable(self, patch: JsonObject) -> None:
        self._applyEditable(patch)
