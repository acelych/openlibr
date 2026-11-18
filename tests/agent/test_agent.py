"""The public Agent object, its result value and its context repository."""

from pathlib import Path
from threading import Event, Thread

import pytest

from openlibr.agent import (
    Agent,
    AgentConfig,
    AgentConfigBuilder,
    AgentContext,
    AgentResult,
    Harness,
    ModelSpec,
)
from openlibr.agent.exec.environment import EnvironmentRequirements


pytestmark = pytest.mark.unit


class EchoHarness(Harness):
    name = "echo-test"
    contextStages = ("beforeRequest", "afterTurn")

    features = (
        "alwaysOn", "sessionResume", "cancellation", "streaming",
    )
    executed: list[str] = []

    def __init__(self, config: AgentConfig, runtime) -> None:
        super().__init__(config, runtime)
        self.started = Event()
        self.gate: Event | None = None

    def requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements(workDirectory=self._runtime.paths.workspace)

    def listModels(self):
        return [ModelSpec("echo", "model")]

    def execute(self) -> None:
        EchoHarness.executed.append(self.name)
        if self.gate is not None:
            self.started.set()
            self.gate.wait(5)
        self.complete(self.serializer.serialize(self.context).message)


class NoStageHarness(Harness):
    name = "no-stage"
    contextStages = ()

    def requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements(workDirectory=self._runtime.paths.workspace)

    def listModels(self):
        return [ModelSpec("no-stage", "model")]

    def execute(self) -> None:
        self.complete("")


class EchoTwoHarness(Harness):
    name = "echo-two"

    features = ("alwaysOn", "cancellation", "streaming")
    executed: list[str] = []

    def requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements(workDirectory=self._runtime.paths.workspace)

    def listModels(self):
        return [ModelSpec("echo", "two-model")]

    def execute(self) -> None:
        EchoTwoHarness.executed.append(self.name)
        self.complete(self.serializer.serialize(self.context).message)


def makeConfig(tmp_path: Path) -> AgentConfigBuilder:
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    return (
        AgentConfigBuilder()
        .paths.workspace(workspace)
        .paths.adapter(tmp_path / "adapter")
        .exec.mode("host")
        .exec.temp_root(tmp_path / "runs")
        .exec.artifact_directory(tmp_path / "artifacts")
        .harness(EchoHarness)
    )


def userTexts(context: AgentContext) -> list[str]:
    return [
        entry["content"]["text"]
        for entry in context.toDocument()["body"]["entries"]
        if entry["role"] == "user"
    ]


@pytest.fixture(autouse=True)
def resetExecutions():
    EchoHarness.executed.clear()
    EchoTwoHarness.executed.clear()
    yield
    EchoHarness.executed.clear()
    EchoTwoHarness.executed.clear()


