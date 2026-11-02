"""Helpers shared by native harness tests; no production import path changes."""

import json
from pathlib import Path
import sys
from threading import Event, Lock, Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from openlibr.agent.exec import (
    EnvironmentPolicy,
    EnvironmentRequirements,
    ExecutionEnvironment,
    ProcessExecution,
)
from openlibr.agent.harness.native import NativeConfig, NativeRuntime


def hostPolicy(
    tmp_path, *, persistSessions=True, network=True, workspaceAccess="read-write",
    readOnlyPaths=(),
):
    return EnvironmentPolicy(
        mode="host",
        tempRoot=tmp_path / "tmp",
        artifactDirectory=tmp_path / "artifacts",
        persistSessions=persistSessions,
        network=network,
        workspaceAccess=workspaceAccess,
        readOnlyPaths=tuple(readOnlyPaths),
    )


def hostEnvironment(
    tmp_path, *, persistSessions=True, network=True, workspaceAccess="read-write",
    readOnlyPaths=(),
):
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    return ExecutionEnvironment(
        hostPolicy(
            tmp_path, persistSessions=persistSessions, network=network,
            workspaceAccess=workspaceAccess, readOnlyPaths=readOnlyPaths,
        ),
        EnvironmentRequirements(workDirectory=work, executable=sys.executable),
    )


def nativeConfig(tmp_path, **overrides):
    work = overrides.pop("workDirectory", tmp_path / "work")
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    values = {
        "model": "test/model",
        "baseUrl": "http://127.0.0.1:1/v1",
        "requestTimeout": 5.0,
        "allowedTools": (),
        "workDirectory": work,
    }
    values.update(overrides)
    return NativeConfig(**values)


class ScriptRunner:
    """Scripted ProcessRunner double: no subprocess is started."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def run(self, command, **options):
        self.calls.append((list(command), options))
        if not self.responses:
            raise AssertionError("Unexpected extra process request")
        response = self.responses.pop(0)
        if callable(response):
            return response(command, options)
        return response

    @property
    def httpCalls(self):
        return [
            call for call in self.calls
            if any("transport.py" in str(part) for part in call[0])
        ]

    @property
    def commandCalls(self):
        return [
            call for call in self.calls
            if not any("transport.py" in str(part) for part in call[0])
        ]


def workerResponse(body):
    return ProcessExecution("exited", 0, json.dumps({"ok": True, "body": body}))


def workerFailure(message):
    return ProcessExecution(
        "exited", 0, json.dumps({"ok": False, "error": message})
    )


def toolCompleted(returncode=0, stdout="", stderr=""):
    return ProcessExecution("exited", returncode, stdout, stderr)


class ModelServer:
    def __init__(self, respond, host="127.0.0.1"):
        self.respond = respond
        self.requests = []
        self.received = Event()
        self.release = Event()
        self._lock = Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                size = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(size)
                body = json.loads(raw.decode("utf-8"))
                with server._lock:
                    server.requests.append({
                        "path": self.path,
                        "headers": dict(self.headers),
                        "body": body,
                    })
                server.received.set()
                status, payload = server.respond(body, server)
                content = (
                    payload if isinstance(payload, bytes)
                    else json.dumps(payload).encode("utf-8")
                )
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer((host, 0), Handler)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def completion(content=None, toolCalls=(), finish="stop"):
    message = {"role": "assistant", "content": content}
    if toolCalls:
        message["tool_calls"] = list(toolCalls)
    return {"choices": [{"finish_reason": finish, "message": message}]}


def toolCall(identifier, name, arguments):
    return {
        "id": identifier,
        "type": "function",
        "function": {
            "name": name,
            "arguments": arguments if isinstance(arguments, str) else json.dumps(arguments),
        },
    }


def runtimeFor(tmp_path, config, sessions, runner):
    return NativeRuntime(config, hostEnvironment(tmp_path), sessions, runner=runner)
