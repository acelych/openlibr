"""Derived experience; specialized content fields remain undecided."""

from .experience import Experience, JsonObject


class DerivedExperience(Experience):
    """Inherits common state without inventing specialized derived fields."""

    def toText(self) -> str:
        raise NotImplementedError

    def updateEditable(self, patch: JsonObject) -> None:
        raise NotImplementedError
