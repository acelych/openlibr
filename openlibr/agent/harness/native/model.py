"""Private OpenAI-compatible response validation.

No provider client or public protocol types are introduced here. The native
runtime only needs one non-streaming completion choice, its text and the tool
requests that must be answered before the conversation can continue.
"""

from dataclasses import dataclass
import json
import math


class NativeProtocolError(RuntimeError):
    """The model response is not a complete, replayable assistant turn."""


@dataclass(frozen=True)
class ToolRequest:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class ModelReply:
    content: str
    toolCalls: tuple[ToolRequest, ...]


def _rejectConstant(value: str):
    raise ValueError(f"Invalid JSON constant: {value}")


def _rejectDuplicateKeys(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"Duplicate JSON key: {key}")
        value[key] = item
    return value


def _finiteFloat(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("JSON numbers must be finite")
    return number


def parseStrictJson(text: str):
    if not isinstance(text, str):
        raise ValueError("JSON text is required")
    return json.loads(
        text,
        parse_float=_finiteFloat,
        parse_constant=_rejectConstant,
        object_pairs_hook=_rejectDuplicateKeys,
    )


def parseToolArguments(arguments: str) -> dict:
    try:
        value = parseStrictJson(arguments)
    except (TypeError, ValueError) as error:
        raise ValueError(f"arguments must be a strict JSON object: {error}") from error
    if not isinstance(value, dict):
        raise ValueError("arguments must be a JSON object")
    return value


def parseCompletion(body: object) -> ModelReply:
    if not isinstance(body, dict):
        raise NativeProtocolError("Model response is not a JSON object")
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        raise NativeProtocolError("Model response has no completion choice")
    choice = choices[0]
    if not isinstance(choice, dict):
        raise NativeProtocolError("Model response choice is not an object")
    finish = choice.get("finish_reason")
    if finish in {"length", "content_filter"}:
        raise NativeProtocolError(f"Model response was incomplete: {finish}")
    if finish not in {"stop", "tool_calls"}:
        raise NativeProtocolError("Model response had an invalid finish reason")
    message = choice.get("message")
    if not isinstance(message, dict):
        raise NativeProtocolError("Model response has no assistant message")
    role = message.get("role", "assistant")
    if role != "assistant":
        raise NativeProtocolError("Model response message is not an assistant role")
    content = message.get("content")
    if content is not None and not isinstance(content, str):
        raise NativeProtocolError("Model response content must be text or null")
    rawCalls = message.get("tool_calls")
    calls: list[ToolRequest] = []
    if rawCalls is not None:
        if not isinstance(rawCalls, list):
            raise NativeProtocolError("Model tool calls must be an array")
        seen: set[str] = set()
        for item in rawCalls:
            if not isinstance(item, dict):
                raise NativeProtocolError("Model tool call is not an object")
            identifier = item.get("id")
            if not isinstance(identifier, str) or not identifier or identifier in seen:
                raise NativeProtocolError("Model tool call ids must be unique nonempty strings")
            seen.add(identifier)
            if item.get("type") != "function":
                raise NativeProtocolError("Model tool call type must be function")
            function = item.get("function")
            if not isinstance(function, dict):
                raise NativeProtocolError("Model tool call has no function object")
            name = function.get("name")
            if not isinstance(name, str) or not name:
                raise NativeProtocolError("Model tool call has no function name")
            arguments = function.get("arguments")
            if not isinstance(arguments, str):
                raise NativeProtocolError("Model tool call arguments must be JSON text")
            calls.append(ToolRequest(identifier, name, arguments))
    if finish == "tool_calls" and not calls:
        raise NativeProtocolError("Model response finished for tool calls without requests")
    if not calls and (content is None or not content.strip()):
        raise NativeProtocolError("Model response has no final text")
    return ModelReply(content or "", tuple(calls))


def assistantMessage(reply: ModelReply) -> dict:
    message = {"role": "assistant", "content": reply.content}
    if reply.toolCalls:
        message["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            for call in reply.toolCalls
        ]
    return message


def toolMessage(identifier: str, content: str) -> dict:
    return {"role": "tool", "tool_call_id": identifier, "content": content}


def conversation(history: list[dict], turn: list[dict], system: str) -> list[dict]:
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.extend(history)
    messages.extend(turn)
    return messages
