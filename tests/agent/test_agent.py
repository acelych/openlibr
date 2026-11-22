"""The public Agent object, its result value and its context repository."""

import json
from pathlib import Path
from threading import Event, Thread

import pytest

from openlibr.agent import (
    Agent,
    AgentConfig,
    AgentConfigBuilder,
    AgentContext,
    AgentResult,
    EnvConfig,
    Harness,
    ModelSpec,
)


pytestmark = pytest.mark.unit


class EchoHarness(Harness):
    name = "echo-test"
    contextStages = ("beforeRequest", "afterTurn")

    features = (
        "alwaysOn", "sessionResume", "cancellation", "streaming",
    )
    executed: list[str] = []
    closed: list[str] = []

    def __init__(self, config: AgentConfig) -> None:
        super().__init__(config)
        self.started = Event()
        self.gate: Event | None = None

    def listModels(self):
        return [ModelSpec("echo", "model")]

    def execute(self) -> None:
        EchoHarness.executed.append(self.name)
        if self.gate is not None:
            self.started.set()
            self.gate.wait(5)
        self.complete(self.serializer.serialize(self.context).message)

    def close(self) -> None:
        EchoHarness.closed.append(self.name)


class NoStageHarness(Harness):
    name = "no-stage"
    contextStages = ()

    def listModels(self):
        return [ModelSpec("no-stage", "model")]

    def execute(self) -> None:
        self.complete("")


class EchoTwoHarness(Harness):
    name = "echo-two"

    features = ("alwaysOn", "cancellation", "streaming")
    executed: list[str] = []

    def listModels(self):
        return [ModelSpec("echo", "two-model")]

    def execute(self) -> None:
        EchoTwoHarness.executed.append(self.name)
        self.complete(self.serializer.serialize(self.context).message)


class DiscoveryFailHarness(NoStageHarness):
    name = "discovery-fail"
    workspaces: list[Path] = []

    def __init__(self, config: AgentConfig) -> None:
        super().__init__(config)
        DiscoveryFailHarness.workspaces.append(config.env.workspace)

    def listModels(self):
        raise NotImplementedError("discovery unavailable")


class ConstructionFailHarness(NoStageHarness):
    name = "construction-fail"
    workspaces: list[Path] = []

    def __init__(self, config: AgentConfig) -> None:
        super().__init__(config)
        ConstructionFailHarness.workspaces.append(config.env.workspace)
        raise RuntimeError("candidate construction failed")


class CloseFailHarness(NoStageHarness):
    name = "close-fail"
    closes: list[str] = []

    def close(self) -> None:
        CloseFailHarness.closes.append(self.name)
        super().close()
        if len(CloseFailHarness.closes) == 1:
            raise RuntimeError("close failed")


def makeConfig(tmp_path: Path) -> AgentConfigBuilder:
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    builder = AgentConfigBuilder()
    builder.env.workspace(workspace)
    builder.env.mode("host")
    builder.harness(EchoHarness)
    return builder


def userTexts(context: AgentContext) -> list[str]:
    return [
        entry["content"]["text"]
        for entry in context.toDocument()["body"]["entries"]
        if entry["role"] == "user"
    ]


