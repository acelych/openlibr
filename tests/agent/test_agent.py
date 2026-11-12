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
    ModelConfig,
)
from openlibr.agent.exec.environment import EnvironmentRequirements


pytestmark = pytest.mark.unit


class EchoHarness(Harness):
    name = "echo-test"

    @classmethod
    def assembleConfig(cls, cfg) -> None:
        return None
    features = ("alwaysOn", "cancellation", "streaming")
    executed: list[str] = []

    def __init__(self, config: AgentConfig) -> None:
        super().__init__(config)
        self.started = Event()
        self.gate: Event | None = None

    def _requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements(workDirectory=self._cfg.paths.workspace)

    def listModels(self):
        return [ModelConfig("echo", "model")]

    def _executeNative(self) -> None:
        EchoHarness.executed.append(self.name)
        if self.gate is not None:
            self.started.set()
            self.gate.wait(5)
        self._text = self._serializer.serialize(self._context).message


class EchoTwoHarness(Harness):
    name = "echo-two"

    @classmethod
    def assembleConfig(cls, cfg) -> None:
        return None
    features = ("alwaysOn", "cancellation", "streaming")
    executed: list[str] = []

    def _requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements(workDirectory=self._cfg.paths.workspace)

    def listModels(self):
        return [ModelConfig("echo", "two-model")]

    def _executeNative(self) -> None:
        EchoTwoHarness.executed.append(self.name)
        self._text = self._serializer.serialize(self._context).message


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
        .harness.name("echo-test")
    )


@pytest.fixture(autouse=True)
def resetExecutions():
    EchoHarness.executed.clear()
    EchoTwoHarness.executed.clear()
    yield
    EchoHarness.executed.clear()
    EchoTwoHarness.executed.clear()


def test_agent_construction_and_minimal_result(tmp_path):
    config = makeConfig(tmp_path)
    agent = Agent(config)

    assert agent.cfg.harness.name == "echo-test"
    assert agent.cfg.revision == 0
    result = agent.run(agent.newContext(), "hello", invocationId="fixed")

    assert isinstance(result, AgentResult)
    assert result.status == "succeeded"
    assert result.text == "hello"
    assert result.error is None
    assert result.artifacts == {}
    assert result.complete
    assert EchoHarness.executed == ["echo-test"]

    with pytest.raises(TypeError):
        Agent(object())
    with pytest.raises(ValueError):
        AgentResult("unknown")


