"""Managed context entries, resources, turns and document round trips."""

import hashlib
import os
from pathlib import Path

import pytest

from openlibr.agent.harness import ContextSerializer
from openlibr.agent.prompts import referenceLocation
from openlibr.agent.utils.context import (
    AgentContext,
    Entry,
    ResourceManager,
    ResourceRef,
    ToolCall,
)


pytestmark = pytest.mark.unit


def entriesOf(context: AgentContext) -> list[dict]:
    return context.toDocument()["body"]["entries"]


def test_always_on_replace_and_append(tmp_path):
    system = tmp_path / "system.md"
    system.write_text("system body", encoding="utf-8")
    context = AgentContext("context", tmp_path)

    assert context.setAlwaysOn(system) is context
    context.setAlwaysOnText("literal guidance", mode="append")

    entries = entriesOf(context)
    assert [entry["section"] for entry in entries] == ["alwaysOn", "alwaysOn"]
    assert [entry["role"] for entry in entries] == ["system", "system"]
    assert [entry["turnId"] for entry in entries] == [None, None]
    assert entries[0]["content"]["type"] == "resource"
    assert entries[1]["content"] == {"type": "text", "text": "literal guidance"}
    assert entries[0]["content"]["id"] in {
        resource["id"]
        for resource in context.toDocument()["resources"]["resources"]
    }

    context.setAlwaysOnText("extra", mode="append")
    assert len(entriesOf(context)) == 3

    context.setAlwaysOnText("only", mode="replace")
    entries = entriesOf(context)
    assert len(entries) == 1
    assert entries[0]["content"] == {"type": "text", "text": "only"}

    context.setAlwaysOn(str(system), mode="replace")
    assert entriesOf(context)[0]["content"]["type"] == "resource"
    assert context._resources.materialize(
        context._body.entries()[0].content.id
    ) == "system body"


def test_string_sources_are_paths_and_text_methods_are_literal(tmp_path):
    path = tmp_path / "system.md"
    path.write_text("file body", encoding="utf-8")
    context = AgentContext("context", tmp_path)

    context.setAlwaysOn("system.md")
    fileEntry = context._body.entries()[0]
    assert isinstance(fileEntry.content, ResourceRef)
    assert context._resources.materialize(fileEntry.content.id) == "file body"

    context.setAlwaysOnText("literal text")
    textEntry = context._body.entries()[0]
    assert textEntry.content == "literal text"
    assert entriesOf(context)[0]["content"] == {
        "type": "text", "text": "literal text",
    }

    with pytest.raises(ValueError):
        context.setAlwaysOn("")
    with pytest.raises(ValueError):
        context.setAlwaysOnText("")
    with pytest.raises(TypeError):
        context.setAlwaysOn(123)
    with pytest.raises(TypeError):
        context.setAlwaysOn([object()])


def test_inject_each_turn_is_kept_separate(tmp_path):
    context = AgentContext("context", tmp_path)
    assert context.injectEachTurnText("always before each turn") is context

    document = context.toDocument()
    assert document["body"]["entries"] == []
    assert len(document["body"]["eachTurnEntries"]) == 1
    assert document["body"]["eachTurnEntries"][0]["id"] == (
        context._body.eachTurnEntries()[0].id
    )
    assert document["body"]["eachTurnEntries"][0]["section"] == "eachTurn"


def test_append_user_assistant_and_tool_results_share_turns(tmp_path):
    context = AgentContext("context", tmp_path)

    first = context.appendUser("one")
    firstAssistant = context.appendAssistant("answer one")
    second = context.appendUser("two")
    call = ToolCall("call-1", "run_command", '{"argv": ["true"]}')
    secondAssistant = context.appendAssistant("", [call])
    result = context.appendToolResult("call-1", "done")

    assert first.turnId is not None
    assert firstAssistant.turnId == first.turnId
    assert second.turnId is not None and second.turnId != first.turnId
    assert secondAssistant.turnId == second.turnId
    assert result.turnId == second.turnId
    assert [entry["role"] for entry in entriesOf(context)] == [
        "user", "assistant", "user", "assistant", "tool",
    ]
    context.validate()


