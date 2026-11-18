"""Managed context: entries, resources, turns and their document form."""

from __future__ import annotations

import base64
import binascii
import hashlib
import mimetypes
import os
import re
from collections.abc import Callable, Sequence
from pathlib import Path
import stat
from threading import Event, Lock
from types import MappingProxyType
from typing import Mapping
from uuid import uuid4

from ..prompts import referenceLocation


_SCHEMA_VERSION = 1
_RESOURCE_KINDS = frozenset({"file", "text", "bytes"})
_ENTRY_SECTIONS = frozenset({"alwaysOn", "eachTurn", "body"})
_ENTRY_ROLES = frozenset({"system", "user", "assistant", "tool"})


class ResourceRef:
    """A resource reference; file content stays lazy until materialized."""

    def __init__(
        self,
        id: str,
        kind: str,
        mediaType: str,
        origin: str,
        digest: str,
        size: int,
        *,
        path: Path | None = None,
        data: bytes | None = None,
        loadMode: str | tuple[str, int, int] = "full",
        required: bool = True,
        revisionHint: str | None = None,
    ) -> None:
        if not isinstance(id, str) or not id:
            raise ValueError("Resource id must be a nonempty string")
        if kind not in _RESOURCE_KINDS:
            raise ValueError("Resource kind must be file, text or bytes")
        if not isinstance(mediaType, str) or not mediaType:
            raise ValueError("Resource mediaType must be a nonempty string")
        if not isinstance(origin, str) or not origin:
            raise ValueError("Resource origin must be a nonempty string")
        if not isinstance(digest, str) or not digest:
            raise ValueError("Resource digest must be a nonempty string")
        if type(size) is not int or size < 0:
            raise ValueError("Resource size must be a nonnegative integer")
        if kind == "file":
            if path is None or data is not None:
                raise ValueError("File resources require a path and no inline data")
            self._path: Path | None = Path(path)
            self._data: bytes | None = None
        else:
            if data is None or path is not None:
                raise ValueError("Text and byte resources require inline data")
            if not isinstance(data, bytes):
                raise ValueError("Resource inline data must be bytes")
            self._path = None
            self._data = data
        if type(required) is not bool:
            raise ValueError("Resource required must be a boolean")
        if revisionHint is not None and (
            not isinstance(revisionHint, str) or not revisionHint
        ):
            raise ValueError(
                "Resource revisionHint must be a nonempty string or None"
            )
        self._id = id
        self._kind = kind
        self._media_type = mediaType
        self._origin = origin
        self._digest = digest
        self._size = size
        self._load_mode = self._normalizeLoadMode(loadMode)
        self._required = required
        self._revision_hint = revisionHint
        self._cached: bytes | None = None

    @property
    def id(self) -> str:
        return self._id

    @property
    def kind(self) -> str:
        return self._kind

    @property
    def mediaType(self) -> str:
        return self._media_type

    @property
    def origin(self) -> str:
        return self._origin

    @property
    def digest(self) -> str:
        return self._digest

    @property
    def size(self) -> int:
        return self._size

    @property
    def loadMode(self) -> str | tuple[str, int, int]:
        return self._load_mode

    @property
    def required(self) -> bool:
        return self._required

    @property
    def revisionHint(self) -> str | None:
        return self._revision_hint

    @staticmethod
    def _normalizeLoadMode(
        value: object,
    ) -> str | tuple[str, int, int]:
        if isinstance(value, str) and value in {"full", "reference"}:
            return value
        if (
            isinstance(value, (tuple, list))
            and len(value) == 3
            and value[0] == "excerpt"
        ):
            start, end = value[1], value[2]
            if type(start) is not int or type(end) is not int:
                raise ValueError("Excerpt range must contain integers")
            if start < 1:
                raise ValueError("Excerpt start must be at least 1")
            if end < start:
                raise ValueError("Excerpt end must not precede its start")
            return ("excerpt", start, end)
        raise ValueError(
            "Resource loadMode must be full, reference or an excerpt range"
        )

    @staticmethod
    def _checkFile(path: Path) -> Path:
        normalized = Path(os.path.abspath(path))
        candidate = Path(normalized.anchor)
        for part in normalized.parts[1:]:
            candidate = candidate / part
            if candidate.is_symlink():
                raise ValueError(f"Resource path is a symlink: {normalized}")
        try:
            status = normalized.stat()
        except FileNotFoundError as error:
            raise FileNotFoundError(normalized) from error
        except NotADirectoryError as error:
            raise ValueError(
                f"Resource ancestor is not a directory: {normalized}"
            ) from error
        if not stat.S_ISREG(status.st_mode):
            raise ValueError(f"Resource is not a regular file: {normalized}")
        return normalized

    @classmethod
    def _readFile(cls, path: Path) -> bytes:
        return cls._checkFile(path).read_bytes()

    def _read(self) -> bytes:
        if self._kind != "file":
            if self._data is None:
                raise RuntimeError("Inline resource data is missing")
            return self._data
        if self._cached is None:
            if self._path is None:
                raise RuntimeError("File resource path is missing")
            self._cached = self._readFile(self._path)
        return self._cached

    def _refresh(self) -> None:
        if self._kind != "file":
            return
        if self._path is None:
            raise RuntimeError("File resource path is missing")
        data = self._readFile(self._path)
        self._cached = data
        self._digest = hashlib.sha256(data).hexdigest()
        self._size = len(data)

    def _invalidate(self) -> None:
        self._cached = None

    def _loadModeDocument(self) -> object:
        if isinstance(self._load_mode, tuple):
            _, start, end = self._load_mode
            return {"mode": "excerpt", "start": start, "end": end}
        return self._load_mode

    @staticmethod
    def _loadModeFromDocument(value: object) -> object:
        if not isinstance(value, Mapping):
            return value
        if set(value) != {"mode", "start", "end"}:
            raise ValueError(
                "Excerpt loadMode must contain mode, start and end"
            )
        if value.get("mode") != "excerpt":
            raise ValueError("Resource loadMode mode must be excerpt")
        return ("excerpt", value.get("start"), value.get("end"))

    def toDocument(self) -> dict[str, object]:
        document: dict[str, object] = {
            "id": self._id,
            "kind": self._kind,
            "mediaType": self._media_type,
            "origin": self._origin,
            "digest": self._digest,
            "size": self._size,
            "loadMode": self._loadModeDocument(),
            "required": self._required,
            "revisionHint": self._revision_hint,
        }
        if self._kind == "file":
            document["path"] = str(self._path)
        else:
            if self._data is None:
                raise RuntimeError("Inline resource data is missing")
            document["encoding"] = "base64"
            document["data"] = base64.b64encode(self._data).decode("ascii")
        return document

    @classmethod
    def fromDocument(cls, document: Mapping[str, object]) -> "ResourceRef":
        if not isinstance(document, Mapping):
            raise ValueError("Resource document must be a mapping")
        allowed = {
            "id", "kind", "mediaType", "origin", "digest", "size",
            "path", "data", "encoding", "loadMode", "required",
            "revisionHint",
        }
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown resource keys: {sorted(unknown)}")
        id = cls._text(document.get("id"), "resource id")
        kind = cls._text(document.get("kind"), "resource kind")
        mediaType = cls._text(document.get("mediaType"), "resource mediaType")
        origin = cls._text(document.get("origin"), "resource origin")
        digest = cls._text(document.get("digest"), "resource digest")
        size = document.get("size")
        if type(size) is not int or size < 0:
            raise ValueError("Resource size must be a nonnegative integer")
        loadMode = cls._loadModeFromDocument(document.get("loadMode", "full"))
        required = document.get("required", True)
        revisionHint = document.get("revisionHint")
        if kind == "file":
            if "data" in document or "encoding" in document:
                raise ValueError("File resources must not contain inline data")
            path = cls._text(document.get("path"), "resource path")
            return cls(
                id, kind, mediaType, origin, digest, size, path=Path(path),
                loadMode=loadMode, required=required,
                revisionHint=revisionHint,
            )
        if "path" in document:
            raise ValueError("Inline resources must not contain a path")
        encoding = document.get("encoding")
        if encoding != "base64":
            raise ValueError("Inline resource encoding must be base64")
        encoded = cls._text(document.get("data"), "resource data")
        try:
            data = base64.b64decode(encoded.encode("ascii"), validate=True)
        except (binascii.Error, UnicodeEncodeError) as error:
            raise ValueError("Resource data is not valid base64") from error
        actualDigest = hashlib.sha256(data).hexdigest()
        if actualDigest != digest or len(data) != size:
            raise ValueError("Resource data does not match its digest or size")
        return cls(
            id, kind, mediaType, origin, digest, size, data=data,
            loadMode=loadMode, required=required, revisionHint=revisionHint,
        )

    @staticmethod
    def _text(value: object, label: str) -> str:
        if not isinstance(value, str) or not value:
            raise ValueError(f"{label} must be a nonempty string")
        return value


