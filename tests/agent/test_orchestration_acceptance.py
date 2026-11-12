"""Read-only acceptance: comfortable downstream orchestration over Agent."""

from pathlib import Path
from threading import Event, Thread

import pytest

from openlibr.agent import Agent, AgentConfig, AgentConfigBuilder, Harness
from openlibr.agent.exec.environment import EnvironmentRequirements
from openlibr.agent.utils.context import ToolCall
from openlibr.storage.library import KnowledgeLibrary
from openlibr.workflows.controller import WorkflowController, WorkflowRequest
from openlibr.workflows.runner import WorkflowRunner


pytestmark = pytest.mark.unit


def _observation(harness, serialized) -> dict:
    return {
        "context": harness._context,
        "contextId": harness._context.id,
        "alwaysOnText": serialized.alwaysOnText,
        "messages": serialized.messages,
        "message": serialized.message,
        "productSessionID": harness._context.productSessionID,
        "environment": dict(harness._variables),
        "features": tuple(harness.seenFeatures),
        "invocationId": harness._invocationId,
    }


class AcceptanceEchoHarness(Harness):
    name = "acceptance-echo"

    @classmethod
    def assembleConfig(cls, cfg) -> None:
        return None
    contextStages = ("beforeRequest", "afterTurn")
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

    def supports(self, feature: str) -> bool:
        self.seenFeatures.append(feature)
        return super().supports(feature)

    def _executeNative(self) -> None:
        serialized = self._serializer.serialize(self._context)
        AcceptanceEchoHarness.observations.append(
            _observation(self, serialized)
        )
        self._text = serialized.message


class AcceptanceGateHarness(Harness):
    name = "acceptance-gate"

    @classmethod
    def assembleConfig(cls, cfg) -> None:
        return None
    contextStages = ("beforeRequest", "afterTurn")
    features = (
        "alwaysOn", "sessionResume", "nativeTools", "cancellation",
        "streaming", "scopedEnvironment", "loopback",
    )
    observations: list[dict] = []

    def __init__(self, config: AgentConfig) -> None:
        super().__init__(config)
        self.seenFeatures: list[str] = []
        self.started: Event | None = None
        self.release: Event | None = None

    def _requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements(workDirectory=self._cfg.paths.workspace)

    def supports(self, feature: str) -> bool:
        self.seenFeatures.append(feature)
        return super().supports(feature)

    def _executeNative(self) -> None:
        serialized = self._serializer.serialize(self._context)
        AcceptanceGateHarness.observations.append(
            _observation(self, serialized)
        )
        if self.started is not None:
            self.started.set()
        if self.release is not None:
            self.release.wait(5)
        self._text = serialized.message


class AcceptanceInvalidHarness(Harness):
    name = "acceptance-invalid"

    @classmethod
    def assembleConfig(cls, cfg) -> None:
        return None

    @classmethod
    def validateConfig(cls, options) -> None:
        raise ValueError("acceptance invalid configuration")

    def _requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements()

    def _executeNative(self) -> None:
        raise RuntimeError("acceptance invalid harness must not execute")


def makeConfig(
    tmp_path: Path,
    *,
    active: str = "acceptance-echo",
    names: tuple[str, ...] = ("acceptance-echo",),
) -> AgentConfigBuilder:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    builder = AgentConfigBuilder()
    for name in names:
        builder = builder.harness.active(name)
    return (
        builder
        .harness.active(active)
        .workspace(workspace)
        .adapter(tmp_path / "adapter")
        .exec.mode("host")
        .exec.tempRoot(tmp_path / "runs")
        .exec.artifactDirectory(tmp_path / "artifacts")
    )


def userTexts(context) -> list[str]:
    return [
        entry["content"]["text"]
        for entry in context.toDocument()["body"]["entries"]
        if entry["role"] == "user"
    ]


