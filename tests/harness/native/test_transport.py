"""Real worker processes: cancellation, bounded timeout and sandbox isolation."""

import json
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from openlibr.agent import ModelSpec
from openlibr.agent.exec import EnvironmentPolicy, EnvironmentUnavailable
from openlibr.agent.utils import ProviderConfig
from openlibr.agent.harness.native import NativeHarness

from .support import completion, hostPolicy, nativeAgent, toolCall


pytestmark = pytest.mark.integration


class ModelsServer:
    """Serve one GET response while recording request headers and path."""

    def __init__(self, status=200, body=b'{"data": []}', headers=None):
        self.status = status
        self.body = body
        self.headers = headers or {}
        self.requests = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                owner.requests.append({
                    "method": self.command,
                    "path": self.path,
                    "headers": dict(self.headers),
                })
                self.send_response(owner.status)
                for name, value in owner.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(owner.body)))
                self.end_headers()
                self.wfile.write(owner.body)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.httpd.server_port}/v1/models"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def runTransport(payload):
    process = subprocess.run(
        [sys.executable, "-I", str(NativeHarness.transportPath())],
        input=json.dumps(payload).encode("utf-8"),
        capture_output=True,
    )
    assert process.returncode == 0
    return json.loads(process.stdout)


def test_models_operation_gets_with_bearer_authentication():
    server = ModelsServer(body=b'{"data": [{"id": "alpha"}]}')
    with server:
        result = runTransport({
            "operation": "models",
            "url": server.url,
            "apiKey": "sk-listing-secret",
            "requestTimeout": 5,
        })
    assert result == {"ok": True, "body": {"data": [{"id": "alpha"}]}}
    request = server.requests[0]
    assert request["method"] == "GET"
    assert request["path"] == "/v1/models"
    assert request["headers"]["Authorization"] == "Bearer sk-listing-secret"


@pytest.mark.parametrize("effort", [5, "", True, []])
def test_chat_transport_rejects_invalid_reasoning_effort(effort):
    result = runTransport({
        "url": "http://127.0.0.1:1/v1/chat/completions",
        "model": "test/model",
        "messages": [],
        "tools": [],
        "apiKey": None,
        "requestTimeout": 5,
        "reasoning_effort": effort,
    })
    assert result == {
        "ok": False, "error": "Invalid transport reasoning effort",
    }


def test_custom_executable_runs_the_real_transport(tmp_path, modelServer):
    executable = tmp_path / "custom-python"
    executable.symlink_to(sys.executable)

    def respond(body, server):
        return 200, completion("custom interpreter")

    server = modelServer(respond)
    agent = nativeAgent(
        tmp_path, provider=ProviderConfig(server.url + "/v1", provider="native"),
        policy=hostPolicy(tmp_path), executable=str(executable),
    )
    result = agent.run(agent.newContext(), "task")

    assert result.status == "succeeded", result.error
    assert result.text == "custom interpreter"


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b'{"data": [NaN]}',
        b'{"data": [], "data": []}',
        b"\xff\xfe",
    ],
)
def test_models_operation_rejects_non_strict_json(body):
    server = ModelsServer(body=body)
    with server:
        result = runTransport({
            "operation": "models",
            "url": server.url,
            "apiKey": None,
            "requestTimeout": 5,
        })
    assert result == {
        "ok": False, "error": "HTTP response was not valid UTF-8 JSON",
    }


def test_models_error_does_not_leak_body_headers_or_credential():
    server = ModelsServer(
        status=401,
        body=b'{"error": "TOPSECRET-BODY"}',
        headers={"X-Provider-Debug": "TOPSECRET-HEADER"},
    )
    with server:
        result = runTransport({
            "operation": "models",
            "url": server.url,
            "apiKey": "sk-listing-secret",
            "requestTimeout": 5,
        })
    assert result == {
        "ok": False, "error": "HTTP request failed with status 401",
    }
    serialized = json.dumps(result)
    assert "TOPSECRET-BODY" not in serialized
    assert "TOPSECRET-HEADER" not in serialized
    assert "sk-listing-secret" not in serialized
    request = server.requests[0]
    assert request["headers"]["Authorization"] == "Bearer sk-listing-secret"


def transportPIDs():
    root = Path("/proc")
    if not root.is_dir():
        return None
    expected = str(NativeHarness.transportPath()).encode("utf-8")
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
    agent = nativeAgent(
        tmp_path, provider=ProviderConfig(server.url, provider="native"),
        policy=hostPolicy(tmp_path), requestTimeout=60,
    )
    cancellation = Event()
    context = agent.newContext()
    context.setCancellation(cancellation)
    results = []
    before = transportPIDs()
    thread = Thread(
        target=lambda: results.append(agent.run(context, "task")),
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


def test_request_timeout_is_bounded_http_not_an_agent_deadline(
    tmp_path, modelServer,
):
    def respond(body, server):
        server.release.wait(3)
        return 200, completion("too late")

    server = modelServer(respond)
    agent = nativeAgent(
        tmp_path, provider=ProviderConfig(server.url, provider="native"),
        policy=hostPolicy(tmp_path), requestTimeout=0.5,
    )
    started = time.monotonic()
    result = agent.run(agent.newContext(), "task")
    elapsed = time.monotonic() - started
    assert result.status == "failed"
    assert "timed out after 0.5 seconds" in result.error
    assert result.status != "timed_out"
    assert elapsed < 3


def test_sandbox_network_false_never_reaches_the_host_endpoint(
    tmp_path, modelServer, monkeypatch,
):
    def respond(body, server):
        return 200, completion("must not arrive")

    server = modelServer(respond)
    policy = EnvironmentPolicy(
        mode="sandbox",
        network=False,
        temp_root=tmp_path / "tmp",
        artifact_directory=tmp_path / "artifacts",
        workspace_access="read-only",
    )
    monkeypatch.setattr(
        NativeHarness, "_listModels",
        lambda self: [ModelSpec("native", "test/model")],
    )
    try:
        agent = nativeAgent(
            tmp_path, provider=ProviderConfig(server.url, provider="native"),
            policy=policy, requestTimeout=5,
        )
        result = agent.run(agent.newContext(), "must not arrive")
    except EnvironmentUnavailable as error:
        pytest.skip(f"bwrap unavailable: {error}")
    assert result.status == "failed"
    assert "Network request failed" in result.error
    assert server.requests == []


def test_sandbox_success_runs_http_and_tool_when_bwrap_is_available(
    tmp_path, modelServer,
):
    def respond(body, server):
        if any(message.get("role") == "tool" for message in body["messages"]):
            return 200, completion("sandbox done")
        return 200, completion(
            toolCalls=[toolCall(
                "sandbox-1", "run_command",
                {"argv": ["echo", "sandbox-output"]},
            )],
            finish="tool_calls",
        )

    server = modelServer(respond)
    policy = EnvironmentPolicy(
        mode="sandbox",
        network=True,
        temp_root=tmp_path / "tmp",
        artifact_directory=tmp_path / "artifacts",
        workspace_access="read-only",
    )
    try:
        agent = nativeAgent(
            tmp_path, provider=ProviderConfig(server.url, provider="native"), policy=policy,
            allowedTools=["run_command"], requestTimeout=10,
        )
        result = agent.run(agent.newContext(), "run inside the sandbox")
    except EnvironmentUnavailable as error:
        pytest.skip(f"bwrap unavailable: {error}")
    assert result.status == "succeeded", result.error
    assert result.text == "sandbox done"
    toolMessage = next(
        message for message in server.requests[1]["body"]["messages"]
        if message["role"] == "tool"
    )
    assert "sandbox-output" in toolMessage["content"]