class ToolCall:
    """One model tool request recorded in an assistant entry."""

    def __init__(self, id: str, name: str, arguments: str) -> None:
        if not isinstance(id, str) or not id:
            raise ValueError("Tool call id must be a nonempty string")
        if not isinstance(name, str) or not name:
            raise ValueError("Tool call name must be a nonempty string")
        if not isinstance(arguments, str):
            raise ValueError("Tool call arguments must be text")
        self._id = id
        self._name = name
        self._arguments = arguments

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return self._name

    @property
    def arguments(self) -> str:
        return self._arguments

    def toDocument(self) -> dict[str, str]:
        return {"id": self._id, "name": self._name, "arguments": self._arguments}

    @classmethod
    def fromDocument(cls, document: Mapping[str, object]) -> "ToolCall":
        if not isinstance(document, Mapping):
            raise ValueError("Tool call document must be a mapping")
        unknown = set(document) - {"id", "name", "arguments"}
        if unknown:
            raise ValueError(f"Unknown tool call keys: {sorted(unknown)}")
        arguments = document.get("arguments")
        if not isinstance(arguments, str):
            raise ValueError("tool call arguments must be text")
        return cls(
            cls._text(document.get("id"), "tool call id"),
            cls._text(document.get("name"), "tool call name"),
            arguments,
        )

    @staticmethod
    def _text(value: object, label: str) -> str:
        if not isinstance(value, str) or not value:
            raise ValueError(f"{label} must be a nonempty string")
        return value


class Entry:
    """One ordered context entry with a stable id."""

    def __init__(
        self,
        id: str,
        turnId: str | None,
        section: str,
        role: str,
        content: str | ResourceRef,
        toolCalls: tuple[ToolCall, ...] = (),
        toolCallId: str | None = None,
    ) -> None:
        if not isinstance(id, str) or not id:
            raise ValueError("Entry id must be a nonempty string")
        if turnId is not None and (not isinstance(turnId, str) or not turnId):
            raise ValueError("Entry turnId must be a nonempty string or None")
        if not isinstance(section, str) or section not in _ENTRY_SECTIONS:
            raise ValueError(
                "Entry section must be alwaysOn, eachTurn or body"
            )
        if not isinstance(role, str) or role not in _ENTRY_ROLES:
            raise ValueError(
                "Entry role must be system, user, assistant or tool"
            )
        if not isinstance(content, (str, ResourceRef)):
            raise ValueError("Entry content must be text or a ResourceRef")
        calls = tuple(toolCalls)
        if any(not isinstance(call, ToolCall) for call in calls):
            raise ValueError("Entry toolCalls must contain ToolCall values")
        if toolCallId is not None and (
            not isinstance(toolCallId, str) or not toolCallId
        ):
            raise ValueError("Entry toolCallId must be a nonempty string or None")
        self._id = id
        self._turn_id = turnId
        self._section = section
        self._role = role
        self._content = content
        self._tool_calls = calls
        self._tool_call_id = toolCallId

    @property
    def id(self) -> str:
        return self._id

    @property
    def turnId(self) -> str | None:
        return self._turn_id

    @property
    def section(self) -> str:
        return self._section

    @property
    def role(self) -> str:
        return self._role

    @property
    def content(self) -> str | ResourceRef:
        return self._content

    @property
    def toolCalls(self) -> tuple[ToolCall, ...]:
        return self._tool_calls

    @property
    def toolCallId(self) -> str | None:
        return self._tool_call_id

    def toDocument(self) -> dict[str, object]:
        if isinstance(self._content, ResourceRef):
            content: dict[str, object] = {
                "type": "resource",
                "id": self._content.id,
            }
        else:
            content = {"type": "text", "text": self._content}
        return {
            "id": self._id,
            "turnId": self._turn_id,
            "section": self._section,
            "role": self._role,
            "content": content,
            "toolCalls": [call.toDocument() for call in self._tool_calls],
            "toolCallId": self._tool_call_id,
        }

    @classmethod
    def fromDocument(
        cls,
        document: Mapping[str, object],
        resources: Mapping[str, ResourceRef] | None = None,
    ) -> "Entry":
        if not isinstance(document, Mapping):
            raise ValueError("Entry document must be a mapping")
        allowed = {
            "id", "turnId", "section", "role", "content", "toolCalls",
            "toolCallId",
        }
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown entry keys: {sorted(unknown)}")
        id = cls._text(document.get("id"), "entry id")
        turnId = document.get("turnId")
        if turnId is not None and (not isinstance(turnId, str) or not turnId):
            raise ValueError("Entry turnId must be a nonempty string or None")
        section = cls._text(document.get("section"), "entry section")
        role = cls._text(document.get("role"), "entry role")
        contentDocument = document.get("content")
        if not isinstance(contentDocument, Mapping):
            raise ValueError("Entry content must be a mapping")
        contentType = contentDocument.get("type")
        if contentType == "text":
            text = contentDocument.get("text")
            if not isinstance(text, str):
                raise ValueError("entry content text must be a string")
            content: str | ResourceRef = text
        elif contentType == "resource":
            resourceId = cls._text(
                contentDocument.get("id"), "entry resource id",
            )
            if resources is None or resourceId not in resources:
                raise ValueError(f"Entry references an unknown resource: {resourceId}")
            content = resources[resourceId]
        else:
            raise ValueError("Entry content type must be text or resource")
        callsDocument = document.get("toolCalls")
        if not isinstance(callsDocument, list):
            raise ValueError("Entry toolCalls must be a list")
        calls = tuple(ToolCall.fromDocument(call) for call in callsDocument)
        toolCallId = document.get("toolCallId")
        if toolCallId is not None and (
            not isinstance(toolCallId, str) or not toolCallId
        ):
            raise ValueError("Entry toolCallId must be a nonempty string or None")
        return cls(id, turnId, section, role, content, calls, toolCallId)

    @staticmethod
    def _text(value: object, label: str) -> str:
        if not isinstance(value, str) or not value:
            raise ValueError(f"{label} must be a nonempty string")
        return value


