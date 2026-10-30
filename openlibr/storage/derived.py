"""deriv.jsonl codec: shared editable fields plus the free-form ``desc`` body."""

from ..core.builder import parseAssociations
from ..core.derived import DerivedExperience
from ..core.experience import JsonObject


def encodeDerived(experience: DerivedExperience) -> dict[str, JsonObject]:
    return {
        experience.id: {
            "title": experience.title,
            "cue": experience.cue,
            "tagAsso": [
                {
                    "tag": association.tag.name,
                    "relation": association.relation.value,
                    "reason": association.reason,
                }
                for association in experience.tagAssociations
            ],
            "conclusion": experience.conclusion,
            "desc": experience.desc,
        }
    }


def decodeDerived(id: str, body: object) -> DerivedExperience:
    if not isinstance(body, dict):
        raise ValueError(f"Derived record {id} must be a JSON object")
    allowed = {"title", "cue", "conclusion", "tagAsso", "desc"}
    if set(body) != allowed:
        raise ValueError(f"Derived record {id} must contain {sorted(allowed)}")
    for field in ("title", "cue", "conclusion", "desc"):
        if not isinstance(body[field], str):
            raise ValueError(f"{id}.{field} must be a string")
    associations = parseAssociations(body["tagAsso"])
    return DerivedExperience(
        id=id,
        title=body["title"],
        cue=body["cue"],
        conclusion=body["conclusion"],
        desc=body["desc"],
        tagAssociations=associations,
    )
