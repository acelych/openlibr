"""Shared Harness lifecycle with real host processes and failure paths."""

import sys
from pathlib import Path
from threading import Event, Thread

import pytest

from openlibr.agent import (
    AgentConfigBuilder, AgentContext, Harness, ModelSpec,
)


pytestmark = pytest.mark.integration


FEATURES = {
    "alwaysOn", "sessionResume", "nativeTools", "cancellation",
    "streaming", "scopedEnvironment",
}


class ProbeHarness(Harness):
    name = "probe"

    features = tuple(FEATURES)

    def __init__(self, config):
        super().__init__(config)
        self.action = lambda instance: None

    def listModels(self):
        return []

    def execute(self):
        self.action(self)


def config(tmp_path, harness=ProbeHarness):
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    builder = AgentConfigBuilder()
    builder.harness(harness)
    builder.env.workspace(work)
    builder.env.mode("host")
    return builder.build()


def probe(tmp_path):
    return ProbeHarness(config(tmp_path))


def test_product_command_declarations():
    from openlibr.agent.harness.entry.opencode import OpenCodeHarness
    from openlibr.agent.harness.native.runtime import NativeHarness

    assert ProbeHarness.commandOptions() is None
    assert ProbeHarness.runtimePaths({}) == ()
    assert OpenCodeHarness.commandOptions() == {}
    options = NativeHarness.commandOptions()
    assert options == {"allowedTools": ["run_command"]}
    NativeHarness._validateOptions(options)
    options["allowedTools"].clear()
    assert NativeHarness.commandOptions() == {"allowedTools": ["run_command"]}
    paths = NativeHarness.runtimePaths({})
    assert (NativeHarness.transportPath(), False) in paths
    assert (Path(sys.executable), False) in paths


def test_static_validation_accepts_a_candidate_without_runtime_config():
    from types import SimpleNamespace

    candidate = SimpleNamespace(
        harness=SimpleNamespace(impl=ProbeHarness, options={}),
        provider_config=SimpleNamespace(providers={}),
    )
    Harness.validate(candidate)


def context(tmp_path, *alwaysOn):
    value = AgentContext("probe-context")
    for item in alwaysOn:
        value.setAlwaysOnText(item)
    return value


