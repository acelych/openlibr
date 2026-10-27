"""Factual experience; fixed facts are exposed as read-only properties."""

from copy import deepcopy
from typing import TypeAlias, TypedDict

from .experience import Experience, JsonObject
from .tag import TagAssociation


class FileReference(TypedDict):
    file: str
    lines: list[int]


class ScriptReference(TypedDict):
    script: str


Reference: TypeAlias = FileReference | ScriptReference


class FactualExperience(Experience):
    """Fixed facts plus the shared editable description inherited from Experience."""

    def __init__(
        self,
        *,
        id: str,
        title: str,
        cue: str,
        conclusion: str,
        furtherThoughts: str,
        environment: list[str],
        background: str,
        process: str,
        results: list[tuple[str, list[Reference]]],
        tagAssociations: list[TagAssociation] | None = None,
    ) -> None:
        super().__init__(
            id=id,
            title=title,
            cue=cue,
            conclusion=conclusion,
            furtherThoughts=furtherThoughts,
            tagAssociations=tagAssociations,
        )
        self._environment = list(environment)
        self._background = background
        self._process = process
        self._results = deepcopy(results)

    @property
    def environment(self) -> list[str]:
        return list(self._environment)

    @property
    def background(self) -> str:
        return self._background

    @property
    def process(self) -> str:
        return self._process

    @property
    def results(self) -> list[tuple[str, list[Reference]]]:
        return deepcopy(self._results)

    def toText(self) -> str:
        raise NotImplementedError

    def updateEditable(self, patch: JsonObject) -> None:
        raise NotImplementedError
