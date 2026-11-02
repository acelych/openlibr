"""Real worker processes: cancellation, bounded timeout and sandbox isolation."""

from pathlib import Path
from threading import Event, Thread
import time

import pytest

from openlibr.agent import Agent
from openlibr.agent.exec import EnvironmentPolicy, EnvironmentUnavailable
from openlibr.agent.harness.native.runtime import TRANSPORT_PATH

from .support import completion, hostPolicy


pytestmark = pytest.mark.integration


def transportPIDs():
    root = Path("/proc")
    if not root.is_dir():
        return None
    expected = str(TRANSPORT_PATH).encode("utf-8")
    pids = set()
    for entry in root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            arguments = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if expected in arguments:
            pids.add(int(entry.name))
    return pids


def waitForNoTransport(before, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = transportPIDs()
        if current is None or not (current - before):
            return True
        time.sleep(0.05)
    return False


def test_cancellation_kills_a_blocked_http_worker_process(tmp_path, modelServer):
    if transportPIDs() is None:
        pytest.skip("This test inspects /proc to verify process reclamation")

    def respond(body, server):
        server.release.wait(30)
        return 200, completion("late")

    server = modelServer(respond)
    agent = Agent(
        harness="native",
        workspace=tmp_path,
        model="test/model",
        harnessOptions={"baseUrl": server.url, "requestTimeout": 60},
        environmentPolicy=hostPolicy(tmp_path),
    )
    cancellation = Event()
    results = []
    before = transportPIDs()
    thread = Thread(
        target=lambda: results.append(agent.run("task", cancellation=cancellation)),
    )
    thread.start()
    try:
        assert server.received.wait(5)
        assert transportPIDs() - before
        cancellation.set()
        thread.join(5)
    finally:
        cancellation.set()
        thread.join(5)
    assert not thread.is_alive()
    assert results[0].status == "cancelled"
    assert waitForNoTransport(before)


def test_request_timeout_is_bounded_http_not_an_agent_deadline(tmp_path, modelServer):
    def respond(body, server):
        server.release.wait(3)
        return 200, completion("too late")

    server = modelServer(respond)
    agent = Agent(
        harness="native",
        workspace=tmp_path,
        model="test/model",
        harnessOptions={"baseUrl": server.url, "requestTimeout": 0.5},
        environmentPolicy=hostPolicy(tmp_path),
    )
    started = time.monotonic()
    result = agent.run("task")
    elapsed = time.monotonic() - started
    assert result.status == "failed"
    assert "timed out after 0.5 seconds" in result.error
    assert result.status != "timed_out"
    assert elapsed < 3


def test_sandbox_network_false_never_reaches_the_host_endpoint(tmp_path, modelServer):
    def respond(body, server):
        return 200, completion("must not arrive")

    server = modelServer(respond)
    policy = EnvironmentPolicy(
        mode="sandbox",
        network=False,
        tempRoot=tmp_path / "tmp",
        artifactDirectory=tmp_path / "artifacts",
        workspaceAccess="read-only",
    )
    agent = Agent(
        harness="native",
        workspace=tmp_path,
        model="test/model",
        harnessOptions={"baseUrl": server.url, "requestTimeout": 5},
        environmentPolicy=policy,
    )
    try:
        result = agent.run("task")
    except EnvironmentUnavailable as error:
        pytest.skip(f"bwrap unavailable: {error}")
    assert result.status == "failed"
    assert server.requests == []


def test_sandbox_success_runs_http_and_tool_when_bwrap_is_available(tmp_path, modelServer):
    def respond(body, server):
        if any(message.get("role") == "tool" for message in body["messages"]):
            return 200, completion("sandbox done")
        return 200, completion(
            toolCalls=[{
                "id": "sandbox-1",
                "type": "function",
                "function": {
                    "name": "run_command",
                    "arguments": '{"argv": ["echo", "sandbox-output"]}',
                },
            }],
            finish="tool_calls",
        )

    server = modelServer(respond)
    policy = EnvironmentPolicy(
        mode="sandbox",
        network=True,
        tempRoot=tmp_path / "tmp",
        artifactDirectory=tmp_path / "artifacts",
        workspaceAccess="read-only",
    )
    agent = Agent(
        harness="native",
        workspace=tmp_path,
        model="test/model",
        harnessOptions={
            "baseUrl": server.url,
            "allowedTools": ["run_command"],
            "requestTimeout": 10,
        },
        environmentPolicy=policy,
    )
    try:
        result = agent.run("run inside the sandbox")
    except EnvironmentUnavailable as error:
        pytest.skip(f"bwrap unavailable: {error}")
    assert result.status == "succeeded", result.error
    assert result.text == "sandbox done"
    toolMessage = next(
        message for message in server.requests[1]["body"]["messages"]
        if message["role"] == "tool"
    )
    assert "sandbox-output" in toolMessage["content"]
