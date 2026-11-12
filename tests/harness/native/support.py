"""Helpers shared by native harness tests; no production import path changes."""

import json
from pathlib import Path
from threading import Event, Lock, Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from openlibr.agent import Agent
from openlibr.agent.exec import EnvironmentPolicy
from openlibr.agent.harness.native import NativeHarness
from openlibr.agent.utils import (
    AgentConfigBuilder,
    GatewayConfig,
    HarnessConfig,
    ModelConfig,
)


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
    executable=None, config_file=None, defaults=True, **options,
):
    work = Path(workspace or tmp_path / "work")
    work.mkdir(parents=True, exist_ok=True)
    values = (
        {"baseUrl": "http://127.0.0.1:1/v1", "requestTimeout": 5.0}
        if defaults else {}
    )
    values.update(options)
    baseUrl = values.pop("baseUrl", None)
    apiKeyEnv = values.pop("apiKeyEnv", None)
    gateway = (
        GatewayConfig(baseUrl, apiKeyEnv) if baseUrl is not None else None
    )
    group = HarnessConfig(
        "native", values, executable=executable, gateway=gateway,
        config_file=config_file,
    )
    builder = (
        AgentConfigBuilder()
        .paths.workspace(work)
        .paths.adapter(tmp_path / "adapter")
        .exec.policy(policy or hostPolicy(tmp_path))
        .harness(group)
    )
    if environment:
        builder = builder.environment.update(environment)
    return builder


def nativeConfig(
    tmp_path, *, model="test/model", policy=None, workspace=None,
    environment=None, executable=None, config_file=None, defaults=True,
    **options,
):
    config = nativeBuilder(
        tmp_path,
        policy=policy,
        workspace=workspace,
        environment=environment,
        executable=executable,
        config_file=config_file,
        defaults=defaults,
        **options,
    ).build()
    if model is not None:
        config.useModel(ModelConfig("native", model))
    return config


def nativeAgent(
    tmp_path, *, model="test/model", policy=None, workspace=None,
    environment=None, executable=None, config_file=None, defaults=True,
    **options,
):
    agent = Agent(nativeBuilder(
        tmp_path,
        policy=policy,
        workspace=workspace,
        environment=environment,
        executable=executable,
        config_file=config_file,
        defaults=defaults,
        **options,
    ))
    if model is not None:
        agent.useModel(ModelConfig("native", model))
    return agent


def nativeHarness(tmp_path, **options):
    config = nativeConfig(tmp_path, **options)
    return NativeHarness(config), config


def invoke(harness, context, message, *, invocationId="invocation", **options):
    harness.load(context)
    context.appendUser(message)
    harness.run(invocationId=invocationId, **options)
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
