"""Native harness: one OpenAI-compatible model loop over the exec boundary."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from ..base import Harness
from ...exec.environment import EnvironmentRequirements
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
        "scopedEnvironment",
    )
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
    def protectedPaths(cls, cfg, *, environment=None) -> tuple[Path, ...]:
        return ()

    @classmethod
    def prerequisitePaths(cls, cfg) -> tuple[tuple[str, Path], ...]:
        return (("HTTP worker", cls.transportPath()),)

    @classmethod
    def validateExecutionPolicy(cls, policy) -> None:
        if (
            getattr(policy, "mode", None) == "host"
            and not getattr(policy, "network", True)
        ):
            raise ValueError("Native HTTP cannot enforce network=False in host mode")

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

    def __init__(self, config, runtime) -> None:
        self._executable = sys.executable
        self._python_resource_paths = None
        super().__init__(config, runtime)
        provider = config.provider_config.get(self.name)
        if provider is None:
            raise ValueError("Native harness requires a provider")
        self._base_url = provider.gateway.rstrip("/")
        self._endpoint = self._base_url + "/chat/completions"
        self._api_key = provider.api_key
        self._request_timeout = 60.0
        self._allowed_tools = ()
        self._tool_definitions = NativeTools.definitions(self._allowed_tools)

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

    @classmethod
    def _probePythonResources(cls, executable: str) -> dict:
        try:
            completed = subprocess.run(
                [executable, "-I", "-c", cls._probeScript],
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
            self.transportPath(), target, target.resolve(),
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
        if self._python_resource_paths is not None:
            return self._python_resource_paths
        executable = self._lexicalPath(self._executable)
        candidates: list[Path] = [
            self.transportPath(), executable, executable.resolve(),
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

    def requirements(self) -> EnvironmentRequirements:
        readOnly = self._pythonResources()
        return EnvironmentRequirements(
            workDirectory=self._runtime.paths.workspace,
            executable=self._executable,
            readOnlyPaths=readOnly,
            environment=self._environment(),
        )

    def listModels(self) -> list[ModelSpec]:
        with self.modelEnvironment() as scope:
            return self._listModels(scope)

    def _listModels(self, scope) -> list[ModelSpec]:
        environment = scope.environment(self._environment())
        payload = {
            "operation": "models",
            "url": self._base_url + "/models",
            "apiKey": self._api_key,
            "requestTimeout": self._request_timeout,
        }
        process = self.runner.run(
            [self._executable, "-I", str(self.transportPath())],
            cwd=scope.work_directory,
            environment=environment,
            input=json.dumps(payload, ensure_ascii=False),
            timeout=self._request_timeout,
            cancellation=None,
            runEnvironment=scope,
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
        scope = self.runEnvironment
        environment = scope.environment(
            self._environment(), self.runInputs,
        )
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
            cwd=scope.work_directory,
            environment=environment,
            input=json.dumps(payload, ensure_ascii=False),
            timeout=self._request_timeout,
            cancellation=self.cancellationRequested,
            runEnvironment=scope,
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
        scope = self.runEnvironment
        environment = scope.environment(self._environment(), self.runInputs)
        process = self.runner.run(
            values["argv"],
            cwd=scope.work_directory,
            environment=environment,
            input=values["input"],
            timeout=None,
            cancellation=self.cancellationRequested,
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
