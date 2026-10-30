"""Real local child processes, without models or vendor executables."""

import os
import sys
from threading import Event

import pytest

from openlibr.harness.exec.process import ProcessRunner


pytestmark = pytest.mark.integration


def test_streams_before_exit_and_supports_cancellation(tmp_path):
    cancellation = Event()
    lines = []

    def receive(line):
        lines.append(line)
        cancellation.set()

    execution = ProcessRunner().run(
        [sys.executable, "-u", "-c", 'import time; print("ready"); time.sleep(30)'],
        cwd=tmp_path, environment=os.environ, input="", timeout=5,
        cancellation=cancellation.is_set, onLine=receive,
    )
    assert execution.status == "cancelled"
    assert lines == ["ready\n"]
    assert "ready" in execution.stdout


def test_timeout_and_pre_cancel_do_not_count_as_success(tmp_path):
    result = ProcessRunner().run(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        cwd=tmp_path, environment=os.environ, input="", timeout=0.1,
    )
    assert result.status == "timed_out"
    cancel = Event()
    cancel.set()
    result = ProcessRunner().run(
        ["nonexistent"], cwd=tmp_path, environment=os.environ,
        input="", timeout=1, cancellation=cancel.is_set,
    )
    assert result.status == "cancelled"


def test_stdio_and_error_exit_are_preserved(tmp_path):
    result = ProcessRunner().run(
        [sys.executable, "-u", "-c", 'import sys; print(sys.stdin.read()); print("problem", file=sys.stderr); sys.exit(3)'],
        cwd=tmp_path, environment=os.environ, input="input text", timeout=5,
    )
    assert result.status == "exited"
    assert result.returncode == 3
    assert result.stdout.strip() == "input text"
    assert result.stderr.strip() == "problem"


def test_consumer_failure_stops_process(tmp_path):
    def broken(line):
        raise ValueError("consumer failed")

    result = ProcessRunner().run(
        [sys.executable, "-u", "-c", 'import time; print("ready"); time.sleep(30)'],
        cwd=tmp_path, environment=os.environ, input="", timeout=5, onLine=broken,
    )
    assert result.status == "failed"
    assert result.error == "consumer failed"
