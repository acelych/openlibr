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

    assert "secret body" not in serialized.always_on_text
    assert referenceLocation(str(path), "none") in serialized.always_on_text


def test_serializer_slices_excerpts_and_rejects_out_of_range(tmp_path):
    path = tmp_path / "source.md"
    path.write_text("line one\nline two\nline three\n", encoding="utf-8")
    context = AgentContext("context", tmp_path)
    context.setAlwaysOn(Path("source.md"), loadMode=("excerpt", 2, 3))

    serialized = ContextSerializer().serialize(context)
    assert serialized.always_on_text == "line two\nline three"

    beyond = AgentContext("beyond", tmp_path)
    beyond.setAlwaysOn(Path("source.md"), loadMode=("excerpt", 3, 4))
    with pytest.raises(ValueError, match="out of range"):
        ContextSerializer().serialize(beyond)


def test_always_on_entries_lead_body_entries_without_reordering_each_turn(
    tmp_path,
):
    context = AgentContext("context", tmp_path)
    first = context.appendUser("first")
    assistant = context.appendAssistant("answer")
    context.injectEachTurnText("each turn")

    context.setAlwaysOnText("rule one")
    context.setAlwaysOnText("rule two", mode="append")
    context.setAlwaysOnText("rule three", mode="append")

    entries = entriesOf(context)
    assert [entry["content"]["text"] for entry in entries[:3]] == [
        "rule one", "rule two", "rule three",
    ]
    assert [entry["role"] for entry in entries[:3]] == ["system"] * 3
    assert [entry["id"] for entry in entries[3:]] == [first.id, assistant.id]
    assert len(context.toDocument()["body"]["eachTurnEntries"]) == 1

    context.setAlwaysOnText("only rule", mode="replace")

    entries = entriesOf(context)
    assert [entry["role"] for entry in entries] == ["system", "user", "assistant"]
    assert entries[0]["content"] == {"type": "text", "text": "only rule"}
    assert [entry["id"] for entry in entries[1:]] == [first.id, assistant.id]


def test_inject_each_turn_accepts_files_and_text_outside_the_body(tmp_path):
    guidance = tmp_path / "guidance.md"
    guidance.write_text("from file", encoding="utf-8")
    context = AgentContext("context", tmp_path)

    context.injectEachTurn(Path("guidance.md"))
    context.injectEachTurnText("literal")
    entries = context._body.eachTurnEntries()

    assert [entry.section for entry in entries] == ["eachTurn", "eachTurn"]
    assert [entry.role for entry in entries] == ["system", "system"]
    assert [entry.turnId for entry in entries] == [None, None]
    assert isinstance(entries[0].content, ResourceRef)
    assert context._resources.materialize(entries[0].content.id) == "from file"
    assert entries[1].content == "literal"
    assert context.toDocument()["body"]["entries"] == []

    document = context.toDocument()
    assert [entry["id"] for entry in document["body"]["eachTurnEntries"]] == [
        entry.id for entry in entries
    ]
    assert [
        entry["content"]["type"]
        for entry in document["body"]["eachTurnEntries"]
    ] == ["resource", "text"]


def test_sources_are_paths_relative_to_base(tmp_path):
    nested = tmp_path / "docs"
    nested.mkdir()
    (nested / "policy.md").write_text("policy body", encoding="utf-8")
    context = AgentContext("context", tmp_path)

    context.setAlwaysOn("docs/policy.md")
    fileEntry = context._body.entries()[0]
    assert isinstance(fileEntry.content, ResourceRef)
    assert context._resources.materialize(fileEntry.content.id) == "policy body"

    included = context.insertFile(Path("docs/policy.md"))

    assert included.section == "body"
    assert included.role == "user"
    assert included.turnId is not None
    assert isinstance(included.content, ResourceRef)
    assert context._resources.materialize(included.content.id) == "policy body"
    origins = {
        Path(resource["origin"])
        for resource in context.toDocument()["resources"]["resources"]
    }
    assert (nested / "policy.md").resolve() in origins


def test_entry_editing_rejects_identity_changes_and_invalid_positions(tmp_path):
    context = AgentContext("context", tmp_path)
    first = context.appendUser("first")
    second = context.appendUser("second")

    with pytest.raises(ValueError):
        context.insert(0, first)
    with pytest.raises(ValueError):
        context.insert(3, Entry("extra", None, "body", "user", "extra"))
    with pytest.raises(KeyError):
        context.get("missing")

    with pytest.raises(ValueError):
        context.move(first.id, 5)
    assert [entry["id"] for entry in entriesOf(context)] == [first.id, second.id]

    with pytest.raises(ValueError):
        context.replace(
            first.id, Entry("other", first.turnId, "body", "user", "changed"),
        )
    assert context.get(first.id).content == "first"

    context.remove(first.id)
    with pytest.raises(KeyError):
        context.remove(first.id)
    with pytest.raises(KeyError):
        context.replace(
            first.id, Entry(first.id, first.turnId, "body", "user", "updated"),
        )


