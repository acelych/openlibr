"""OpenCode's harness entry and native step; lifecycle belongs to the base."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from ..base import Harness
from ...exec.environment import EnvironmentRequirements
from ...utils.config import ModelSpec

if TYPE_CHECKING:
    from ...utils.configbuilder import AgentConfigBuilder


class OpenCodeHarness(Harness):
    """OpenCode 1.19.4 CLI with native configuration and session state."""

    name = "opencode"
    supportedVersion: str | None = "1.19.4"
    providerRequired = False
    providerId: str | None = None
    contextStages = ("beforeRequest",)
    features = (
        "alwaysOn", "sessionResume", "nativeTools", "cancellation",
        "streaming", "scopedEnvironment",
    )
    @classmethod
    def _validateFixedConfig(cls, cfg) -> None:
        providers = cfg.provider_config.providers
        model = cfg.model()
        if model is None or not providers:
            return
        if model.provider not in providers:
            raise ValueError(
                "Configured provider does not match the model provider: "
                f"expected one of {sorted(providers)}, found {model.provider}"
            )

    @classmethod
    def parseModel(cls, value: object) -> ModelSpec:
        if not isinstance(value, str) or "/" not in value:
            raise ValueError("model must use provider/name")
        return super().parseModel(value)

    @classmethod
    def default(cls, cfg: "AgentConfigBuilder") -> None:
        return None

    @classmethod
    def protectedPaths(cls, cfg, *, environment=None) -> tuple[Path, ...]:
        paths: list[Path] = []
        values = dict(os.environ if environment is None else environment)
        configFile = values.get("OPENCODE_CONFIG")
        if configFile:
            paths.append(Path(configFile).expanduser().resolve())
        configHome = Path(
            values.get("XDG_CONFIG_HOME") or Path.home() / ".config"
        ).expanduser().resolve()
        dataHome = Path(
            values.get("XDG_DATA_HOME")
            or Path.home() / ".local" / "share"
        ).expanduser().resolve()
        for base in (configHome, dataHome):
            root = base / "opencode"
            paths.extend((root, root / "auth.json"))
        unique: list[Path] = []
        for path in paths:
            if path not in unique:
                unique.append(path)
        return tuple(unique)

    def __init__(self, config, runtime=None) -> None:
        values = {} if runtime is None else runtime.environment
        configFile = values.get("OPENCODE_CONFIG")
        self._configFile = (
            None if not configFile
            else Path(configFile).expanduser().resolve()
        )
        self._executable = "opencode"
        self._permissions = None
        self._agent = "build"
        self._promptMode = "append"
        super().__init__(config, runtime)

    def _requirements(self) -> EnvironmentRequirements:
        values = self._environment()
        state: dict[str, Path] = {}
        database = values.get("OPENCODE_DB")
        if database and database != ":memory:":
            state["database"] = Path(database).expanduser().resolve()
        return EnvironmentRequirements(
            workDirectory=self._runtime.paths.workspace,
            executable="opencode",
            readOnlyPaths=(self._configFile,) if self._configFile is not None else (),
            statePaths=state,
            environment=values,
        )

    def listModels(self) -> list[ModelSpec]:
        if not self._runLock.acquire(blocking=False):
            raise RuntimeError("Cannot list models while the harness is running")
        try:
            return self._listModels()
        finally:
            self._runLock.release()

    def _applyProviderConfig(
        self, overlay: dict, environment: dict, model: ModelSpec | None,
    ) -> None:
        providers = self._cfg.provider_config.providers
        if not providers:
            return
        if model is None:
            raise ValueError(
                "OpenCode provider configuration requires a model with provider/name"
            )
        provider = model.provider
        entry = self._cfg.provider_config.get(provider)
        if entry is None:
            raise ValueError(
                "Configured provider does not match the model provider: "
                f"expected one of {sorted(providers)}, found {provider}"
            )
        configured = overlay.get("provider")
        if configured is None:
            configured = {}
            overlay["provider"] = configured
        if not isinstance(configured, dict):
            raise ValueError("provider must be a native config object")
        providerConfig = configured.get(provider)
        if providerConfig is None:
            providerConfig = {}
            configured[provider] = providerConfig
        if not isinstance(providerConfig, dict):
            raise ValueError(
                f"provider.{provider} must be a native config object"
            )
        providerOptions = providerConfig.get("options")
        if providerOptions is None:
            providerOptions = {}
            providerConfig["options"] = providerOptions
        if not isinstance(providerOptions, dict):
            raise ValueError(
                f"provider.{provider}.options must be a native config object"
            )
        providerOptions["baseURL"] = entry.gateway
        providerOptions["apiKey"] = entry.api_key

    def _listModels(self) -> list[ModelSpec]:
        with self._execution.open() as scope:
            environment = scope.environment(self._environment())
            environment["PWD"] = str(scope.workDirectory)
            if self._configFile is not None:
                environment["OPENCODE_CONFIG"] = str(self._configFile)
            model = self._cfg.model()
            if self._cfg.provider_config.providers and model is not None:
                overlay = json.loads(
                    environment.get("OPENCODE_CONFIG_CONTENT") or "{}"
                )
                if not isinstance(overlay, dict):
                    raise ValueError(
                        "OPENCODE_CONFIG_CONTENT must be a native config object"
                    )
                self._applyProviderConfig(overlay, environment, model)
                environment["OPENCODE_CONFIG_CONTENT"] = json.dumps(overlay)
            process = self._runner.run(
                [self._executable, "models"],
                cwd=scope.workDirectory,
                environment=environment,
                input="",
                timeout=10,
                runEnvironment=scope,
            )
        if process.status == "timed_out":
            raise RuntimeError(
                "OpenCode model listing timed out after 10 seconds"
            )
        if process.status == "cancelled":
            raise RuntimeError("OpenCode model listing was cancelled")
        if process.status == "failed":
            raise RuntimeError(
                "OpenCode model listing failed: "
                + (process.error or process.status)
            )
        if process.status != "exited":
            raise RuntimeError(
                "OpenCode model listing ended with status: "
                f"{process.status}"
            )
        if process.returncode != 0:
            raise RuntimeError(
                "OpenCode model listing exited with code "
                f"{process.returncode}"
            )
        models: list[ModelSpec] = []
        seen: set[tuple[str, str]] = set()
        for line in process.stdout.splitlines():
            value = line.strip()
            if not value:
                continue
            if "/" not in value:
                raise RuntimeError(
                    "OpenCode model listing returned a malformed entry"
                )
            provider, name = value.split("/", 1)
            provider, name = provider.strip(), name.strip()
            if not provider or not name:
                raise RuntimeError(
                    "OpenCode model listing returned a malformed entry"
                )
            identity = (provider, name)
            if identity in seen:
                continue
            seen.add(identity)
            models.append(ModelSpec(provider, name))
        return models

    def _executeNative(self) -> None:
        context = self._context
        scope = self._runEnvironment
        workspace = self._runtime.paths.workspace
        model = self._cfg.model()
        if self._cfg.provider_config.providers and model is None:
            raise ValueError(
                "OpenCode provider configuration requires a model with provider/name"
            )
        if (
            self._runtime.exec.mode == "sandbox" and model is None
            and self._configFile is None
        ):
            raise ValueError(
                "Private OpenCode environments require an explicit model or "
                "native config file"
            )
        modelId = (
            None if model is None else f"{model.provider}/{model.name}"
        )
        database = scope.statePath("database")
        environment = scope.environment(
            self._environment(), self._variables,
        )
        environment["PWD"] = str(workspace)
        if self._configFile is not None:
            environment["OPENCODE_CONFIG"] = str(self._configFile)
        if database is not None:
            environment["OPENCODE_DB"] = str(database)
        overlay = json.loads(environment.get("OPENCODE_CONFIG_CONTENT") or "{}")
        if not isinstance(overlay, dict):
            raise ValueError(
                "OPENCODE_CONFIG_CONTENT must be a native config object"
            )
        self._applyProviderConfig(overlay, environment, model)
        serialized = self._serializer.serialize(context)
        if self._promptMode == "append":
            alwaysOn = scope.statePath("alwaysOn") or scope.contextPath(
                "AGENTS.md",
            )
            alwaysOn = alwaysOn.expanduser().resolve()
            self._writeText(alwaysOn, serialized.alwaysOnText)
            instructions = overlay.get("instructions", [])
            if not isinstance(instructions, list) or any(
                not isinstance(item, str) for item in instructions
            ):
                raise ValueError(
                    "instructions must be an array of path or URL strings"
                )
            if str(alwaysOn) not in instructions:
                instructions = [*instructions, str(alwaysOn)]
            overlay["instructions"] = instructions
        else:
            agents = overlay.setdefault("agents", {})
            if not isinstance(agents, dict):
                raise ValueError("agents must be a native config object")
            agent = agents.setdefault(self._agent, {})
            if not isinstance(agent, dict):
                raise ValueError(
                    f"agents.{self._agent} must be a native config object"
                )
            agent.update({"mode": "primary", "system": serialized.alwaysOnText})
        if self._permissions is not None:
            overlay["permission"] = self._permissions
        environment["OPENCODE_CONFIG_CONTENT"] = json.dumps(overlay)
        command = [self._executable, "run", "--format", "json"]
        if self._promptMode == "replace":
            command.extend(["--agent", self._agent])
        command.extend(["--dir", str(workspace)])
        if modelId is not None:
            command.extend(["--model", modelId])
            if model.reasoning is not None:
                command.extend(["--variant", model.reasoning])
        session = context.productSessionID
        if session is not None:
            if not self._runtime.exec.persist_sessions:
                raise ValueError(
                    "OpenCode session recovery is disabled for this invocation"
                )
            if not session.startswith("ses_"):
                raise ValueError("Invalid native session id")
            command.extend(["--session", session])
        version = self._runner.run(
            [self._executable, "--version"],
            cwd=workspace,
            environment=environment,
            input="",
            timeout=10,
            cancellation=self._cancelled,
            runEnvironment=scope,
        )
        if (
            version.status != "exited"
            or version.returncode != 0
        ):
            self._status = (
                "cancelled" if version.status == "cancelled" else "failed"
            )
            self._error = (
                "OpenCode version probe timed out after 10 seconds"
                if version.status == "timed_out"
                else version.error or "OpenCode version probe failed"
            )
            return
        if version.stdout.strip() != self.supportedVersion:
            raise ValueError(
                f"Only the verified OpenCode {self.supportedVersion} CLI is supported"
            )
        event_count, event_error = 0, None
        text: list[str] = []

        def receive(line: str) -> None:
            nonlocal event_count, event_error
            if not line.strip():
                return
            value = json.loads(line)
            kind, content, sessionID, error = self._decodeEvent(value)
            event_count += 1
            if sessionID:
                context.setProductSessionID(sessionID)
            if kind == "text":
                text.append(content)
                self._text = "\n".join(text)
            if error:
                event_error = error
            self._emit(kind, content)

        process = self._runner.run(
            command,
            cwd=workspace,
            environment=environment,
            input=serialized.message,
            cancellation=self._cancelled,
            onLine=receive,
            runEnvironment=scope,
        )
        self._status = (
            "cancelled" if process.status == "cancelled" else "failed"
        )
        if (
            process.status == "exited" and process.returncode == 0
            and event_count and event_error is None
        ):
            self._status = "succeeded"
        self._error = process.error or event_error or (
            "No OpenCode events received" if not event_count else None
        )
        self._artifacts = (
            {"database": database} if database is not None else {}
        )
        if self._text:
            context.appendAssistant(self._text)

    @staticmethod
    def _decodeEvent(value: object) -> tuple[str, str, str | None, str | None]:
        if not isinstance(value, dict) or not isinstance(value.get("type"), str):
            raise ValueError("Invalid OpenCode event shape")
        kinds = {
            "text": "text", "reasoning": "reasoning", "tool_use": "tool",
            "step_start": "step_start", "step_finish": "step_finish",
            "error": "error",
        }
        kind = kinds.get(value["type"], "native")
        part = value.get("part", {})
        if not isinstance(part, dict):
            raise ValueError("Invalid OpenCode event part")
        content = part.get("text", "")
        if not isinstance(content, str):
            raise ValueError("Invalid OpenCode text")
        if kind == "tool":
            state = part.get("state", {})
            if not isinstance(state, dict):
                raise ValueError("Invalid OpenCode tool state")
            content = json.dumps({
                "name": part.get("tool", "unknown"),
                "status": state.get("status", "unknown"),
                "arguments": state.get("input", {}),
                "output": state.get("output"),
                "error": state.get("error"),
            }, ensure_ascii=False)
        error = None
        if kind == "error":
            body = value.get("error", {})
            if (
                not isinstance(body, dict)
                or not isinstance(body.get("data", {}), dict)
            ):
                raise ValueError("Invalid OpenCode error")
            error = (
                body.get("data", {}).get("message")
                or body.get("message") or body.get("name") or "OpenCode error"
            )
            if not isinstance(error, str):
                raise ValueError("Invalid OpenCode error message")
            content = error
        if kind == "native":
            content = json.dumps(value, ensure_ascii=False)
        session = value.get("sessionID")
        if session is not None and not isinstance(session, str):
            raise ValueError("Invalid OpenCode session id")
        return kind, content, session, error

    @staticmethod
    def _writeText(path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent,
                prefix=f".{path.name}.", delete=False,
            ) as stream:
                temporary = Path(stream.name)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
