"""Helpers shared by native harness tests; no production import path changes."""

import json
from pathlib import Path
from threading import Event, Lock, Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from openlibr.agent import Agent
from openlibr.agent import AgentConfig, AgentConfigBuilder, HarnessConfig
from openlibr.agent.exec import EnvironmentPolicy
from openlibr.agent.harness.native import NativeHarness
from openlibr.agent.harness.native.tools import NativeTools
from openlibr.agent.utils import ModelEntry, ModelSpec, ProviderConfig, ProviderEntry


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


def nativeProvider(url, api_key="test-key", model="test/model"):
    return ProviderConfig({
        "native": ProviderEntry(url, api_key, (ModelEntry(model),)),
    })


def nativeBuilder(
    tmp_path, *, policy=None, workspace=None, environment=None,
    provider=None, defaults=True,
):
    work = Path(workspace or tmp_path / "work")
    work.mkdir(parents=True, exist_ok=True)
    if provider is None:
        provider = (
            ProviderConfig({
                "native": ProviderEntry(
                    "http://127.0.0.1:1/v1", "test-key",
                    (ModelEntry("test/model"),),
                ),
            })
            if defaults else ProviderConfig()
        )
    builder = AgentConfigBuilder(
        AgentConfig(HarnessConfig(NativeHarness), provider),
    )
    builder.paths.workspace(work)
    builder.paths.adapter(tmp_path / "adapter")
    builder.exec.policy(policy or hostPolicy(tmp_path))
    builder.harness(NativeHarness)
    if environment:
        builder.environment.update(environment)
    return builder


def nativeConfig(
    tmp_path, *, model="test/model", policy=None, workspace=None,
    environment=None, provider=None, defaults=True,
):
    builder = nativeBuilder(
        tmp_path,
        policy=policy,
        workspace=workspace,
        environment=environment,
        provider=provider,
        defaults=defaults,
    )
    if model is not None:
        builder.model(
            model if isinstance(model, ModelSpec)
            else ModelSpec("native", model)
        )
    return builder.build()


def applyNativeOptions(
    harness, *, allowedTools=None, requestTimeout=None,
):
    if allowedTools is not None:
        tools = tuple(allowedTools)
        harness._allowed_tools = tools
        harness._tool_definitions = NativeTools.definitions(tools)
    if requestTimeout is not None:
        harness._request_timeout = float(requestTimeout)
    return harness


def nativeHarness(
    tmp_path, *, allowedTools=None, requestTimeout=None, **options,
):
    builder = nativeBuilder(
        tmp_path,
        policy=options.pop("policy", None),
        workspace=options.pop("workspace", None),
        environment=options.pop("environment", None),
        provider=options.pop("provider", None),
        defaults=options.pop("defaults", True),
    )
    model = options.pop("model", "test/model")
    if model is not None:
        builder.model(
            model if isinstance(model, ModelSpec)
            else ModelSpec("native", model)
        )
    if options:
        raise TypeError(f"Unexpected native options: {sorted(options)}")
    harness = NativeHarness(builder.build(), builder.runtime())
    return applyNativeOptions(
        harness,
        allowedTools=allowedTools,
        requestTimeout=requestTimeout,
    )


def nativeAgent(
    tmp_path, *, model="test/model", policy=None, workspace=None,
    environment=None, provider=None, defaults=True,
    allowedTools=None, requestTimeout=None,
):
    builder = nativeBuilder(
        tmp_path,
        policy=policy,
        workspace=workspace,
        environment=environment,
        provider=provider,
        defaults=defaults,
    )
    if model is not None:
        builder.model(
            model if isinstance(model, ModelSpec)
            else ModelSpec("native", model)
        )
    agent = Agent(builder)
    applyNativeOptions(
        agent._harness,
        allowedTools=allowedTools,
        requestTimeout=requestTimeout,
    )
    return agent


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