def test_entry_ids_stay_stable_through_edits(tmp_path):
    context = AgentContext("context", tmp_path)
    first = context.appendUser("first")
    second = context.appendUser("second")

    moved = context.move(first.id, 1)
    assert moved.id == first.id
    assert [entry["id"] for entry in entriesOf(context)] == [second.id, first.id]

    replacement = Entry(
        first.id, first.turnId, "body", "user", "updated content",
    )
    context.replace(first.id, replacement)
    assert context.get(first.id).content == "updated content"

    removed = context.remove(first.id)
    assert removed.id == first.id
    with pytest.raises(KeyError):
        context.get(first.id)

    context.insert(0, first)
    assert context.get(first.id).id == first.id
    assert [entry["id"] for entry in entriesOf(context)] == [first.id, second.id]


def test_retain_turns_and_drop_older_user_messages(tmp_path):
    retained = AgentContext("retain", tmp_path)
    first = retained.appendUser("first")
    retained.appendAssistant("first answer")
    second = retained.appendUser("second")
    retained.appendAssistant("second answer")

    retained.onEachTurn().turns().last(1).keep()

    remaining = entriesOf(retained)
    assert {entry["turnId"] for entry in remaining} == {
        first.turnId, second.turnId,
    }
    retained.applyAfterTurn()
    remaining = entriesOf(retained)
    assert {entry["turnId"] for entry in remaining} == {second.turnId}
    assert first.turnId not in {entry["turnId"] for entry in remaining}
    assert retained.toDocument()["body"]["retainRule"] == {
        "kind": "last", "n": 1,
    }

    dropped = AgentContext("drop", tmp_path)
    first = dropped.appendUser("first")
    dropped.appendAssistant("first answer")
    second = dropped.appendUser("second")
    dropped.appendAssistant("second answer")

    dropped.onEachTurn().turns().exceptLast().dropUserMessages()

    remaining = entriesOf(dropped)
    userEntries = [entry for entry in remaining if entry["role"] == "user"]
    assert [entry["turnId"] for entry in userEntries] == [
        first.turnId, second.turnId,
    ]
    dropped.applyAfterTurn()
    remaining = entriesOf(dropped)
    userEntries = [entry for entry in remaining if entry["role"] == "user"]
    assert [entry["turnId"] for entry in userEntries] == [second.turnId]
    assert first.turnId not in {entry["turnId"] for entry in userEntries}
    assert any(
        entry["role"] == "assistant" and entry["turnId"] == first.turnId
        for entry in remaining
    )


def test_validate_keeps_entries_whose_user_message_was_dropped(tmp_path):
    context = AgentContext("context", tmp_path)
    first = context.appendUser("first")
    context.appendAssistant("first answer")
    second = context.appendUser("second")
    context.appendAssistant("second answer")

    context.onEachTurn().turns().exceptLast().dropUserMessages()
    context.applyAfterTurn()

    remaining = entriesOf(context)
    assert first.turnId not in {
        entry["turnId"] for entry in remaining if entry["role"] == "user"
    }
    assert any(
        entry["role"] == "assistant" and entry["turnId"] == first.turnId
        for entry in remaining
    )
    assert second.turnId in {entry["turnId"] for entry in remaining}
    context.validate()


def test_validate_rejects_a_resource_from_another_context(tmp_path):
    current = AgentContext("current", tmp_path)
    other = AgentContext("other", tmp_path)
    path = tmp_path / "data.txt"
    path.write_text("data", encoding="utf-8")
    foreign = other.insertFile(path)

    current.insert(
        0, Entry("foreign", None, "body", "user", foreign.content),
    )

    with pytest.raises(ValueError, match="unregistered resource"):
        current.validate()


def test_file_resources_are_lazy_and_use_sha256(tmp_path):
    path = tmp_path / "data.bin"
    path.write_bytes(b"alpha")
    manager = ResourceManager()

    reference = manager.addFile(path)

    assert reference.digest == hashlib.sha256(b"alpha").hexdigest()
    assert reference.size == 5
    assert manager.addFile(path) is reference

    path.write_bytes(b"beta")
    assert manager.materialize(reference.id) == b"beta"
    with pytest.raises(ValueError, match="digest"):
        manager.validate()

    manager.refresh(reference.id)
    assert reference.digest == hashlib.sha256(b"beta").hexdigest()
    assert reference.size == 4
    manager.validate()


