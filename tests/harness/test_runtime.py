"""Shared Harness lifecycle with real host processes and failure paths."""

import sys
from pathlib import Path
from threading import Event, Thread

import pytest

from openlibr.agent.harness import Harness
from openlibr.agent.exec import EnvironmentPolicy
from openlibr.agent.utils import (
    AgentConfig, AgentContext, HarnessConfig, PathConfig,
)


pytestmark = pytest.mark.integration


FEATURES = {
    "alwaysOn", "sessionResume", "nativeTools", "cancellation",
    "streaming", "scopedEnvironment",
}


class ProbeHarness(Harness):
    name = "probe"

    @classmethod
    def assembleConfig(cls, cfg) -> None:
        return None
    features = tuple(FEATURES)

    def __init__(self, config):
        super().__init__(config)
        self.action = lambda instance: None
        self.roots = []

    def _executeNative(self):
        self.roots.append(self._runEnvironment.root)
        self.action(self)


def config(tmp_path, **policy):
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    execution = EnvironmentPolicy(
        mode="host",
        tempRoot=tmp_path / "tmp",
        artifactDirectory=tmp_path / "artifacts",
        workspaceAccess="read-write",
        **policy,
    )
    return AgentConfig(
        PathConfig(work, tmp_path / "adapter"), {}, execution,
        "probe", {"probe": HarnessConfig("probe")},
    )


def context(tmp_path, *alwaysOn):
    value = AgentContext("probe-context", tmp_path / "work")
    for item in alwaysOn:
        value.setAlwaysOnText(item)
    return value


def pythonStep(instance, code: str):
    scope = instance._runEnvironment
    process = instance._runner.run(
        [sys.executable, "-u", "-c", code],
        cwd=scope.workDirectory,
        environment=scope.environment(
            instance._cfg.environment, instance._variables,
        ),
        input="",
        cancellation=instance._cancelled,
        onLine=lambda line: instance._emit("text", line.rstrip("\n")),
        runEnvironment=scope,
    )
    instance._text = process.stdout.strip()
    instance._stderr = process.stderr
    instance._returncode = process.returncode
    instance._error = process.error
    if process.status == "cancelled":
        instance._status = "cancelled"
    elif process.status == "exited" and process.returncode == 0:
        instance._status = "succeeded"
    else:
        instance._status = "failed"


def test_each_run_opens_and_reclaims_its_own_environment(tmp_path):
    instance = ProbeHarness(config(tmp_path))
    loaded = context(tmp_path, "Context")
    instance.load(loaded)
    events = []

    def action(harness):
        result = harness._runEnvironment.tmp / "result.txt"
        result.write_text("result")
        harness._text = "answer"
        harness._artifacts = {"result": result}
        harness._emit("text", "answer")

    instance.action = action
    assert instance.run(
        invocationId="first",
        onEvent=lambda kind, value: events.append((kind, value)),
    ) is None
    assert instance.succeeded and instance.text == "answer"
    assert instance.artifacts["result"].read_text() == "result"
    assert events == [("text", "answer")]
    firstRoot = instance.roots[0]
    assert not firstRoot.exists()
    assert instance._runEnvironment is None and instance._variables == {}

    snapshot = instance.artifacts
    snapshot.clear()
    assert "result" in instance.artifacts

    instance.action = lambda harness: setattr(harness, "_text", "second")
    instance.run(invocationId="second")
    assert instance.status == "succeeded" and instance.text == "second"
    assert instance._invocationId == "second"
    assert instance.roots[1] != firstRoot and not instance.roots[1].exists()
    assert not firstRoot.exists()

    instance.eject()
    with pytest.raises(RuntimeError, match="loaded context"):
        instance.run(invocationId="third")


def test_construction_and_configuration_are_validated(tmp_path):
    with pytest.raises(TypeError, match="AgentConfig"):
        ProbeHarness(object())
    with pytest.raises(KeyError):
        ProbeHarness(AgentConfig(
            PathConfig(tmp_path / "work", tmp_path / "adapter"),
            {}, EnvironmentPolicy(
                mode="host",
                tempRoot=tmp_path / "tmp",
                artifactDirectory=tmp_path / "artifacts",
            ),
            "opencode", {"opencode": HarnessConfig("opencode")},
        ))
    with pytest.raises(ValueError, match="mapping"):
        ProbeHarness.validateConfig([])
    assert ProbeHarness.configSchema() == ()


