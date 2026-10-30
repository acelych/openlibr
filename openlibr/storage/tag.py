"""tag.jsonl codec: one stable resource id mapped to its unique name."""

from ..core.experience import JsonObject
from ..core.tag import Tag


def encodeTag(tag: Tag) -> dict[str, JsonObject]:
    return {tag.id: {"name": tag.name}}


def decodeTag(id: str, body: object) -> Tag:
    if not isinstance(body, dict):
        raise ValueError(f"Tag record {id} must be a JSON object")
    if set(body) != {"name"}:
        raise ValueError(f"Tag record {id} must contain exactly name")
    name = body["name"]
    if not isinstance(name, str) or not name:
        raise ValueError(f"Tag record {id}.name must be a nonempty string")
    if not isinstance(id, str) or not id:
        raise ValueError("Tag record ids must be nonempty strings")
    return Tag(id, name)
