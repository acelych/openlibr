"""Shared lifecycle with real processes and failure paths."""

import sys
from threading import Event, Thread

import pytest

from openlibr.agent.harness import HarnessRuntime
from openlibr.agent.exec import EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable, ExecutionEnvironment, ProcessRunner


pytestmark = pytest.mark.integration


FEATURES = {"alwaysOn", "sessionResume", "cancellation", "streaming", "scopedEnvironment"}


class ActionRuntime(HarnessRuntime):
    def __init__(self, manager, action, features=FEATURES):
        super().__init__(manager, features=features)
        self.action, self.roots = action, []

    def _executeNative(self):
        self.roots.append(self._runEnvironment.root)
        self.action(self)


def manager(tmp_path, **policy):
    return ExecutionEnvironment(
        EnvironmentPolicy(mode=policy.pop("mode", "host"), tempRoot=tmp_path / "tmp", artifactDirectory=tmp_path / "artifacts", **policy),
        EnvironmentRequirements(executable=sys.executable),
    )


def python_step(instance):
    scope = instance._runEnvironment
    process = ProcessRunner().run(
        [sys.executable, "-u", "-c", instance._message], cwd=scope.workDirectory,
        environment=scope.environment(instance._variables), input=instance._alwaysOnText,
        cancellation=instance._cancelled,
        onLine=lambda line: instance._emit("text", line.rstrip("\n")), runEnvironment=scope,
    )
    instance._text, instance._stderr = process.stdout.strip(), process.stderr
    instance._returncode, instance._error = process.returncode, process.error
    instance._status = ("succeeded" if process.returncode == 0 else "failed") if process.status == "exited" else process.status


def test_runtime_returns_no_record_and_exports_only_value_snapshots(tmp_path):
    def action(instance):
        file = instance._runEnvironment.tmp / "result.txt"
        file.write_text("result")
        instance._text = "answer"
        instance._artifacts = {"result": file}
    instance = ActionRuntime(manager(tmp_path), action)
    assert instance.run("current", "Context", "message") is None
    assert instance.succeeded and instance.text == "answer" and instance.invocationId == "current"
    assert not instance.roots[0].exists() and instance._runEnvironment is None
    assert instance.artifacts["result"].read_text() == "result"
    snapshot = instance.artifacts
    snapshot.clear()
    assert "result" in instance.artifacts
    with pytest.raises(AttributeError):
        instance.status = "failed"
    with pytest.raises(RuntimeError, match="single-use"):
        instance.run("second", "", "message")
    assert instance.invocationId == "current" and instance.text == "answer"


@pytest.mark.parametrize("error,status", [(ValueError("native failure"), "failed"), (TimeoutError("native deadline"), "failed"), (KeyboardInterrupt(), "cancelled")])
def test_native_exceptions_use_shared_exit_path(tmp_path, error, status):
    def action(instance):
        raise error
    instance = ActionRuntime(manager(tmp_path), action)
    instance.run("current", "", "message")
    assert instance.status == status and not instance.roots[0].exists()
    assert instance._runEnvironment is None and instance._variables == {}


def test_artifact_validation_failure_does_not_leak_host_path_or_keep_scope(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    def action(instance):
        instance._artifacts = {"secret": outside}
    instance = ActionRuntime(manager(tmp_path), action)
    instance.run("current", "", "message")
    assert instance.status == "failed" and "Artifact preservation" in instance.error
    assert instance.artifacts == {} and not instance.roots[0].exists()
    assert outside.read_text() == "secret"


def test_system_exit_is_not_swallowed_but_state_and_resources_are_finalized(tmp_path):
    def action(instance):
        raise SystemExit("stop")
    instance = ActionRuntime(manager(tmp_path), action)
    with pytest.raises(SystemExit, match="stop"):
        instance.run("current", "", "message")
    assert instance.status == "failed" and not instance.roots[0].exists()
    assert instance._runEnvironment is None


def test_unsupported_and_precancelled_calls_never_open_scope(tmp_path):
    instance = ActionRuntime(manager(tmp_path), lambda _: pytest.fail("Must not run"), features=set())
    instance.run("current", "Context", "message")
    assert instance.status == "unsupported" and instance.roots == []
    assert not (tmp_path / "tmp").exists()
    cancelled = ActionRuntime(manager(tmp_path), lambda _: pytest.fail("Must not run"))
    cancelled.cancel()
    cancelled.run("cancelled", "", "message")
    assert cancelled.status == "cancelled" and cancelled.roots == []
    with pytest.raises(ValueError, match="Unknown"):
        cancelled.supports("promptMode")
    with pytest.raises(ValueError, match="Unknown"):
        cancelled.supports("timeout")


@pytest.mark.parametrize("external", [False, True])
def test_cancellation_and_concurrent_run_cannot_corrupt_the_active_call(tmp_path, external):
    instance = ActionRuntime(manager(tmp_path), python_step)
    ready, signal = Event(), Event()
    errors = []
    def run():
        try:
            instance.run("current", "", 'import time; print("ready"); time.sleep(30)',
                         cancellation=signal if external else None, onEvent=lambda *_: ready.set())
        except BaseException as error:
            errors.append(error)
    thread = Thread(target=run)
    thread.start()
    try:
        assert ready.wait(5)
        with pytest.raises(RuntimeError, match="concurrently"):
            instance.run("other", "", "another message")
    finally:
        signal.set() if external else instance.cancel()
        thread.join(5)
    assert not thread.is_alive() and errors == []
    assert instance.status == "cancelled" and instance.invocationId == "current"
    assert instance.text == "ready" and not instance.roots[0].exists()


def test_observer_exception_stops_child_and_reclaims_scope(tmp_path):
    def observer(kind, text):
        raise ValueError("observer failed")
    instance = ActionRuntime(manager(tmp_path), python_step)
    instance.run("current", "", 'import time; print("ready"); time.sleep(30)', onEvent=observer)
    assert instance.status == "failed" and instance.error == "observer failed"
    assert not instance.roots[0].exists()


def test_ephemeral_sessions_cannot_resume(tmp_path):
    instance = ActionRuntime(manager(tmp_path, persistSessions=False), lambda _: pytest.fail("Must not run"))
    instance.run("current", "", "message", sessionID="old-session")
    assert instance.status == "unsupported" and instance.roots == []


def test_isolated_network_rejects_loopback_before_starting_child(tmp_path):
    try:
        scope_manager = manager(tmp_path, mode="sandbox", network=False)
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))
    instance = ActionRuntime(scope_manager, lambda _: pytest.fail("Must not run"))
    instance.run("current", "", "message", requiredFeatures={"loopback"})
    assert instance.status == "unsupported" and instance.roots == []
