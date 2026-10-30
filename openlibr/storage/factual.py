"""fact.jsonl codec: fixed facts, embedded evidence and shared editable fields."""

from collections.abc import Callable
from copy import deepcopy

from ..core.builder import parseAssociations
from ..core.factual import FactualExperience, parseFacts
from ..core.experience import JsonObject
from ..core.tag import Tag


def encodeFactual(experience: FactualExperience) -> dict[str, JsonObject]:
    return {
        experience.id: {
            "title": experience.title,
            "cue": experience.cue,
            "tagAsso": [
                {
                    "tag": association.tag.id,
                    "relation": association.relation.value,
                    "reason": association.reason,
                }
                for association in experience.tagAssociations
            ],
            "conclusion": experience.conclusion,
            "facts": {
                "environment": experience.environment,
                "background": experience.background,
                "process": experience.process,
                "results": [
                    [statement, deepcopy(references)]
                    for statement, references in experience.results
                ],
            },
        }
    }


def decodeFactual(
    id: str, body: object, resolveTag: Callable[[str], Tag],
) -> FactualExperience:
    if not isinstance(body, dict):
        raise ValueError(f"Factual record {id} must be a JSON object")
    allowed = {"title", "cue", "conclusion", "tagAsso", "facts"}
    if set(body) != allowed:
        raise ValueError(f"Factual record {id} must contain {sorted(allowed)}")
    for field in ("title", "cue", "conclusion"):
        if not isinstance(body[field], str):
            raise ValueError(f"{id}.{field} must be a string")
    facts = parseFacts(body["facts"])
    associations = parseAssociations(body["tagAsso"], resolveTag)
    return FactualExperience(
        id=id,
        title=body["title"],
        cue=body["cue"],
        conclusion=body["conclusion"],
        environment=facts["environment"],
        background=facts["background"],
        process=facts["process"],
        results=facts["results"],
        tagAssociations=associations,
    )
