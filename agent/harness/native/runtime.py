"""Native model loop over the shared runtime lifecycle and exec boundary."""

from dataclasses import dataclass
import json
from pathlib import Path
import sys

from ..runtime import HarnessRuntime
from ...exec.process import ProcessRunner
from .model import (
    assistantMessage,
    conversation,
    parseCompletion,
    parseStrictJson,
    toolMessage,
)
from .tools import (
    RUN_COMMAND,
    executionContent,
    failureContent,
    toolDefinitions,
    validateRunCommand,
)


TRANSPORT_PATH = Path(__file__).with_name("transport.py").resolve()


def _policyFingerprint(policy) -> tuple:
    return (
        policy.mode,
        policy.workspaceAccess,
        policy.network,
        policy.persistSessions,
        tuple(str(path) for path in policy.readOnlyPaths),
        tuple(str(path) for path in policy.writablePaths),
        tuple(
            (str(binding.source), binding.target, binding.writable)
            for binding in policy.bindings
        ),
        tuple(str(path) for path in policy.protectedRoots),
        tuple(str(path) for path in policy.runtimePaths),
        tuple(policy.inheritEnvironment),
    )


def _workerDiagnostic(error: object) -> str | None:
    if not isinstance(error, str) or not error.strip():
        return None
    cleaned = " ".join(error.split())
    return cleaned[:300]


def _displayArguments(arguments: str):
    try:
        return parseStrictJson(arguments)
    except (TypeError, ValueError):
        return arguments


@dataclass(frozen=True)
class _ToolOutcome:
    content: str
    status: str
    output: object = None
    error: str | None = None
    infrastructure: bool = False
    cancelled: bool = False


class NativeRuntime(HarnessRuntime):
    """One isolated OpenAI-compatible conversation and its system tools."""

    def __init__(self, config, environment, sessions, runner: ProcessRunner | None = None) -> None:
        super().__init__(environment, features={
            "alwaysOn", "sessionResume", "nativeTools", "cancellation",
            "streaming", "scopedEnvironment",
        })
        self._config = config
        self._sessions = sessions
        self._toolDefinitions = toolDefinitions(config.allowedTools)
        self._runner = runner if runner is not None else ProcessRunner()

    def _executeNative(self) -> None:
        scope = self._runEnvironment
        persist = scope.policy.persistSessions
        history: list[dict] = []
        turn: list[dict] = [{"role": "user", "content": self._message}]
        pending: list = []
        sessionID = None
        if persist:
            sessionID, history = self._sessions.acquire(
                self._sessionID,
                (self._config.fingerprint, _policyFingerprint(scope.policy)),
            )
            self._sessionID = sessionID
        elif self._sessionID is not None:
            raise ValueError("Native session recovery is disabled for this invocation")
        try:
            self._runConversation(history, turn, pending)
        finally:
            try:
                for call in pending:
                    turn.append(toolMessage(
                        call.id,
                        failureContent("not_executed", "run ended before this tool call"),
                    ))
                if persist and sessionID is not None:
                    self._sessions.commit(sessionID, [*history, *turn])
            finally:
                if persist and sessionID is not None:
                    self._sessions.release(sessionID)

    def _runConversation(self, history: list[dict], turn: list[dict], pending: list) -> None:
        while True:
            if self._cancelled():
                self._status = "cancelled"
                return
            reply = self._request(conversation(history, turn, self._alwaysOnText))
            if reply is None:
                return
            turn.append(assistantMessage(reply))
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
                turn.append(toolMessage(call.id, outcome.content))
                pending.pop(0)
                self._emit("tool", json.dumps({
                    "name": call.name,
                    "status": outcome.status,
                    "arguments": _displayArguments(call.arguments),
                    "output": outcome.output,
                    "error": outcome.error,
                }, ensure_ascii=True, allow_nan=False))
                if outcome.cancelled:
                    self._status = "cancelled"
                    return
                if outcome.infrastructure:
                    raise RuntimeError(outcome.error or "System tool infrastructure failed")

    def _request(self, messages: list[dict]):
        scope = self._runEnvironment
        config = self._config
        environment = scope.environment(config.environment, self._variables)
        apiKey = None
        if config.apiKeyEnv is not None:
            apiKey = environment.get(config.apiKeyEnv)
            if not apiKey:
                raise RuntimeError(
                    f"Missing API key environment variable: {config.apiKeyEnv}"
                )
            environment.pop(config.apiKeyEnv, None)
        payload = {
            "url": config.endpoint,
            "model": config.model,
            "messages": messages,
            "tools": self._toolDefinitions,
            "apiKey": apiKey,
            "requestTimeout": config.requestTimeout,
        }
        process = self._runner.run(
            [sys.executable, "-I", str(TRANSPORT_PATH)],
            cwd=scope.workDirectory,
            environment=environment,
            input=json.dumps(payload, ensure_ascii=False),
            timeout=config.requestTimeout,
            cancellation=self._cancelled,
            runEnvironment=scope,
            encodingErrors="strict",
        )
        if process.status == "cancelled":
            self._status = "cancelled"
            return None
        if process.status == "timed_out":
            raise RuntimeError(
                f"Model HTTP request timed out after {config.requestTimeout:g} seconds"
            )
        if process.status == "failed":
            detail = _workerDiagnostic(process.error)
            if detail:
                raise RuntimeError(f"Model HTTP worker failed: {detail}")
            raise RuntimeError("Model HTTP worker failed")
        if process.status != "exited":
            raise RuntimeError(
                f"Model HTTP worker ended with status: {process.status}"
            )
        if process.returncode != 0:
            raise RuntimeError(f"Model HTTP worker exited with code {process.returncode}")
        try:
            result = json.loads(process.stdout)
        except (TypeError, ValueError) as error:
            raise RuntimeError("Model HTTP worker returned invalid JSON") from error
        if not isinstance(result, dict) or type(result.get("ok")) is not bool:
            raise RuntimeError("Model HTTP worker returned an invalid result")
        if not result["ok"]:
            message = result.get("error")
            if not isinstance(message, str) or not message:
                message = "request failed"
            raise RuntimeError("Model HTTP request failed: " + message)
        return parseCompletion(result.get("body"))

    def _invokeTool(self, call) -> _ToolOutcome:
        config = self._config
        if call.name not in config.allowedTools:
            message = f"tool is not allowed: {call.name}"
            return _ToolOutcome(failureContent("error", message), "error", error=message)
        if call.name != RUN_COMMAND:
            message = f"unknown tool: {call.name}"
            return _ToolOutcome(failureContent("error", message), "error", error=message)
        try:
            values = validateRunCommand(call.arguments)
        except ValueError as error:
            message = f"invalid run_command arguments: {error}"
            return _ToolOutcome(failureContent("error", message), "error", error=message)
        scope = self._runEnvironment
        environment = scope.environment(config.environment, self._variables)
        if config.apiKeyEnv is not None:
            environment.pop(config.apiKeyEnv, None)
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
            return _ToolOutcome(
                failureContent("cancelled", "run_command was cancelled"),
                "cancelled",
                error="run_command was cancelled",
                cancelled=True,
            )
        if process.status != "exited":
            message = "run_command infrastructure failed: " + (
                process.error or process.status
            )
            return _ToolOutcome(
                failureContent("failed", message),
                "failed",
                error=message,
                infrastructure=True,
            )
        content = executionContent(process.returncode, process.stdout, process.stderr)
        return _ToolOutcome(
            content,
            "completed",
            output={
                "returncode": process.returncode,
                "stdout": process.stdout,
                "stderr": process.stderr,
            },
        )
