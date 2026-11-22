"""Real local child processes, without models or vendor executables."""

import sys
from threading import Event, Thread

import pytest

from openlibr.agent import AgentConfigBuilder, Harness
from openlibr.agent.exec import ExecutionEnvironment, ProcessRunner


pytestmark = pytest.mark.integration


class ProcessHarness(Harness):
    name = "process-probe"

    def listModels(self):
        return []

    def execute(self):
        pass


def runner(tmp_path, *, mode="host"):
    builder = AgentConfigBuilder()
    builder.harness(ProcessHarness)
    builder.env.workspace(tmp_path)
    builder.env.mode(mode)
    return ProcessRunner(ExecutionEnvironment(builder.build()))


def test_streams_before_exit_and_supports_cancellation(tmp_path):
    cancellation = Event()
    lines = []

    def receive(line):
        lines.append(line)
        cancellation.set()

    execution = runner(tmp_path).run(
        [sys.executable, "-u", "-c", 'import time; print("ready"); time.sleep(30)'],
        input="", cancellation=cancellation.is_set, onLine=receive,
    )
    assert execution.status == "cancelled"
    assert lines == ["ready\n"]
    assert "ready" in execution.stdout


def test_timeout_and_pre_cancel_do_not_count_as_success(tmp_path):
    result = runner(tmp_path).run(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        input="", timeout=0.1,
    )
    assert result.status == "timed_out"
    cancel = Event()
    cancel.set()
    result = runner(tmp_path).run(
        ["nonexistent"], input="", timeout=1,
        cancellation=cancel.is_set,
    )
    assert result.status == "cancelled"


def test_stdio_and_error_exit_are_preserved(tmp_path):
    result = runner(tmp_path).run(
        [sys.executable, "-u", "-c", 'import sys; print(sys.stdin.read()); print("problem", file=sys.stderr); sys.exit(3)'],
        input="input text", timeout=5,
    )
    assert result.status == "exited"
    assert result.returncode == 3
    assert result.stdout.strip() == "input text"
    assert result.stderr.strip() == "problem"


def test_consumer_failure_stops_process(tmp_path):
    def broken(line):
        raise ValueError("consumer failed")

    result = runner(tmp_path).run(
        [sys.executable, "-u", "-c", 'import time; print("ready"); time.sleep(30)'],
        input="", onLine=broken,
    )
    assert result.status == "failed"
    assert result.error == "consumer failed"


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), 0, -1, True])
def test_invalid_bounded_timeout_is_rejected_before_start(tmp_path, timeout):
    marker = tmp_path / "started"
    command = [sys.executable, "-c", f"open({str(marker)!r}, 'w').write('started')"]
    with pytest.raises(ValueError, match="finite and positive"):
        runner(tmp_path).run(command, input="", timeout=timeout)
    assert not marker.exists()


def collect_with_watchdog(tmp_path, code):
    cancellation = Event()
    results = []

    def target():
        results.append(runner(tmp_path).run(
            [sys.executable, "-u", "-c", code],
            input="", cancellation=cancellation.is_set,
        ))

    worker = Thread(target=target)
    worker.start()
    worker.join(10)
    if worker.is_alive():
        cancellation.set()
        worker.join(5)
        pytest.fail("ProcessRunner did not finish after a stream read error")
    return results[0]


def test_stdout_decode_error_fails_and_terminates_without_deadline(tmp_path):
    result = collect_with_watchdog(
        tmp_path,
        'import sys, time; sys.stdout.buffer.write(b"\\xff\\n"); sys.stdout.buffer.flush(); time.sleep(30)',
    )
    assert result.status == "failed" and "stdout read failed" in result.error


def test_stderr_decode_error_is_checked_after_child_exit(tmp_path):
    result = collect_with_watchdog(
        tmp_path,
        'import sys; sys.stderr.buffer.write(b"\\xff\\n"); sys.stderr.buffer.flush()',
    )
    assert result.status == "failed" and "stderr read failed" in result.error


@pytest.mark.unit
@pytest.mark.parametrize("encodingErrors", ["ignore", "surrogateescape", "", None, 1])
def test_invalid_encoding_errors_is_rejected_before_start(tmp_path, encodingErrors):
    marker = tmp_path / "started"
    command = [sys.executable, "-c", f"open({str(marker)!r}, 'w').write('started')"]
    with pytest.raises(ValueError, match="encodingErrors"):
        runner(tmp_path).run(
            command, input="", encodingErrors=encodingErrors,
        )
    assert not marker.exists()


def test_replace_keeps_invalid_utf8_output_visible_and_exits_normally(tmp_path):
    seen = []
    code = (
        'import sys; sys.stdout.buffer.write(b"out-\\xff-ok\\n");'
        ' sys.stderr.buffer.write(b"err-\\xfe-ok\\n");'
        ' sys.stdout.buffer.flush(); sys.stderr.buffer.flush()'
    )
    result = runner(tmp_path).run(
        [sys.executable, "-c", code], input="", encodingErrors="replace",
        onLine=seen.append,
    )
    assert result.status == "exited" and result.returncode == 0
    assert "out-" in result.stdout and "-ok" in result.stdout and "\ufffd" in result.stdout
    assert "err-" in result.stderr and "-ok" in result.stderr and "\ufffd" in result.stderr
    assert any("\ufffd" in line for line in seen)


@pytest.mark.unit
@pytest.mark.parametrize(
    "value,error",
    [("\ud800", ValueError), (b"bytes", TypeError), (None, TypeError)],
)
def test_invalid_stdin_is_rejected_before_start(tmp_path, value, error):
    marker = tmp_path / "started"
    command = [sys.executable, "-c", f"open({str(marker)!r}, 'w').write('started')"]
    with pytest.raises(error, match="input"):
        runner(tmp_path).run(command, input=value)
    assert not marker.exists()
