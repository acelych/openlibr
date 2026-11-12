"""Harness base lifecycle, registration and context serialization."""

from pathlib import Path
from threading import Event, Thread

import pytest

from openlibr.agent.exec.environment import EnvironmentRequirements
from openlibr.agent.harness import ContextSerializer, Harness
from openlibr.agent.utils.configuration import AgentConfig
from openlibr.agent.utils.context import AgentContext, ToolCall


pytestmark = pytest.mark.unit


class EchoHarness(Harness):
    name = "echo-harness-test"
    contextStages = ("beforeRequest", "afterTurn")
    features = ("alwaysOn", "cancellation", "streaming")

    @classmethod
    def assembleConfig(cls, cfg) -> None:
        return None

    def _requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements(workDirectory=self._cfg.paths.workspace)

    def _executeNative(self) -> None:
        self._text = self._serializer.serialize(self._context).message


def makeConfig(tmp_path: Path) -> AgentConfig:
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    builder = (
        AgentConfig.builder()
        .harness.active("echo-harness-test")
        .workspace(workspace)
        .adapter(tmp_path / "adapter")
        .exec.mode("host")
        .exec.tempRoot(tmp_path / "runs")
        .exec.artifactDirectory(tmp_path / "artifacts")
    )
    return builder.build()


def makeContext(tmp_path: Path, text: str = "hello") -> AgentContext:
    context = AgentContext("context", tmp_path)
    context.appendUser(text)
    return context


def test_registration_resolution_and_unknown_names():
    assert Harness.resolve("echo-harness-test") is EchoHarness
    assert "echo-harness-test" in Harness.names()
    with pytest.raises(KeyError):
        Harness.resolve("missing-harness")


def test_base_assemble_config_is_a_noop():
    builder = AgentConfig.builder().harness.active("echo-harness-test")
    assert builder.harness.native("keep", "value") is builder
    before = builder.build().optionsFor("echo-harness-test")

    assert EchoHarness.assembleConfig(builder.harness) is None

    assert builder.build().optionsFor("echo-harness-test") == before


def test_load_run_and_repeat_run(tmp_path):
    config = makeConfig(tmp_path)
    harness = EchoHarness(config)
    context = makeContext(tmp_path)

    harness.load(context)
    harness.run(invocationId="first")
    assert harness.succeeded and harness.text == "hello"

    context.appendUser("second")
    harness.run(invocationId="second")
    assert harness.succeeded and harness.text == "second"

    harness.eject()
    with pytest.raises(RuntimeError):
        harness.run(invocationId="third")


def test_load_and_eject_are_rejected_while_running(tmp_path):
    harness = EchoHarness(makeConfig(tmp_path))
    context = makeContext(tmp_path)
    harness.load(context)
    entered, release = Event(), Event()

    def blocking() -> None:
        entered.set()
        release.wait(5)
        EchoHarness._executeNative(harness)

    harness._executeNative = blocking
    thread = Thread(target=lambda: harness.run(invocationId="running"))
    thread.start()
    try:
        assert entered.wait(5)
        with pytest.raises(RuntimeError):
            harness.load(context)
        with pytest.raises(RuntimeError):
            harness.eject()
    finally:
        release.set()
        thread.join(5)
    assert harness.succeeded and harness.text == "hello"


def test_context_stage_defaults_and_run_invocation_id(tmp_path):
    assert Harness.contextStages == ("beforeRequest",)
    harness = EchoHarness(makeConfig(tmp_path))
    assert harness.invocationId == ""

    harness.load(makeContext(tmp_path))
    harness.run(invocationId="readable")

    assert harness.invocationId == "readable"
    assert "afterTurn" in EchoHarness.contextStages


def test_load_and_run_accept_dropped_old_user_turns(tmp_path):
    harness = EchoHarness(makeConfig(tmp_path))
    context = AgentContext("context", tmp_path)
    first = context.appendUser("first")
    context.appendAssistant("first answer")
    context.appendUser("second")
    context.appendAssistant("second answer")
    context.onEachTurn().turns().exceptLast().dropUserMessages()

    assert first.turnId in {
        entry.turnId for entry in context._body.entries()
        if entry.role == "user"
    }
    harness.load(context)
    harness.run(invocationId="drop")

    assert harness.succeeded and harness.text == "second"
    assert first.turnId not in {
        entry.turnId for entry in context._body.entries()
        if entry.role == "user"
    }


def test_after_turn_rules_apply_after_a_successful_run(tmp_path):
    harness = EchoHarness(makeConfig(tmp_path))
    context = AgentContext("context", tmp_path)
    for index in range(3):
        context.appendUser(f"user-{index}")
        context.appendAssistant(f"answer-{index}")
    context.onEachTurn().turns().last(1).keep()

    harness.load(context)
    harness.run(invocationId="retain")

    assert harness.succeeded
    assert len(context.turns()) == 1


def test_after_turn_rules_do_not_apply_after_failure(tmp_path):
    harness = EchoHarness(makeConfig(tmp_path))
    context = makeContext(tmp_path)
    context.appendAssistant("answer")
    context.onEachTurn().turns().last(0).keep()

    def fail() -> None:
        raise RuntimeError("native failure")

    harness._executeNative = fail
    harness.load(context)
    harness.run(invocationId="failure")

    assert harness.status == "failed"
    assert len(context.turns()) == 1


def test_json_and_yaml_file_resources_serialize_as_text(tmp_path):
    payload = tmp_path / "payload.json"
    payload.write_text('{"value": 1}', encoding="utf-8")
    settings = tmp_path / "settings.yaml"
    settings.write_text("value: 1\n", encoding="utf-8")
    context = makeContext(tmp_path, "body")
    context.setAlwaysOn([payload, settings])

    serialized = ContextSerializer().serialize(context)

    assert serialized.alwaysOnText == '{"value": 1}\nvalue: 1\n'
    assert ContextSerializer().supportsMedia("application/json")
    assert ContextSerializer().supportsMedia("application/yaml")


def test_serializer_builds_always_on_and_openai_messages(tmp_path):
    context = makeContext(tmp_path, "first")
    context.setAlwaysOnText("system rule")
    context.injectEachTurnText("each rule")
    context.appendAssistant(
        "assistant text", (ToolCall("call-1", "run_command", "{}"),),
    )
    context.appendToolResult("call-1", "tool result")
    context.appendUser("second")

    serialized = ContextSerializer().serialize(context)

    assert serialized.alwaysOnText == "system rule\neach rule"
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
    context = makeContext(tmp_path, "run")
    context.appendAssistant("", (ToolCall("call-1", "run_command", "{}"),))

    serialized = ContextSerializer().serialize(context)

    assert serialized.messages[-1]["role"] == "assistant"
    assert serialized.messages[-1]["content"] is None
    assert serialized.messages[-1]["tool_calls"][0]["id"] == "call-1"


def test_default_token_usage_model_listing_and_exec_config(tmp_path):
    config = makeConfig(tmp_path)
    harness = EchoHarness(config)

    assert harness.tokenUsage(makeContext(tmp_path), "tokens") is None
    with pytest.raises(NotImplementedError, match="not supported by echo-harness-test"):
        harness.listModels()
    assert harness.cfg is config
    assert harness._execution.cfg is config
    assert harness._execution.cfg.exec is config.exec
    assert harness._execution.cfg.exec.tempRoot == (tmp_path / "runs")