def test_retention_rules_keep_non_turn_entries_and_range_clears_turns(tmp_path):
    context = AgentContext("retain", tmp_path)
    context.setAlwaysOnText("system rule")
    context.injectEachTurnText("each rule")
    first = context.appendUser("first")
    context.appendAssistant("first answer")
    second = context.appendUser("second")
    context.appendAssistant("second answer")

    context.onEachTurn().turns().last(1).keep()

    remaining = entriesOf(context)
    assert {
        entry["turnId"] for entry in remaining if entry["turnId"] is not None
    } == {first.turnId, second.turnId}
    assert len(context.toDocument()["body"]["eachTurnEntries"]) == 1

    context.applyAfterTurn()
    remaining = entriesOf(context)
    assert {
        entry["turnId"] for entry in remaining if entry["turnId"] is not None
    } == {second.turnId}
    assert any(entry["role"] == "system" for entry in remaining)

    kept = AgentContext("kept", tmp_path)
    kept.setAlwaysOnText("system rule")
    kept.appendUser("only user")
    kept.onEachTurn().turns().last(0).keep()
    kept.applyAfterTurn()
    assert [entry["role"] for entry in entriesOf(kept)] == ["system"]

    cleared = AgentContext("cleared", tmp_path)
    cleared.appendUser("user")
    cleared.turns().range(0, 1).dropUserMessages()
    assert entriesOf(cleared) == []


def test_validate_rejects_malformed_tool_pairing(tmp_path):
    early = AgentContext("early", tmp_path)
    early.appendUser("run")
    early.appendToolResult("call-1", "result")
    with pytest.raises(ValueError, match="no earlier tool call"):
        early.validate()

    duplicate = AgentContext("duplicate", tmp_path)
    duplicate.appendUser("run")
    duplicate.appendAssistant("", [ToolCall("same", "run_command", "{}")])
    duplicate.appendAssistant("", [ToolCall("same", "run_command", "{}")])
    duplicate.appendToolResult("same", "done")
    with pytest.raises(ValueError, match="Duplicate tool call id"):
        duplicate.validate()

    missingId = AgentContext("missing-id", tmp_path)
    user = missingId.appendUser("run")
    missingId.appendAssistant("", [ToolCall("call-1", "run_command", "{}")])
    missingId.insert(
        2, Entry("tool-without-id", user.turnId, "body", "tool", "done"),
    )
    with pytest.raises(ValueError, match="must name a tool call"):
        missingId.validate()

    wrongOwner = AgentContext("wrong-owner", tmp_path)
    owner = wrongOwner.appendUser("run")
    wrongOwner.insert(
        1,
        Entry(
            "assistant-with-call-id", owner.turnId, "body", "assistant",
            "text", (), "call-1",
        ),
    )
    with pytest.raises(ValueError, match="Only tool result entries"):
        wrongOwner.validate()

    orphan = AgentContext("orphan", tmp_path)
    orphan.appendUser("run")
    orphan.insert(
        1, Entry("orphan", "turn-99", "body", "assistant", "text"),
    )
    with pytest.raises(ValueError, match="unknown turn"):
        orphan.validate()


def test_sequence_sources_apply_load_modes_to_each_item(tmp_path):
    first = tmp_path / "first.md"
    first.write_text("one\ntwo\nthree\n", encoding="utf-8")
    second = tmp_path / "second.md"
    second.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    context = AgentContext("context", tmp_path)

    context.setAlwaysOn(
        [Path("first.md"), Path("second.md")],
        loadMode=("excerpt", 2, 2),
    )

    entries = context._body.entries()
    assert len(entries) == 2
    assert [entry.content.loadMode for entry in entries] == [
        ("excerpt", 2, 2), ("excerpt", 2, 2),
    ]

    context.injectEachTurn(
        [Path("first.md"), Path("second.md")], loadMode="reference",
    )
    injected = context._body.eachTurnEntries()
    assert [entry.content.loadMode for entry in injected] == [
        "reference", "reference",
    ]


