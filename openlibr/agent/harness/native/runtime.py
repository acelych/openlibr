"""Native harness: one OpenAI-compatible model loop over the exec boundary."""

from __future__ import annotations

import json
import math
import ssl
from collections.abc import Mapping
from pathlib import Path
import platform
import sys
import sysconfig
from typing import TYPE_CHECKING

from ..base import Harness
from ...utils.config import AgentConfig, ModelSpec
from ...utils.context import ToolCall
from .model import NativeProtocol
from .tools import NativeTools

if TYPE_CHECKING:
    from ...utils.configbuilder import AgentConfigBuilder


class NativeHarness(Harness):
    """Non-streaming chat completions with the explicitly allowed tools."""

    name = "native"
    providerRequired = True
    providerId: str | None = "native"
    contextStages = ("beforeRequest", "afterTurn")
    features = (
        "alwaysOn", "nativeTools", "cancellation", "streaming",
        "scopedEnvironment", "loopback",
    )
    _transport = Path(__file__).with_name("transport.py").resolve()

    class _ToolOutcome:
        def __init__(
            self, content: str, status: str, output: object = None,
            error: str | None = None, infrastructure: bool = False,
            cancelled: bool = False,
        ) -> None:
            self.content = content
            self.status = status
            self.output = output
            self.error = error
            self.infrastructure = infrastructure
            self.cancelled = cancelled

    @classmethod
    def transportPath(cls) -> Path:
        """Return the HTTP worker resource path used by this harness."""
        return cls._transport

    @classmethod
    def default(cls, cfg: "AgentConfigBuilder") -> None:
        return None

    @classmethod
    def parseModel(cls, value: object) -> ModelSpec:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("model must be a nonempty string")
        return ModelSpec(cls.name, value)

    @classmethod
    def prerequisitePaths(
        cls, cfg: AgentConfig,
    ) -> tuple[tuple[str, Path], ...]:
        return (("HTTP worker", cls.transportPath()),)

    @classmethod
    def commandOptions(cls) -> Mapping[str, object]:
        return {"allowedTools": [NativeTools.RUN_COMMAND]}

    @classmethod
    def runtimePaths(
        cls, environment: Mapping[str, str],
    ) -> tuple[tuple[Path, bool], ...]:
        executable = Path(sys.executable)
        candidates = [executable, executable.resolve(), cls.transportPath()]
        for name in ("stdlib", "platstdlib", "purelib", "platlib"):
            value = sysconfig.get_path(name)
            if value:
                candidates.append(Path(value))
        for name in ("LIBDIR", "LIBPL"):
            value = sysconfig.get_config_var(name)
            if isinstance(value, str) and value:
                candidates.append(Path(value))
        multiarch = sysconfig.get_config_var("MULTIARCH")
        if isinstance(multiarch, str) and multiarch:
            candidates.append(Path("/lib") / multiarch)
        loader = {
            "x86_64": "ld-linux-x86-64.so.2", "aarch64": "ld-linux-aarch64.so.1",
            "armv7l": "ld-linux-armhf.so.3", "armv6l": "ld-linux-armhf.so.3",
            "i386": "ld-linux.so.2", "i686": "ld-linux.so.2",
            "ppc64le": "ld64.so.2", "s390x": "ld64.so.2",
            "riscv64": "ld-linux-riscv64-lp64d.so.1",
        }.get(platform.machine())
        if loader:
            candidates.extend((Path("/lib64") / loader, Path("/lib") / loader))
            if isinstance(multiarch, str) and multiarch:
                candidates.append(Path("/lib") / multiarch / loader)
        verify = ssl.get_default_verify_paths()
        candidates.extend(Path(value) for value in (verify.cafile, verify.capath) if value)
        candidates.extend(Path(value) for value in (
            "/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf", "/etc/gai.conf",
        ))
        paths: list[tuple[Path, bool]] = []
        for path in candidates:
            entry = (path, False)
            if path.exists() and entry not in paths:
                paths.append(entry)
        return tuple(paths)

    @classmethod
    def _validateOptions(cls, options: object) -> None:
        if options is None:
            return
        if not isinstance(options, Mapping):
            raise ValueError("Native harness options must be a JSON object")
        unknown = sorted(set(options) - {"requestTimeout", "allowedTools"})
        if unknown:
            raise ValueError(
                f"Unsupported Native harness options: {unknown}"
            )
        timeout = options.get("requestTimeout")
        if "requestTimeout" in options and (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ValueError(
                "Native requestTimeout must be finite and positive"
            )
        tools = options.get("allowedTools")
        if "allowedTools" in options:
            if not isinstance(tools, (list, tuple)) or any(
                not isinstance(name, str) or not name for name in tools
            ):
                raise ValueError(
                    "Native allowedTools must be an array of tool names"
                )
            unsupported = sorted(
                set(tools) - set(NativeTools.KNOWN_TOOLS)
            )
            if unsupported:
                raise ValueError(
                    f"Unknown Native tools: {unsupported}"
                )

    @classmethod
    def modelSelector(cls, model: ModelSpec) -> str:
        return model.name

    @classmethod
    def formatModel(cls, model: ModelSpec) -> str:
        return model.name

    def _modelIdentifier(self) -> str:
        model = self._cfg.model()
        if model is None:
            raise ValueError("Native harness requires a model")
        if model.provider != self.name:
            raise ValueError(
                "Native model provider must be native: "
                f"{model.provider}/{model.name}"
            )
        return model.name

    @classmethod
    def _validateFixedConfig(cls, config: AgentConfig) -> None:
        model = config.model()
        if model is not None and model.provider != cls.name:
            raise ValueError(
                "Native model provider must be native: "
                f"{model.provider}/{model.name}"
            )
        transport = cls.transportPath()
        if not transport.is_file():
            raise FileNotFoundError(
                f"Native HTTP transport resource is missing: {transport}"
            )

    def __init__(self, config) -> None:
        self._executable = sys.executable
        super().__init__(config)
        provider = config.provider_config.get(self.name)
        if provider is None:
            raise ValueError("Native harness requires a provider")
        self._base_url = provider.gateway.rstrip("/")
        self._endpoint = self._base_url + "/chat/completions"
        self._api_key = provider.api_key
        options = dict(config.harness.options or {})
        self._request_timeout = float(options.get("requestTimeout", 60.0))
        self._allowed_tools = tuple(dict.fromkeys(
            options.get("allowedTools", ()),
        ))
        self._tool_definitions = NativeTools.definitions(self._allowed_tools)

    def listModels(self) -> list[ModelSpec]:
        return self._listModels()

    def _listModels(self) -> list[ModelSpec]:
        payload = {
            "operation": "models",
            "url": self._base_url + "/models",
            "apiKey": self._api_key,
            "requestTimeout": self._request_timeout,
        }
        process = self.runner.run(
            [self._executable, "-I", str(self.transportPath())],
            input=json.dumps(payload, ensure_ascii=False),
            timeout=self._request_timeout,
            cancellation=None,
            encodingErrors="strict",
        )
        if process.status == "cancelled":
            raise RuntimeError("Model listing request was cancelled")
        if process.status == "timed_out":
            raise RuntimeError(
                "Model listing request timed out after "
                f"{self._request_timeout:g} seconds"
            )
        if process.status == "failed":
            detail = self._workerDiagnostic(process.error)
            if detail:
                raise RuntimeError(
                    f"Model listing worker failed: {detail}"
                )
            raise RuntimeError("Model listing worker failed")
        if process.status != "exited":
            raise RuntimeError(
                f"Model listing worker ended with status: {process.status}"
            )
        if process.returncode != 0:
            raise RuntimeError(
                "Model listing worker exited with code "
                f"{process.returncode}"
            )
        try:
            result = json.loads(process.stdout)
        except (TypeError, ValueError) as error:
            raise RuntimeError(
                "Model listing worker returned invalid JSON"
            ) from error
        if not isinstance(result, dict) or type(result.get("ok")) is not bool:
            raise RuntimeError(
                "Model listing worker returned an invalid result"
            )
        if not result["ok"]:
            message = result.get("error")
            if not isinstance(message, str) or not message:
                message = "request failed"
            raise RuntimeError("Model listing request failed: " + message)
        body = result.get("body")
        if not isinstance(body, dict):
            raise RuntimeError(
                "Model listing response is not an OpenAI-compatible object"
            )
        data = body.get("data")
        if not isinstance(data, list):
            raise RuntimeError(
                "Model listing response has no OpenAI-compatible data array"
            )
        models: list[ModelSpec] = []
        seen: set[str] = set()
        for item in data:
            if not isinstance(item, dict):
                raise RuntimeError(
                    "Model listing response has an invalid model entry"
                )
            identifier = item.get("id")
            if not isinstance(identifier, str) or not identifier.strip():
                raise RuntimeError(
                    "Model listing response has an invalid model entry"
                )
            identifier = identifier.strip()
            if identifier in seen:
                continue
            seen.add(identifier)
            models.append(ModelSpec(self.name, identifier))
        return models

    def execute(self) -> None:
        if self._cfg.model() is None:
            raise ValueError("Native harness requires a model")
        pending: list[NativeProtocol.ToolRequest] = []
        try:
            self._runConversation(pending)
        finally:
            for call in pending:
                self.context.appendToolResult(
                    call.id,
                    NativeTools.failureContent(
                        "not_executed",
                        "run ended before this tool call",
                    ),
                )

    def _runConversation(
        self, pending: list[NativeProtocol.ToolRequest],
    ) -> None:
        while True:
            if self.cancellationRequested():
                self.cancel()
                return
            reply = self._request(self._messages())
            if reply is None:
                self.cancel()
                return
            calls = tuple(
                ToolCall(call.id, call.name, call.arguments)
                for call in reply.tool_calls
            )
            self.context.appendAssistant(reply.content, calls)
            pending[:] = list(reply.tool_calls)
            if not reply.tool_calls:
                pending.clear()
                self.complete(reply.content)
                self.emit("text", reply.content)
                return
            if reply.content:
                self.emit("text", reply.content)
            for call in reply.tool_calls:
                if self.cancellationRequested():
                    self.cancel()
                    return
                outcome = self._invokeTool(call)
                self.context.appendToolResult(call.id, outcome.content)
                pending.pop(0)
                self.emit("tool", json.dumps({
                    "name": call.name,
                    "status": outcome.status,
                    "arguments": self._displayArguments(call.arguments),
                    "output": outcome.output,
                    "error": outcome.error,
                }, ensure_ascii=True, allow_nan=False))
                if outcome.cancelled:
                    self.cancel()
                    return
                if outcome.infrastructure:
                    raise RuntimeError(
                        outcome.error or "System tool infrastructure failed"
                    )

    def _messages(self) -> list[dict]:
        serialized = self.serializer.serialize(self.context)
        messages: list[dict] = []
        if serialized.always_on_text:
            messages.append({
                "role": "system", "content": serialized.always_on_text,
            })
        messages.extend(serialized.messages)
        return messages

    def _request(self, messages: list[dict]):
        payload = {
            "url": self._endpoint,
            "model": self._modelIdentifier(),
            "messages": messages,
            "tools": self._tool_definitions,
            "apiKey": self._api_key,
            "requestTimeout": self._request_timeout,
        }
        model = self._cfg.model()
        if model is not None and model.reasoning is not None:
            payload["reasoning_effort"] = model.reasoning
        process = self.runner.run(
            [self._executable, "-I", str(self.transportPath())],
            input=json.dumps(payload, ensure_ascii=False),
            timeout=self._request_timeout,
            cancellation=self.cancellationRequested,
            encodingErrors="strict",
        )
        if process.status == "cancelled":
            return None
        if process.status == "timed_out":
            raise RuntimeError(
                "Model HTTP request timed out after "
                f"{self._request_timeout:g} seconds"
            )
        if process.status == "failed":
            detail = self._workerDiagnostic(process.error)
            if detail:
                raise RuntimeError(f"Model HTTP worker failed: {detail}")
            raise RuntimeError("Model HTTP worker failed")
        if process.status != "exited":
            raise RuntimeError(
                f"Model HTTP worker ended with status: {process.status}"
            )
        if process.returncode != 0:
            raise RuntimeError(
                f"Model HTTP worker exited with code {process.returncode}"
            )
        try:
            result = json.loads(process.stdout)
        except (TypeError, ValueError) as error:
            raise RuntimeError(
                "Model HTTP worker returned invalid JSON"
            ) from error
        if not isinstance(result, dict) or type(result.get("ok")) is not bool:
            raise RuntimeError(
                "Model HTTP worker returned an invalid result"
            )
        if not result["ok"]:
            message = result.get("error")
            if not isinstance(message, str) or not message:
                message = "request failed"
            raise RuntimeError("Model HTTP request failed: " + message)
        return NativeProtocol.parseCompletion(result.get("body"))

    def _invokeTool(
        self, call: NativeProtocol.ToolRequest,
    ) -> "NativeHarness._ToolOutcome":
        if call.name not in self._allowed_tools:
            message = f"tool is not allowed: {call.name}"
            return self._ToolOutcome(
                NativeTools.failureContent("error", message),
                "error", error=message,
            )
        if call.name != NativeTools.RUN_COMMAND:
            message = f"unknown tool: {call.name}"
            return self._ToolOutcome(
                NativeTools.failureContent("error", message),
                "error", error=message,
            )
        try:
            values = NativeTools.validateRunCommand(call.arguments)
        except ValueError as error:
            message = f"invalid run_command arguments: {error}"
            return self._ToolOutcome(
                NativeTools.failureContent("error", message),
                "error", error=message,
            )
        process = self.runner.run(
            values["argv"],
            input=values["input"],
            timeout=None,
            cancellation=self.cancellationRequested,
            encodingErrors="replace",
        )
        if process.status == "cancelled":
            return self._ToolOutcome(
                NativeTools.failureContent(
                    "cancelled", "run_command was cancelled",
                ),
                "cancelled",
                error="run_command was cancelled",
                cancelled=True,
            )
        if process.status != "exited":
            message = "run_command infrastructure failed: " + (
                process.error or process.status
            )
            return self._ToolOutcome(
                NativeTools.failureContent("failed", message),
                "failed",
                error=message,
                infrastructure=True,
            )
        content = NativeTools.executionContent(
            process.returncode, process.stdout, process.stderr,
        )
        return self._ToolOutcome(
            content,
            "completed",
            output={
                "returncode": process.returncode,
                "stdout": process.stdout,
                "stderr": process.stderr,
            },
        )

    @staticmethod
    def _workerDiagnostic(error: object) -> str | None:
        if not isinstance(error, str) or not error.strip():
            return None
        cleaned = " ".join(error.split())
        return cleaned[:300]

    @staticmethod
    def _displayArguments(arguments: str):
        try:
            return NativeProtocol.parseStrictJson(arguments)
        except (TypeError, ValueError):
            return arguments
