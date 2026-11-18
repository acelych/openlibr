"""Product-neutral conversion of an AgentContext into model messages."""

from __future__ import annotations

from ..utils.context import AgentContext, Entry, ResourceManager, ResourceRef


class ContextSerializer:
    """Serialize managed context; unsupported media becomes explicit text."""

    class Serialized:
        def __init__(
            self, always_on_text: str, messages: list[dict], message: str,
        ) -> None:
            self.always_on_text = always_on_text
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
        return AgentContext._fallbackText(item)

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
        always_on_text = "\n".join(value for value in sections if value)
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
        return self.Serialized(always_on_text, messages, lastUser or lastText)

    def countTokens(self, context: AgentContext, unit: str):
        return None

    def _text(self, context: AgentContext, entry: Entry) -> str:
        return context._entryText(entry)