def test_file_resources_reject_symlinks_and_non_utf8_text(tmp_path):
    manager = ResourceManager()
    real = tmp_path / "real.txt"
    real.write_text("real", encoding="utf-8")
    link = tmp_path / "link.txt"
    os.symlink(real, link)
    with pytest.raises(ValueError, match="symlink"):
        manager.addFile(link)

    binary = tmp_path / "binary.txt"
    binary.write_bytes(b"\xff\xfe")
    with pytest.raises(ValueError, match="UTF-8"):
        manager.addFile(binary, "text/plain")

    directory = tmp_path / "directory"
    directory.mkdir()
    with pytest.raises(ValueError, match="regular file"):
        manager.addFile(directory)


def test_text_and_byte_resources_and_reference_removal(tmp_path):
    manager = ResourceManager()
    text = manager.addText("hello")
    data = manager.addBytes(b"\x00\x01")

    assert manager.materialize(text.id) == "hello"
    assert manager.materialize(data.id) == b"\x00\x01"
    assert manager.references(text.id) == 0

    manager._acquire(text.id)
    assert manager.references(text.id) == 1
    with pytest.raises(ValueError, match="still referenced"):
        manager.remove(text.id)

    manager._release(text.id)
    manager.remove(text.id)
    with pytest.raises(KeyError):
        manager.get(text.id)


def test_resource_document_round_trip(tmp_path):
    path = tmp_path / "file.bin"
    path.write_bytes(b"file body")
    manager = ResourceManager()
    fileReference = manager.addFile(path)
    textReference = manager.addText("text body")
    byteReference = manager.addBytes(b"bytes body")

    restored = ResourceManager.fromDocument(manager.toDocument())

    assert restored.materialize(fileReference.id) == b"file body"
    assert restored.materialize(textReference.id) == "text body"
    assert restored.materialize(byteReference.id) == b"bytes body"
    assert restored.get(fileReference.id).digest == fileReference.digest


def test_context_document_round_trip_keeps_resource_objects(tmp_path):
    system = tmp_path / "system.md"
    system.write_text("system guidance", encoding="utf-8")
    context = AgentContext(
        "context", tmp_path, revision=3, productSessionID="native-session",
    )
    context.setAlwaysOn(system)
    systemEntry = context._body.entries()[0]
    user = context.appendUser("do the work")
    call = ToolCall("call-1", "run_command", '{"argv": ["true"]}')
    context.appendAssistant("", [call])
    context.appendToolResult("call-1", "done")
    attached = context.insertFile(system, role="user")
    context.validate()

    document = context.toDocument()
    restored = AgentContext.fromDocument(document)

    assert restored.id == "context"
    assert restored.base == tmp_path.resolve()
    assert restored.revision == 3
    assert restored.productSessionID == "native-session"
    assert restored.get(user.id).content == "do the work"
    assert isinstance(restored.get(systemEntry.id).content, ResourceRef)
    assert isinstance(restored.get(attached.id).content, ResourceRef)
    assert restored.get(attached.id).content.id == attached.content.id
    assert restored.toDocument()["resources"] == document["resources"]
    restored.validate()

    overridden = AgentContext.fromDocument(document, base=tmp_path / "other")
    assert overridden.base == (tmp_path / "other").resolve()


def test_validate_requires_complete_tool_call_pairing(tmp_path):
    context = AgentContext("context", tmp_path)
    context.appendUser("run")
    context.appendAssistant("", [ToolCall("call-1", "run_command", "{}")])

    with pytest.raises(ValueError, match="without results"):
        context.validate()

    context.appendToolResult("call-1", "done")
    context.validate()

    context.appendToolResult("call-1", "again")
    with pytest.raises(ValueError, match="Duplicate tool result"):
        context.validate()


def test_file_load_modes_use_independent_resource_references(tmp_path):
    path = tmp_path / "source.md"
    path.write_text("line one\nline two\nline three\n", encoding="utf-8")
    manager = ResourceManager()

    full = manager.addFile(path)
    reference = manager.addFile(path, loadMode="reference")
    excerpt = manager.addFile(path, loadMode=("excerpt", 2, 3))

    assert full.loadMode == "full"
    assert reference.loadMode == "reference"
    assert excerpt.loadMode == ("excerpt", 2, 3)
    assert full.required is True and reference.required is True
    assert full.revisionHint is None
    assert len({full.id, reference.id, excerpt.id}) == 3
    assert manager.addFile(path) is full
    assert manager.addFile(path, loadMode="reference") is reference

    restored = ResourceManager.fromDocument(manager.toDocument())
    assert restored.get(full.id).loadMode == "full"
    assert restored.get(reference.id).loadMode == "reference"
    assert restored.get(excerpt.id).loadMode == ("excerpt", 2, 3)