def test_agent_construction_does_not_run_product_preparation(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("Agent construction must not call Harness.prepare")

    monkeypatch.setattr(Harness, "prepare", fail)
    agent = Agent(makeConfig(tmp_path))
    assert agent.cfg.harness.impl is EchoHarness


def test_agent_construction_and_minimal_result(tmp_path):
    config = makeConfig(tmp_path)
    agent = Agent(config)

    assert agent.cfg.harness.impl is EchoHarness
    assert agent.cfg.revision == 0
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


def test_agent_derivation_preserves_the_runtime(tmp_path):
    builder = (
        makeConfig(tmp_path)
        .environment.set("TOKEN", "value")
        .exec.network(False)
    )
    agent = Agent(builder)
    derived = agent.toBuilder()

    assert derived.runtime() == agent.runtime
    assert derived.paths.adapter() == agent.runtime.paths.adapter
    assert derived.environment() == {"TOKEN": "value"}
    assert derived.exec.network() is False

    other = Agent(derived)
    assert other.runtime == agent.runtime
    assert other.run(other.newContext(), "kept").text == "kept"


def test_cfg_is_a_snapshot_without_public_switches(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    snapshot = agent.cfg
    assert snapshot is not agent.cfg
    assert snapshot.model() is None
    assert agent.model() is None
    assert not hasattr(agent, "eject")
    assert not hasattr(agent, "useHarness")
    assert not hasattr(agent, "useModel")
    assert not hasattr(agent, "listModels")
    assert not hasattr(snapshot, "availableModels")


def test_agent_run_uses_the_atomic_harness_entry(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    harness = agent._harness
    assert not hasattr(harness, "load")
    assert not hasattr(harness, "eject")
    context = agent.newContext()

    result = agent.run(context, "hello")

    assert result.text == "hello"
    assert harness.context is context
    assert context.environment() == {}
    assert context.cancellation() is None
    assert context.observer() is None
    assert context.requiredCapabilities() == ()


def test_new_context_save_load_and_list(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()
    context.appendUser("hello")

    assert context.id
    assert context.revision == 0
    assert context.base == agent._runtime.paths.workspace
    assert agent.listContexts() == []

    agent.saveContext(context)
    assert context.revision == 1
    assert agent.listContexts() == [context.id]

    loaded = agent.loadContext(context.id)
    assert loaded.id == context.id
    assert loaded.revision == 1
    assert loaded.base == context.base

    stored = agent._runtime.paths.adapter / "contexts" / f"{context.id}.json"
    assert stored.is_file()
    assert stored.stat().st_mode & 0o777 == 0o600
    assert stored.parent.stat().st_mode & 0o777 == 0o700


def test_save_context_rejects_stale_revision(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()
    context.appendUser("first")
    agent.saveContext(context)

    loaded = agent.loadContext(context.id)
    loaded.appendUser("second")
    agent.saveContext(loaded)
    assert loaded.revision == 2

    with pytest.raises(ValueError, match="revision"):
        agent.saveContext(context)


def test_token_usage_delegates_to_harness(tmp_path):
    agent = Agent(makeConfig(tmp_path))

    assert agent.tokenUsage(agent.newContext()) is None


def test_shared_context_rejects_concurrent_agents_until_released(tmp_path):
    config = makeConfig(tmp_path)
    first = Agent(config)
    second = Agent(config)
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


def test_derived_builder_creates_a_new_agent_with_another_harness(tmp_path):
    agent = Agent(makeConfig(tmp_path))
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


def test_config_to_builder_keeps_the_construction_time_model(tmp_path):
    listed = ModelSpec("echo", "model")
    agent = Agent(makeConfig(tmp_path).model(listed))
    oldCfg = agent.cfg
    context = agent.newContext()
    assert oldCfg.model() == listed
    assert "model" not in oldCfg.toDocument()

    other = Agent(oldCfg.toBuilder())

    assert other.cfg is not oldCfg
    assert other.cfg.revision == 0
    assert other.cfg.harness.impl is EchoHarness
    assert other.model() == listed
    assert agent.cfg.harness.impl is oldCfg.harness.impl
    assert oldCfg.model() == listed
    assert other.run(context, "derived").text == "derived"
    assert agent.run(context, "original").text == "original"
    assert EchoHarness.executed == ["echo-test", "echo-test"]


def test_agent_accepts_reasoning_for_a_discovered_provider_and_model(tmp_path):
    listed = ModelSpec("echo", "model", "high")
    agent = Agent(makeConfig(tmp_path).model(listed))

    assert agent.model() == listed


def test_agent_construction_validates_the_configured_model(tmp_path):
    listed = ModelSpec("echo", "model")
    agent = Agent(makeConfig(tmp_path).model(listed))
    before = agent.cfg.toDocument()
    assert agent.model() == listed
    assert agent.cfg.model() == listed
    assert agent.cfg.toDocument() == before
    assert agent.cfg.revision == 0
    assert agent.cfg.harness.impl is EchoHarness

    with pytest.raises(ValueError, match="discovered"):
        Agent(makeConfig(tmp_path).model(ModelSpec("source", "model", "high")))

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


def test_run_validation_failure_raises_before_appending_the_turn(tmp_path):
    agent = Agent(
        AgentConfigBuilder(makeConfig(tmp_path)).harness(NoStageHarness)
    )
    context = agent.newContext()
    context.setAlwaysOnText("system")
    before = context.toDocument()

    with pytest.raises(ValueError, match="context stage"):
        agent.run(context, "must not persist")

    assert context.toDocument() == before
    assert len(context.turns()) == 0
    assert agent._harness.status == "created"


def test_pre_start_failure_never_returns_created(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    harness = agent._harness
    assert harness._run_lock.acquire(blocking=False)
    try:
        result = agent.run(agent.newContext(), "blocked")
    finally:
        harness._run_lock.release()

    assert result.status == "failed"
    assert result.errorKind == "harness"
    assert "already running" in result.error


def test_validation_failure_after_success_does_not_replace_the_last_status(
    tmp_path,
):
    agent = Agent(
        AgentConfigBuilder(makeConfig(tmp_path)).harness(NoStageHarness)
    )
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


def test_unknown_required_capability_raises_before_appending_the_turn(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()
    context.setRequiredCapabilities(["not-a-feature"])
    before = context.toDocument()

    with pytest.raises(ValueError, match="Unknown harness feature"):
        agent.run(context, "must not remain")

    assert context.toDocument() == before
    assert len(context.turns()) == 0
    assert agent._harness.status == "created"


def test_context_save_and_token_usage_are_idle_only(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    model = ModelSpec("echo", "model")
    agent = Agent(makeConfig(tmp_path).model(model))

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


def test_failed_new_agent_construction_leaves_the_old_agent_usable(
    tmp_path, monkeypatch,
):
    agent = Agent(makeConfig(tmp_path))
    previous = agent._harness
    oldCfg = agent.cfg
    context = agent.newContext()

    def fail(self, config, runtime):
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


def test_run_input_validation(tmp_path):
    agent = Agent(makeConfig(tmp_path))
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


def test_runtime_inputs_do_not_enter_the_context_document(tmp_path):
    agent = Agent(makeConfig(tmp_path))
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


def test_load_context_rejects_mismatched_id(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()
    context.appendUser("hello")
    agent.saveContext(context)

    stored = agent._runtime.paths.adapter / "contexts" / f"{context.id}.json"
    stored.rename(stored.with_name("other.json"))

    with pytest.raises(ValueError, match="id"):
        agent.loadContext("other")


def test_load_context_rejects_invalid_ids(tmp_path):
    agent = Agent(makeConfig(tmp_path))

    for identifier in ("", ".", "..", "../escape", "nested/name", "bad\\name"):
        with pytest.raises((ValueError, FileNotFoundError)):
            agent.loadContext(identifier)


def test_agent_context_type_is_required(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()

    assert isinstance(context, AgentContext)
    with pytest.raises(TypeError):
        agent.saveContext(object())
    with pytest.raises(TypeError):
        agent.saveContext(None)
    with pytest.raises(ValueError):
        agent.loadContext(123)


def test_failed_run_preserves_history_and_reports_new_turns(tmp_path):
    agent = Agent(makeConfig(tmp_path))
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


def test_unsupported_run_preserves_history_and_reports_new_turns(tmp_path):
    agent = Agent(makeConfig(tmp_path))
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


def test_cancelled_run_preserves_history_and_reports_new_turns(tmp_path):
    agent = Agent(makeConfig(tmp_path))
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


def test_run_turns_counts_all_new_turns_added_by_the_run(tmp_path):
    agent = Agent(makeConfig(tmp_path))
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


def test_run_turns_reports_only_the_turns_added_by_that_run(tmp_path):
    agent = Agent(makeConfig(tmp_path))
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


def test_after_turn_rules_do_not_apply_after_a_failed_run(tmp_path):
    agent = Agent(makeConfig(tmp_path))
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


def test_run_does_not_autosave_the_context(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()

    result = agent.run(context, "hello")

    assert result.status == "succeeded"
    assert agent.listContexts() == []
    assert not (
        agent._runtime.paths.adapter / "contexts" / f"{context.id}.json"
    ).exists()


@pytest.mark.integration
def test_multiple_contexts_stay_isolated_and_persist_independently(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    markers = ("ALPHA", "BETA", "GAMMA")
    contexts = []
    for marker in markers:
        base = tmp_path / f"base-{marker.lower()}"
        base.mkdir()
        (base / "note.md").write_text(f"RESOURCE-{marker}", encoding="utf-8")
        context = agent.newContext(base)
        context.setProductSessionID(f"session-{marker.lower()}")
        context.setAlwaysOnText(f"RULE-{marker}")
        context.injectEachTurn(Path("note.md"))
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
            Path(resource["origin"]).parent == context.base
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
        agent._runtime.paths.adapter / "contexts" / f"{beta.id}.json"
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