@pytest.fixture(autouse=True)
def resetObservations():
    AcceptanceEchoHarness.observations.clear()
    AcceptanceGateHarness.observations.clear()
    yield
    AcceptanceEchoHarness.observations.clear()
    AcceptanceGateHarness.observations.clear()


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

    observed: dict[str, list[dict]] = {}
    for observation in AcceptanceEchoHarness.observations:
        observed.setdefault(observation["contextId"], []).append(observation)

    assert [item["message"] for item in observed[alpha.id]] == [
        "ALPHA-first", "ALPHA-second",
    ]
    for context, marker in zip(contexts, markers):
        latest = observed[context.id][-1]
        assert latest["alwaysOnText"] == f"RULE-{marker}\nRESOURCE-{marker}"
        assert latest["productSessionID"] == f"session-{marker.lower()}"
        assert latest["context"] is context
        resources = context.toDocument()["resources"]["resources"]
        assert resources
        assert all(
            Path(resource["origin"]).parent == context.base
            for resource in resources
        )
        assert (
            context._resources.materialize(resources[0]["id"])
            == f"RESOURCE-{marker}"
        )

    assert userTexts(alpha) == ["ALPHA-first", "ALPHA-second"]
    assert userTexts(beta) == ["BETA-first"]
    assert userTexts(gamma) == ["GAMMA-first"]

    agent.saveContext(alpha)
    agent.saveContext(gamma)
    assert sorted(agent.listContexts()) == sorted([alpha.id, gamma.id])
    assert not (
        agent.cfg.paths.adapter / "contexts" / f"{beta.id}.json"
    ).exists()

    loaded = agent.loadContext(alpha.id)
    assert loaded.productSessionID == "session-alpha"
    assert userTexts(loaded) == ["ALPHA-first", "ALPHA-second"]

    loaded.appendUser("ALPHA-third")
    agent.saveContext(loaded)
    assert loaded.revision == alpha.revision + 1
    with pytest.raises(ValueError, match="revision conflict"):
        agent.saveContext(alpha)
    stored = agent.loadContext(alpha.id)
    assert stored.revision == loaded.revision
    assert userTexts(stored) == [
        "ALPHA-first", "ALPHA-second", "ALPHA-third",
    ]


def test_shared_context_rejects_concurrent_agents_until_released(tmp_path):
    first = Agent(makeConfig(tmp_path, active="acceptance-gate", names=(
        "acceptance-gate", "acceptance-echo",
    )))
    second = Agent(makeConfig(tmp_path, active="acceptance-gate", names=(
        "acceptance-gate", "acceptance-echo",
    )))
    context = first.newContext()
    gate = first._harness
    gate.started = Event()
    gate.release = Event()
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
        assert gate.started.wait(5)
        with pytest.raises(RuntimeError, match="context"):
            second.run(context, "second")
    finally:
        gate.release.set()
        thread.join(5)

    assert failures == []
    assert results[0].text == "first"
    assert second.run(context, "third").text == "third"
    assert userTexts(context) == ["first", "third"]


def test_harness_switch_rejects_active_run_and_keeps_the_context(tmp_path):
    config = makeConfig(
        tmp_path,
        active="acceptance-gate",
        names=("acceptance-gate", "acceptance-echo", "acceptance-invalid"),
    )
    agent = Agent(config)
    gate = agent._harness
    gateCfg = agent.cfg
    gate.started = Event()
    gate.release = Event()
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
    assert gate.started.wait(5)
    revision = agent.cfg.revision
    try:
        with pytest.raises(RuntimeError):
            agent.useHarness("acceptance-echo")
        assert agent.cfg is gateCfg
        assert agent.cfg.activeHarness == "acceptance-gate"
        assert agent.cfg.revision == revision
        assert agent._harness is gate
    finally:
        gate.release.set()
        thread.join(5)

    assert failures == []
    assert results[0].text == "first"

    agent.useHarness("acceptance-echo")
    assert agent.cfg is not gateCfg
    assert gateCfg.activeHarness == "acceptance-gate"
    assert agent.cfg.activeHarness == "acceptance-echo"
    assert agent._harness.name == "acceptance-echo"
    assert gate._context is None
    assert agent.run(context, "second").text == "second"

    echo = agent._harness
    echoCfg = agent.cfg
    revision = agent.cfg.revision
    with pytest.raises(ValueError, match="acceptance invalid"):
        agent.useHarness("acceptance-invalid")
    assert agent.cfg is echoCfg
    assert agent.cfg.activeHarness == "acceptance-echo"
    assert agent.cfg.revision == revision
    assert agent._harness is echo
    assert agent.run(context, "third").text == "third"
    assert userTexts(context) == ["first", "second", "third"]