class BodyManager:
    """Ordered body entries, turn bookkeeping and editing rules."""

    def __init__(
        self,
        entries: tuple[Entry, ...] | list[Entry] | None = None,
        *,
        turnCount: int = 0,
        alwaysOnMode: str = "replace",
        retainRule: tuple | list | None = None,
        dropUserRule: tuple | list | None = None,
        eachTurnEntries: tuple[Entry, ...] | list[Entry] | None = None,
    ) -> None:
        self._entries = list(entries or ())
        self._each_turn_entries = list(eachTurnEntries or ())
        if type(turnCount) is not int or turnCount < 0:
            raise ValueError("Turn count must be a nonnegative integer")
        if alwaysOnMode not in {"replace", "append"}:
            raise ValueError("alwaysOn mode must be replace or append")
        self._turn_count = turnCount
        self._always_on_mode = alwaysOnMode
        self._retain_rule = self._selector(retainRule, "retainRule")
        self._drop_user_rule = self._selector(dropUserRule, "dropUserRule")
        self._validateEntries(self._entries)
        self._validateEntries(self._each_turn_entries)
        if self._entries and self._turn_count == 0:
            self._turn_count = self._deriveTurnCount()

    @staticmethod
    def _selector(value: tuple | list | None, label: str) -> tuple | None:
        if value is None:
            return None
        if not isinstance(value, (tuple, list)) or not value:
            raise ValueError(f"{label} must be a selector or None")
        kind = value[0]
        if kind in {"last", "first"}:
            if len(value) != 2:
                raise ValueError(f"{label} selector is malformed")
            count = value[1]
            if type(count) is not int or count < 0:
                raise ValueError(
                    f"{label} selector count must be a nonnegative integer"
                )
            return (kind, count)
        if kind == "allExceptLast":
            if len(value) not in {1, 2}:
                raise ValueError(f"{label} selector is malformed")
            count = value[1] if len(value) == 2 else 1
            if type(count) is not int or count < 0:
                raise ValueError(
                    f"{label} selector count must be a nonnegative integer"
                )
            return ("allExceptLast", count)
        if kind == "range":
            if len(value) != 3:
                raise ValueError(f"{label} selector is malformed")
            start, end = value[1], value[2]
            if type(start) is not int or type(end) is not int:
                raise ValueError(f"{label} selector range must use integers")
            if start < 0 or end < start:
                raise ValueError(
                    f"{label} selector range must satisfy 0 <= start <= end"
                )
            return ("range", start, end)
        raise ValueError(f"{label} selector kind is invalid")

    @staticmethod
    def _selectedTurnIds(
        selector: tuple, ordered: list[str],
    ) -> list[str]:
        kind = selector[0]
        if kind == "last":
            count = selector[1]
            return ordered[-count:] if count else []
        if kind == "first":
            return ordered[:selector[1]]
        if kind == "allExceptLast":
            count = selector[1]
            if count == 0:
                return list(ordered)
            return ordered[:len(ordered) - count] if count < len(ordered) else []
        start, end = selector[1], selector[2]
        return ordered[start:end]

    @staticmethod
    def _selectorDocument(selector: tuple | None) -> dict[str, object] | None:
        if selector is None:
            return None
        kind = selector[0]
        if kind in {"last", "first", "allExceptLast"}:
            return {"kind": kind, "n": selector[1]}
        return {
            "kind": "range", "start": selector[1], "end": selector[2],
        }

    @classmethod
    def _selectorFromDocument(
        cls, value: object, label: str,
    ) -> tuple | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError(f"{label} must be a mapping or None")
        kind = value.get("kind")
        if kind in {"last", "first"}:
            if set(value) != {"kind", "n"}:
                raise ValueError(f"{label} must contain kind and n")
            return cls._selector((kind, value.get("n")), label)
        if kind == "allExceptLast":
            if set(value) - {"kind", "n"} or "kind" not in value:
                raise ValueError(f"{label} must contain kind and n")
            count = value.get("n", 1)
            return cls._selector(("allExceptLast", count), label)
        if kind == "range":
            if set(value) != {"kind", "start", "end"}:
                raise ValueError(f"{label} must contain kind, start and end")
            return cls._selector(
                ("range", value.get("start"), value.get("end")), label,
            )
        raise ValueError(f"{label} selector kind is invalid")

    @staticmethod
    def _validateEntries(entries: list[Entry]) -> None:
        seen: set[str] = set()
        for entry in entries:
            if not isinstance(entry, Entry):
                raise ValueError("Body entries must be Entry values")
            if entry.id in seen:
                raise ValueError(f"Duplicate entry id: {entry.id}")
            seen.add(entry.id)

    def _deriveTurnCount(self) -> int:
        highest = 0
        for turnId in self._orderedTurnIds():
            suffix = turnId.rsplit("-", 1)[-1]
            if suffix.isdigit():
                highest = max(highest, int(suffix))
        return max(highest, len(self._orderedTurnIds()))

    def _allocateTurnId(self) -> str:
        self._turn_count += 1
        return f"turn-{self._turn_count}"

    def _currentTurnId(self) -> str | None:
        for entry in reversed(self._entries):
            if entry.turnId is not None:
                return entry.turnId
        return None

    def _orderedTurnIds(self) -> list[str]:
        order: list[str] = []
        for entry in self._entries:
            if entry.turnId is not None and entry.turnId not in order:
                order.append(entry.turnId)
        return order

    def _insertPosition(self, entry: Entry) -> int:
        if entry.section != "alwaysOn":
            return len(self._entries)
        position = 0
        while position < len(self._entries) and self._entries[position].section == "alwaysOn":
            position += 1
        return position

    def append(self, entry: Entry) -> Entry:
        return self.insert(self._insertPosition(entry), entry)

    def insert(self, index: int, entry: Entry) -> Entry:
        if type(index) is not int or index < 0 or index > len(self._entries):
            raise ValueError("Entry index is out of range")
        if not isinstance(entry, Entry):
            raise ValueError("Body entries must be Entry values")
        if any(existing.id == entry.id for existing in self._entries):
            raise ValueError(f"Duplicate entry id: {entry.id}")
        self._entries.insert(index, entry)
        return entry

    def get(self, id: str) -> Entry:
        for entry in self._entries:
            if entry.id == id:
                return entry
        raise KeyError(id)

    def replace(self, id: str, entry: Entry) -> Entry:
        if not isinstance(entry, Entry):
            raise ValueError("Body entries must be Entry values")
        if entry.id != id:
            raise ValueError("Replacement entry must keep the stable id")
        index = self._indexOf(id)
        self._entries[index] = entry
        return entry

    def move(self, id: str, index: int) -> Entry:
        if type(index) is not int or index < 0:
            raise ValueError("Entry index is out of range")
        current = self._indexOf(id)
        entry = self._entries.pop(current)
        if index > len(self._entries):
            self._entries.insert(current, entry)
            raise ValueError("Entry index is out of range")
        self._entries.insert(index, entry)
        return entry

    def remove(self, id: str) -> Entry:
        index = self._indexOf(id)
        return self._entries.pop(index)

    def _indexOf(self, id: str) -> int:
        if not isinstance(id, str) or not id:
            raise ValueError("Entry id must be a nonempty string")
        for index, entry in enumerate(self._entries):
            if entry.id == id:
                return index
        raise KeyError(id)

    def turns(self) -> int:
        return len(self._orderedTurnIds())

    def requiredStages(self) -> tuple[str, ...]:
        stages: list[str] = []
        if self._each_turn_entries or any(
            entry.section == "alwaysOn" for entry in self._entries
        ):
            stages.append("beforeRequest")
        if self._retain_rule is not None or self._drop_user_rule is not None:
            stages.append("afterTurn")
        return tuple(stages)

    def entries(self) -> tuple[Entry, ...]:
        return tuple(self._entries)

    def eachTurnEntries(self) -> tuple[Entry, ...]:
        return tuple(self._each_turn_entries)

    def setAlwaysOn(self, entries: tuple[Entry, ...] | list[Entry], mode: str) -> None:
        if mode not in {"replace", "append"}:
            raise ValueError("alwaysOn mode must be replace or append")
        values = tuple(entries)
        self._validateEntries(list(values))
        for entry in values:
            if entry.section != "alwaysOn":
                raise ValueError("Always-on entries must use section alwaysOn")
            if entry.turnId is not None:
                raise ValueError("Always-on entries must not belong to a turn")
            if entry.role != "system":
                raise ValueError("Always-on entries must use role system")
        if mode == "replace":
            retained = [
                entry for entry in self._entries
                if entry.section != "alwaysOn"
            ]
            existingIds = {entry.id for entry in retained}
        else:
            retained = list(self._entries)
            existingIds = {entry.id for entry in self._entries}
        for entry in values:
            if entry.id in existingIds:
                raise ValueError(f"Duplicate entry id: {entry.id}")
        if mode == "replace":
            self._entries = retained
            position = 0
        else:
            position = sum(
                1 for entry in self._entries if entry.section == "alwaysOn"
            )
        for offset, entry in enumerate(values):
            self._entries.insert(position + offset, entry)
        self._always_on_mode = mode

    def injectEachTurn(self, entry: Entry) -> Entry:
        if not isinstance(entry, Entry):
            raise ValueError("Each-turn entries must be Entry values")
        if any(existing.id == entry.id for existing in self._each_turn_entries):
            raise ValueError(f"Duplicate each-turn entry id: {entry.id}")
        if any(existing.id == entry.id for existing in self._entries):
            raise ValueError(f"Duplicate entry id: {entry.id}")
        self._each_turn_entries.append(entry)
        return entry

    def _turnIdSet(
        self, turnIds: object, label: str,
    ) -> set[str]:
        if isinstance(turnIds, str):
            raise ValueError(f"{label} requires a sequence of turn ids")
        try:
            values = tuple(turnIds)
        except TypeError as error:
            raise ValueError(
                f"{label} requires a sequence of turn ids"
            ) from error
        for turnId in values:
            if not isinstance(turnId, str) or not turnId:
                raise ValueError(f"{label} turn ids must be nonempty strings")
        current = set(self._orderedTurnIds())
        unknown = set(values) - current
        if unknown:
            raise ValueError(
                f"{label} references unknown turns: {sorted(unknown)}"
            )
        return set(values)

    def keepTurns(self, turnIds: object) -> None:
        keep = self._turnIdSet(turnIds, "keepTurns")
        self._entries = [
            entry for entry in self._entries
            if entry.turnId is None or entry.turnId in keep
        ]

    def dropUserMessagesIn(self, turnIds: object) -> None:
        drop = self._turnIdSet(turnIds, "dropUserMessagesIn")
        self._entries = [
            entry for entry in self._entries
            if not (entry.role == "user" and entry.turnId in drop)
        ]

    def setRetainRule(self, selector: tuple | list | None) -> tuple | None:
        self._retain_rule = self._selector(selector, "retainRule")
        return self._retain_rule

    def setDropUserRule(self, selector: tuple | list | None) -> tuple | None:
        self._drop_user_rule = self._selector(selector, "dropUserRule")
        return self._drop_user_rule

    def applyAfterTurn(self) -> None:
        if self._retain_rule is not None:
            self._applyRetain()
        if self._drop_user_rule is not None:
            self._applyDropUserMessages()

    def _applyRetain(self) -> None:
        if self._retain_rule is None:
            return
        keep = set(self._selectedTurnIds(
            self._retain_rule, self._orderedTurnIds(),
        ))
        self._entries = [
            entry for entry in self._entries
            if entry.turnId is None or entry.turnId in keep
        ]

    def _applyDropUserMessages(self) -> None:
        if self._drop_user_rule is None:
            return
        drop = set(self._selectedTurnIds(
            self._drop_user_rule, self._orderedTurnIds(),
        ))
        self._entries = [
            entry for entry in self._entries
            if not (entry.role == "user" and entry.turnId in drop)
        ]

    def validate(self) -> None:
        self._validateEntries(self._entries)
        self._validateEntries(self._each_turn_entries)
        turnIds = {
            f"turn-{index}" for index in range(1, self._turn_count + 1)
        }
        for entry in self._entries:
            if entry.section == "alwaysOn":
                if entry.turnId is not None:
                    raise ValueError("Always-on entries must not belong to a turn")
                if entry.role != "system":
                    raise ValueError("Always-on entries must use role system")
            if entry.turnId is not None and entry.turnId not in turnIds:
                raise ValueError(
                    f"Entry {entry.id} belongs to an unknown turn: {entry.turnId}"
                )
            if entry.role == "tool":
                if entry.toolCallId is None:
                    raise ValueError("Tool result entries must name a tool call")
            elif entry.toolCallId is not None:
                raise ValueError(
                    f"Only tool result entries may carry toolCallId: {entry.id}"
                )

        callIndexes: dict[str, int] = {}
        resultIds: set[str] = set()
        for index, entry in enumerate(self._entries):
            for call in entry.toolCalls:
                if call.id in callIndexes:
                    raise ValueError(f"Duplicate tool call id: {call.id}")
                callIndexes[call.id] = index
            if entry.role == "tool" and entry.toolCallId is not None:
                if entry.toolCallId not in callIndexes:
                    raise ValueError(
                        f"Tool result {entry.id} has no earlier tool call: "
                        f"{entry.toolCallId}"
                    )
                if entry.toolCallId in resultIds:
                    raise ValueError(
                        f"Duplicate tool result for call: {entry.toolCallId}"
                    )
                resultIds.add(entry.toolCallId)
        missing = set(callIndexes) - resultIds
        if missing:
            raise ValueError(f"Tool calls without results: {sorted(missing)}")

    def toDocument(self) -> dict[str, object]:
        return {
            "entries": [entry.toDocument() for entry in self._entries],
            "turnCount": self._turn_count,
            "alwaysOnMode": self._always_on_mode,
            "retainRule": self._selectorDocument(self._retain_rule),
            "dropUserRule": self._selectorDocument(self._drop_user_rule),
            "eachTurnEntries": [
                entry.toDocument() for entry in self._each_turn_entries
            ],
        }

    @classmethod
    def fromDocument(
        cls,
        document: Mapping[str, object],
        resources: Mapping[str, ResourceRef],
    ) -> "BodyManager":
        if not isinstance(document, Mapping):
            raise ValueError("Body document must be a mapping")
        allowed = {
            "entries", "turnCount", "alwaysOnMode", "eachTurnEntries",
            "retainRule", "dropUserRule",
        }
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown body keys: {sorted(unknown)}")
        required = {
            "entries", "turnCount", "alwaysOnMode", "eachTurnEntries",
        }
        missing = required - set(document)
        if missing:
            raise ValueError(f"Missing body keys: {sorted(missing)}")
        entriesDocument = document.get("entries")
        if not isinstance(entriesDocument, list):
            raise ValueError("Body entries must be a list")
        entries = [
            Entry.fromDocument(item, resources) for item in entriesDocument
        ]
        eachTurnDocument = document.get("eachTurnEntries")
        if not isinstance(eachTurnDocument, list):
            raise ValueError("Each-turn entries must be a list")
        eachTurn = [
            Entry.fromDocument(item, resources) for item in eachTurnDocument
        ]
        turnCount = document.get("turnCount")
        if type(turnCount) is not int or turnCount < 0:
            raise ValueError("Turn count must be a nonnegative integer")
        alwaysOnMode = document.get("alwaysOnMode")
        if alwaysOnMode not in {"replace", "append"}:
            raise ValueError("alwaysOn mode must be replace or append")
        retainRule = cls._selectorFromDocument(
            document.get("retainRule"), "retainRule",
        )
        dropUserRule = cls._selectorFromDocument(
            document.get("dropUserRule"), "dropUserRule",
        )
        manager = cls(
            entries,
            turnCount=turnCount,
            alwaysOnMode=alwaysOnMode,
            retainRule=retainRule,
            dropUserRule=dropUserRule,
            eachTurnEntries=eachTurn,
        )
        manager.validate()
        return manager


