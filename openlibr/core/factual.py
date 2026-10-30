"""Factual experience; fixed facts and their embedded evidence are read-only."""

from copy import deepcopy
from typing import TypeAlias

from .experience import Experience, JsonObject
from .tag import TagAssociation

# A reference carries the original source locator and the observed text. It is
# embedded in fact.jsonl; it never points at a per-experience evidence tree.
Reference: TypeAlias = dict[str, object]


def validateReference(reference: object) -> Reference:
    if not isinstance(reference, dict):
        raise ValueError("Each result reference must be a JSON object")
    unknown = set(reference) - {"source", "content", "lines"}
    if unknown:
        raise ValueError(f"Unknown reference field(s): {', '.join(sorted(unknown))}")
    source = reference.get("source")
    content = reference.get("content")
    if not isinstance(source, str) or not source:
        raise ValueError("Reference source must be a nonempty string")
    if not isinstance(content, str):
        raise ValueError("Reference content must be a string")
    parsed: Reference = {"source": source, "content": content}
    if "lines" in reference:
        lines = reference["lines"]
        if (
            not isinstance(lines, (list, tuple))
            or len(lines) != 2
            or any(isinstance(value, bool) or not isinstance(value, int) for value in lines)
            or lines[0] < 1
            or lines[0] > lines[1]
        ):
            raise ValueError("Reference lines must be [start, end] positive integers")
        parsed["lines"] = list(lines)
    return parsed


def parseFacts(value: object) -> dict[str, object]:
    """Validate the fixed ``facts`` object used by fact.jsonl and submissions."""
    if not isinstance(value, dict):
        raise ValueError("facts must be a JSON object")
    unknown = set(value) - {"environment", "background", "process", "results"}
    if unknown or set(value) != {"environment", "background", "process", "results"}:
        raise ValueError("facts must contain environment, background, process and results")
    environment = value["environment"]
    if not isinstance(environment, list) or any(
        not isinstance(item, str) for item in environment
    ):
        raise ValueError("facts.environment must be an array of strings")
    background = value["background"]
    process = value["process"]
    if not isinstance(background, str) or not isinstance(process, str):
        raise ValueError("facts.background and facts.process must be strings")
    results = value["results"]
    if not isinstance(results, list):
        raise ValueError("facts.results must be an array")
    parsedResults: list[tuple[str, list[Reference]]] = []
    for result in results:
        if (
            not isinstance(result, (list, tuple))
            or len(result) != 2
            or not isinstance(result[0], str)
            or not isinstance(result[1], (list, tuple))
        ):
            raise ValueError("Each result must be [statement, references]")
        parsedResults.append(
            (result[0], [validateReference(reference) for reference in result[1]])
        )
    return {
        "environment": list(environment),
        "background": background,
        "process": process,
        "results": parsedResults,
    }


class FactualExperience(Experience):
    """Fixed facts plus the shared editable description inherited from Experience."""

    def __init__(
        self,
        *,
        id: str,
        title: str,
        cue: str,
        conclusion: str,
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
        lines = self._commonText()
        lines.append("environment:")
        if self._environment:
            lines.extend(f"- {item}" for item in self._environment)
        else:
            lines.append("-")
        lines.append(f"background: {self._background}")
        lines.append(f"process: {self._process}")
        lines.append("results:")
        if not self._results:
            lines.append("-")
        for index, (statement, references) in enumerate(self._results, start=1):
            lines.append(f"{index}. {statement}")
            for reference in references:
                source = reference.get("source", "")
                content = reference.get("content", "")
                location = f" lines {reference['lines']}" if "lines" in reference else ""
                lines.append(f"   [{source}{location}] {content}")
        return "\n".join(lines)

    def updateEditable(self, patch: JsonObject) -> None:
        self._applyEditable(patch)
