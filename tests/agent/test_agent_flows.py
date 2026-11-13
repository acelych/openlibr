"""Agent runs, context persistence and harness switching through public values."""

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
from openlibr.agent.utils.context import ResourceRef


pytestmark = pytest.mark.unit


class ExecEchoHarness(Harness):
    name = "exec-echo"

    @classmethod
    def assembleConfig(cls, cfg) -> None:
        return None
    features = (
        "alwaysOn", "sessionResume", "nativeTools", "cancellation",
        "streaming", "scopedEnvironment", "loopback",
    )
    observations: list[dict] = []

    def __init__(self, config: AgentConfig) -> None:
        super().__init__(config)
        self.seenFeatures: list[str] = []

    def _requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements(workDirectory=self._cfg.paths.workspace)

    def listModels(self):
        return [ModelConfig("exec", "echo")]

    def _supports(self, feature: str) -> bool:
        self.seenFeatures.append(feature)
        return super()._supports(feature)

    def _executeNative(self) -> None:
        serialized = self._serializer.serialize(self._context)
        ExecEchoHarness.observations.append({
            "context": self._context,
            "message": serialized.message,
            "environment": dict(self._variables),
            "features": tuple(self.seenFeatures),
        })
        self._text = serialized.message


class ExecBlockHarness(Harness):
    name = "exec-block"

    @classmethod
    def assembleConfig(cls, cfg) -> None:
        return None
    features = ("alwaysOn", "cancellation", "streaming")
    observations: list[dict] = []

    def __init__(self, config: AgentConfig) -> None:
        super().__init__(config)
        self.started: Event | None = None
        self.release: Event | None = None

    def _requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements(workDirectory=self._cfg.paths.workspace)

    def listModels(self):
        return [ModelConfig("exec", "block")]

    def _executeNative(self) -> None:
        serialized = self._serializer.serialize(self._context)
        ExecBlockHarness.observations.append({"message": serialized.message})
        if self.started is not None:
            self.started.set()
        if self.release is not None:
            self.release.wait(5)
        self._text = serialized.message


class ExecBrokenHarness(Harness):
    name = "exec-broken"

    @classmethod
    def assembleConfig(cls, cfg) -> None:
        return None

    def __init__(self, config: AgentConfig) -> None:
        super().__init__(config)
        raise RuntimeError("candidate harness unavailable")

    def listModels(self):
        raise NotImplementedError("candidate harness unavailable")

    def _executeNative(self) -> None:
        raise RuntimeError("candidate harness unavailable")


def makeConfig(
    tmp_path: Path,
    name: str = "exec-echo",
) -> AgentConfigBuilder:
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    return (
        AgentConfigBuilder()
        .paths.workspace(workspace)
        .paths.adapter(tmp_path / "adapter")
        .exec.mode("host")
        .exec.temp_root(tmp_path / "runs")
        .exec.artifact_directory(tmp_path / "artifacts")
        .harness.name(name)
    )


@pytest.fixture(autouse=True)
def resetObservations():
    ExecEchoHarness.observations.clear()
    ExecBlockHarness.observations.clear()
    yield
    ExecEchoHarness.observations.clear()
    ExecBlockHarness.observations.clear()