class ResourceManager:
    """Registers resources, reuses file references and materializes content."""

    _textMedia = frozenset({
        "application/json", "application/ld+json", "application/xml",
        "application/xhtml+xml", "application/yaml", "application/x-yaml",
        "application/javascript", "application/x-sh",
    })

    @classmethod
    def supportsText(cls, mediaType: object) -> bool:
        if not isinstance(mediaType, str) or not mediaType:
            return False
        base = mediaType.split(";", 1)[0].strip().lower()
        return base.startswith("text/") or base in cls._textMedia

    def __init__(self, resources: tuple[ResourceRef, ...] | list[ResourceRef] | None = None) -> None:
        self._resources: dict[str, ResourceRef] = {}
        self._file_index: dict[tuple, str] = {}
        self._reference_counts: dict[str, int] = {}
        for resource in resources or ():
            self._register(resource)

    @staticmethod
    def _fileKey(resource: ResourceRef) -> tuple:
        return (
            Path(resource.origin),
            resource.loadMode,
            resource.required,
            resource.revisionHint,
        )

    def _register(self, resource: ResourceRef) -> ResourceRef:
        if not isinstance(resource, ResourceRef):
            raise ValueError("Resources must be ResourceRef values")
        if resource.id in self._resources:
            raise ValueError(f"Duplicate resource id: {resource.id}")
        self._resources[resource.id] = resource
        if resource.kind == "file":
            key = self._fileKey(resource)
            if key in self._file_index:
                raise ValueError(
                    f"Duplicate file resource path: {Path(resource.origin)}"
                )
            self._file_index[key] = resource.id
        self._reference_counts.setdefault(resource.id, 0)
        return resource

    @staticmethod
    def _allocateId() -> str:
        return f"res-{uuid4().hex}"

    @staticmethod
    def _normalizeFile(path: Path | str) -> Path:
        if not isinstance(path, (str, Path)):
            raise TypeError("Resource path must be a path")
        if isinstance(path, str) and not path.strip():
            raise ValueError("Resource path must not be empty")
        return Path(os.path.abspath(Path(path).expanduser()))

    def addFile(
        self,
        path: Path | str,
        mediaType: str = "application/octet-stream",
        *,
        loadMode: str | tuple[str, int, int] = "full",
        required: bool = True,
        revisionHint: str | None = None,
    ) -> ResourceRef | None:
        if not isinstance(mediaType, str) or not mediaType:
            raise ValueError("Resource mediaType must be a nonempty string")
        if type(required) is not bool:
            raise ValueError("Resource required must be a boolean")
        mode = ResourceRef._normalizeLoadMode(loadMode)
        if revisionHint is not None and (
            not isinstance(revisionHint, str) or not revisionHint
        ):
            raise ValueError(
                "Resource revisionHint must be a nonempty string or None"
            )
        normalized = self._normalizeFile(path)
        key = (normalized, mode, required, revisionHint)
        if key in self._file_index:
            return self._resources[self._file_index[key]]
        try:
            data = ResourceRef._readFile(normalized)
        except FileNotFoundError:
            if not required:
                return None
            raise
        if self.supportsText(mediaType):
            try:
                data.decode("utf-8")
            except UnicodeDecodeError as error:
                raise ValueError(
                    f"Text resource is not UTF-8: {normalized}"
                ) from error
        digest = hashlib.sha256(data).hexdigest()
        if revisionHint is not None and revisionHint != digest:
            raise ValueError(
                f"Resource revisionHint does not match its digest: {normalized}"
            )
        resource = ResourceRef(
            self._allocateId(), "file", mediaType, str(normalized),
            digest, len(data), path=normalized, loadMode=mode,
            required=required, revisionHint=revisionHint,
        )
        return self._register(resource)

    def addText(self, text: str, mediaType: str = "text/plain") -> ResourceRef:
        if not isinstance(text, str):
            raise TypeError("Text resource content must be a string")
        if not isinstance(mediaType, str) or not mediaType:
            raise ValueError("Resource mediaType must be a nonempty string")
        data = text.encode("utf-8")
        resource = ResourceRef(
            self._allocateId(), "text", mediaType, "text",
            hashlib.sha256(data).hexdigest(), len(data), data=data,
        )
        return self._register(resource)

    def addBytes(
        self,
        data: bytes | bytearray | memoryview,
        mediaType: str = "application/octet-stream",
    ) -> ResourceRef:
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("Byte resource content must be bytes-like")
        if not isinstance(mediaType, str) or not mediaType:
            raise ValueError("Resource mediaType must be a nonempty string")
        value = bytes(data)
        resource = ResourceRef(
            self._allocateId(), "bytes", mediaType, "bytes",
            hashlib.sha256(value).hexdigest(), len(value), data=value,
        )
        return self._register(resource)

    def get(self, id: str) -> ResourceRef:
        if not isinstance(id, str) or not id:
            raise ValueError("Resource id must be a nonempty string")
        try:
            return self._resources[id]
        except KeyError as error:
            raise KeyError(id) from error

    def references(self, id: str) -> int:
        self.get(id)
        return self._reference_counts.get(id, 0)

    def _acquire(self, id: str) -> None:
        self.get(id)
        self._reference_counts[id] = self._reference_counts.get(id, 0) + 1

    def _release(self, id: str) -> None:
        self.get(id)
        self._reference_counts[id] = max(0, self._reference_counts.get(id, 0) - 1)

    def _recount(self, entries: tuple[Entry, ...] | list[Entry]) -> None:
        counts: dict[str, int] = {id: 0 for id in self._resources}
        for entry in entries:
            if isinstance(entry.content, ResourceRef):
                resourceId = entry.content.id
                if resourceId in counts:
                    counts[resourceId] += 1
        self._reference_counts = counts

    def remove(self, id: str) -> ResourceRef:
        resource = self.get(id)
        if self.references(id) != 0:
            raise ValueError(f"Resource is still referenced: {id}")
        del self._resources[id]
        self._reference_counts.pop(id, None)
        if resource.kind == "file":
            self._file_index.pop(self._fileKey(resource), None)
        return resource

    def materialize(self, id: str) -> str | bytes:
        resource = self.get(id)
        data = resource._read()
        if resource.kind == "text" or self.supportsText(resource.mediaType):
            try:
                return data.decode("utf-8")
            except UnicodeDecodeError as error:
                raise ValueError(f"Resource is not UTF-8: {id}") from error
        return data

    def refresh(self, id: str) -> ResourceRef:
        resource = self.get(id)
        resource._refresh()
        return resource

    def close(self) -> None:
        for resource in self._resources.values():
            resource._invalidate()

    def validate(self) -> None:
        for resource in self._resources.values():
            if resource.kind == "file":
                if resource._path is None:
                    raise RuntimeError("File resource path is missing")
                data = ResourceRef._readFile(resource._path)
            else:
                data = resource._read()
            if hashlib.sha256(data).hexdigest() != resource.digest:
                raise ValueError(
                    f"Resource content does not match its digest: {resource.id}"
                )
            if len(data) != resource.size:
                raise ValueError(
                    f"Resource content does not match its size: {resource.id}"
                )

    def toDocument(self) -> dict[str, object]:
        return {
            "schemaVersion": _SCHEMA_VERSION,
            "resources": [
                resource.toDocument() for resource in self._resources.values()
            ],
        }

    @classmethod
    def fromDocument(cls, document: Mapping[str, object]) -> "ResourceManager":
        if not isinstance(document, Mapping):
            raise ValueError("Resource document must be a mapping")
        unknown = set(document) - {"schemaVersion", "resources"}
        if unknown:
            raise ValueError(f"Unknown resource document keys: {sorted(unknown)}")
        schema = document.get("schemaVersion")
        if type(schema) is not int or schema != _SCHEMA_VERSION:
            raise ValueError("Resource schemaVersion must be 1")
        values = document.get("resources")
        if not isinstance(values, list):
            raise ValueError("Resource document resources must be a list")
        resources = tuple(ResourceRef.fromDocument(item) for item in values)
        return cls(resources)


