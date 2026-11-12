"""Product-neutral conversion of an AgentContext into model messages."""

from __future__ import annotations

from ..prompts import referenceLocation
from ..utils.context import AgentContext, Entry, ResourceManager, ResourceRef


class ContextSerializer:
    """Serialize managed context; unsupported media becomes explicit text."""

    class Serialized:
        def __init__(
            self, alwaysOnText: str, messages: list[dict], message: str,
        ) -> None:
            self.alwaysOnText = alwaysOnText
            self.messages = messages
            self.message = message

    _roles = frozenset({"system", "user", "assistant", "tool"})
    _sections = frozenset({"alwaysOn", "eachTurn", "body"})

    def supportsEntry(self, entry: object) -> bool:
        return (
            isinstance(entry, Entry)
            and entry.section in self._sections
            and entry.role in self._roles
            and isinstance(entry.content, (str, ResourceRef))
        )

    def supportsMedia(self, mediaType: object) -> bool:
        return ResourceManager.supportsText(mediaType)

    def fallback(self, item: object) -> str:
        if isinstance(item, ResourceRef):
            return (
                f"[unsupported resource {item.id} ({item.mediaType}, "
                f"{item.size} bytes)]"
            )
        return f"[unsupported content {type(item).__name__}]"

    def serialize(self, context: AgentContext) -> "ContextSerializer.Serialized":
        if not isinstance(context, AgentContext):
            raise TypeError("ContextSerializer requires an AgentContext")
        body = context._body
        alwaysOn = [
            *body.entries(),
            *body.eachTurnEntries(),
        ]
        for entry in alwaysOn:
            if not self.supportsEntry(entry):
                raise ValueError(f"Unsupported context entry: {entry.id}")
        sections = [
            self._text(context, entry)
            for entry in alwaysOn
            if entry.section in {"alwaysOn", "eachTurn"}
        ]
        alwaysOnText = "\n".join(value for value in sections if value)
        messages: list[dict] = []
        lastText = ""
        lastUser = ""
        for entry in body.entries():
            if entry.section == "alwaysOn":
                continue
            text = self._text(context, entry)
            lastText = text
            if entry.role == "user":
                lastUser = text
            message: dict = {"role": entry.role, "content": text}
            if entry.role == "assistant" and entry.toolCalls:
                if not text:
                    message["content"] = None
                message["tool_calls"] = [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.name,
                            "arguments": call.arguments,
                        },
                    }
                    for call in entry.toolCalls
                ]
            if entry.role == "tool":
                message["tool_call_id"] = entry.toolCallId
            messages.append(message)
        return self.Serialized(alwaysOnText, messages, lastUser or lastText)

    def countTokens(self, context: AgentContext, unit: str):
        return None

    def _text(self, context: AgentContext, entry: Entry) -> str:
        content = entry.content
        if isinstance(content, str):
            return content
        if content.loadMode == "reference":
            return referenceLocation(content.origin, "none")
        try:
            value = context._resources.materialize(content.id)
        except ValueError:
            return self.fallback(content)
        if not isinstance(value, str):
            return self.fallback(content)
        if isinstance(content.loadMode, tuple):
            _, start, end = content.loadMode
            lines = value.splitlines()
            if end > len(lines):
                raise ValueError(
                    f"Resource excerpt is out of range: {content.id}"
                )
            return "\n".join(lines[start - 1:end])
        return value