def test_optional_missing_sources_are_skipped(tmp_path):
    context = AgentContext("context", tmp_path)

    context.setAlwaysOn(Path("missing.md"), required=False)
    context.setAlwaysOnText("fallback")
    entries = context._body.entries()
    assert len(entries) == 1
    assert entries[0].content == "fallback"
    assert context.toDocument()["resources"]["resources"] == []

    assert context.injectEachTurn(Path("missing.md"), required=False) is context
    assert context.toDocument()["body"]["eachTurnEntries"] == []
    assert context.insertFile(Path("missing.md"), required=False) is None
    assert [entry["content"]["text"] for entry in entriesOf(context)] == [
        "fallback",
    ]

    for missing in (
        lambda: context.setAlwaysOn(Path("missing.md")),
        lambda: context.injectEachTurn(Path("missing.md")),
        lambda: context.insertFile(Path("missing.md")),
    ):
        with pytest.raises(FileNotFoundError):
            missing()


def test_document_round_trip_preserves_source_load_modes(tmp_path):
    path = tmp_path / "source.md"
    path.write_text("one\ntwo\nthree\n", encoding="utf-8")
    context = AgentContext("context", tmp_path)
    context.setAlwaysOn(Path("source.md"), loadMode="reference")
    context.injectEachTurn(Path("source.md"), loadMode=("excerpt", 2, 3))
    context.insertFile(Path("source.md"), required=False)

    restored = AgentContext.fromDocument(context.toDocument())
    resources = restored.toDocument()["resources"]["resources"]

    modes = {
        resource["loadMode"] if isinstance(resource["loadMode"], str)
        else tuple(resource["loadMode"].values())
        for resource in resources
    }
    assert modes == {"full", "reference", ("excerpt", 2, 3)}
    assert any(resource["required"] is False for resource in resources)
    restored.validate()


def test_turn_view_snapshots_slices_ranges_and_validates_selectors(tmp_path):
    context = AgentContext("turns", tmp_path)
    turns = []
    for index in range(5):
        turns.append(context.appendUser(f"user-{index}").turnId)
        context.appendAssistant(f"answer-{index}")

    assert len(context.turns()) == 5
    assert context.turns()[-2:]._turn_ids == tuple(turns[-2:])
    assert context.turns().last(2)._turn_ids == tuple(turns[-2:])
    assert context.turns().first(3)._turn_ids == tuple(turns[:3])
    assert context.turns().exceptLast()._turn_ids == tuple(turns[:-1])
    assert context.turns().range(1, 4)._turn_ids == tuple(turns[1:4])

    with pytest.raises(ValueError):
        context.turns().range(0, 6)
    with pytest.raises(ValueError):
        context.turns().range(-1, 2)
    with pytest.raises(ValueError):
        context.turns().range(3, 2)
    with pytest.raises(ValueError):
        context.turns().last(-1)
    with pytest.raises(TypeError):
        context.turns()["turn-1"]

    assert context.turns()[-2:].keep() is context
    context.validate()
    assert {
        entry["turnId"] for entry in entriesOf(context)
        if entry["turnId"] is not None
    } == set(turns[-2:])


def test_immediate_turn_selection_edits_keep_validation_valid(tmp_path):
    context = AgentContext("immediate", tmp_path)
    turns = []
    for index in range(3):
        turns.append(context.appendUser(f"user-{index}").turnId)
        context.appendAssistant(f"answer-{index}")

    assert context.turns().range(1, 3).dropUserMessages() is context
    context.validate()
    assert [
        entry["turnId"] for entry in entriesOf(context)
        if entry["role"] == "user"
    ] == [turns[0]]

    assert context.turns().last(1).keep() is context
    context.validate()
    assert {
        entry["turnId"] for entry in entriesOf(context)
        if entry["turnId"] is not None
    } == {turns[-1]}


def test_per_turn_rules_register_without_trimming_until_after_turn(tmp_path):
    retained = AgentContext("retained", tmp_path)
    retained.onEachTurn().turns().last(2).keep()
    turns = []
    for index in range(4):
        turns.append(retained.appendUser(f"user-{index}").turnId)
        retained.appendAssistant(f"answer-{index}")

    assert {
        entry["turnId"] for entry in entriesOf(retained)
        if entry["turnId"] is not None
    } == set(turns)
    retained.applyAfterTurn()
    assert {
        entry["turnId"] for entry in entriesOf(retained)
        if entry["turnId"] is not None
    } == set(turns[-2:])
    retained.validate()

    dropped = AgentContext("dropped", tmp_path)
    dropped.onEachTurn().turns().exceptLast().dropUserMessages()
    turns = []
    for index in range(4):
        turns.append(dropped.appendUser(f"user-{index}").turnId)
        dropped.appendAssistant(f"answer-{index}")

    assert [
        entry["turnId"] for entry in entriesOf(dropped)
        if entry["role"] == "user"
    ] == turns
    dropped.applyAfterTurn()
    assert [
        entry["turnId"] for entry in entriesOf(dropped)
        if entry["role"] == "user"
    ] == [turns[-1]]
    dropped.validate()