@pytest.fixture(autouse=True)
def adapterHome(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture(autouse=True)
def resetExecutions():
    EchoHarness.executed.clear()
    EchoHarness.closed.clear()
    EchoTwoHarness.executed.clear()
    DiscoveryFailHarness.workspaces.clear()
    ConstructionFailHarness.workspaces.clear()
    CloseFailHarness.closes.clear()
    yield
    EchoHarness.executed.clear()
    EchoHarness.closed.clear()
    EchoTwoHarness.executed.clear()
    DiscoveryFailHarness.workspaces.clear()
    ConstructionFailHarness.workspaces.clear()
    CloseFailHarness.closes.clear()


def test_agent_construction_does_not_run_product_preparation(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("Agent construction must not call Harness.prepare")

    monkeypatch.setattr(Harness, "prepare", fail)
    agent = Agent(makeConfig(tmp_path))
    try:
        assert agent.cfg.harness.impl is EchoHarness
    finally:
        agent.close()


def test_agent_construction_and_minimal_result(tmp_path):
    config = makeConfig(tmp_path)
    agent = Agent(config)
    try:
        assert agent.cfg.harness.impl is EchoHarness
        result = agent.run(agent.newContext(), "hello")

        assert isinstance(result, AgentResult)
        assert result.status == "succeeded"
        assert result.text == "hello"
        assert result.error is None
        assert result.artifacts == {}
        assert result.turns == 1
        assert result.complete
        assert EchoHarness.executed == ["echo-test"]

        with pytest.raises(TypeError):
            Agent(object())
        with pytest.raises(ValueError):
            AgentResult("unknown")
    finally:
        agent.close()


def test_result_records_reported_artifact_paths_without_touching_files(tmp_path):
    reported = tmp_path / "report.txt"
    reported.write_text("data", encoding="utf-8")

    result = AgentResult(
        "succeeded", text="done", artifacts={"report": reported},
    )
    reported.unlink()

    assert result.status == "succeeded"
    assert result.text == "done"
    assert result.artifacts == {"report": reported}
    assert not reported.exists()


def test_result_accepts_only_the_execution_error_kinds():
    for kind in (None, "harness", "unsupported", "cancelled"):
        assert AgentResult("failed", errorKind=kind).errorKind == kind
    with pytest.raises(ValueError, match="error kind"):
        AgentResult("failed", errorKind="artifact")


def test_agent_to_builder_restores_static_inputs_independently(tmp_path):
    builder = makeConfig(tmp_path)
    builder.env.env_vals.set("TOKEN", "value")
    agent = Agent(builder)
    try:
        derived = agent.toBuilder()

        assert derived is not builder
        assert derived.env.workspace() == agent.cfg.env.workspace
        assert derived.env.mode() == agent.cfg.env.mode
        assert derived.env.env_vals() == {"TOKEN": "value"}
        assert derived.harness.impl() is EchoHarness

        otherWorkspace = tmp_path / "other"
        otherWorkspace.mkdir()
        derived.env.workspace(otherWorkspace)
        assert agent.cfg.env.workspace != otherWorkspace

        other = Agent(derived)
        try:
            assert other.cfg is not agent.cfg
            assert other.run(other.newContext(), "kept").text == "kept"
        finally:
            other.close()
    finally:
        agent.close()


def test_to_builder_does_not_reuse_an_owned_workspace(tmp_path):
    builder = AgentConfigBuilder()
    builder.env.mode("host")
    builder.harness(NoStageHarness)
    first = Agent(builder)
    second = None
    try:
        firstWorkspace = first.cfg.env.workspace
        assert first.cfg.env.owns_workspace

        derived = first.toBuilder()
        assert derived.env.workspace() is None

        second = Agent(derived)
        assert second.cfg.env.owns_workspace
        assert second.cfg.env.workspace != firstWorkspace
    finally:
        first.close()
        if second is not None:
            second.close()


def test_cfg_is_the_single_owned_instance_without_public_switches(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        assert agent.cfg is agent.cfg
        assert agent.cfg.model() is None
        assert agent.model() is None
        assert not hasattr(agent, "eject")
        assert not hasattr(agent, "useHarness")
        assert not hasattr(agent, "useModel")
        assert not hasattr(agent, "listModels")
        assert not hasattr(agent.cfg, "availableModels")
    finally:
        agent.close()


def test_agent_run_uses_the_atomic_harness_entry(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        harness = agent._harness
        assert not hasattr(harness, "load")
        assert not hasattr(harness, "eject")
        context = agent.newContext()

        result = agent.run(context, "hello")

        assert result.text == "hello"
        with pytest.raises(RuntimeError, match="only available during execution"):
            _ = harness.context
        assert context.environment() == {}
        assert context.cancellation() is None
        assert context.observer() is None
        assert context.requiredCapabilities() == ()
    finally:
        agent.close()


def test_new_context_save_load_and_list(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        context = agent.newContext()
        context.appendUser("hello")

        assert context.id
        assert context.revision == 0
        assert not hasattr(context, "base")
        assert agent.listContexts() == []

        agent.saveContext(context)
        assert context.revision == 1
        assert agent.listContexts() == [context.id]

        loaded = agent.loadContext(context.id)
        assert loaded.id == context.id
        assert loaded.revision == 1
        assert not hasattr(loaded, "base")

        stored = agent.cfg.contextDirectory() / f"{context.id}.json"
        assert stored.is_file()
        assert stored.stat().st_mode & 0o777 == 0o600
        assert stored.parent.stat().st_mode & 0o777 == 0o700
    finally:
        agent.close()


def test_save_context_rejects_stale_revision(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        context = agent.newContext()
        context.appendUser("first")
        agent.saveContext(context)

        loaded = agent.loadContext(context.id)
        loaded.appendUser("second")
        agent.saveContext(loaded)
        assert loaded.revision == 2

        with pytest.raises(ValueError, match="revision"):
            agent.saveContext(context)
    finally:
        agent.close()


def test_token_usage_delegates_to_harness(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        assert agent.tokenUsage(agent.newContext()) is None
    finally:
        agent.close()


def test_shared_context_rejects_concurrent_agents_until_released(tmp_path):
    config = makeConfig(tmp_path)
    first = Agent(config)
    second = Agent(config)
    try:
        assert first.cfg is not second.cfg
        context = first.newContext()
        harness = first._harness
        harness.gate = Event()
        results = []
        failures = []

        def work():
            try:
                results.append(first.run(context, "first"))
            except BaseException as error:
                failures.append(error)

        thread = Thread(target=work)
        thread.start()
        try:
            assert harness.started.wait(5)
            with pytest.raises(RuntimeError, match="context"):
                second.run(context, "second")
        finally:
            harness.gate.set()
            thread.join(5)

        assert failures == []
        assert results[0].text == "first"
        assert second.run(context, "third").text == "third"
        assert [
            entry["content"]["text"]
            for entry in context.toDocument()["body"]["entries"]
        ] == ["first", "third"]
    finally:
        first.close()
        second.close()


def test_derived_builder_creates_a_new_agent_with_another_harness(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    other = None
    try:
        context = agent.newContext()
        previous = agent._harness
        oldCfg = agent.cfg
        assert oldCfg.harness.impl is EchoHarness

        other = Agent(AgentConfigBuilder(makeConfig(tmp_path)).harness(EchoTwoHarness))

        newCfg = other.cfg
        assert newCfg is not oldCfg
        assert newCfg.harness.impl is EchoTwoHarness
        assert oldCfg.harness.impl is EchoHarness
        assert other._harness is not previous
        assert agent.cfg.harness.impl is oldCfg.harness.impl
        assert agent._harness is previous
        result = other.run(context, "after switch")
        assert result.text == "after switch"
        assert EchoHarness.executed == []
        assert EchoTwoHarness.executed == ["echo-two"]

        assert agent.run(context, "original").text == "original"
        assert EchoHarness.executed == ["echo-test"]
    finally:
        agent.close()
        if other is not None:
            other.close()


def test_config_to_builder_keeps_the_construction_time_model(tmp_path):
    listed = ModelSpec("echo", "model")
    agent = Agent(makeConfig(tmp_path).model(listed))
    other = None
    try:
        oldCfg = agent.cfg
        context = agent.newContext()
        assert oldCfg.model() == listed
        oldCfg.toBuilder().saveTo(expectedRevision=None)
        stored = json.loads(
            (tmp_path / ".agents" / "adapter" / "config.json").read_text(encoding="utf-8")
        )
        assert "model" not in stored
        assert stored["revision"] == 0

        other = Agent(oldCfg.toBuilder())

        assert other.cfg is not oldCfg
        assert other.cfg.harness.impl is EchoHarness
        assert other.model() == listed
        assert agent.cfg.harness.impl is oldCfg.harness.impl
        assert oldCfg.model() == listed
        assert other.run(context, "derived").text == "derived"
        assert agent.run(context, "original").text == "original"
        assert EchoHarness.executed == ["echo-test", "echo-test"]
    finally:
        agent.close()
        if other is not None:
            other.close()


def test_agent_accepts_reasoning_for_a_discovered_provider_and_model(tmp_path):
    listed = ModelSpec("echo", "model", "high")
    agent = Agent(makeConfig(tmp_path).model(listed))
    try:
        assert agent.model() == listed
    finally:
        agent.close()


def test_agent_construction_validates_the_configured_model(tmp_path):
    listed = ModelSpec("echo", "model")
    agent = Agent(makeConfig(tmp_path).model(listed))
    try:
        assert agent.model() == listed
        assert agent.cfg.model() == listed
        assert agent.cfg.harness.impl is EchoHarness
    finally:
        agent.close()

    EchoHarness.closed.clear()
    with pytest.raises(ValueError, match="discovered"):
        Agent(makeConfig(tmp_path).model(ModelSpec("source", "model", "high")))
    assert EchoHarness.closed == ["echo-test"]

    with pytest.raises(ValueError):
        makeConfig(tmp_path).model("provider/name")


def test_construction_fails_when_harness_model_discovery_fails(tmp_path):
    def missing(self) -> None:
        raise NotImplementedError("model discovery unavailable")

    original = EchoHarness.listModels
    EchoHarness.listModels = missing
    try:
        with pytest.raises(NotImplementedError, match="discovery"):
            Agent(makeConfig(tmp_path))
    finally:
        EchoHarness.listModels = original


def test_model_discovery_failure_releases_the_owned_workspace(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(Agent, "__del__", lambda self: None)
    monkeypatch.setattr(EnvConfig, "__del__", lambda self: None)
    builder = AgentConfigBuilder()
    builder.env.mode("host")
    builder.harness(DiscoveryFailHarness)

    with pytest.raises(NotImplementedError, match="discovery"):
        Agent(builder)

    workspace = DiscoveryFailHarness.workspaces[-1]
    assert not workspace.exists()


def test_harness_construction_failure_releases_the_owned_workspace(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(Agent, "__del__", lambda self: None)
    monkeypatch.setattr(EnvConfig, "__del__", lambda self: None)
    builder = AgentConfigBuilder()
    builder.env.mode("host")
    builder.harness(ConstructionFailHarness)

    with pytest.raises(RuntimeError, match="candidate construction"):
        Agent(builder)

    workspace = ConstructionFailHarness.workspaces[-1]
    assert not workspace.exists()


def test_close_failure_preserves_resources_until_retry(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(Agent, "__del__", lambda self: None)
    monkeypatch.setattr(EnvConfig, "__del__", lambda self: None)
    builder = AgentConfigBuilder()
    builder.env.mode("host")
    builder.harness(CloseFailHarness)
    agent = Agent(builder)
    workspace = agent.cfg.env.workspace

    with pytest.raises(RuntimeError, match="close failed"):
        agent.close()

    assert workspace.exists()
    with pytest.raises(RuntimeError, match="closed"):
        agent.run(agent.newContext(), "blocked")
    agent.close()
    assert not workspace.exists()
    agent.close()
    assert CloseFailHarness.closes == ["close-fail", "close-fail"]


def test_run_validation_failure_raises_before_appending_the_turn(tmp_path):
    agent = Agent(
        AgentConfigBuilder(makeConfig(tmp_path)).harness(NoStageHarness)
    )
    try:
        context = agent.newContext()
        context.setAlwaysOnText("system")
        before = context.toDocument()

        with pytest.raises(ValueError, match="context stage"):
            agent.run(context, "must not persist")

        assert context.toDocument() == before
        assert len(context.turns()) == 0
        assert agent._harness.status == "created"
    finally:
        agent.close()


def test_pre_start_failure_never_returns_created(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        harness = agent._harness
        assert harness._run_lock.acquire(blocking=False)
        try:
            result = agent.run(agent.newContext(), "blocked")
        finally:
            harness._run_lock.release()

        assert result.status == "failed"
        assert result.errorKind == "harness"
        assert "already running" in result.error
    finally:
        agent.close()


def test_validation_failure_after_success_does_not_replace_the_last_status(
    tmp_path,
):
    agent = Agent(
        AgentConfigBuilder(makeConfig(tmp_path)).harness(NoStageHarness)
    )
    try:
        context = agent.newContext()
        assert agent.run(context, "first").status == "succeeded"
        assert agent._harness.status == "succeeded"
        invalid = agent.newContext()
        invalid.setAlwaysOnText("system")
        before = invalid.toDocument()

        with pytest.raises(ValueError, match="context stage"):
            agent.run(invalid, "second")

        assert invalid.toDocument() == before
        assert agent._harness.status == "succeeded"
    finally:
        agent.close()


def test_unknown_required_capability_raises_before_appending_the_turn(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        context = agent.newContext()
        context.setRequiredCapabilities(["not-a-feature"])
        before = context.toDocument()

        with pytest.raises(ValueError, match="Unknown harness feature"):
            agent.run(context, "must not remain")

        assert context.toDocument() == before
        assert len(context.turns()) == 0
        assert agent._harness.status == "created"
    finally:
        agent.close()


def test_context_save_and_token_usage_are_idle_only(tmp_path):
    model = ModelSpec("echo", "model")
    agent = Agent(makeConfig(tmp_path).model(model))
    try:
        gate = Event()
        entered = Event()

        def blocking() -> None:
            entered.set()
            gate.wait(5)
            EchoHarness.execute(agent._harness)

        agent._harness.execute = blocking
        outcomes = []

        def work() -> None:
            outcomes.append(agent.run(agent.newContext(), "blocked"))

        thread = Thread(target=work)
        thread.start()
        try:
            assert entered.wait(5)
            with pytest.raises(RuntimeError, match="running"):
                agent.saveContext(agent.newContext())
            with pytest.raises(RuntimeError, match="running"):
                agent.tokenUsage(agent.newContext())
        finally:
            gate.set()
            thread.join(5)

        assert outcomes[0].text == "blocked"
        assert agent.model() == model
    finally:
        agent.close()


def test_failed_new_agent_construction_leaves_the_old_agent_usable(
    tmp_path, monkeypatch,
):
    agent = Agent(makeConfig(tmp_path))
    try:
        previous = agent._harness
        oldCfg = agent.cfg
        context = agent.newContext()

        def fail(self, config):
            raise RuntimeError("candidate construction failed")

        monkeypatch.setattr(EchoTwoHarness, "__init__", fail)
        with pytest.raises(RuntimeError, match="candidate"):
            Agent(AgentConfigBuilder(makeConfig(tmp_path)).harness(EchoTwoHarness))

        assert agent._harness is previous
        assert agent.cfg.harness.impl is oldCfg.harness.impl
        assert agent.cfg.harness.impl is EchoHarness
        assert agent.run(context, "still usable").text == "still usable"
        assert EchoHarness.executed == ["echo-test"]
        assert EchoTwoHarness.executed == []
    finally:
        agent.close()


def test_run_input_validation(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        context = agent.newContext()

        with pytest.raises(TypeError):
            agent.run(object(), "hello")
        with pytest.raises(ValueError):
            agent.run(context, "")
        with pytest.raises(ValueError):
            context.setRequiredCapabilities("streaming")
        with pytest.raises(ValueError):
            context.setEnvironment({"A": 1})
        with pytest.raises(TypeError):
            context.setCancellation("stop")
        with pytest.raises(TypeError):
            context.setObserver("callback")
    finally:
        agent.close()


def test_runtime_inputs_do_not_enter_the_context_document(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        context = agent.newContext()
        context.setEnvironment({"RUNTIME_TOKEN": "secret"})
        context.setCancellation(Event())
        context.setObserver(lambda kind, content: None)
        context.setRequiredCapabilities(["alwaysOn"])

        document = context.toDocument()
        serialized = str(document)
        assert "RUNTIME_TOKEN" not in serialized
        assert "secret" not in serialized
        assert "alwaysOn" not in document
        assert "requiredCapabilities" not in document
        assert "environment" not in document
        assert "observer" not in document
        assert "cancellation" not in document

        assert agent.run(context, "hello").text == "hello"
        assert "RUNTIME_TOKEN" not in str(context.toDocument())
        assert context.environment() == {}
        assert context.cancellation() is None
        assert context.observer() is None
        assert context.requiredCapabilities() == ()
    finally:
        agent.close()


def test_load_context_rejects_mismatched_id(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        context = agent.newContext()
        context.appendUser("hello")
        agent.saveContext(context)

        stored = agent.cfg.contextDirectory() / f"{context.id}.json"
        stored.rename(stored.with_name("other.json"))

        with pytest.raises(ValueError, match="id"):
            agent.loadContext("other")
    finally:
        agent.close()


def test_load_context_rejects_invalid_ids(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        for identifier in ("", ".", "..", "../escape", "nested/name", "bad\\name"):
            with pytest.raises((ValueError, FileNotFoundError)):
                agent.loadContext(identifier)
    finally:
        agent.close()


def test_agent_context_type_is_required(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        context = agent.newContext()

        assert isinstance(context, AgentContext)
        with pytest.raises(TypeError):
            agent.saveContext(object())
        with pytest.raises(TypeError):
            agent.saveContext(None)
        with pytest.raises(ValueError):
            agent.loadContext(123)
    finally:
        agent.close()


def test_failed_run_preserves_history_and_reports_new_turns(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        context = agent.newContext()

        def fail() -> None:
            raise RuntimeError("native failed")

        agent._harness.execute = fail
        result = agent.run(context, "kept after failure")

        assert result.status == "failed"
        assert result.errorKind == "harness"
        assert "native failed" in result.error
        assert result.turns == 1
        assert [
            entry["content"]["text"]
            for entry in context.toDocument()["body"]["entries"]
        ] == ["kept after failure"]
    finally:
        agent.close()


def test_unsupported_run_preserves_history_and_reports_new_turns(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        context = agent.newContext()
        context.setRequiredCapabilities(["nativeTools"])

        result = agent.run(context, "kept after unsupported")

        assert result.status == "unsupported"
        assert result.errorKind == "unsupported"
        assert result.turns == 1
        assert [
            entry["content"]["text"]
            for entry in context.toDocument()["body"]["entries"]
        ] == ["kept after unsupported"]
    finally:
        agent.close()


def test_cancelled_run_preserves_history_and_reports_new_turns(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        context = agent.newContext()
        signal = Event()
        signal.set()
        context.setCancellation(signal)

        result = agent.run(context, "kept after cancellation")

        assert result.status == "cancelled"
        assert result.errorKind == "cancelled"
        assert result.turns == 1
        assert [
            entry["content"]["text"]
            for entry in context.toDocument()["body"]["entries"]
        ] == ["kept after cancellation"]
    finally:
        agent.close()


def test_run_turns_counts_all_new_turns_added_by_the_run(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        context = agent.newContext()

        def execute(harness) -> None:
            harness.context.appendUser("inner")
            harness.complete("ok")

        original = EchoHarness.execute
        EchoHarness.execute = execute
        try:
            result = agent.run(context, "outer")
        finally:
            EchoHarness.execute = original

        assert result.status == "succeeded"
        assert result.turns == 2
        assert len(context.turns()) == 2
    finally:
        agent.close()


def test_run_turns_reports_only_the_turns_added_by_that_run(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        context = agent.newContext()

        assert agent.run(context, "first").turns == 1
        assert agent.run(context, "second").turns == 1
        assert len(context.turns()) == 2

        context.onEachTurn().turns().last(1).keep()
        assert agent.run(context, "third").turns == 1

        cleared = agent.newContext()
        cleared.appendUser("old")
        cleared.appendAssistant("old-answer")
        cleared.onEachTurn().turns().last(0).keep()
        assert agent.run(cleared, "dropped").turns == 0
    finally:
        agent.close()


def test_after_turn_rules_do_not_apply_after_a_failed_run(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        context = agent.newContext()
        context.appendUser("first")
        context.appendAssistant("answer")
        context.onEachTurn().turns().last(0).keep()

        def fail() -> None:
            raise RuntimeError("native failure")

        agent._harness.execute = fail
        result = agent.run(context, "failed")

        assert result.status == "failed"
        assert len(context.turns()) == 2
    finally:
        agent.close()


def test_run_does_not_autosave_the_context(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        context = agent.newContext()

        result = agent.run(context, "hello")

        assert result.status == "succeeded"
        assert agent.listContexts() == []
        assert not (
            agent.cfg.contextDirectory() / f"{context.id}.json"
        ).exists()
    finally:
        agent.close()


def test_close_is_idempotent_and_rejects_while_running(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()
    harness = agent._harness
    harness.gate = Event()
    outcomes = []

    def work() -> None:
        outcomes.append(agent.run(context, "blocked"))

    thread = Thread(target=work)
    thread.start()
    try:
        assert harness.started.wait(5)
        with pytest.raises(RuntimeError, match="running"):
            agent.close()
        with pytest.raises(RuntimeError, match="running"):
            agent.copyWorkspace(tmp_path / "export")
    finally:
        harness.gate.set()
        thread.join(5)

    assert outcomes[0].text == "blocked"
    agent.close()
    agent.close()
    assert EchoHarness.closed == ["echo-test"]
    with pytest.raises(RuntimeError, match="closed"):
        agent.run(agent.newContext(), "after close")


def test_close_rejects_while_run_inputs_are_being_validated(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    harness = agent._harness
    entered = Event()
    gate = Event()
    original = harness._validateRunInputs
    outcomes = []

    def blocking(*args, **kwargs):
        entered.set()
        gate.wait(5)
        return original(*args, **kwargs)

    harness._validateRunInputs = blocking
    thread = Thread(target=lambda: outcomes.append(
        agent.run(agent.newContext(), "blocked"),
    ))
    thread.start()
    try:
        assert entered.wait(5)
        with pytest.raises(RuntimeError, match="running"):
            agent.close()
    finally:
        gate.set()
        thread.join(5)

    assert outcomes[0].text == "blocked"
    agent.close()


def test_copy_workspace_exports_an_agent_owned_workspace(tmp_path):
    builder = AgentConfigBuilder()
    builder.env.mode("host")
    builder.harness(NoStageHarness)
    agent = Agent(builder)
    workspace = agent.cfg.env.workspace
    try:
        assert agent.cfg.env.owns_workspace
        (workspace / "note.txt").write_text("data", encoding="utf-8")

        def forbidden(destination):
            raise AssertionError("Agent.copyWorkspace must not use the harness")

        agent._harness.copyWorkspace = forbidden
        destination = tmp_path / "export"
        assert agent.copyWorkspace(destination) == destination
        assert (destination / "note.txt").read_text(encoding="utf-8") == "data"

        with pytest.raises(TypeError):
            agent.copyWorkspace(5)
        with pytest.raises(ValueError):
            agent.copyWorkspace("")
    finally:
        agent.close()
    assert not workspace.exists()
    with pytest.raises(RuntimeError, match="closed"):
        agent.copyWorkspace(tmp_path / "late")


def test_copy_workspace_rejects_overlapping_destinations(tmp_path):
    builder = AgentConfigBuilder()
    builder.env.mode("host")
    builder.harness(NoStageHarness)
    agent = Agent(builder)
    try:
        workspace = agent.cfg.env.workspace
        with pytest.raises(ValueError, match="inside"):
            agent.copyWorkspace(workspace)
        with pytest.raises(ValueError, match="inside"):
            agent.copyWorkspace(workspace / "export")
        with pytest.raises(ValueError, match="contain"):
            agent.copyWorkspace(workspace.parent)
    finally:
        agent.close()


def test_copy_workspace_ignores_a_caller_provided_workspace(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    builder = AgentConfigBuilder()
    builder.env.workspace(workspace)
    builder.env.mode("host")
    builder.harness(NoStageHarness)
    agent = Agent(builder)
    try:
        with pytest.warns(UserWarning, match="caller-provided"):
            assert agent.copyWorkspace(tmp_path / "export") is None
    finally:
        agent.close()
    assert workspace.exists()


@pytest.mark.integration
def test_multiple_contexts_stay_isolated_and_persist_independently(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    try:
        markers = ("ALPHA", "BETA", "GAMMA")
        sources = {}
        contexts = []
        for marker in markers:
            source = tmp_path / f"base-{marker.lower()}"
            source.mkdir()
            (source / "note.md").write_text(
                f"RESOURCE-{marker}", encoding="utf-8",
            )
            sources[marker] = source
            context = agent.newContext()
            context.setProductSessionID(f"session-{marker.lower()}")
            context.setAlwaysOnText(f"RULE-{marker}")
            context.injectEachTurn(source / "note.md")
            contexts.append(context)

        alpha, beta, gamma = contexts
        assert agent.run(alpha, "ALPHA-first").text == "ALPHA-first"
        assert agent.run(beta, "BETA-first").text == "BETA-first"
        assert agent.run(gamma, "GAMMA-first").text == "GAMMA-first"
        assert agent.run(alpha, "ALPHA-second").text == "ALPHA-second"

        for context, marker in zip(contexts, markers):
            document = context.toDocument()
            alwaysOn = [
                entry for entry in document["body"]["entries"]
                if entry["section"] == "alwaysOn"
            ]
            assert alwaysOn[0]["content"] == {
                "type": "text", "text": f"RULE-{marker}",
            }
            assert len(document["body"]["eachTurnEntries"]) == 1
            resources = document["resources"]["resources"]
            assert resources
            assert all(
                Path(resource["origin"]).parent == sources[marker]
                for resource in resources
            )
            assert (
                context._resources.materialize(resources[0]["id"])
                == f"RESOURCE-{marker}"
            )
            assert context.productSessionID == f"session-{marker.lower()}"

        assert userTexts(alpha) == ["ALPHA-first", "ALPHA-second"]
        assert userTexts(beta) == ["BETA-first"]
        assert userTexts(gamma) == ["GAMMA-first"]

        agent.saveContext(alpha)
        agent.saveContext(gamma)
        assert sorted(agent.listContexts()) == sorted([alpha.id, gamma.id])
        assert not (
            agent.cfg.contextDirectory() / f"{beta.id}.json"
        ).exists()

        loaded = agent.loadContext(alpha.id)
        assert loaded.productSessionID == "session-alpha"
        assert userTexts(loaded) == ["ALPHA-first", "ALPHA-second"]

        loaded.appendUser("ALPHA-third")
        agent.saveContext(loaded)
        assert loaded.revision == alpha.revision + 1
        with pytest.raises(ValueError, match="revision"):
            agent.saveContext(alpha)
        stored = agent.loadContext(alpha.id)
        assert stored.revision == loaded.revision
        assert userTexts(stored) == [
            "ALPHA-first", "ALPHA-second", "ALPHA-third",
        ]
    finally:
        agent.close()