def test_new_context_save_load_and_list(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()
    context.appendUser("hello")

    assert context.id
    assert context.revision == 0
    assert context.base == agent.cfg.paths.workspace
    assert agent.listContexts() == []

    agent.saveContext(context)
    assert context.revision == 1
    assert agent.listContexts() == [context.id]

    loaded = agent.loadContext(context.id)
    assert loaded.id == context.id
    assert loaded.revision == 1
    assert loaded.base == context.base

    stored = agent.cfg.paths.adapter / "contexts" / f"{context.id}.json"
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


def test_token_usage_and_model_listing_delegate_to_harness(tmp_path):
    agent = Agent(makeConfig(tmp_path))

    assert agent.tokenUsage(agent.newContext()) is None
    assert agent.cfg.availableModels() is None
    models = agent.listModels()
    assert len(models) == 1
    assert (models[0].provider, models[0].name) == ("echo", "model")
    assert isinstance(agent.cfg.availableModels(), tuple)
    assert agent.cfg.availableModels() == tuple(models)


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
    assert oldCfg.harness.name == "echo-test"

    other = Agent(AgentConfigBuilder(makeConfig(tmp_path)).harness.name("echo-two"))

    newCfg = other.cfg
    assert newCfg is not oldCfg
    assert newCfg.harness.name == "echo-two"
    assert oldCfg.harness.name == "echo-test"
    assert other._harness is not previous
    assert agent.cfg is oldCfg
    assert agent._harness is previous
    result = other.run(context, "after switch")
    assert result.text == "after switch"
    assert EchoHarness.executed == []
    assert EchoTwoHarness.executed == ["echo-two"]
    models = other.listModels()
    assert len(models) == 1
    assert (models[0].provider, models[0].name) == ("echo", "two-model")

    assert agent.run(context, "original").text == "original"
    assert EchoHarness.executed == ["echo-test"]


def test_config_to_builder_derives_a_new_agent_from_a_built_snapshot(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    agent.useModel(ModelConfig("source", "model"))
    oldCfg = agent.cfg
    context = agent.newContext()
    assert oldCfg.model().provider == "source"
    assert oldCfg.model().name == "model"
    assert "model" not in oldCfg.toDocument()["harness"]

    other = Agent(oldCfg.toBuilder())

    assert other.cfg is not oldCfg
    assert other.cfg.revision == 0
    assert other.cfg.harness.name == "echo-test"
    assert other.model() is None
    other.useModel(ModelConfig("cannbot", "GLM-5.3"))
    assert other.model().provider == "cannbot"
    assert other.model().name == "GLM-5.3"
    assert agent.cfg is oldCfg
    assert oldCfg.model().name == "model"
    assert other.run(context, "derived").text == "derived"
    assert agent.run(context, "original").text == "original"
    assert EchoHarness.executed == ["echo-test", "echo-test"]


def test_agent_use_model_before_a_catalog_is_the_initial_model(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    before = agent.cfg.toDocument()
    assert agent.model() is None
    assert agent.cfg.availableModels() is None
    assert hasattr(agent.cfg, "useModel")

    model = ModelConfig("provider", "name", reasoning=None)
    agent.useModel(model)
    assert agent.model() is model
    assert agent.cfg.model() is model
    assert agent.cfg.toDocument() == before
    assert agent.cfg.revision == 0
    assert agent.cfg.harness.name == "echo-test"

    reasoning = ModelConfig("source", "model", "high")
    agent.useModel(reasoning)
    assert agent.model() is reasoning
    assert agent.model().reasoning == "high"

    for invalid in ("", "provider/name", 1, object()):
        with pytest.raises(ValueError):
            agent.useModel(invalid)

    with pytest.raises(TypeError):
        agent.useModel(model, reasoning="low")

    agent.useModel(None)
    assert agent.model() is None


def test_agent_list_models_catalog_limits_model_switching(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    models = agent.listModels()
    listed = models[0]

    assert isinstance(agent.cfg.availableModels(), tuple)
    assert agent.cfg.availableModels() == (listed,)

    agent.useModel(listed)
    assert agent.model() is listed

    equal = ModelConfig(listed.provider, listed.name, listed.reasoning)
    agent.useModel(equal)
    assert agent.model() == equal
    assert agent.model() in agent.cfg.availableModels()

    with pytest.raises(ValueError, match="catalog"):
        agent.useModel(ModelConfig("outside", "model"))
    assert agent.model() == listed

    agent.useModel(None)
    assert agent.model() is None


def test_agent_model_switching_and_listing_are_idle_only(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    model = ModelConfig("provider", "name")
    agent.useModel(model)

    gate = Event()
    entered = Event()

    def blocking() -> None:
        entered.set()
        gate.wait(5)
        EchoHarness._executeNative(agent._harness)

    agent._harness._executeNative = blocking
    outcomes = []

    def work() -> None:
        outcomes.append(agent.run(agent.newContext(), "blocked"))

    thread = Thread(target=work)
    thread.start()
    try:
        assert entered.wait(5)
        with pytest.raises(RuntimeError, match="running"):
            agent.useModel(ModelConfig("other", "model"))
        with pytest.raises(RuntimeError, match="running"):
            agent.listModels()
    finally:
        gate.set()
        thread.join(5)

    assert outcomes[0].text == "blocked"
    assert agent.model() is model


def test_failed_new_agent_construction_leaves_the_old_agent_usable(
    tmp_path, monkeypatch,
):
    agent = Agent(makeConfig(tmp_path))
    previous = agent._harness
    oldCfg = agent.cfg
    context = agent.newContext()

    def fail(self, config):
        raise RuntimeError("candidate construction failed")

    monkeypatch.setattr(EchoTwoHarness, "__init__", fail)
    with pytest.raises(RuntimeError, match="candidate"):
        Agent(AgentConfigBuilder(makeConfig(tmp_path)).harness.name("echo-two"))

    assert agent._harness is previous
    assert agent.cfg is oldCfg
    assert agent.cfg.harness.name == "echo-test"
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
        agent.run(context, "hello", requiredCapabilities="streaming")
    with pytest.raises(ValueError):
        agent.run(context, "hello", environment={"A": 1})
    with pytest.raises(TypeError):
        agent.run(context, "hello", cancellation="stop")
    with pytest.raises(TypeError):
        agent.run(context, "hello", onEvent="callback")


def test_load_context_rejects_mismatched_id(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()
    context.appendUser("hello")
    agent.saveContext(context)

    stored = agent.cfg.paths.adapter / "contexts" / f"{context.id}.json"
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
