"""Helpers shared by native harness tests; no production import path changes."""

import json
from pathlib import Path
from threading import Event, Lock, Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

from openlibr.agent import Agent
from openlibr.agent import AgentConfig, AgentConfigBuilder
from openlibr.agent.harness.native import NativeHarness
from openlibr.agent.utils import ModelEntry, ModelSpec, ProviderConfig, ProviderEntry


def nativeProvider(url, api_key="test-key", model="test/model"):
    return ProviderConfig({
        "native": ProviderEntry(url, api_key, (ModelEntry(model),)),
    })


def providerDocument(provider):
    return {
        name: {
            "gateway": entry.gateway,
            "api_key": entry.api_key,
            "models": [
                {
                    key: value
                    for key, value in (
                        ("name", model.name),
                        ("reasoning", model.reasoning),
                        ("context_window", model.context_window),
                        ("max_tokens", model.max_tokens),
                    )
                    if value is not None
                }
                for model in entry.models
            ],
        }
        for name, entry in provider.providers.items()
    }


def nativeBuilder(
    tmp_path, *, workspace=None, environment=None,
    provider=None, defaults=True, mode="host", paths=(),
    options=None,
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
    builder = AgentConfigBuilder()
    if len(provider):
        loaded = AgentConfig.createFrom(
            tmp_path / f"agent-{uuid4().hex}",
            {"provider_config": providerDocument(provider)},
            impl=NativeHarness,
        )
        builder = AgentConfigBuilder(loaded)
    builder.env.workspace(work)
    builder.env.mode(mode)
    builder.env.paths(tuple(paths))
    builder.harness(NativeHarness)
    if options:
        builder.harness.options(options)
    if environment:
        builder.env.env_vals.update(environment)
    return builder


def nativeConfig(
    tmp_path, *, model="test/model", workspace=None,
    environment=None, provider=None, defaults=True, mode="host", paths=(),
    options=None,
):
    builder = nativeBuilder(
        tmp_path,
        workspace=workspace,
        environment=environment,
        provider=provider,
        defaults=defaults,
        mode=mode,
        paths=paths,
        options=options,
    )
    if model is not None:
        builder.model(
            model if isinstance(model, ModelSpec)
            else ModelSpec("native", model)
        )
    return builder.build()


def nativeHarness(tmp_path, *, allowedTools=None, requestTimeout=None, **options):
    harnessOptions = {}
    if allowedTools is not None:
        harnessOptions["allowedTools"] = list(allowedTools)
    if requestTimeout is not None:
        harnessOptions["requestTimeout"] = requestTimeout
    builder = nativeBuilder(
        tmp_path,
        workspace=options.pop("workspace", None),
        environment=options.pop("environment", None),
        provider=options.pop("provider", None),
        defaults=options.pop("defaults", True),
        mode=options.pop("mode", "host"),
        paths=options.pop("paths", ()),
        options={**harnessOptions, **options.pop("options", {})},
    )
    model = options.pop("model", "test/model")
    if model is not None:
        builder.model(
            model if isinstance(model, ModelSpec)
            else ModelSpec("native", model)
        )
    if options:
        raise TypeError(f"Unexpected native options: {sorted(options)}")
    return NativeHarness(builder.build())


def nativeAgent(
    tmp_path, *, model="test/model", workspace=None,
    environment=None, provider=None, defaults=True, mode="host", paths=(),
    allowedTools=None, requestTimeout=None, options=None,
):
    merged = dict(options or {})
    if allowedTools is not None:
        merged["allowedTools"] = list(allowedTools)
    if requestTimeout is not None:
        merged["requestTimeout"] = requestTimeout
    builder = nativeBuilder(
        tmp_path,
        workspace=workspace,
        environment=environment,
        provider=provider,
        defaults=defaults,
        mode=mode,
        paths=paths,
        options=merged,
    )
    if model is not None:
        builder.model(
            model if isinstance(model, ModelSpec)
            else ModelSpec("native", model)
        )
    return Agent(builder)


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