def test_run_returns_a_minimal_result_and_observes_the_request(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()

    context.setRequiredCapabilities(["nativeTools"])
    context.setEnvironment({"EXEC_TOKEN": "secret"})
    result = agent.run(context, "hello")

    assert isinstance(result, AgentResult)
    assert result.status == "succeeded"
    assert result.text == "hello"
    assert result.error is None
    assert result.artifacts == {}
    assert result.complete is True
    assert result.turns == 1

    observation = ExecEchoHarness.observations[-1]
    assert observation["context"] is context
    assert observation["message"] == "hello"
    assert observation["environment"] == {"EXEC_TOKEN": "secret"}
    assert set(observation["features"]) == {"nativeTools"}

    entries = context.toDocument()["body"]["entries"]
    assert len(entries) == 1
    assert entries[0]["role"] == "user"
    assert entries[0]["content"] == {"type": "text", "text": "hello"}
    serialized = str(context.toDocument())
    assert "EXEC_TOKEN" not in serialized
    assert "secret" not in serialized
    assert "nativeTools" not in serialized


def test_each_run_appends_a_new_user_turn(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()

    first = agent.run(context, "first")
    second = agent.run(context, "second")

    assert first.text == "first"
    assert second.text == "second"
    entries = context.toDocument()["body"]["entries"]
    assert [entry["role"] for entry in entries] == ["user", "user"]
    assert [entry["content"]["text"] for entry in entries] == ["first", "second"]
    assert entries[0]["turnId"] != entries[1]["turnId"]
    assert [
        observation["message"] for observation in ExecEchoHarness.observations
    ] == ["first", "second"]


def test_overlapping_runs_are_rejected_and_a_later_run_is_serial(tmp_path):
    agent = Agent(makeConfig(tmp_path, "exec-block"))
    harness = agent._harness
    harness.started = Event()
    harness.release = Event()
    context = agent.newContext()
    results = []
    failures = []

    def work():
        try:
            results.append(agent.run(context, "first"))
        except BaseException as error:
            failures.append(error)

    thread = Thread(target=work)
    thread.start()
    try:
        assert harness.started.wait(5)
        with pytest.raises(RuntimeError, match="overlapping"):
            agent.run(context, "second")
        assert [
            entry["content"]["text"]
            for entry in context.toDocument()["body"]["entries"]
        ] == ["first"]
    finally:
        harness.release.set()
        thread.join(5)

    assert failures == []
    assert results[0].text == "first"
    assert ExecBlockHarness.observations[0]["message"] == "first"

    assert agent.run(context, "third").text == "third"
    assert [
        entry["content"]["text"]
        for entry in context.toDocument()["body"]["entries"]
    ] == ["first", "third"]
    assert [
        observation["message"] for observation in ExecBlockHarness.observations
    ] == ["first", "third"]


def test_invalid_inputs_fail_before_the_harness_or_context_changes(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()

    with pytest.raises(ValueError, match="nonempty message"):
        agent.run(context, "   ")
    with pytest.raises(ValueError, match="requiredCapabilities"):
        context.setRequiredCapabilities([""])
    with pytest.raises(TypeError, match="environment"):
        context.setEnvironment("EXEC=1")

    assert ExecEchoHarness.observations == []
    assert context.toDocument()["body"]["entries"] == []


def test_context_repository_round_trips_rules_resources_and_session(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    system = agent.cfg.paths.workspace / "system.md"
    system.write_text("SYSTEM BODY", encoding="utf-8")
    context = agent.newContext()
    context.setProductSessionID("session-9")
    context.setAlwaysOn(Path("system.md"))
    ruleEntry = context._body.entries()[0]
    context.injectEachTurnText("each rule")
    context.appendUser("question")
    context.appendAssistant("answer")
    context.onEachTurn().turns().last(1).keep()
    context.onEachTurn().turns().exceptLast().dropUserMessages()

    agent.saveContext(context)
    loaded = agent.loadContext(context.id)

    assert loaded.id == context.id
    assert loaded.revision == 1
    assert loaded.productSessionID == "session-9"
    document = loaded.toDocument()
    assert document["body"]["retainRule"] == {"kind": "last", "n": 1}
    assert document["body"]["dropUserRule"] == {
        "kind": "allExceptLast", "n": 1,
    }
    assert document["body"]["alwaysOnMode"] == "replace"
    assert [entry["id"] for entry in document["body"]["entries"]] == [
        entry["id"] for entry in context.toDocument()["body"]["entries"]
    ]
    assert [entry["id"] for entry in document["body"]["eachTurnEntries"]] == [
        entry["id"] for entry in context.toDocument()["body"]["eachTurnEntries"]
    ]
    restoredRule = loaded.get(ruleEntry.id)
    assert isinstance(restoredRule.content, ResourceRef)
    assert loaded._resources.materialize(restoredRule.content.id) == "SYSTEM BODY"


def test_conflicting_save_leaves_the_stored_context_untouched(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    storedContext = agent.newContext()
    storedContext.appendUser("first")
    agent.saveContext(storedContext)
    target = (
        agent.cfg.paths.adapter / "contexts" / f"{storedContext.id}.json"
    )
    before = target.read_bytes()

    conflicting = AgentContext(
        storedContext.id, storedContext.base, revision=0,
    )
    conflicting.appendUser("other")

    with pytest.raises(ValueError, match="revision conflict"):
        agent.saveContext(conflicting)

    assert target.read_bytes() == before
    loaded = agent.loadContext(storedContext.id)
    assert loaded.revision == 1
    assert [
        entry["content"]["text"]
        for entry in loaded.toDocument()["body"]["entries"]
    ] == ["first"]


def test_save_rejects_an_invalid_context_id(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = AgentContext("../escape", agent.cfg.paths.workspace)
    context.appendUser("escape")

    with pytest.raises(ValueError, match="Invalid context id"):
        agent.saveContext(context)


def test_derived_builder_switches_harness_and_keeps_context_usable(tmp_path):
    agent = Agent(makeConfig(tmp_path, "exec-echo"))
    firstHarness = agent._harness
    oldCfg = agent.cfg
    context = agent.newContext()

    assert agent.run(context, "first").text == "first"

    other = Agent(AgentConfigBuilder(makeConfig(tmp_path, "exec-block")))

    assert other.cfg is not oldCfg
    assert oldCfg.harness.name == "exec-echo"
    assert other.cfg.harness.name == "exec-block"
    assert agent.cfg.harness.name == oldCfg.harness.name
    assert agent._harness is firstHarness
    assert other.run(context, "second").text == "second"
    assert other._harness.name == "exec-block"
    assert [
        entry["content"]["text"]
        for entry in context.toDocument()["body"]["entries"]
    ] == ["first", "second"]

    assert agent.run(context, "third").text == "third"
    assert [
        observation["message"] for observation in ExecEchoHarness.observations
    ] == ["first", "third"]
    assert [
        observation["message"] for observation in ExecBlockHarness.observations
    ] == ["second"]


def test_failed_new_agent_construction_leaves_the_old_agent_usable(tmp_path):
    agent = Agent(makeConfig(tmp_path, "exec-echo"))
    oldHarness = agent._harness
    oldCfg = agent.cfg
    context = agent.newContext()
    assert agent.run(context, "before").text == "before"

    with pytest.raises(RuntimeError, match="candidate harness unavailable"):
        Agent(AgentConfigBuilder(makeConfig(tmp_path, "exec-broken")))

    assert agent.cfg.harness.name == oldCfg.harness.name
    assert agent.cfg.harness.name == "exec-echo"
    assert agent._harness is oldHarness
    assert agent.run(context, "after").text == "after"
    assert [
        observation["message"] for observation in ExecEchoHarness.observations
    ] == ["before", "after"]