class AgentContext:
    """Caller-owned context: stable body, lazy resources and editing rules."""

    class TurnSelection:
        """A frozen turn choice or a per-turn rule waiting to be applied."""

        def __init__(
            self,
            context: "AgentContext",
            turnIds: tuple[str, ...],
            selector: tuple,
            ruleMode: bool,
        ) -> None:
            self._context = context
            self._turn_ids = tuple(turnIds)
            self._selector = selector
            self._rule_mode = ruleMode

        def keep(self) -> "AgentContext":
            context = self._context
            if self._rule_mode:
                context._body.setRetainRule(self._selector)
            else:
                context._body.keepTurns(self._turn_ids)
            context._syncReferences()
            return context

        def dropUserMessages(self) -> "AgentContext":
            context = self._context
            if self._rule_mode:
                context._body.setDropUserRule(self._selector)
            else:
                context._body.dropUserMessagesIn(self._turn_ids)
            context._syncReferences()
            return context

    class TurnView:
        """Read-only view over the body's current ordered turns."""

        def __init__(self, context: "AgentContext", ruleMode: bool) -> None:
            self._context = context
            self._rule_mode = ruleMode

        def _orderedTurnIds(self) -> list[str]:
            return self._context._body._orderedTurnIds()

        def __len__(self) -> int:
            return len(self._orderedTurnIds())

        def _selection(
            self, selector: tuple, turnIds: tuple[str, ...] | list[str],
        ) -> "AgentContext.TurnSelection":
            return AgentContext.TurnSelection(
                self._context, tuple(turnIds), selector, self._rule_mode,
            )

        def __getitem__(self, index: int | slice) -> "AgentContext.TurnSelection":
            ordered = self._orderedTurnIds()
            if isinstance(index, slice):
                start, stop, _ = index.indices(len(ordered))
                return self._selection(
                    ("range", start, stop), tuple(ordered[index]),
                )
            if isinstance(index, int):
                position = index if index >= 0 else len(ordered) + index
                return self._selection(
                    ("range", position, position + 1),
                    (ordered[index],),
                )
            raise TypeError("Turn view indices must be integers or slices")

        @staticmethod
        def _count(n: object, label: str) -> int:
            if type(n) is not int or n < 0:
                raise ValueError(f"{label} must be a nonnegative integer")
            return n

        def last(self, n: int) -> "AgentContext.TurnSelection":
            count = self._count(n, "last")
            ordered = self._orderedTurnIds()
            turnIds = ordered[-count:] if count else []
            return self._selection(("last", count), turnIds)

        def first(self, n: int) -> "AgentContext.TurnSelection":
            count = self._count(n, "first")
            return self._selection(("first", count), self._orderedTurnIds()[:count])

        def exceptLast(self) -> "AgentContext.TurnSelection":
            ordered = self._orderedTurnIds()
            turnIds = ordered[:-1] if ordered else []
            return self._selection(("allExceptLast", 1), turnIds)

        def range(self, start: int, end: int) -> "AgentContext.TurnSelection":
            if type(start) is not int or type(end) is not int:
                raise ValueError("range bounds must be integers")
            ordered = self._orderedTurnIds()
            if start < 0 or end < start or end > len(ordered):
                raise ValueError(
                    "range must satisfy 0 <= start <= end <= turn count"
                )
            return self._selection(
                ("range", start, end), ordered[start:end],
            )

    class TurnRuleBuilder:
        """Builds selectors that are re-applied after each turn."""

        def __init__(self, context: "AgentContext") -> None:
            self._context = context

        def turns(self) -> "AgentContext.TurnView":
            return AgentContext.TurnView(self._context, True)

    def __init__(
        self,
        id: str,
        base: Path | str,
        *,
        revision: int = 0,
        productSessionID: str | None = None,
        body: BodyManager | None = None,
        resources: ResourceManager | None = None,
    ) -> None:
        if not isinstance(id, str) or not id:
            raise ValueError("Context id must be a nonempty string")
        if not isinstance(base, (str, Path)):
            raise TypeError("Context base must be a path")
        if isinstance(base, str) and not base.strip():
            raise ValueError("Context base must not be empty")
        if type(revision) is not int or revision < 0:
            raise ValueError("Context revision must be a nonnegative integer")
        if productSessionID is not None and (
            not isinstance(productSessionID, str) or not productSessionID
        ):
            raise ValueError("productSessionID must be a nonempty string or None")
        if body is not None and not isinstance(body, BodyManager):
            raise ValueError("Context body must be a BodyManager")
        if resources is not None and not isinstance(resources, ResourceManager):
            raise ValueError("Context resources must be a ResourceManager")
        self._id = id
        self._base = Path(base).expanduser().resolve()
        self._revision = revision
        self._product_session_id = productSessionID
        self._body = body if body is not None else BodyManager()
        self._resources = resources if resources is not None else ResourceManager()
        self._environment: dict[str, str] = {}
        self._cancellation: Event | None = None
        self._observer: Callable[[str, str], None] | None = None
        self._required_capabilities: tuple[str, ...] = ()
        self._run_lock = Lock()
        self._syncReferences()

    @property
    def id(self) -> str:
        return self._id

    @staticmethod
    def validateId(identifier: str) -> str:
        if (
            not isinstance(identifier, str)
            or not identifier
            or identifier in {".", ".."}
            or re.fullmatch(r"[A-Za-z0-9._-]+", identifier) is None
        ):
            raise ValueError(f"Invalid context id: {identifier!r}")
        return identifier

    @property
    def base(self) -> Path:
        return self._base

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def productSessionID(self) -> str | None:
        return self._product_session_id

    def setProductSessionID(self, value: str | None) -> None:
        if value is not None and (not isinstance(value, str) or not value):
            raise ValueError("productSessionID must be a nonempty string or None")
        self._product_session_id = value

    def setRevision(self, value: int) -> None:
        if type(value) is not int or value < 0:
            raise ValueError("Context revision must be a nonnegative integer")
        self._revision = value

    def environment(self) -> dict[str, str]:
        return dict(self._environment)

    def setEnvironment(self, value: Mapping[str, str] | None) -> "AgentContext":
        if value is None:
            self._environment = {}
            return self
        if not isinstance(value, Mapping):
            raise TypeError("environment must be a mapping or None")
        variables: dict[str, str] = {}
        for name, item in value.items():
            self._validateEnvironmentName(name)
            if not isinstance(item, str):
                raise ValueError("environment values must be strings")
            variables[name] = item
        self._environment = variables
        return self

    def cancellation(self) -> Event | None:
        return self._cancellation

    def setCancellation(self, value: Event | None) -> "AgentContext":
        if value is not None and not isinstance(value, Event):
            raise TypeError("cancellation must be a threading.Event or None")
        self._cancellation = value
        return self

    def observer(self) -> Callable[[str, str], None] | None:
        return self._observer

    def setObserver(
        self, value: Callable[[str, str], None] | None,
    ) -> "AgentContext":
        if value is not None and not callable(value):
            raise TypeError("observer must be callable or None")
        self._observer = value
        return self

    def requiredCapabilities(self) -> tuple[str, ...]:
        return self._required_capabilities

    def setRequiredCapabilities(
        self, value: tuple[str, ...] | list[str] | None,
    ) -> "AgentContext":
        if value is None:
            self._required_capabilities = ()
            return self
        if isinstance(value, str):
            raise ValueError(
                "requiredCapabilities must be a collection of names"
            )
        try:
            names = tuple(value)
        except TypeError as error:
            raise TypeError(
                "requiredCapabilities must be a collection of names"
            ) from error
        if any(not isinstance(name, str) or not name for name in names):
            raise ValueError(
                "requiredCapabilities must contain nonempty strings"
            )
        self._required_capabilities = names
        return self

    @staticmethod
    def _validateEnvironmentName(value: object) -> None:
        if (
            not isinstance(value, str) or not value
            or "=" in value or "\x00" in value
        ):
            raise ValueError(
                "environment names must be nonempty and contain no '=' or NUL"
            )

    @staticmethod
    def _newEntryId() -> str:
        return f"ent-{uuid4().hex}"

    def _resolvePath(self, path: Path | str) -> Path:
        if not isinstance(path, (str, Path)):
            raise TypeError("Context file source must be a path")
        if isinstance(path, str) and not path.strip():
            raise ValueError("Context file source must not be empty")
        value = Path(path).expanduser()
        if not value.is_absolute():
            value = self._base / value
        return Path(os.path.abspath(value))

    @staticmethod
    def _mediaType(path: Path) -> str:
        guessed, _ = mimetypes.guess_type(str(path))
        return guessed or "application/octet-stream"

    def _fileEntries(
        self,
        source: str | Path | Sequence[str | Path],
        section: str,
        *,
        loadMode: str | tuple[str, int, int] = "full",
        required: bool = True,
        revisionHint: str | None = None,
    ) -> tuple[Entry, ...]:
        if isinstance(source, (str, Path)):
            items = [source]
        elif isinstance(source, Sequence):
            items = list(source)
        else:
            raise TypeError(
                "Context sources must be paths or a sequence of paths"
            )
        mode = ResourceRef._normalizeLoadMode(loadMode)
        if type(required) is not bool:
            raise ValueError("Context required must be a boolean")
        if revisionHint is not None and (
            not isinstance(revisionHint, str) or not revisionHint
        ):
            raise ValueError(
                "Context revisionHint must be a nonempty string or None"
            )
        entries: list[Entry] = []
        for item in items:
            if not isinstance(item, (str, Path)):
                raise TypeError(
                    "Context sources must be paths or a sequence of paths"
                )
            path = self._resolvePath(item)
            resource = self._resources.addFile(
                path, self._mediaType(path),
                loadMode=mode, required=required,
                revisionHint=revisionHint,
            )
            if resource is None:
                continue
            entries.append(Entry(
                self._newEntryId(), None, section, "system", resource,
            ))
        return tuple(entries)

    @classmethod
    def _textEntry(
        cls, text: str, section: str, label: str,
    ) -> Entry:
        if not isinstance(text, str):
            raise TypeError(f"{label} must be a string")
        if not text:
            raise ValueError(f"{label} must not be empty")
        return Entry(cls._newEntryId(), None, section, "system", text)

    def turns(self) -> "AgentContext.TurnView":
        return AgentContext.TurnView(self, False)

    def turnIds(self) -> tuple[str, ...]:
        return tuple(self._body._orderedTurnIds())

    def entries(self) -> tuple[Entry, ...]:
        return self._body.entries()

    def resources(self) -> Mapping[str, ResourceRef]:
        return MappingProxyType(dict(self._resources._resources))

    def lastUserMessage(self) -> str:
        for entry in reversed(self._body.entries()):
            if entry.role == "user":
                return self._entryText(entry)
        return ""

    def onEachTurn(self) -> "AgentContext.TurnRuleBuilder":
        return AgentContext.TurnRuleBuilder(self)

    def setAlwaysOn(
        self,
        source: str | Path | Sequence[str | Path],
        mode: str = "replace",
        *,
        loadMode: str | tuple[str, int, int] = "full",
        required: bool = True,
        revisionHint: str | None = None,
    ) -> "AgentContext":
        entries = self._fileEntries(
            source, "alwaysOn", loadMode=loadMode, required=required,
            revisionHint=revisionHint,
        )
        self._body.setAlwaysOn(entries, mode)
        self._syncReferences()
        return self

    def setAlwaysOnText(
        self, text: str, mode: str = "replace",
    ) -> "AgentContext":
        entry = self._textEntry(text, "alwaysOn", "Always-on text")
        self._body.setAlwaysOn([entry], mode)
        self._syncReferences()
        return self

    def injectEachTurn(
        self,
        source: str | Path | Sequence[str | Path],
        *,
        loadMode: str | tuple[str, int, int] = "full",
        required: bool = True,
        revisionHint: str | None = None,
    ) -> "AgentContext":
        entries = self._fileEntries(
            source, "eachTurn", loadMode=loadMode, required=required,
            revisionHint=revisionHint,
        )
        for entry in entries:
            self._body.injectEachTurn(entry)
        self._syncReferences()
        return self

    def injectEachTurnText(self, text: str) -> "AgentContext":
        entry = self._textEntry(text, "eachTurn", "Each-turn text")
        self._body.injectEachTurn(entry)
        self._syncReferences()
        return self

    def _turnForRole(self, role: str) -> str | None:
        return (
            self._body._allocateTurnId()
            if role == "user" else self._body._currentTurnId()
        )

    def insertFile(
        self,
        path: Path | str,
        role: str = "user",
        *,
        loadMode: str | tuple[str, int, int] = "full",
        required: bool = True,
        revisionHint: str | None = None,
    ) -> Entry | None:
        if not isinstance(role, str) or not role:
            raise ValueError("Entry role must be a nonempty string")
        normalized = self._resolvePath(path)
        resource = self._resources.addFile(
            normalized, self._mediaType(normalized), loadMode=loadMode,
            required=required, revisionHint=revisionHint,
        )
        if resource is None:
            return None
        entry = Entry(
            self._newEntryId(), self._turnForRole(role), "body", role, resource,
        )
        self._body.append(entry)
        self._syncReferences()
        return entry

    def appendUser(self, content: str) -> Entry:
        if not isinstance(content, str):
            raise TypeError("User content must be a string")
        entry = Entry(
            self._newEntryId(), self._body._allocateTurnId(), "body", "user",
            content,
        )
        self._body.append(entry)
        self._syncReferences()
        return entry

    def appendAssistant(
        self,
        content: str,
        toolCalls: tuple[ToolCall, ...] | list[ToolCall] = (),
    ) -> Entry:
        if not isinstance(content, str):
            raise TypeError("Assistant content must be a string")
        entry = Entry(
            self._newEntryId(), self._body._currentTurnId(), "body", "assistant",
            content, tuple(toolCalls),
        )
        self._body.append(entry)
        self._syncReferences()
        return entry

    def appendToolResult(self, callId: str, content: str) -> Entry:
        if not isinstance(callId, str) or not callId:
            raise ValueError("Tool call id must be a nonempty string")
        if not isinstance(content, str):
            raise TypeError("Tool result content must be a string")
        entry = Entry(
            self._newEntryId(), self._body._currentTurnId(), "body", "tool",
            content, (), callId,
        )
        self._body.append(entry)
        self._syncReferences()
        return entry

    def get(self, id: str) -> Entry:
        return self._body.get(id)

    def insert(self, index: int, entry: Entry) -> Entry:
        value = self._body.insert(index, entry)
        self._syncReferences()
        return value

    def remove(self, id: str) -> Entry:
        entry = self._body.remove(id)
        self._syncReferences()
        return entry

    def replace(self, id: str, entry: Entry) -> Entry:
        value = self._body.replace(id, entry)
        self._syncReferences()
        return value

    def move(self, id: str, index: int) -> Entry:
        value = self._body.move(id, index)
        self._syncReferences()
        return value

    def applyAfterTurn(self) -> None:
        self._body.applyAfterTurn()
        self._syncReferences()

    def requiredStages(self) -> tuple[str, ...]:
        return self._body.requiredStages()

    def validate(self) -> None:
        self._body.validate()
        for entry in (*self._body.entries(), *self._body.eachTurnEntries()):
            content = entry.content
            if isinstance(content, ResourceRef):
                try:
                    self._resources.get(content.id)
                except KeyError as error:
                    raise ValueError(
                        f"Entry {entry.id} references an unregistered resource: "
                        f"{content.id}"
                    ) from error
        self._resources.validate()

    def _syncReferences(self) -> None:
        entries = (*self._body.entries(), *self._body.eachTurnEntries())
        self._resources._recount(entries)

    @staticmethod
    def _fallbackText(item: object) -> str:
        if isinstance(item, ResourceRef):
            return (
                f"[unsupported resource {item.id} ({item.mediaType}, "
                f"{item.size} bytes)]"
            )
        return f"[unsupported content {type(item).__name__}]"

    def _entryText(self, entry: Entry) -> str:
        content = entry.content
        if isinstance(content, str):
            return content
        if content.loadMode == "reference":
            return referenceLocation(content.origin, "none")
        try:
            value = self._resources.materialize(content.id)
        except ValueError:
            return self._fallbackText(content)
        if not isinstance(value, str):
            return self._fallbackText(content)
        if isinstance(content.loadMode, tuple):
            _, start, end = content.loadMode
            lines = value.splitlines()
            if end > len(lines):
                raise ValueError(
                    f"Resource excerpt is out of range: {content.id}"
                )
            return "\n".join(lines[start - 1:end])
        return value

    def toDocument(self) -> dict[str, object]:
        return {
            "schemaVersion": _SCHEMA_VERSION,
            "id": self._id,
            "base": str(self._base),
            "revision": self._revision,
            "productSessionID": self._product_session_id,
            "body": self._body.toDocument(),
            "resources": self._resources.toDocument(),
        }

    @classmethod
    def fromDocument(
        cls,
        document: Mapping[str, object],
        base: Path | str | None = None,
    ) -> "AgentContext":
        if not isinstance(document, Mapping):
            raise ValueError("Context document must be a mapping")
        allowed = {
            "schemaVersion", "id", "base", "revision", "productSessionID",
            "body", "resources",
        }
        unknown = set(document) - allowed
        if unknown:
            raise ValueError(f"Unknown context keys: {sorted(unknown)}")
        missing = allowed - set(document)
        if missing:
            raise ValueError(f"Missing context keys: {sorted(missing)}")
        schema = document.get("schemaVersion")
        if type(schema) is not int or schema != _SCHEMA_VERSION:
            raise ValueError("Context schemaVersion must be 1")
        id = document.get("id")
        cls.validateId(id)
        baseValue = base if base is not None else document.get("base")
        if not isinstance(baseValue, (str, Path)):
            raise ValueError("Context base must be a path")
        revision = document.get("revision")
        if type(revision) is not int or revision < 0:
            raise ValueError("Context revision must be a nonnegative integer")
        productSessionID = document.get("productSessionID")
        if productSessionID is not None and (
            not isinstance(productSessionID, str) or not productSessionID
        ):
            raise ValueError("productSessionID must be a nonempty string or None")
        resourcesDocument = document.get("resources")
        if not isinstance(resourcesDocument, Mapping):
            raise ValueError("Context resources must be a mapping")
        resources = ResourceManager.fromDocument(resourcesDocument)
        bodyDocument = document.get("body")
        if not isinstance(bodyDocument, Mapping):
            raise ValueError("Context body must be a mapping")
        body = BodyManager.fromDocument(bodyDocument, resources._resources)
        context = cls(
            id, baseValue, revision=revision,
            productSessionID=productSessionID, body=body, resources=resources,
        )
        context.validate()
        return context
