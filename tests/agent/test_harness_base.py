"""Harness base lifecycle, registration and context serialization."""

from pathlib import Path
from threading import Event, Thread

import pytest

from openlibr.agent import Agent, AgentConfig, AgentConfigBuilder, ModelConfig
from openlibr.agent.exec.environment import EnvironmentRequirements
from openlibr.agent.harness import ContextSerializer, Harness
from openlibr.agent.utils.context import AgentContext, ToolCall


pytestmark = pytest.mark.unit


def test_unnamed_adapter_needs_no_registry_or_implicit_default(tmp_path, monkeypatch):
    class UnnamedHarness(Harness):
        @classmethod
        def default(cls, builder):
            raise AssertionError("A constructor must not apply a template")

        def listModels(self):
            return [ModelConfig("local", "test")]

        def _executeNative(self):
            return None

    def no_directory(*args, **kwargs):
        raise AssertionError("Explicit types must not use the product directory")

    monkeypatch.setattr(Harness, "implementations", no_directory)
    builder = AgentConfigBuilder().harness(UnnamedHarness).paths.workspace(tmp_path)
    agent = Agent(builder)
    assert agent.cfg.harness.impl is UnnamedHarness
    assert agent.cfg.harness.options == {}


def test_prepare_copies_values_without_reconstructing_a_builder_subclass():
    class CustomBuilder(AgentConfigBuilder):
        def __init__(self, *, instruction):
            super().__init__()
            self.harness(EchoHarness)
            self.harness.options["instruction"] = instruction

    builder = CustomBuilder(instruction="keep this setup")
    prepared = Harness.prepare(builder)
    assert prepared.harness.impl is EchoHarness
    assert prepared.harness.options == {"instruction": "keep this setup"}
    assert builder.harness.options == {"instruction": "keep this setup"}


class EchoHarness(Harness):
    name = "echo-harness-test"
    contextStages = ("beforeRequest", "afterTurn")
    features = ("alwaysOn", "cancellation", "streaming")

    def _requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements(workDirectory=self._cfg.paths.workspace)

    def listModels(self):
        return []

    def _executeNative(self) -> None:
        self._text = self._serializer.serialize(self._context).message


def makeConfig(tmp_path: Path) -> AgentConfig:
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    builder = (
        AgentConfig.builder()
        .paths.workspace(workspace)
        .paths.adapter(tmp_path / "adapter")
        .exec.mode("host")
        .exec.temp_root(tmp_path / "runs")
        .exec.artifact_directory(tmp_path / "artifacts")
        .harness(EchoHarness)
    )
    return builder.build()


def makeContext(tmp_path: Path, text: str = "hello") -> AgentContext:
    context = AgentContext("context", tmp_path)
    context.appendUser(text)
    return context


def test_registration_catalog_and_unknown_names():
    assert Harness.implementations()["echo-harness-test"] is EchoHarness
    assert "echo-harness-test" in Harness.names()
    assert not hasattr(Harness, "resolve")
    with pytest.raises(KeyError):
        Harness.implementations()["missing-harness"]


def test_base_configure_is_a_noop():
    builder = AgentConfig.builder().harness(EchoHarness)
    builder.harness.options["keep"] = "value"
    before = builder.build().harness.options

    assert EchoHarness._configure(builder) is None

    assert builder.build().harness.options == before


class PrepareHarness(Harness):
    name = "prepare-harness-test"
    observations: list[tuple] = []

    @classmethod
    def _configure(
        cls, rootBuilder, *, environment=None, paths=None,
        configDirectory=None, settings=None,
    ) -> None:
        cls.observations.append(
            (dict(environment or {}), paths, configDirectory, settings)
        )
        rootBuilder.harness.options.setdefault("configured", True)

    def _requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements(workDirectory=self._cfg.paths.workspace)

    def listModels(self):
        return []

    def _executeNative(self) -> None:
        return None


def test_prepare_copies_the_builder_and_merges_the_environment(tmp_path):
    PrepareHarness.observations.clear()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    builder = (
        AgentConfig.builder()
        .paths.workspace(workspace)
        .paths.adapter(tmp_path / "adapter")
        .exec.mode("host")
        .exec.temp_root(tmp_path / "runs")
        .exec.artifact_directory(tmp_path / "artifacts")
        .harness(PrepareHarness)
    )
    builder.environment.update({"ROOT": "1"})
    builder.harness.environment.update({"SCOPED": "2"})
    settings = {"setting": True}

    config = Harness.prepare(
        builder,
        paths={"named": "value"},
        configDirectory=tmp_path,
        settings=settings,
    )

    assert config.harness.impl is PrepareHarness
    assert config.harness.options["configured"] is True
    assert PrepareHarness.observations == [
        (
            {"ROOT": "1", "SCOPED": "2"},
            {"named": "value"},
            tmp_path,
            settings,
        ),
    ]
    assert builder.build().harness.options == {}


def test_harness_exposes_no_public_run_entry():
    assert not hasattr(Harness, "run")
    for name in ("cancel", "load", "eject", "supports", "stderr", "returncode"):
        assert not hasattr(Harness, name)
    assert callable(Harness._runInContext)
    assert callable(Harness._supports)


def test_run_and_repeat_run(tmp_path):
    config = makeConfig(tmp_path)
    harness = EchoHarness(config)
    context = makeContext(tmp_path)

    harness._runInContext(context)
    assert harness.succeeded and harness.text == "hello"

    context.appendUser("second")
    harness._runInContext(context)
    assert harness.succeeded and harness.text == "second"


def test_run_in_context_is_atomic_and_retains_the_context(tmp_path):
    harness = EchoHarness(makeConfig(tmp_path))
    context = makeContext(tmp_path)

    harness._runInContext(context)

    assert harness.succeeded and harness.text == "hello"
    assert harness._context is context


def test_run_in_context_rejects_overlapping_runs_while_running(tmp_path):
    harness = EchoHarness(makeConfig(tmp_path))
    context = makeContext(tmp_path)
    entered, release = Event(), Event()

    def blocking() -> None:
        entered.set()
        release.wait(5)
        EchoHarness._executeNative(harness)

    harness._executeNative = blocking
    thread = Thread(
        target=lambda: harness._runInContext(context)
    )
    thread.start()
    try:
        assert entered.wait(5)
        with pytest.raises(RuntimeError, match="already running"):
            harness._runInContext(context)
    finally:
        release.set()
        thread.join(5)
    assert harness.succeeded and harness.text == "hello"


def test_context_stage_defaults(tmp_path):
    assert Harness.contextStages == ("beforeRequest",)
    harness = EchoHarness(makeConfig(tmp_path))

    harness._runInContext(makeContext(tmp_path))

    assert "afterTurn" in EchoHarness.contextStages


def test_run_accepts_dropped_old_user_turns(tmp_path):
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
    harness._runInContext(context)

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

    harness._runInContext(context)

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
    harness._runInContext(context)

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


def test_token_usage_model_listing_and_exec_config(tmp_path):
    config = makeConfig(tmp_path)
    harness = EchoHarness(config)

    assert harness.tokenUsage(makeContext(tmp_path), "tokens") is None
    assert harness.listModels() == []
    assert Harness.listModels.__isabstractmethod__
    assert harness.cfg is config
    assert harness._execution.cfg is config
    assert harness._execution.cfg.exec is config.exec
    assert harness._execution.cfg.exec.temp_root == (tmp_path / "runs")
