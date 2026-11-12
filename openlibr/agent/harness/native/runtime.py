"""Native harness: one OpenAI-compatible model loop over the exec boundary."""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import sys
import sysconfig
from urllib.parse import urlsplit

from ..base import Harness
from ...exec.environment import EnvironmentRequirements
from ...utils.configuration import HarnessConfigBuilder
from ...utils.context import ToolCall
from .model import NativeProtocol
from .tools import NativeTools


class NativeHarness(Harness):
    """Non-streaming chat completions with the explicitly allowed tools."""

    name = "native"
    contextStages = ("beforeRequest", "afterTurn")
    features = (
        "alwaysOn", "nativeTools", "cancellation", "streaming",
        "scopedEnvironment",
    )
    _options = ("baseUrl", "apiKeyEnv", "requestTimeout", "allowedTools")
    _environmentName = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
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
    def configSchema(cls) -> tuple[str, ...]:
        return cls._options

    @classmethod
    def assembleConfig(cls, cfg: HarnessConfigBuilder) -> None:
        return None

    @classmethod
    def validateConfig(cls, options) -> None:
        super().validateConfig(options)
        unknown = set(options) - set(cls._options)
        if unknown:
            raise ValueError(f"Unknown native option: {sorted(unknown)[0]}")
        if "baseUrl" in options:
            cls._baseUrlValue(options.get("baseUrl"))
        apiKeyEnv = options.get("apiKeyEnv")
        if apiKeyEnv is not None and (
            not isinstance(apiKeyEnv, str)
            or cls._environmentName.fullmatch(apiKeyEnv) is None
        ):
            raise ValueError(
                "apiKeyEnv must be an environment variable name or null"
            )
        cls._timeoutValue(options.get("requestTimeout", 60.0))
        cls._toolValue(options.get("allowedTools"))

    @staticmethod
    def _baseUrlValue(value: object) -> str:
        if not isinstance(value, str) or not value:
            raise ValueError("baseUrl must be a nonempty HTTP or HTTPS URL")
        if any(
            character.isspace() or ord(character) < 32 for character in value
        ):
            raise ValueError(
                "baseUrl must not contain whitespace or control characters"
            )
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.netloc or not parts.hostname:
            raise ValueError("baseUrl must be an absolute HTTP or HTTPS URL")
        if parts.username is not None or parts.password is not None:
            raise ValueError("baseUrl must not contain user information")
        if "?" in value or "#" in value or parts.query or parts.fragment:
            raise ValueError("baseUrl must not contain a query or fragment")
        try:
            port = parts.port
        except ValueError as error:
            raise ValueError("baseUrl has an invalid port") from error
        if port is not None and not 0 < port < 65536:
            raise ValueError("baseUrl has an invalid port")
        return value.rstrip("/")

    @staticmethod
    def _timeoutValue(value: object) -> float:
        if (
            isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0
        ):
            raise ValueError("requestTimeout must be a finite positive number")
        return float(value)

    @classmethod
    def _toolValue(cls, value: object) -> tuple[str, ...]:
        if value is None:
            return ()
        if not isinstance(value, (list, tuple)):
            raise ValueError("allowedTools must be an array of tool names")
        tools: list[str] = []
        for name in value:
            if not isinstance(name, str) or name not in NativeTools.KNOWN_TOOLS:
                raise ValueError(f"Unknown native tool: {name!r}")
            if name in tools:
                raise ValueError(f"Duplicate native tool: {name}")
            tools.append(name)
        return tuple(tools)

    @staticmethod
    def _modelValue(value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("model must be a nonempty string")
        return value.strip()

    def __init__(self, config) -> None:
        super().__init__(config)
        options = config.optionsFor(self.name)
        group = self.group
        gateway = group.gateway
        self._model = self._modelValue(group.model)
        baseUrl = gateway.baseUrl if gateway is not None else options.get("baseUrl")
        self._baseUrl = self._baseUrlValue(baseUrl)
        self._endpoint = self._baseUrl + "/chat/completions"
        apiKeyEnv = (
            gateway.apiKeyEnv if gateway is not None else options.get("apiKeyEnv")
        )
        self._apiKeyEnv = apiKeyEnv if apiKeyEnv is not None else None
        self._requestTimeout = self._timeoutValue(
            options.get("requestTimeout", 60.0)
        )
        self._allowedTools = self._toolValue(options.get("allowedTools"))
        self._toolDefinitions = NativeTools.definitions(self._allowedTools)
        if config.exec.mode == "host" and not config.exec.network:
            raise ValueError(
                "Native HTTP cannot enforce network=False in host mode"
            )
        if not self._transport.is_file():
            raise FileNotFoundError(
                f"Native HTTP transport resource is missing: {self._transport}"
            )

    @staticmethod
    def _lexicalPath(value: object) -> Path:
        path = Path(value)
        return path if path.is_absolute() else path.absolute()

    @classmethod
    def _pythonResources(cls) -> tuple[Path, ...]:
        executable = cls._lexicalPath(sys.executable)
        candidates: list[Path] = [
            cls._transport, executable, executable.resolve(),
        ]
        for name in ("stdlib", "platstdlib"):
            value = sysconfig.get_path(name)
            if not value:
                continue
            path = cls._lexicalPath(value)
            if not path.exists():
                continue
            candidates.append(path)
            dynamic = cls._lexicalPath(path / "lib-dynload")
            if dynamic.exists():
                candidates.append(dynamic)
        libdir = sysconfig.get_config_var("LIBDIR")
        if libdir:
            directory = cls._lexicalPath(libdir)
            for name in ("LDLIBRARY", "INSTSONAME", "LIBRARY", "PY3LIBRARY"):
                value = sysconfig.get_config_var(name)
                if not value:
                    continue
                library = cls._lexicalPath(directory / value)
                if library.exists():
                    candidates.extend((library, library.resolve()))
        unique: list[Path] = []
        seen: set[Path] = set()
        for path in candidates:
            lexical = cls._lexicalPath(path)
            if not lexical.exists() or lexical in seen:
                continue
            seen.add(lexical)
            unique.append(lexical)
        return tuple(unique)

    def _requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements(
            workDirectory=self._cfg.paths.workspace,
            executable=sys.executable,
            readOnlyPaths=self._pythonResources(),
            environment=self._environment(),
        )

    def _executeNative(self) -> None:
        pending: list[NativeProtocol.ToolRequest] = []
        try:
            self._runConversation(pending)
        finally:
            for call in pending:
                self._context.appendToolResult(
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
            if self._cancelled():
                self._status = "cancelled"
                return
            reply = self._request(self._messages())
            if reply is None:
                return
            calls = tuple(
                ToolCall(call.id, call.name, call.arguments)
                for call in reply.toolCalls
            )
            self._context.appendAssistant(reply.content, calls)
            pending[:] = list(reply.toolCalls)
            if reply.content:
                self._text = reply.content
                self._emit("text", reply.content)
            if not reply.toolCalls:
                pending.clear()
                return
            for call in reply.toolCalls:
                if self._cancelled():
                    self._status = "cancelled"
                    return
                outcome = self._invokeTool(call)
                self._context.appendToolResult(call.id, outcome.content)
                pending.pop(0)
                self._emit("tool", json.dumps({
                    "name": call.name,
                    "status": outcome.status,
                    "arguments": self._displayArguments(call.arguments),
                    "output": outcome.output,
                    "error": outcome.error,
                }, ensure_ascii=True, allow_nan=False))
                if outcome.cancelled:
                    self._status = "cancelled"
                    return
                if outcome.infrastructure:
                    raise RuntimeError(
                        outcome.error or "System tool infrastructure failed"
                    )

    def _messages(self) -> list[dict]:
        serialized = self._serializer.serialize(self._context)
        messages: list[dict] = []
        if serialized.alwaysOnText:
            messages.append({
                "role": "system", "content": serialized.alwaysOnText,
            })
        messages.extend(serialized.messages)
        return messages

    def _request(self, messages: list[dict]):
        scope = self._runEnvironment
        environment = scope.environment(
            self._environment(), self._variables,
        )
        apiKey = None
        if self._apiKeyEnv is not None:
            apiKey = environment.get(self._apiKeyEnv)
            if not apiKey:
                raise RuntimeError(
                    f"Missing API key environment variable: {self._apiKeyEnv}"
                )
            environment.pop(self._apiKeyEnv, None)
        payload = {
            "url": self._endpoint,
            "model": self._model,
            "messages": messages,
            "tools": self._toolDefinitions,
            "apiKey": apiKey,
            "requestTimeout": self._requestTimeout,
        }
        process = self._runner.run(
            [sys.executable, "-I", str(self._transport)],
            cwd=scope.workDirectory,
            environment=environment,
            input=json.dumps(payload, ensure_ascii=False),
            timeout=self._requestTimeout,
            cancellation=self._cancelled,
            runEnvironment=scope,
            encodingErrors="strict",
        )
        if process.status == "cancelled":
            self._status = "cancelled"
            return None
        if process.status == "timed_out":
            raise RuntimeError(
                "Model HTTP request timed out after "
                f"{self._requestTimeout:g} seconds"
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
        if call.name not in self._allowedTools:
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
        scope = self._runEnvironment
        environment = scope.environment(self._environment(), self._variables)
        if self._apiKeyEnv is not None:
            environment.pop(self._apiKeyEnv, None)
        process = self._runner.run(
            values["argv"],
            cwd=scope.workDirectory,
            environment=environment,
            input=values["input"],
            timeout=None,
            cancellation=self._cancelled,
            runEnvironment=scope,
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
