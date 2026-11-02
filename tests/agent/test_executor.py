"""Agent execution path, input normalization and construction binding."""

from pathlib import Path
from threading import Event, Thread

import pytest

from openlibr.agent.context import (
    AlwaysOnContext,
    ContextAssembler,
    ContextManifest,
    ContextPlan,
    ContextProfile,
    ContextSource,
    StartupMessage,
)
from openlibr.agent.executor import Agent, AgentInvocation, AgentResult
from openlibr.agent.harness import HarnessRuntime
from openlibr.agent.harness.registry import HarnessRegistry
from openlibr.agent.exec.environment import EnvironmentPolicy, ExecutionEnvironment


pytestmark = pytest.mark.integration


def text(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def source(path: Path, mode="full", purpose="auxiliary"):
    return ContextSource(str(path), purpose, mode)


def environment(tmp_path: Path) -> ExecutionEnvironment:
    return ExecutionEnvironment(EnvironmentPolicy(
        mode="host",
        tempRoot=tmp_path / "tmp",
        artifactDirectory=tmp_path / "artifacts",
    ))


class CaptureRuntime(HarnessRuntime):
    def __init__(self, env, *, started=None, block=None):
        super().__init__(env, features={
            "alwaysOn", "sessionResume", "nativeTools", "cancellation",
            "streaming", "scopedEnvironment", "loopback",
        })
        self.started = started
        self.block = block
        self.alwaysOnText = None
        self.message = None
        self.session = None
        self.variables = None

    def _executeNative(self):
        self.alwaysOnText = self._alwaysOnText
        self.message = self._message
        self.session = self._sessionID
        self.variables = dict(self._variables)
        if self.started is not None:
            self.started.set()
        if self.block is not None:
            self.block.wait()
        if self._onEvent is not None:
            self._emit("text", "ok")
        self._text = "ok"


def runtimeFactory(env, created):
    def build():
        runtime = CaptureRuntime(env)
        created.append(runtime)
        return runtime
    return build


def test_ordinary_run_accepts_a_direct_message_without_a_profile(tmp_path):
    created = []
    result = Agent(buildRuntime=runtimeFactory(environment(tmp_path), created)).run("hello")

    assert result.status == "succeeded" and result.complete
    assert result.text == "ok"
    assert created[0].message == "hello"
    assert created[0].alwaysOnText == ""
    assert created[0].variables == {}


def test_profile_stable_sources_and_direct_message_use_one_assembly_path(tmp_path):
    system = text(tmp_path / "system.md", "system")
    tools = text(tmp_path / "tools.md", "tools")
    declared = ContextProfile(
        "role", source(system, purpose="system"), (), (source(tools),),
    )
    created = []
    result = Agent(
        buildRuntime=runtimeFactory(environment(tmp_path), created), profile=declared,
    ).run("hello")

    assert result.complete
    assert created[0].message == "hello"
    assert "system" in created[0].alwaysOnText and "tools" in created[0].alwaysOnText


def test_explicit_template_uses_the_bound_callback(tmp_path):
    system = text(tmp_path / "system.md", "system")
    declared = ContextProfile("role", source(system, purpose="system"), (), ())
    template = text(tmp_path / "startup.md", "task={{value}}")
    created = []
    agent = Agent(
        buildRuntime=runtimeFactory(environment(tmp_path), created),
        profile=declared,
        assembler=ContextAssembler(
            lambda body, data: body.replace("{{value}}", data["value"])
        ),
    )

    result = agent.run(
        startupSource=source(template, purpose="startup"),
        startupData={"value": "inspect"},
    )
    assert result.complete
    assert created[0].message == "task=inspect"
    assert "system" in created[0].alwaysOnText


def test_missing_template_callback_is_rejected_before_runtime_creation(tmp_path):
    template = text(tmp_path / "startup.md", "task")
    created = []
    agent = Agent(
        buildRuntime=runtimeFactory(environment(tmp_path), created),
        assembler=ContextAssembler(),
    )
    with pytest.raises(ValueError, match="composeStartup callback"):
        agent.run(startupSource=source(template, purpose="startup"))
    assert created == []


def test_explicit_session_is_forwarded_to_the_fresh_runtime(tmp_path):
    created = []
    result = Agent(
        buildRuntime=runtimeFactory(environment(tmp_path), created),
    ).run("continue", session="ses_current")

    assert result.complete
    assert created[0].session == "ses_current"


def test_submission_environment_is_neutral_and_optional(tmp_path):
    created = []
    agent = Agent(buildRuntime=runtimeFactory(environment(tmp_path), created))

    plain = agent.run("hello")
    assert plain.complete and plain.requireSubmission is False
    assert not any(name.startswith("AGENT_") for name in created[0].variables)

    created.clear()
    required = agent.run("hello", requireSubmission=True)
    assert required.requireSubmission is True
    assert required.complete is False
    assert required.submission is None
    assert {"AGENT_SUBMISSION_URL", "AGENT_SUBMISSION_TOKEN", "AGENT_INVOCATION_ID"} <= set(
        created[0].variables
    )
    assert not any(name.startswith("OPENLIBR_") for name in created[0].variables)


def test_on_event_is_forwarded_and_advanced_record_uses_the_same_path(tmp_path):
    events = []
    created = []
    agent = Agent(buildRuntime=runtimeFactory(environment(tmp_path), created))

    record = AgentInvocation("fixed", message="hello")
    result = agent.run(record, onEvent=lambda kind, content: events.append((kind, content)))

    assert result.invocationId == "fixed" and result.complete
    assert events == [("text", "ok")]
    assert created[0].message == "hello"

    with pytest.raises(ValueError, match="cannot be combined"):
        agent.run(record, session="ses_other")
    with pytest.raises(ValueError, match="cannot be combined"):
        agent.run(record, requireSubmission=False)
    with pytest.raises(ValueError, match="cannot be combined"):
        agent.run(record, requiredCapabilities=[])


def test_advanced_record_applies_the_constructor_profile_and_candidate_check(tmp_path):
    system = text(tmp_path / "system.md", "system")
    declared = ContextProfile("role", source(system, purpose="system"), (), ())
    created = []
    agent = Agent(
        buildRuntime=runtimeFactory(environment(tmp_path), created), profile=declared,
    )

    result = agent.run(AgentInvocation("fixed", message="hello"))
    assert result.complete
    assert "system" in created[0].alwaysOnText

    candidate = ContextPlan(
        "fixed", "ready", AlwaysOnContext(()), StartupMessage("hello"),
        ContextManifest((), (), ()),
    )
    created.clear()
    with pytest.raises(ValueError, match="does not match the profile assembly"):
        agent.run(AgentInvocation("fixed", message="hello", contextPlan=candidate))
    assert created == []


def test_explicit_none_profile_overrides_the_constructor_profile(tmp_path):
    system = text(tmp_path / "system.md", "system")
    declared = ContextProfile("role", source(system, purpose="system"), (), ())
    created = []
    agent = Agent(
        buildRuntime=runtimeFactory(environment(tmp_path), created), profile=declared,
    )

    result = agent.run("hello", profile=None)
    assert result.complete
    assert created[0].alwaysOnText == ""
    assert agent.profile is declared
    with pytest.raises(AttributeError):
        agent.profile = None
    with pytest.raises(AttributeError):
        agent.assembler = ContextAssembler()


@pytest.mark.parametrize("conflict", [
    {"harness": "opencode"},
    {"workspace": "."},
    {"model": "provider/model"},
    {"harnessOptions": {}},
    {"environmentPolicy": object()},
    {"registry": HarnessRegistry()},
])
def test_explicit_build_runtime_cannot_be_mixed_with_binding_settings(conflict):
    with pytest.raises(ValueError, match="cannot be combined"):
        Agent(buildRuntime=lambda: None, **conflict)


def test_build_runtime_must_be_callable_and_profile_typed():
    with pytest.raises(TypeError, match="buildRuntime"):
        Agent(buildRuntime=object())
    with pytest.raises(TypeError, match="profile"):
        Agent(buildRuntime=lambda: None, profile=object())


def test_overlapping_run_is_rejected_before_a_second_runtime(tmp_path):
    started, release = Event(), Event()
    created = []

    def build():
        runtime = CaptureRuntime(environment(tmp_path), started=started, block=release)
        created.append(runtime)
        return runtime

    agent = Agent(buildRuntime=build)
    results, errors = [], []

    def worker():
        try:
            results.append(agent.run("first"))
        except BaseException as error:
            errors.append(error)

    thread = Thread(target=worker)
    thread.start()
    assert started.wait(timeout=5)
    with pytest.raises(RuntimeError, match="overlapping"):
        agent.run("second")
    assert len(created) == 1
    release.set()
    thread.join(timeout=5)

    assert not errors and results[0].complete


def test_input_errors_are_rejected_before_runtime_creation(tmp_path):
    created = []
    agent = Agent(buildRuntime=runtimeFactory(environment(tmp_path), created))

    with pytest.raises(ValueError, match="message, startup source, or context plan"):
        agent.run()
    with pytest.raises(ValueError, match="Startup data is unused"):
        agent.run("hello", startupData={"x": 1})
    with pytest.raises(ValueError, match="cannot be combined with a direct message"):
        agent.run(
            "hello",
            startupSource=source(tmp_path / "startup.md", purpose="startup"),
        )
    assert created == []


def test_profile_plan_mismatch_is_rejected_before_runtime_creation(tmp_path):
    system = text(tmp_path / "system.md", "system")
    declared = ContextProfile("role", source(system, purpose="system"), (), ())
    candidate = ContextPlan(
        "invocation", "ready", AlwaysOnContext(()), StartupMessage("hello"),
        ContextManifest((), (), ()),
    )
    created = []
    agent = Agent(
        buildRuntime=runtimeFactory(environment(tmp_path), created), profile=declared,
    )
    with pytest.raises(ValueError, match="does not match the profile assembly"):
        agent.run("hello", contextPlan=candidate, invocationId="invocation")
    assert created == []


def test_reference_mode_delivers_location_without_source_body(tmp_path):
    system = text(tmp_path / "system.md", "system")
    tools = text(tmp_path / "tools.md", "tools")
    referenced = text(tmp_path / "referenced.md", "secret body")
    declared = ContextProfile(
        "role",
        source(system, purpose="system"),
        (),
        (source(tools), source(referenced, "reference", purpose="background")),
    )
    created = []
    result = Agent(
        buildRuntime=runtimeFactory(environment(tmp_path), created), profile=declared,
    ).run("hello")

    assert result.complete
    alwaysOn = created[0].alwaysOnText
    assert str(referenced) in alwaysOn
    assert "Declared range: none" in alwaysOn
    assert "secret body" not in alwaysOn
    assert "system" in alwaysOn and "tools" in alwaysOn


@pytest.mark.parametrize("value", [
    object(), [object()], {1: "value"}, float("nan"), ("tuple",),
])
def test_invocation_rejects_non_json_startup_data(value):
    with pytest.raises(ValueError, match="JSON|keys|finite"):
        AgentInvocation("work", message="hello", startupData={"value": value})


def test_invocation_accepts_nested_json_startup_data():
    data = {"a": [1, True, None, {"b": "c"}]}
    invocation = AgentInvocation("work", message="hello", startupData=data)
    assert invocation.startupData == data


@pytest.mark.unit
def test_result_requires_a_receipt_only_when_requested():
    assert AgentResult("work", "succeeded", text="done").complete
    assert not AgentResult(
        "work", "succeeded", text="done", requireSubmission=True,
    ).complete