def test_run_requires_a_loaded_context_and_matching_types(tmp_path):
    instance = ProbeHarness(config(tmp_path))
    with pytest.raises(RuntimeError, match="loaded context"):
        instance.run(invocationId="missing")
    with pytest.raises(TypeError, match="AgentContext"):
        instance.load(object())
    loaded = context(tmp_path)
    instance.load(loaded)
    for value in ("", None):
        with pytest.raises(ValueError, match="invocation id"):
            instance.run(invocationId=value)
    with pytest.raises(ValueError, match="collection"):
        instance.run(invocationId="text", requiredFeatures="alwaysOn")
    with pytest.raises(TypeError, match="threading.Event"):
        instance.run(invocationId="event", cancellation=Event().set)
    with pytest.raises(TypeError, match="callable"):
        instance.run(invocationId="observer", onEvent="not-callable")
    with pytest.raises(ValueError, match="strings to strings"):
        instance.run(invocationId="env", environment={"KEY": 1})
    instance.eject()
    with pytest.raises(RuntimeError, match="loaded context"):
        instance.run(invocationId="ejected")


def test_unsupported_and_precancelled_runs_never_open_a_scope(tmp_path):
    instance = ProbeHarness(config(tmp_path))
    instance.features = ()
    instance.load(context(tmp_path, "Context"))
    instance.run(invocationId="unsupported")
    assert instance.status == "unsupported" and instance.roots == []
    assert "alwaysOn" in instance.error
    assert not (tmp_path / "tmp").exists()

    cancelled = ProbeHarness(config(tmp_path))
    cancelled.load(context(tmp_path))
    signal = Event()
    signal.set()
    cancelled.run(invocationId="cancelled", cancellation=signal)
    assert cancelled.status == "cancelled" and cancelled.roots == []
    assert not (tmp_path / "tmp").exists()

    for feature in ("promptMode", "timeout"):
        with pytest.raises(ValueError, match="Unknown harness feature"):
            cancelled.supports(feature)


@pytest.mark.parametrize("external", [False, True])
def test_running_rejects_load_eject_and_second_run_until_cancelled(
    tmp_path, external,
):
    instance = ProbeHarness(config(tmp_path))
    loaded = context(tmp_path, "Context")
    instance.load(loaded)
    ready, signal = Event(), Event()
    errors = []

    def action(harness):
        pythonStep(
            harness, 'import time; print("ready"); time.sleep(30)',
        )

    instance.action = action

    def run():
        try:
            instance.run(
                invocationId="current",
                cancellation=signal if external else None,
                onEvent=lambda *_: ready.set(),
            )
        except BaseException as error:
            errors.append(error)

    thread = Thread(target=run)
    thread.start()
    try:
        assert ready.wait(5)
        with pytest.raises(RuntimeError, match="running"):
            instance.load(context(tmp_path))
        with pytest.raises(RuntimeError, match="running"):
            instance.eject()
        with pytest.raises(RuntimeError, match="already running"):
            instance.run(invocationId="other")
    finally:
        signal.set() if external else instance.cancel()
        thread.join(5)
    assert not thread.is_alive() and errors == []
    assert instance.status == "cancelled"
    assert instance.text == "ready"
    assert not instance.roots[0].exists()
    assert instance._runEnvironment is None and instance._variables == {}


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
    instance = ProbeHarness(config(tmp_path))

    def action(harness):
        raise error

    instance.action = action
    instance.load(context(tmp_path))
    instance.run(invocationId="current")
    assert instance.status == status and instance.error == message
    assert not instance.roots[0].exists() and instance._runEnvironment is None


def test_keyboard_interrupt_cancels_while_system_exit_is_not_swallowed(tmp_path):
    interrupted = ProbeHarness(config(tmp_path))
    interrupted.action = lambda harness: (_ for _ in ()).throw(KeyboardInterrupt())
    interrupted.load(context(tmp_path))
    interrupted.run(invocationId="interrupted")
    assert interrupted.status == "cancelled"
    assert not interrupted.roots[0].exists()

    exited = ProbeHarness(config(tmp_path))
    exited.action = lambda harness: (_ for _ in ()).throw(SystemExit("stop"))
    exited.load(context(tmp_path))
    with pytest.raises(SystemExit, match="stop"):
        exited.run(invocationId="system-exit")
    assert exited.status == "failed" and not exited.roots[0].exists()


def test_artifact_preservation_failure_is_reported_without_host_leak(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    instance = ProbeHarness(config(tmp_path))
    instance.action = lambda harness: setattr(
        harness, "_artifacts", {"secret": outside},
    )
    instance.load(context(tmp_path))
    instance.run(invocationId="current")
    assert instance.status == "failed"
    assert "Artifact preservation" in instance.error
    assert instance.artifacts == {}
    assert not instance.roots[0].exists()
    assert outside.read_text() == "secret"


def test_observer_failure_stops_execution_and_reclaims_the_scope(tmp_path):
    instance = ProbeHarness(config(tmp_path))

    def observer(kind, value):
        raise ValueError("observer failed")

    instance.action = lambda harness: pythonStep(
        harness, 'import time; print("ready"); time.sleep(30)',
    )
    instance.load(context(tmp_path))
    instance.run(invocationId="current", onEvent=observer)
    assert instance.status == "failed"
    assert "observer failed" in instance.error
    assert not instance.roots[0].exists()
