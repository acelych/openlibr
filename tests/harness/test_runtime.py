"""Shared Harness lifecycle with real host processes and failure paths."""

import sys
from threading import Event, Thread

import pytest

from openlibr.agent.harness import Harness
from openlibr.agent.exec import EnvironmentPolicy
from openlibr.agent.utils import (
    AgentConfig, AgentContext, AgentRuntime, HarnessConfig, PathConfig,
)


pytestmark = pytest.mark.integration


FEATURES = {
    "alwaysOn", "sessionResume", "nativeTools", "cancellation",
    "streaming", "scopedEnvironment",
}


class ProbeHarness(Harness):
    name = "probe"

    features = tuple(FEATURES)

    def __init__(self, config, runtime):
        super().__init__(config, runtime)
        self.action = lambda instance: None
        self.roots = []

    def listModels(self):
        return []

    def execute(self):
        self.roots.append(self.runEnvironment.root)
        self.action(self)


def config(tmp_path):
    return AgentConfig(HarnessConfig(ProbeHarness))


def runtime(tmp_path, **policy):
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    execution = EnvironmentPolicy(
        mode="host",
        temp_root=tmp_path / "tmp",
        artifact_directory=tmp_path / "artifacts",
        workspace_access="read-write",
        **policy,
    )
    return AgentRuntime(
        PathConfig(work, tmp_path / "adapter"), {}, execution,
    )


def probe(tmp_path, **policy):
    return ProbeHarness(config(tmp_path), runtime(tmp_path, **policy))


def context(tmp_path, *alwaysOn):
    value = AgentContext("probe-context", tmp_path / "work")
    for item in alwaysOn:
        value.setAlwaysOnText(item)
    return value


def pythonStep(instance, code: str):
    scope = instance.runEnvironment
    process = instance.runner.run(
        [sys.executable, "-u", "-c", code],
        cwd=scope.work_directory,
        environment=scope.environment(
            instance.runtime.environment, instance.runInputs,
        ),
        input="",
        cancellation=instance.cancellationRequested,
        onLine=lambda line: instance.emit("text", line.rstrip("\n")),
        runEnvironment=scope,
    )
    text = process.stdout.strip()
    if process.status == "cancelled":
        instance.cancel(text=text)
    elif process.status == "exited" and process.returncode == 0:
        instance.complete(text)
    else:
        instance.fail(process.error or process.status, text=text)


def test_each_run_opens_and_reclaims_its_own_environment(tmp_path):
    instance = probe(tmp_path)
    loaded = context(tmp_path, "Context")
    events = []

    def action(harness):
        result = harness.runEnvironment.tmp / "result.txt"
        result.write_text("result")
        harness.complete("answer", artifacts={"result": result})
        harness.emit("text", "answer")

    instance.action = action
    assert instance._runInContext(
        loaded,
        onEvent=lambda kind, value: events.append((kind, value)),
    ) is None
    assert instance.succeeded and instance.text == "answer"
    assert instance.artifacts["result"].read_text() == "result"
    assert events == [("text", "answer")]
    firstRoot = instance.roots[0]
    assert not firstRoot.exists()
    with pytest.raises(RuntimeError, match="run environment"):
        instance.runEnvironment
    assert instance.runInputs == {}

    snapshot = instance.artifacts
    snapshot.clear()
    assert "result" in instance.artifacts

    instance.action = lambda harness: harness.complete("second")
    instance._runInContext(loaded)
    assert instance.status == "succeeded" and instance.text == "second"
    assert instance.roots[1] != firstRoot and not instance.roots[1].exists()
    assert not firstRoot.exists()
    assert instance.context is loaded


def test_construction_and_configuration_are_validated(tmp_path):
    with pytest.raises(TypeError, match="AgentConfig"):
        ProbeHarness(object(), runtime(tmp_path))
    with pytest.raises(TypeError):
        ProbeHarness(config(tmp_path))
    single = ProbeHarness(
        AgentConfig(HarnessConfig(ProbeHarness)), runtime(tmp_path),
    )
    assert single.cfg.harness.impl is ProbeHarness
    with pytest.raises(TypeError, match="AgentRuntime"):
        ProbeHarness(config(tmp_path), object())


def test_default_requirements_see_the_configured_workspace(tmp_path):
    instance = probe(tmp_path)

    assert instance.requirements().workDirectory == (tmp_path / "work")


def test_model_environment_holds_the_execution_slot(tmp_path):
    instance = probe(tmp_path)
    instance.action = lambda harness: harness.complete("done")
    with instance.modelEnvironment() as scope:
        assert scope is instance.runEnvironment
        assert scope.work_directory == (tmp_path / "work")
        with pytest.raises(RuntimeError, match="already running"):
            instance._runInContext(context(tmp_path))
    with pytest.raises(RuntimeError, match="run environment"):
        instance.runEnvironment
    assert instance._runInContext(context(tmp_path)) is None
    assert instance.status == "succeeded"


