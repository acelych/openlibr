"""Native harness: one OpenAI-compatible model loop over the exec boundary."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import sysconfig
from urllib.parse import urlsplit
from uuid import uuid4

from ..base import Harness
from ...exec.environment import EnvironmentRequirements
from ...utils.configuration import (
    AgentConfig,
    HarnessConfigBuilder,
    ModelConfig,
)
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
    _probeScript = (
        "import json, sysconfig\n"
        "value = {name: sysconfig.get_path(name)"
        " for name in ('stdlib', 'platstdlib')}\n"
        "for name in ('LIBDIR', 'LDLIBRARY', 'INSTSONAME',"
        " 'LIBRARY', 'PY3LIBRARY'):\n"
        "    value[name] = sysconfig.get_config_var(name)\n"
        "print(json.dumps(value))\n"
    )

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

    def _modelIdentifier(self) -> str:
        model = self._cfg.model()
        if model is None:
            raise ValueError("Native harness requires a model")
        if model.provider == self.name:
            return model.name
        return f"{model.provider}/{model.name}"

    @classmethod
    def _readConfigFile(cls, path: Path | None) -> dict:
        if path is None:
            return {}
        if not path.exists():
            raise FileNotFoundError(
                f"Native config_file does not exist: {path}"
            )
        if not path.is_file():
            raise ValueError(
                f"Native config_file is not a regular file: {path}"
            )
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as error:
            raise ValueError(
                f"Native config_file is not valid UTF-8: {path}"
            ) from error
        try:
            value = json.loads(text)
        except ValueError as error:
            raise ValueError(
                f"Native config_file is not valid JSON: {path}"
            ) from error
        if not isinstance(value, dict):
            raise ValueError(
                f"Native config_file must contain a JSON object: {path}"
            )
        return value

    def __init__(self, config) -> None:
        if isinstance(config, AgentConfig):
            group = config.harness
            if group.executable is not None:
                self._executable = self._resolveExecutable(
                    str(group.executable)
                )
                self._pythonResourcePaths = self._buildPythonResources(
                    self._executable,
                    self._probePythonResources(self._executable),
                )
            else:
                self._executable = sys.executable
                self._pythonResourcePaths = None
            self._configFile = group.config_file
            self._configOptions = self._readConfigFile(self._configFile)
        super().__init__(config)
        group = config.harness
        options = {**self._configOptions, **group.options}
        gateway = group.gateway
        if gateway is not None:
            options["baseUrl"] = gateway.base_url
            options["apiKeyEnv"] = gateway.api_key_env
        self.validateConfig(options)
        self._baseUrl = self._baseUrlValue(options.get("baseUrl"))
        self._endpoint = self._baseUrl + "/chat/completions"
        apiKeyEnv = options.get("apiKeyEnv")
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
    def _uniqueResources(cls, candidates: list[Path]) -> tuple[Path, ...]:
        unique: list[Path] = []
        seen: set[Path] = set()
        for path in candidates:
            lexical = cls._lexicalPath(path)
            if not lexical.exists() or lexical in seen:
                continue
            seen.add(lexical)
            unique.append(lexical)
        return tuple(unique)

    @staticmethod
    def _resolveExecutable(value: str) -> str:
        if os.sep in value or (os.altsep is not None and os.altsep in value):
            candidate = Path(value)
            if not candidate.is_file():
                raise FileNotFoundError(value)
            if not os.access(candidate, os.X_OK):
                raise PermissionError(value)
            return str(candidate.absolute())
        resolved = shutil.which(value)
        if resolved is None:
            raise FileNotFoundError(value)
        return str(Path(resolved).absolute())

    def _probePythonResources(self, executable: str) -> dict:
        try:
            completed = subprocess.run(
                [executable, "-I", "-c", self._probeScript],
                capture_output=True,
                timeout=10,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(
                "Native Python resource probe timed out after 10 seconds"
            ) from error
        except OSError as error:
            raise RuntimeError(
                "Native Python resource probe could not start"
            ) from error
        if completed.returncode != 0:
            raise RuntimeError(
                "Native Python resource probe exited with code "
                f"{completed.returncode}"
            )
        try:
            text = completed.stdout.decode("utf-8")
        except UnicodeDecodeError as error:
            raise RuntimeError(
                "Native Python resource probe output is not valid UTF-8"
            ) from error
        try:
            value = json.loads(text)
        except ValueError as error:
            raise RuntimeError(
                "Native Python resource probe output is not valid JSON"
            ) from error
        if not isinstance(value, dict):
            raise RuntimeError(
                "Native Python resource probe output is not a JSON object"
            )
        for name in (
            "stdlib", "platstdlib", "LIBDIR", "LDLIBRARY",
            "INSTSONAME", "LIBRARY", "PY3LIBRARY",
        ):
            if name not in value or (
                value[name] is not None
                and not isinstance(value[name], str)
            ):
                raise RuntimeError(
                    "Native Python resource probe returned an invalid manifest"
                )
        return value

    def _buildPythonResources(
        self, executable: str, manifest: dict,
    ) -> tuple[Path, ...]:
        target = self._lexicalPath(executable)
        candidates: list[Path] = [
            self._transport, target, target.resolve(),
        ]
        for name in ("stdlib", "platstdlib"):
            value = manifest.get(name)
            if not isinstance(value, str) or not value:
                continue
            path = self._lexicalPath(value)
            if not path.exists():
                continue
            candidates.append(path)
            dynamic = self._lexicalPath(path / "lib-dynload")
            if dynamic.exists():
                candidates.append(dynamic)
        libdir = manifest.get("LIBDIR")
        if isinstance(libdir, str) and libdir:
            directory = self._lexicalPath(libdir)
            for name in ("LDLIBRARY", "INSTSONAME", "LIBRARY", "PY3LIBRARY"):
                value = manifest.get(name)
                if not isinstance(value, str) or not value:
                    continue
                library = self._lexicalPath(directory / value)
                if library.exists():
                    candidates.extend((library, library.resolve()))
        return self._uniqueResources(candidates)

    def _pythonResources(self) -> tuple[Path, ...]:
        if self._pythonResourcePaths is not None:
            return self._pythonResourcePaths
        executable = self._lexicalPath(self._executable)
        candidates: list[Path] = [
            self._transport, executable, executable.resolve(),
        ]
        for name in ("stdlib", "platstdlib"):
            value = sysconfig.get_path(name)
            if not value:
                continue
            path = self._lexicalPath(value)
            if not path.exists():
                continue
            candidates.append(path)
            dynamic = self._lexicalPath(path / "lib-dynload")
            if dynamic.exists():
                candidates.append(dynamic)
        libdir = sysconfig.get_config_var("LIBDIR")
        if libdir:
            directory = self._lexicalPath(libdir)
            for name in ("LDLIBRARY", "INSTSONAME", "LIBRARY", "PY3LIBRARY"):
                value = sysconfig.get_config_var(name)
                if not value:
                    continue
                library = self._lexicalPath(directory / value)
                if library.exists():
                    candidates.extend((library, library.resolve()))
        return self._uniqueResources(candidates)

    def _requirements(self) -> EnvironmentRequirements:
        readOnly = self._pythonResources()
        if self._configFile is not None:
            readOnly = (self._configFile, *readOnly)
        return EnvironmentRequirements(
            workDirectory=self._cfg.paths.workspace,
            executable=self._executable,
            readOnlyPaths=readOnly,
            environment=self._environment(),
        )

    def listModels(self) -> list[ModelConfig]:
        with self._execution.open(uuid4().hex) as scope:
            environment = scope.environment(self._environment())
            apiKey = None
            if self._apiKeyEnv is not None:
                apiKey = environment.get(self._apiKeyEnv)
                if not apiKey:
                    raise RuntimeError(
                        "Missing API key environment variable: "
                        f"{self._apiKeyEnv}"
                    )
                environment.pop(self._apiKeyEnv, None)
            payload = {
                "operation": "models",
                "url": self._baseUrl + "/models",
                "apiKey": apiKey,
                "requestTimeout": self._requestTimeout,
            }
            process = self._runner.run(
                [self._executable, "-I", str(self._transport)],
                cwd=scope.workDirectory,
                environment=environment,
                input=json.dumps(payload, ensure_ascii=False),
                timeout=self._requestTimeout,
                cancellation=None,
                runEnvironment=scope,
                encodingErrors="strict",
            )
        if process.status == "cancelled":
            raise RuntimeError("Model listing request was cancelled")
        if process.status == "timed_out":
            raise RuntimeError(
                "Model listing request timed out after "
                f"{self._requestTimeout:g} seconds"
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
        models: list[ModelConfig] = []
        seen: set[str] = set()
        for item in data:
            if not isinstance(item, dict):
                raise RuntimeError(
                    "Model listing response has an invalid model entry"
                )
            identifier = item.get("id")
            if not isinstance(identifier, str) or not identifier.strip():
                continue
            identifier = identifier.strip()
            if identifier in seen:
                continue
            seen.add(identifier)
            models.append(ModelConfig(self.name, identifier))
        return models

    def _executeNative(self) -> None:
        if self._cfg.model() is None:
            raise ValueError("Native harness requires a model")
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
            "model": self._modelIdentifier(),
            "messages": messages,
            "tools": self._toolDefinitions,
            "apiKey": apiKey,
            "requestTimeout": self._requestTimeout,
        }
        model = self._cfg.model()
        if model is not None and model.reasoning is not None:
            payload["reasoning_effort"] = model.reasoning
        process = self._runner.run(
            [self._executable, "-I", str(self._transport)],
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