def test_resource_document_keeps_source_fields_and_accepts_old_documents(tmp_path):
    path = tmp_path / "source.md"
    path.write_text("body", encoding="utf-8")
    manager = ResourceManager()
    reference = manager.addFile(
        path, loadMode="reference", required=False, revisionHint=None,
    )

    document = reference.toDocument()
    assert document["loadMode"] == "reference"
    assert document["required"] is False
    assert document["revisionHint"] is None

    legacy = dict(document)
    for key in ("loadMode", "required", "revisionHint"):
        legacy.pop(key)
    restored = ResourceRef.fromDocument(legacy)
    assert restored.loadMode == "full"
    assert restored.required is True
    assert restored.revisionHint is None


def test_add_file_optional_missing_and_revision_hint(tmp_path):
    manager = ResourceManager()
    missing = tmp_path / "missing.md"

    assert manager.addFile(missing, required=False) is None
    with pytest.raises(FileNotFoundError):
        manager.addFile(missing)
    assert manager.toDocument()["resources"] == []

    path = tmp_path / "source.md"
    path.write_text("body", encoding="utf-8")
    digest = hashlib.sha256(b"body").hexdigest()
    reference = manager.addFile(path, revisionHint=digest)
    assert reference.revisionHint == digest
    with pytest.raises(ValueError, match="revisionHint"):
        manager.addFile(path, revisionHint="0" * 64, required=False)


def test_resource_validation_rereads_file_content_and_refresh_recovers(tmp_path):
    path = tmp_path / "source.md"
    path.write_text("original", encoding="utf-8")
    manager = ResourceManager()
    reference = manager.addFile(path)
    manager.materialize(reference.id)
    manager.validate()

    path.write_text("modified", encoding="utf-8")
    with pytest.raises(ValueError, match="digest"):
        manager.validate()

    manager.refresh(reference.id)
    manager.validate()
    assert reference.digest == hashlib.sha256(b"modified").hexdigest()


def test_inline_resource_validation_compares_in_memory_data():
    manager = ResourceManager()
    reference = manager.addText("value")
    manager.validate()
    reference._data = b"changed"
    with pytest.raises(ValueError, match="digest"):
        manager.validate()


def test_file_load_mode_validation_rejects_invalid_ranges(tmp_path):
    path = tmp_path / "source.md"
    path.write_text("body", encoding="utf-8")
    manager = ResourceManager()

    for mode in (("excerpt", 0, 1), ("excerpt", 2, 1), ("unknown",)):
        with pytest.raises(ValueError):
            manager.addFile(path, loadMode=mode)
    with pytest.raises(ValueError):
        manager.addFile(path, required="yes")


def test_entry_rejects_unknown_sections_and_roles(tmp_path):
    with pytest.raises(ValueError, match="section"):
        Entry("entry-1", None, "elsewhere", "user", "text")
    with pytest.raises(ValueError, match="role"):
        Entry("entry-2", None, "body", "developer", "text")


def test_serializer_rejects_unsupported_entries_before_provider(tmp_path):
    context = AgentContext("context", tmp_path)
    entry = context.appendUser("text")
    entry._role = "developer"

    with pytest.raises(ValueError, match="Unsupported context entry"):
        ContextSerializer().serialize(context)


def test_serializer_renders_reference_as_location_without_body(tmp_path):
    path = tmp_path / "source.md"
    path.write_text("secret body", encoding="utf-8")
    context = AgentContext("context", tmp_path)
    context.setAlwaysOn(Path("source.md"), loadMode="reference")

    serialized = ContextSerializer().serialize(context)

    assert "secret body" not in serialized.alwaysOnText
    assert referenceLocation(str(path), "none") in serialized.alwaysOnText


def test_serializer_slices_excerpts_and_rejects_out_of_range(tmp_path):
    path = tmp_path / "source.md"
    path.write_text("line one\nline two\nline three\n", encoding="utf-8")
    context = AgentContext("context", tmp_path)
    context.setAlwaysOn(Path("source.md"), loadMode=("excerpt", 2, 3))

    serialized = ContextSerializer().serialize(context)
    assert serialized.alwaysOnText == "line two\nline three"

    beyond = AgentContext("beyond", tmp_path)
    beyond.setAlwaysOn(Path("source.md"), loadMode=("excerpt", 3, 4))
    with pytest.raises(ValueError, match="out of range"):
        ContextSerializer().serialize(beyond)