def test_run_requires_a_loaded_context_and_matching_types(tmp_path):
    instance = probe(tmp_path)
    with pytest.raises(RuntimeError, match="loaded context"):
        instance._runLocked({}, None, (), None)
    with pytest.raises(TypeError, match="AgentContext"):
        instance._runInContext(object())
    loaded = context(tmp_path)
    with pytest.raises(ValueError, match="collection"):
        instance._runInContext(loaded, requiredFeatures="alwaysOn")
    with pytest.raises(TypeError, match="threading.Event"):
        instance._runInContext(loaded, cancellation=Event().set)
    with pytest.raises(TypeError, match="callable"):
        instance._runInContext(loaded, onEvent="not-callable")
    with pytest.raises(ValueError, match="strings to strings"):
        instance._runInContext(loaded, environment={"KEY": 1})


def test_unsupported_and_precancelled_runs_never_open_a_scope(tmp_path):
    instance = probe(tmp_path)
    instance.features = ()
    instance._runInContext(context(tmp_path, "Context"))
    assert instance.status == "unsupported" and instance.roots == []
    assert "alwaysOn" in instance.error
    assert not (tmp_path / "tmp").exists()

    cancelled = probe(tmp_path)
    signal = Event()
    signal.set()
    cancelledContext = context(tmp_path)
    cancelled._runInContext(
        cancelledContext, cancellation=signal,
    )
    assert cancelled.status == "cancelled" and cancelled.roots == []
    assert not (tmp_path / "tmp").exists()

    for feature in ("promptMode", "timeout"):
        with pytest.raises(ValueError, match="Unknown harness feature"):
            cancelled._supports(feature)


@pytest.mark.parametrize("external", [False, True])
def test_running_rejects_second_run_until_cancelled(
    tmp_path, external,
):
    instance = probe(tmp_path)
    loaded = context(tmp_path, "Context")
    ready, signal = Event(), Event()
    errors = []

    def action(harness):
        pythonStep(
            harness, 'import time; print("ready"); time.sleep(30)',
        )

    instance.action = action

    def run():
        try:
            instance._runInContext(
                loaded,
                cancellation=signal,
                onEvent=lambda *_: ready.set(),
            )
        except BaseException as error:
            errors.append(error)

    thread = Thread(target=run)
    thread.start()
    try:
        assert ready.wait(5)
        with pytest.raises(RuntimeError, match="already running"):
            instance._runInContext(loaded)
    finally:
        signal.set()
        thread.join(5)
    assert not thread.is_alive() and errors == []
    assert instance.status == "cancelled"
    assert instance.text == "ready"
    assert not instance.roots[0].exists()
    with pytest.raises(RuntimeError, match="run environment"):
        instance.runEnvironment
    assert instance.runInputs == {}


@pytest.mark.parametrize(
    "error,status,message",
    [
        (ValueError("native failure"), "failed", "ValueError: native failure"),
        (TimeoutError("native deadline"), "failed", "TimeoutError: native deadline"),
    ],
)
def test_native_exceptions_use_the_shared_exit_path(
    tmp_path, error, status, message,
):
    instance = probe(tmp_path)

    def action(harness):
        raise error

    instance.action = action
    instance._runInContext(context(tmp_path))
    assert instance.status == status and instance.error == message
    assert instance.errorKind == "harness"
    assert not instance.roots[0].exists()


def test_keyboard_interrupt_cancels_while_system_exit_is_not_swallowed(tmp_path):
    interrupted = probe(tmp_path)
    interrupted.action = lambda harness: (_ for _ in ()).throw(KeyboardInterrupt())
    interrupted._runInContext(context(tmp_path))
    assert interrupted.status == "cancelled"
    assert interrupted.errorKind == "cancelled"
    assert not interrupted.roots[0].exists()

    exited = probe(tmp_path)
    exited.action = lambda harness: (_ for _ in ()).throw(SystemExit("stop"))
    with pytest.raises(SystemExit, match="stop"):
        exited._runInContext(context(tmp_path))
    assert exited.status == "failed" and not exited.roots[0].exists()


def test_artifact_preservation_failure_is_reported_without_host_leak(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    instance = probe(tmp_path)
    instance.action = lambda harness: harness.complete(
        "", artifacts={"secret": outside},
    )
    instance._runInContext(context(tmp_path))
    assert instance.status == "failed"
    assert instance.errorKind == "artifact"
    assert "Artifact preservation" in instance.error
    assert instance.artifacts == {}
    assert not instance.roots[0].exists()
    assert outside.read_text() == "secret"


def test_observer_failure_stops_execution_and_reclaims_the_scope(tmp_path):
    instance = probe(tmp_path)

    def observer(kind, value):
        raise ValueError("observer failed")

    instance.action = lambda harness: pythonStep(
        harness, 'import time; print("ready"); time.sleep(30)',
    )
    instance._runInContext(context(tmp_path), onEvent=observer)
    assert instance.status == "failed"
    assert "observer failed" in instance.error
    assert not instance.roots[0].exists()


def test_terminal_methods_require_a_running_state(tmp_path):
    instance = probe(tmp_path)
    for call in (
        lambda: instance.complete("text"),
        lambda: instance.fail("failure"),
        lambda: instance.cancel(),
    ):
        with pytest.raises(RuntimeError, match="only valid during a run"):
            call()
