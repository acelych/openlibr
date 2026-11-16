"""Helpers shared by native harness tests; no production import path changes."""

import json
from pathlib import Path
from threading import Event, Lock, Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from openlibr.agent import Agent
from openlibr.agent import AgentConfigBuilder
from openlibr.agent.exec import EnvironmentPolicy
from openlibr.agent.harness.native import NativeHarness
from openlibr.agent.utils import ModelSpec, ProviderConfig


def hostPolicy(
    tmp_path, *, persist_sessions=True, network=True, workspace_access="read-write",
    read_only_paths=(),
):
    return EnvironmentPolicy(
        mode="host",
        temp_root=tmp_path / "tmp",
        artifact_directory=tmp_path / "artifacts",
        persist_sessions=persist_sessions,
        network=network,
        workspace_access=workspace_access,
        read_only_paths=tuple(read_only_paths),
    )


def nativeBuilder(
    tmp_path, *, policy=None, workspace=None, environment=None,
    executable=None, config_file=None, defaults=True, provider=None,
    **options,
):
    work = Path(workspace or tmp_path / "work")
    work.mkdir(parents=True, exist_ok=True)
    values = {"requestTimeout": 5.0} if defaults else {}
    values.update(options)
    if provider is None and defaults:
        provider = ProviderConfig("http://127.0.0.1:1/v1", provider="native")
    builder = (
        AgentConfigBuilder()
        .paths.workspace(work)
        .paths.adapter(tmp_path / "adapter")
        .exec.policy(policy or hostPolicy(tmp_path))
        .harness(NativeHarness)
    )
    builder.harness.options.update(values)
    builder.harness.executable(executable)
    builder.harness.provider(provider)
    builder.harness.config_file(config_file)
    if environment:
        builder = builder.environment.update(environment)
    return builder


def nativeConfig(
    tmp_path, *, model="test/model", policy=None, workspace=None,
    environment=None, executable=None, config_file=None, defaults=True,
    provider=None, **options,
):
    builder = nativeBuilder(
        tmp_path,
        policy=policy,
        workspace=workspace,
        environment=environment,
        executable=executable,
        config_file=config_file,
        defaults=defaults,
        provider=provider,
        **options,
    )
    if model is not None:
        builder.model(
            model if isinstance(model, ModelSpec)
            else ModelSpec("native", model)
        )
    return builder.build()


def nativeAgent(
    tmp_path, *, model="test/model", policy=None, workspace=None,
    environment=None, executable=None, config_file=None, defaults=True,
    provider=None, **options,
):
    builder = nativeBuilder(
        tmp_path,
        policy=policy,
        workspace=workspace,
        environment=environment,
        executable=executable,
        config_file=config_file,
        defaults=defaults,
        provider=provider,
        **options,
    )
    if model is not None:
        builder.model(
            model if isinstance(model, ModelSpec)
            else ModelSpec("native", model)
        )
    return Agent(builder)


def nativeHarness(tmp_path, **options):
    config = nativeConfig(tmp_path, **options)
    return NativeHarness(config), config


def invoke(harness, context, message, **options):
    context.appendUser(message)
    harness._runInContext(context, **options)
    return harness


class ModelServer:
    def __init__(self, respond, host="127.0.0.1"):
        self.respond = respond
        self.requests = []
        self.received = Event()
        self.release = Event()
        self._lock = Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if not self.path.rstrip("/").endswith("/models"):
                    self.send_response(404)
                    self.end_headers()
                    return
                payload = json.dumps({
                    "data": [{"id": "test/model"}],
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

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