def pythonStep(instance, code: str):
    process = instance.runner.run(
        [sys.executable, "-u", "-c", code],
        input="",
        cancellation=instance.cancellationRequested,
        onLine=lambda line: instance.emit("text", line.rstrip("\n")),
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
    markers = []

    def action(harness):
        result = harness._contextPath("result.txt")
        result.write_text("result")
        markers.append(result)
        harness.complete("answer", artifacts={"result": result})
        harness.emit("text", "answer")

    instance.action = action
    assert instance._runInContext(
        loaded,
        onEvent=lambda kind, value: events.append((kind, value)),
    ) is None
    assert instance.succeeded and instance.text == "answer"
    assert instance.artifacts == {"result": markers[0]}
    assert not markers[0].exists()
    assert events == [("text", "answer")]
    assert instance.runInputs == {}

    snapshot = instance.artifacts
    snapshot.clear()
    assert "result" in instance.artifacts

    instance.action = lambda harness: harness.complete("second")
    instance._runInContext(loaded)
    assert instance.status == "succeeded" and instance.text == "second"
    with pytest.raises(RuntimeError, match="only available during execution"):
        _ = instance.context


def test_failed_scope_cleanup_is_retried_on_close(tmp_path, monkeypatch):
    instance = probe(tmp_path)
    execution = instance._execution
    instance.action = lambda harness: harness.complete("done")
    from tempfile import TemporaryDirectory

    cleanup = TemporaryDirectory.cleanup
    attempts = []

    def flaky(directory):
        attempts.append(directory.name)
        if len(attempts) == 1:
            raise OSError("cleanup failed")
        cleanup(directory)

    monkeypatch.setattr(TemporaryDirectory, "cleanup", flaky)
    instance._runInContext(context(tmp_path))
    assert instance.status == "failed"
    assert execution._root is not None
    assert execution._root.name == attempts[0]
    instance.close()
    assert len(attempts) == 2
    assert execution._root is None


def test_construction_and_configuration_are_validated(tmp_path):
    with pytest.raises(TypeError, match="AgentConfig"):
        ProbeHarness(object())
    single = ProbeHarness(config(tmp_path))
    assert single.cfg.harness.impl is ProbeHarness
    assert single.cfg.env.workspace == (tmp_path / "work")


def test_processes_use_the_configured_workspace(tmp_path):
    instance = probe(tmp_path)
    process = instance.runner.run(
        [sys.executable, "-c", "import os; print(os.getcwd())"],
        input="", timeout=10,
    )
    assert process.status == "exited" and process.returncode == 0
    assert process.stdout.strip() == str(tmp_path / "work")
    instance.close()


def test_run_inputs_override_the_configuration_for_that_run_only(tmp_path):
    instance = probe(tmp_path)

    def action(harness):
        process = harness.runner.run(
            [sys.executable, "-c", "import os; print(os.getenv('RUN_ONLY'))"],
            input="", timeout=10,
        )
        harness.complete(process.stdout.strip())

    instance.action = action
    instance._runInContext(
        context(tmp_path), environment={"RUN_ONLY": "value"},
    )
    assert instance.succeeded and instance.text == "value"
    assert instance.runInputs == {}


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


def test_unsupported_and_precancelled_runs_never_execute(tmp_path):
    instance = probe(tmp_path)
    instance.features = ()
    instance.action = lambda harness: pytest.fail("unsupported run executed")
    instance._runInContext(context(tmp_path, "Context"))
    assert instance.status == "unsupported"
    assert "alwaysOn" in instance.error

    cancelled = probe(tmp_path)
    cancelled.action = lambda harness: pytest.fail("cancelled run executed")
    signal = Event()
    signal.set()
    cancelledContext = context(tmp_path)
    cancelled._runInContext(
        cancelledContext, cancellation=signal,
    )
    assert cancelled.status == "cancelled"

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
    assert instance.runInputs == {}


class GatedDiscoveryHarness(ProbeHarness):
    name = "gated-discovery"

    def __init__(self, config):
        super().__init__(config)
        self.discoveryStarted = Event()
        self.discoveryRelease = Event()

    def listModels(self):
        self.discoveryStarted.set()
        self.discoveryRelease.wait(5)
        return [ModelSpec("probe", "model")]


class LayeredDiscoveryHarness(ProbeHarness):
    name = "layered-discovery"

    def listModels(self):
        return [*super().listModels(), ModelSpec("probe", "second")]


class FailingDiscoveryHarness(ProbeHarness):
    name = "failing-discovery"

    def listModels(self):
        raise RuntimeError("discovery failed")


class RecordingDiscoveryHarness(ProbeHarness):
    name = "recording-discovery"

    def __init__(self, config):
        super().__init__(config)
        self.discovered = False

    def listModels(self):
        self.discovered = True
        return []


def test_model_discovery_waits_for_an_active_run(tmp_path):
    instance = GatedDiscoveryHarness(config(tmp_path, GatedDiscoveryHarness))
    runStarted, runRelease = Event(), Event()
    runErrors = []

    def action(harness):
        runStarted.set()
        runRelease.wait(5)
        harness.complete("done")

    instance.action = action

    def run():
        try:
            instance._runInContext(context(tmp_path))
        except BaseException as error:
            runErrors.append(error)

    discovery = None
    thread = Thread(target=run)
    thread.start()
    try:
        assert runStarted.wait(5)
        discovery = Thread(target=instance.listModels)
        discovery.start()
        assert not instance.discoveryStarted.wait(0.2)
        runRelease.set()
        thread.join(5)
        assert instance.discoveryStarted.wait(5)
    finally:
        runRelease.set()
        instance.discoveryRelease.set()
        thread.join(5)
        if discovery is not None:
            discovery.join(5)
    assert runErrors == []
    assert instance.status == "succeeded"
    assert discovery is not None and not discovery.is_alive()
    assert instance.discoveryStarted.is_set()


def test_run_is_rejected_while_model_discovery_is_active(tmp_path):
    instance = GatedDiscoveryHarness(config(tmp_path, GatedDiscoveryHarness))
    discoveryErrors = []

    def discover():
        try:
            instance.listModels()
        except BaseException as error:
            discoveryErrors.append(error)

    thread = Thread(target=discover)
    thread.start()
    try:
        assert instance.discoveryStarted.wait(5)
        with pytest.raises(RuntimeError, match="already running"):
            instance._runInContext(context(tmp_path))
    finally:
        instance.discoveryRelease.set()
        thread.join(5)
    assert discoveryErrors == [] and not thread.is_alive()
    assert instance.status == "created"
    assert instance._run_lock.acquire(blocking=False)
    instance._run_lock.release()


def test_subclass_super_list_models_reenters_the_shared_guard(tmp_path):
    instance = LayeredDiscoveryHarness(config(tmp_path, LayeredDiscoveryHarness))
    assert instance.listModels() == [ModelSpec("probe", "second")]
    assert instance.listModels() == [ModelSpec("probe", "second")]
    assert instance._run_lock.acquire(blocking=False)
    instance._run_lock.release()


def test_failed_discovery_releases_the_shared_guard(tmp_path):
    instance = FailingDiscoveryHarness(config(tmp_path, FailingDiscoveryHarness))
    with pytest.raises(RuntimeError, match="discovery failed"):
        instance.listModels()
    assert instance._run_lock.acquire(blocking=False)
    instance._run_lock.release()
    instance.action = lambda harness: harness.complete("after")
    instance._runInContext(context(tmp_path))
    assert instance.succeeded and instance.text == "after"


def test_execute_cannot_start_discovery_during_its_own_run(tmp_path):
    instance = RecordingDiscoveryHarness(
        config(tmp_path, RecordingDiscoveryHarness)
    )

    def action(harness):
        with pytest.raises(RuntimeError, match="already executing"):
            harness.listModels()
        harness.complete("blocked")

    instance.action = action
    instance._runInContext(context(tmp_path))
    assert instance.succeeded and instance.text == "blocked"
    assert instance.discovered is False


def test_close_rejects_active_operations_and_discovery_fails_closed(tmp_path):
    discovery = GatedDiscoveryHarness(config(tmp_path, GatedDiscoveryHarness))
    thread = Thread(target=lambda: discovery.listModels())
    thread.start()
    try:
        assert discovery.discoveryStarted.wait(5)
        with pytest.raises(RuntimeError, match="running"):
            discovery.close()
    finally:
        discovery.discoveryRelease.set()
        thread.join(5)
    discovery.close()
    with pytest.raises(RuntimeError, match="closed"):
        discovery.listModels()

    running = probe(tmp_path)
    started, release = Event(), Event()

    def action(harness):
        started.set()
        release.wait(5)
        harness.complete("done")

    running.action = action
    thread = Thread(target=lambda: running._runInContext(context(tmp_path)))
    thread.start()
    try:
        assert started.wait(5)
        with pytest.raises(RuntimeError, match="running"):
            running.close()
    finally:
        release.set()
        thread.join(5)
    running.close()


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


def test_keyboard_interrupt_cancels_while_system_exit_is_not_swallowed(tmp_path):
    interrupted = probe(tmp_path)
    interrupted.action = lambda harness: (_ for _ in ()).throw(KeyboardInterrupt())
    interrupted._runInContext(context(tmp_path))
    assert interrupted.status == "cancelled"
    assert interrupted.errorKind == "cancelled"

    exited = probe(tmp_path)
    exited.action = lambda harness: (_ for _ in ()).throw(SystemExit("stop"))
    with pytest.raises(SystemExit, match="stop"):
        exited._runInContext(context(tmp_path))
    assert exited.status == "failed"


def test_reported_artifacts_are_recorded_without_copying(tmp_path):
    missing = tmp_path / "not-created.txt"
    instance = probe(tmp_path)
    instance.action = lambda harness: harness.complete(
        "done", artifacts={"report": missing},
    )
    instance._runInContext(context(tmp_path))
    assert instance.succeeded
    assert instance.artifacts == {"report": missing}
    assert not missing.exists()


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


def test_terminal_methods_require_a_running_state(tmp_path):
    instance = probe(tmp_path)
    for call in (
        lambda: instance.complete("text"),
        lambda: instance.fail("failure"),
        lambda: instance.cancel(),
    ):
        with pytest.raises(RuntimeError, match="only valid during a run"):
            call()


def test_close_only_releases_execution_not_the_caller_owned_config(tmp_path):
    builder = AgentConfigBuilder()
    builder.harness(ProbeHarness)
    cfg = builder.build()
    owned = cfg.env.workspace
    assert owned.is_dir()
    instance = ProbeHarness(cfg)
    instance.close()
    assert owned.is_dir()
    cfg._releaseResources()
    assert not owned.exists()