def test_extreme_context_rules_tools_and_after_turn_validation(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()
    context.setAlwaysOnText("SYSTEM RULE")
    context.injectEachTurnText("EACH TURN RULE")
    context.appendUser("prepare")
    context.appendAssistant("", [ToolCall("call-1", "run_command", "{}")])
    context.appendToolResult("call-1", "TOOL RESULT")
    context.appendAssistant("done")
    context.onEachTurn().turns().last(2).keep()
    context.onEachTurn().turns().exceptLast().dropUserMessages()

    assert context.requiredStages() == ("beforeRequest", "afterTurn")
    assert "afterTurn" in AcceptanceEchoHarness.contextStages

    result = agent.run(context, "final question")

    assert result.text == "final question"
    context.validate()
    observation = AcceptanceEchoHarness.observations[-1]
    assert observation["alwaysOnText"] == "SYSTEM RULE\nEACH TURN RULE"
    assert [
        message["role"] for message in observation["messages"]
    ] == ["user", "assistant", "tool", "assistant", "user"]
    assert observation["messages"][1]["tool_calls"][0]["id"] == "call-1"
    assert observation["messages"][2]["tool_call_id"] == "call-1"
    assert observation["messages"][-1]["content"] == "final question"
    assert userTexts(context) == ["final question"]


def test_missing_tool_result_fails_load_and_run(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()
    context.appendUser("prepare")
    context.appendAssistant("", [ToolCall("call-x", "run_command", "{}")])

    with pytest.raises(ValueError, match="Tool calls without results"):
        agent._harness.load(context)
    with pytest.raises(ValueError, match="Tool calls without results"):
        agent.run(context, "next")
    assert len(context.toDocument()["body"]["entries"]) == 2


def test_text_resources_enter_body_and_binary_resources_fall_back(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    base = agent.cfg.paths.workspace
    (base / "data.json").write_text('{"value": 1}', encoding="utf-8")
    (base / "settings.yaml").write_text("value: 1\n", encoding="utf-8")
    (base / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"payload")
    (base / "blob.bin").write_bytes(b"\x00\xff")
    context = agent.newContext()
    context.insertFile(Path("data.json"))
    context.insertFile(Path("settings.yaml"))
    context.injectEachTurn(Path("image.png"))
    context.insertFile(Path("blob.bin"))

    assert agent.run(context, "resources").text == "resources"
    observation = AcceptanceEchoHarness.observations[-1]
    contents = [
        message["content"]
        for message in observation["messages"]
        if message["role"] == "user"
    ]
    assert '{"value": 1}' in contents
    assert "value: 1\n" in contents
    assert "[unsupported resource" in observation["alwaysOnText"]
    assert "image/png" in observation["alwaysOnText"]
    assert any(
        isinstance(content, str)
        and "[unsupported resource" in content
        and "application/octet-stream" in content
        for content in contents
    )


def test_resource_ref_from_another_context_fails_validation(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()
    context.appendUser("local")
    otherBase = tmp_path / "other-base"
    otherBase.mkdir()
    (otherBase / "secret.md").write_text("SECRET", encoding="utf-8")
    other = agent.newContext(otherBase)
    foreign = other.insertFile(Path("secret.md"))
    context.insert(len(context.toDocument()["body"]["entries"]), foreign)

    with pytest.raises(ValueError, match="unregistered resource"):
        context.validate()
    with pytest.raises(ValueError, match="unregistered resource"):
        agent.run(context, "cross")


def test_result_surface_does_not_autosave_and_reports_unsupported(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    context = agent.newContext()

    result = agent.run(context, "hello")

    assert {
        name for name in dir(result) if not name.startswith("_")
    } == {"artifacts", "complete", "error", "status", "text"}
    assert result.status == "succeeded"
    assert result.text == "hello"
    assert result.error is None
    assert result.artifacts == {}
    assert result.complete is True
    assert agent.listContexts() == []
    assert agent.tokenUsage(context) is None
    with pytest.raises(NotImplementedError, match="not supported by acceptance-echo"):
        agent.listModels()


@pytest.mark.integration
def test_workflow_runner_drives_the_agent_with_workflow_parameters(tmp_path):
    agent = Agent(makeConfig(tmp_path))
    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"),
        WorkflowRequest("ask", question="what applies?"),
    )

    class AgentExecutor:
        def newContext(self):
            return agent.newContext()

        def run(
            self, context, message, *, invocationId, requiredCapabilities,
            environment, cancellation=None, onEvent=None,
        ):
            return agent.run(
                context, message,
                invocationId=invocationId,
                requiredCapabilities=requiredCapabilities,
                environment=environment,
                cancellation=cancellation,
                onEvent=onEvent,
            )

    result = WorkflowRunner(controller).run(AgentExecutor())

    assert result.status == "incomplete"
    observation = AcceptanceEchoHarness.observations[-1]
    context = observation["context"]
    assert context.base == agent.cfg.paths.workspace
    assert observation["message"]
    assert "what applies?" in observation["message"]
    assert "loopback" in observation["features"]
    assert observation["invocationId"]
    environment = observation["environment"]
    assert environment["OPENLIBR_SUBMISSION_URL"]
    assert environment["OPENLIBR_SUBMISSION_TOKEN"]
    assert environment["OPENLIBR_INVOCATION_ID"] == observation["invocationId"]
    alwaysOn = [
        entry for entry in context._body.entries()
        if entry.section == "alwaysOn"
    ]
    assert sorted(
        Path(entry.content.origin).name for entry in alwaysOn
    ) == ["system.md", "tools.md"]