def test_chained_context_editing_returns_the_context(tmp_path):
    context = AgentContext("chained", tmp_path)
    for index in range(3):
        context.appendUser(f"user-{index}")
        context.appendAssistant(f"answer-{index}")

    chained = (
        context.setAlwaysOnText("rule")
        .turns().last(2).keep()
        .injectEachTurnText("each rule")
    )

    assert chained is context
    assert len(context._body.eachTurnEntries()) == 1
    assert len(context.turns()) == 2
    context.validate()


def test_document_round_trip_preserves_selectors(tmp_path):
    context = AgentContext("selectors", tmp_path)
    for index in range(3):
        context.appendUser(f"user-{index}")
        context.appendAssistant(f"answer-{index}")
    context.onEachTurn().turns().last(2).keep()
    context.onEachTurn().turns().exceptLast().dropUserMessages()

    document = context.toDocument()
    restored = AgentContext.fromDocument(document)
    body = restored.toDocument()["body"]
    assert body["retainRule"] == {"kind": "last", "n": 2}
    assert body["dropUserRule"] == {"kind": "allExceptLast", "n": 1}
    restored.validate()


def test_serializer_merges_json_and_yaml_resources_as_text(tmp_path):
    payload = tmp_path / "payload.json"
    payload.write_text('{"value": 1}', encoding="utf-8")
    settings = tmp_path / "settings.yaml"
    settings.write_text("value: 1\n", encoding="utf-8")
    context = AgentContext("context", tmp_path)
    context.appendUser("body")
    context.setAlwaysOn([payload, settings])

    serialized = ContextSerializer().serialize(context)

    assert serialized.always_on_text == '{"value": 1}\nvalue: 1\n'
    assert ContextSerializer().supportsMedia("application/json")
    assert ContextSerializer().supportsMedia("application/yaml")


def test_serializer_builds_always_on_and_openai_messages(tmp_path):
    context = AgentContext("context", tmp_path)
    context.appendUser("first")
    context.setAlwaysOnText("system rule")
    context.injectEachTurnText("each rule")
    context.appendAssistant(
        "assistant text", (ToolCall("call-1", "run_command", "{}"),),
    )
    context.appendToolResult("call-1", "tool result")
    context.appendUser("second")

    serialized = ContextSerializer().serialize(context)

    assert serialized.always_on_text == "system rule\neach rule"
    assert serialized.message == "second"
    assert [message["role"] for message in serialized.messages] == [
        "user", "assistant", "tool", "user",
    ]
    assert serialized.messages[1]["tool_calls"] == [{
        "id": "call-1",
        "type": "function",
        "function": {"name": "run_command", "arguments": "{}"},
    }]
    assert serialized.messages[2]["tool_call_id"] == "call-1"
    assert ContextSerializer().supportsMedia("text/plain")
    assert not ContextSerializer().supportsMedia("image/png")


def test_serializer_uses_none_content_for_tool_call_only_assistant(tmp_path):
    context = AgentContext("context", tmp_path)
    context.appendUser("run")
    context.appendAssistant("", (ToolCall("call-1", "run_command", "{}"),))

    serialized = ContextSerializer().serialize(context)

    assert serialized.messages[-1]["role"] == "assistant"
    assert serialized.messages[-1]["content"] is None
    assert serialized.messages[-1]["tool_calls"][0]["id"] == "call-1"


def test_public_context_read_views_expose_entries_resources_and_last_user(
    tmp_path,
):
    path = tmp_path / "source.md"
    path.write_text("line one\nline two\n", encoding="utf-8")
    context = AgentContext("read-views", tmp_path)
    context.setAlwaysOnText("system rule")
    context.appendUser("first question")
    context.appendAssistant("first answer")
    context.appendUser("second question")

    entries = context.entries()
    assert [entry.role for entry in entries] == [
        "system", "user", "assistant", "user",
    ]
    resources = context.resources()
    assert resources == {}

    context.setAlwaysOn(path)
    resource = next(iter(context.resources().values()))
    assert isinstance(resource, ResourceRef)
    with pytest.raises(TypeError):
        context.resources()["other"] = resource

    assert context.lastUserMessage() == "second question"

    fileContext = AgentContext("file-user", tmp_path)
    fileContext.setAlwaysOn(path)
    fileContext.insertFile(path)
    assert fileContext.lastUserMessage() == "line one\nline two\n"

    empty = AgentContext("empty", tmp_path)
    assert empty.lastUserMessage() == ""
