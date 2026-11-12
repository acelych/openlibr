"""AgentContext public editing surface: ordering, rules and documents."""

from pathlib import Path

import pytest

from openlibr.agent.utils.context import (
    AgentContext,
    Entry,
    ResourceRef,
    ToolCall,
)


pytestmark = pytest.mark.unit


def entriesOf(context: AgentContext) -> list[dict]:
    return context.toDocument()["body"]["entries"]


def eachTurnOf(context: AgentContext) -> list[dict]:
    return context.toDocument()["body"]["eachTurnEntries"]


def test_always_on_replace_and_append_keep_body_order(tmp_path):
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
    assert len(eachTurnOf(context)) == 1

    context.setAlwaysOnText("only rule", mode="replace")

    entries = entriesOf(context)
    assert [entry["role"] for entry in entries] == ["system", "user", "assistant"]
    assert entries[0]["content"] == {"type": "text", "text": "only rule"}
    assert [entry["id"] for entry in entries[1:]] == [first.id, assistant.id]
    assert context.get(first.id).content == "first"
    assert len(eachTurnOf(context)) == 1

    with pytest.raises(ValueError):
        context.setAlwaysOnText("rule", mode="invalid")
    with pytest.raises(ValueError):
        context.setAlwaysOnText("")
    with pytest.raises(TypeError):
        context.setAlwaysOn([object()])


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
    assert entriesOf(context) == []

    document = context.toDocument()
    assert [entry["id"] for entry in eachTurnOf(context)] == [
        entry.id for entry in entries
    ]
    assert [entry["content"]["type"] for entry in eachTurnOf(context)] == [
        "resource", "text",
    ]
    resourceIds = {
        resource["id"] for resource in document["resources"]["resources"]
    }
    assert entries[0].content.id in resourceIds


def test_sources_are_paths_relative_to_base(tmp_path):
    nested = tmp_path / "docs"
    nested.mkdir()
    (nested / "policy.md").write_text("policy body", encoding="utf-8")
    context = AgentContext("context", tmp_path)

    context.setAlwaysOn("docs/policy.md")
    fileEntry = context._body.entries()[0]
    assert isinstance(fileEntry.content, ResourceRef)
    assert context._resources.materialize(fileEntry.content.id) == "policy body"

    fileEntry = context.insertFile(Path("docs/policy.md"))

    assert fileEntry.section == "body"
    assert fileEntry.role == "user"
    assert fileEntry.turnId is not None
    assert isinstance(fileEntry.content, ResourceRef)
    assert context._resources.materialize(fileEntry.content.id) == "policy body"
    origins = {
        Path(resource["origin"])
        for resource in context.toDocument()["resources"]["resources"]
    }
    assert (nested / "policy.md").resolve() in origins


def test_entry_editing_keeps_stable_ids_and_rejects_identity_changes(tmp_path):
    context = AgentContext("context", tmp_path)
    first = context.appendUser("first")
    second = context.appendUser("second")

    with pytest.raises(ValueError):
        context.insert(0, first)
    with pytest.raises(ValueError):
        context.insert(3, Entry("extra", None, "body", "user", "extra"))
    with pytest.raises(KeyError):
        context.get("missing")

    moved = context.move(first.id, 1)
    assert moved.id == first.id
    assert [entry["id"] for entry in entriesOf(context)] == [second.id, first.id]

    with pytest.raises(ValueError):
        context.move(first.id, 5)
    assert context.get(first.id).id == first.id
    assert [entry["id"] for entry in entriesOf(context)] == [second.id, first.id]
    assert context.move(first.id, 0).id == first.id

    with pytest.raises(ValueError):
        context.replace(
            first.id, Entry("other", first.turnId, "body", "user", "changed"),
        )
    assert context.get(first.id).content == "first"

    replacement = Entry(first.id, first.turnId, "body", "user", "updated")
    assert context.replace(first.id, replacement).id == first.id
    assert context.get(first.id).content == "updated"

    removed = context.remove(first.id)
    assert removed.id == first.id
    with pytest.raises(KeyError):
        context.get(first.id)
    with pytest.raises(KeyError):
        context.remove(first.id)
    with pytest.raises(KeyError):
        context.replace(first.id, replacement)


