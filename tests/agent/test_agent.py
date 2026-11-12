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
        return ["echo-model"]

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
        return ["echo-two-model"]

    def _executeNative(self) -> None:
        EchoTwoHarness.executed.append(self.name)
        self._text = self._serializer.serialize(self._context).message


def makeConfig(tmp_path: Path) -> AgentConfigBuilder:
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    return (
        AgentConfigBuilder()
        .harness.active("echo-test")
        .harness.active("echo-two")
        .harness.active("echo-test")
        .workspace(workspace)
        .adapter(tmp_path / "adapter")
        .exec.mode("host")
        .exec.tempRoot(tmp_path / "runs")
        .exec.artifactDirectory(tmp_path / "artifacts")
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

    assert agent.cfg.activeHarness == "echo-test"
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
    assert agent.listModels() == ["echo-model"]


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


def test_use_harness_switches_the_next_run(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()
    previous = agent._harness
    oldCfg = agent.cfg
    assert oldCfg.revision == 0

    agent.useHarness("echo-two")

    newCfg = agent.cfg
    assert newCfg is not oldCfg
    assert newCfg.activeHarness == "echo-two"
    assert newCfg.revision == 1
    assert oldCfg.activeHarness == "echo-test"
    assert oldCfg.revision == 0
    assert agent._harness is not previous
    agent.useHarness("echo-two")
    assert agent.cfg is newCfg
    assert agent.cfg.revision == 1
    result = agent.run(context, "after switch")
    assert result.text == "after switch"
    assert EchoHarness.executed == []
    assert EchoTwoHarness.executed == ["echo-two"]
    assert agent.listModels() == ["echo-two-model"]


def test_use_harness_during_run_is_rejected_and_rolled_back(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    harness = agent._harness
    oldCfg = agent.cfg
    harness.gate = Event()
    context = agent.newContext()
    results = []
    failures = []

    def work():
        try:
            results.append(agent.run(context, "blocked"))
        except BaseException as error:
            failures.append(error)

    thread = Thread(target=work)
    thread.start()
    assert harness.started.wait(5)
    try:
        with pytest.raises(RuntimeError):
            agent.useHarness("echo-two")
        assert agent.cfg is oldCfg
        assert agent.cfg.activeHarness == "echo-test"
        assert agent.cfg.revision == 0
        assert agent._harness is harness
    finally:
        harness.gate.set()
        thread.join(5)

    assert failures == []
    assert results[0].text == "blocked"
    assert EchoHarness.executed == ["echo-test"]
    assert EchoTwoHarness.executed == []

    agent.useHarness("echo-two")
    assert agent._harness.name == "echo-two"


def test_concurrent_harness_switches_are_serialized(tmp_path, monkeypatch):
    agent = Agent(makeConfig(tmp_path))
    entered, release = Event(), Event()
    original = EchoTwoHarness.__init__

    def blocking(self, config):
        entered.set()
        release.wait(5)
        original(self, config)

    monkeypatch.setattr(EchoTwoHarness, "__init__", blocking)
    failures = []
    oldCfg = agent.cfg

    def switch():
        try:
            agent.useHarness("echo-two")
        except BaseException as error:
            failures.append(error)

    thread = Thread(target=switch)
    thread.start()
    try:
        assert entered.wait(5)
        with pytest.raises(RuntimeError, match="running"):
            agent.useHarness("echo-two")
        assert agent.cfg is oldCfg
        assert agent.cfg.activeHarness == "echo-test"
        assert agent.cfg.revision == 0
        assert agent._harness.name == "echo-test"
    finally:
        release.set()
        thread.join(5)

    assert failures == []
    assert agent.cfg.activeHarness == "echo-two"
    assert agent.cfg.revision == 1
    assert agent._harness.name == "echo-two"


def test_failed_harness_switch_preserves_the_active_object_and_config(
    tmp_path, monkeypatch,
):
    agent = Agent(makeConfig(tmp_path))
    previous = agent._harness
    oldCfg = agent.cfg

    def fail(self, config):
        raise RuntimeError("candidate construction failed")

    monkeypatch.setattr(EchoTwoHarness, "__init__", fail)
    with pytest.raises(RuntimeError, match="candidate"):
        agent.useHarness("echo-two")

    assert agent._harness is previous
    assert agent.cfg is oldCfg
    assert agent.cfg.activeHarness == "echo-test"
    assert agent.cfg.revision == 0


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