def test_retention_rules_prune_turns_and_keep_non_turn_entries(tmp_path):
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
    assert context.toDocument()["body"]["retainRule"] == {
        "kind": "last", "n": 1,
    }
    assert len(eachTurnOf(context)) == 1

    context.applyAfterTurn()
    remaining = entriesOf(context)
    assert {
        entry["turnId"] for entry in remaining if entry["turnId"] is not None
    } == {second.turnId}
    assert any(entry["role"] == "system" for entry in remaining)

    third = context.appendUser("third")
    context.appendAssistant("third answer")
    context.applyAfterTurn()
    remaining = entriesOf(context)
    assert {
        entry["turnId"] for entry in remaining if entry["turnId"] is not None
    } == {third.turnId}
    assert first.turnId not in {entry["turnId"] for entry in remaining}

    kept = AgentContext("kept", tmp_path)
    kept.setAlwaysOnText("system rule")
    kept.appendUser("only user")
    kept.onEachTurn().turns().last(0).keep()
    assert [entry["role"] for entry in entriesOf(kept)] == ["system", "user"]
    kept.applyAfterTurn()
    assert [entry["role"] for entry in entriesOf(kept)] == ["system"]
    assert kept.toDocument()["body"]["retainRule"] == {
        "kind": "last", "n": 0,
    }

    dropped = AgentContext("dropped", tmp_path)
    dropped.appendUser("old user")
    dropped.appendAssistant("old answer")
    newUser = dropped.appendUser("new user")
    dropped.appendAssistant("new answer")

    dropped.onEachTurn().turns().exceptLast().dropUserMessages()

    userTurns = [
        entry["turnId"] for entry in entriesOf(dropped)
        if entry["role"] == "user"
    ]
    assert len(userTurns) == 2 and userTurns[-1] == newUser.turnId
    dropped.applyAfterTurn()
    userTurns = [
        entry["turnId"] for entry in entriesOf(dropped)
        if entry["role"] == "user"
    ]
    assert userTurns == [newUser.turnId]
    assert len([
        entry for entry in entriesOf(dropped) if entry["role"] == "assistant"
    ]) == 2
    assert dropped.toDocument()["body"]["dropUserRule"] == {
        "kind": "allExceptLast", "n": 1,
    }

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


def test_document_round_trip_preserves_entries_rules_and_resources(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    system = sources / "system.md"
    system.write_text("SYSTEM BODY", encoding="utf-8")

    context = AgentContext(
        "roundtrip", tmp_path, revision=4, productSessionID="session-7",
    )
    context.setAlwaysOn(Path("sources/system.md"))
    ruleEntry = context._body.entries()[0]
    context.setAlwaysOnText("literal rule", mode="append")
    context.setAlwaysOnText("appended rule", mode="append")
    context.injectEachTurnText("each turn rule")
    context.insertFile(Path("sources/system.md"), role="user")
    user = context.appendUser("question")
    context.appendAssistant("answer")
    context.onEachTurn().turns().last(1).keep()
    context.onEachTurn().turns().exceptLast().dropUserMessages()

    document = context.toDocument()
    restored = AgentContext.fromDocument(document)

    assert restored.id == "roundtrip"
    assert restored.base == tmp_path.resolve()
    assert restored.revision == 4
    assert restored.productSessionID == "session-7"

    body = restored.toDocument()["body"]
    assert body["alwaysOnMode"] == "append"
    assert body["retainRule"] == {"kind": "last", "n": 1}
    assert body["dropUserRule"] == {"kind": "allExceptLast", "n": 1}
    assert [entry["id"] for entry in body["entries"]] == [
        entry["id"] for entry in entriesOf(context)
    ]
    assert [entry["section"] for entry in body["entries"]] == [
        entry["section"] for entry in entriesOf(context)
    ]
    assert [entry["turnId"] for entry in body["entries"]] == [
        entry["turnId"] for entry in entriesOf(context)
    ]
    assert [entry["id"] for entry in body["eachTurnEntries"]] == [
        entry["id"] for entry in eachTurnOf(context)
    ]

    assert restored.get(user.id).content == "question"
    restoredRule = restored.get(ruleEntry.id)
    assert isinstance(restoredRule.content, ResourceRef)
    assert restored._resources.materialize(restoredRule.content.id) == "SYSTEM BODY"
    assert restored.toDocument()["resources"] == document["resources"]
    restored.validate()


def test_source_load_modes_apply_to_each_sequence_item(tmp_path):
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
    assert eachTurnOf(context) == []
    assert context.insertFile(Path("missing.md"), required=False) is None
    assert [entry["content"]["text"] for entry in entriesOf(context)] == ["fallback"]

    with pytest.raises(FileNotFoundError):
        context.setAlwaysOn(Path("missing.md"))
    with pytest.raises(FileNotFoundError):
        context.injectEachTurn(Path("missing.md"))
    with pytest.raises(FileNotFoundError):
        context.insertFile(Path("missing.md"))


def test_text_methods_keep_literal_text_without_files(tmp_path):
    context = AgentContext("context", tmp_path)

    context.setAlwaysOnText("literal")
    context.injectEachTurnText("each literal")

    assert entriesOf(context)[0]["content"] == {
        "type": "text", "text": "literal",
    }
    assert eachTurnOf(context)[0]["content"] == {
        "type": "text", "text": "each literal",
    }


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


def test_turn_view_snapshots_slices_last_first_except_last_and_range(tmp_path):
    context = AgentContext("turns", tmp_path)
    turns = []
    for index in range(5):
        turns.append(context.appendUser(f"user-{index}").turnId)
        context.appendAssistant(f"answer-{index}")

    assert len(context.turns()) == 5
    assert context.turns()[-2:]._turnIds == tuple(turns[-2:])
    assert context.turns().last(2)._turnIds == tuple(turns[-2:])
    assert context.turns().first(3)._turnIds == tuple(turns[:3])
    assert context.turns().exceptLast()._turnIds == tuple(turns[:-1])
    assert context.turns().range(1, 4)._turnIds == tuple(turns[1:4])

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
