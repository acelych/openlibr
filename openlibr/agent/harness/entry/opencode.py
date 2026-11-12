"""OpenCode's harness entry and native step; lifecycle belongs to the base."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..base import Harness
from ...exec.environment import EnvironmentRequirements
from ...utils.configuration import HarnessConfigBuilder


class OpenCodeHarness(Harness):
    """OpenCode 1.19.4 CLI with native configuration and session state."""

    name = "opencode"
    contextStages = ("beforeRequest",)
    features = (
        "alwaysOn", "sessionResume", "nativeTools", "cancellation",
        "streaming", "scopedEnvironment",
    )
    _options = (
        "executable", "configFile", "database", "permissions", "agent",
        "promptMode", "alwaysOnFile",
    )
    _actions = frozenset({"allow", "deny", "ask"})

    @classmethod
    def configSchema(cls) -> tuple[str, ...]:
        return cls._options

    @classmethod
    def validateConfig(cls, options) -> None:
        super().validateConfig(options)
        unknown = set(options) - set(cls._options)
        if unknown:
            raise ValueError(f"Unknown opencode option: {sorted(unknown)[0]}")
        executable = options.get("executable", "opencode")
        if not isinstance(executable, str) or not executable:
            raise ValueError("executable must be a nonempty string")
        promptMode = options.get("promptMode", "append")
        if promptMode not in {"append", "replace"}:
            raise ValueError("promptMode must be 'append' or 'replace'")
        agent = options.get("agent", "build")
        if agent is not None and (
            not isinstance(agent, str) or not agent
        ):
            raise ValueError("agent must be a nonempty string or null")
        if promptMode == "replace" and agent is None:
            raise ValueError("replace requires an explicit native agent name")
        for name in ("configFile", "database", "alwaysOnFile"):
            cls._pathValue(options.get(name), name)
        permissions = options.get("permissions")
        if permissions is not None:
            if isinstance(permissions, str):
                if permissions not in cls._actions:
                    raise ValueError(
                        "permissions must be allow, deny, ask, or a native "
                        "permission object"
                    )
            elif isinstance(permissions, dict):
                for name, rule in permissions.items():
                    values = rule.values() if isinstance(rule, dict) else [rule]
                    if not isinstance(name, str) or any(
                        not isinstance(value, str)
                        or value not in cls._actions
                        for value in values
                    ):
                        raise ValueError("Invalid native permission rule")
            else:
                raise ValueError(
                    "permissions must use OpenCode V1 permission syntax"
                )

    @staticmethod
    def _pathValue(value: object, name: str) -> Path | None:
        if value is None:
            return None
        if not isinstance(value, (str, Path)) or not str(value):
            raise ValueError(
                f"{name} must be a nonempty path string, Path, or null"
            )
        return Path(value).expanduser().resolve()

    @staticmethod
    def _modelValue(value: object) -> str | None:
        if value is None:
            return None
        if (
            not isinstance(value, str) or "/" not in value
            or any(not part for part in value.split("/", 1))
        ):
            raise ValueError(
                "model must be provider/model, or None for native configuration"
            )
        return value

    @classmethod
    def assembleConfig(cls, cfg: HarnessConfigBuilder) -> None:
        configFile = os.environ.get("OPENCODE_CONFIG", "")
        if configFile:
            if cfg.configFile() is None:
                cfg.configFile(str(Path(configFile).expanduser().resolve()))
        else:
            base = Path(
                os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
            ) / "opencode"
            existing = [
                path for path in (base / "opencode.json", base / "opencode.jsonc")
                if path.is_file()
            ]
            if len(existing) == 1 and cfg.configFile() is None:
                cfg.configFile(str(existing[0].expanduser().resolve()))
        database = os.environ.get("OPENCODE_DB", "")
        if database:
            if database != ":memory:":
                cfg.default(
                    "database", str(Path(database).expanduser().resolve()),
                )
        else:
            candidate = Path(
                os.environ.get("XDG_DATA_HOME")
                or Path.home() / ".local" / "share"
            ) / "opencode" / "opencode.db"
            if candidate.is_file():
                cfg.default(
                    "database", str(candidate.expanduser().resolve()),
                )

    def __init__(self, config) -> None:
        super().__init__(config)
        options = config.optionsFor(self.name)
        group = self.group
        self._model = self._modelValue(group.model)
        self._executable = group.executable or options.get(
            "executable", "opencode",
        )
        self._configFile = group.configFile or self._pathValue(
            options.get("configFile"), "configFile",
        )
        self._gateway = group.gateway
        self._permissions = options.get("permissions")
        self._agent = options.get("agent", "build")
        self._promptMode = options.get("promptMode", "append")
        if self._gateway is not None and self._model is None:
            raise ValueError(
                "OpenCode gateway requires a model with provider/model"
            )
        if self._configFile is not None and not self._configFile.is_file():
            raise FileNotFoundError(self._configFile)
        if (
            config.exec.mode == "sandbox" and self._model is None
            and self._configFile is None
        ):
            raise ValueError(
                "Private OpenCode environments require an explicit model or "
                "native config file"
            )

    def _requirements(self) -> EnvironmentRequirements:
        options = self._cfg.optionsFor(self.name)
        group = self.group
        executable = group.executable or options.get("executable", "opencode")
        configFile = group.configFile or self._pathValue(
            options.get("configFile"), "configFile",
        )
        database = self._pathValue(options.get("database"), "database")
        alwaysOnFile = self._pathValue(
            options.get("alwaysOnFile"), "alwaysOnFile",
        )
        state: dict[str, Path] = {}
        if database is not None:
            state["database"] = database
        if (
            alwaysOnFile is not None
            and options.get("promptMode", "append") == "append"
        ):
            state["alwaysOn"] = alwaysOnFile
        return EnvironmentRequirements(
            workDirectory=self._cfg.paths.workspace,
            executable=executable,
            readOnlyPaths=(configFile,) if configFile is not None else (),
            statePaths=state,
            environment=self._environment(),
        )

    def _executeNative(self) -> None:
        context = self._context
        scope = self._runEnvironment
        workspace = self._cfg.paths.workspace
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
        if self._gateway is not None:
            provider = self._model.split("/", 1)[0]
            providers = overlay.get("provider")
            if providers is None:
                providers = {}
                overlay["provider"] = providers
            if not isinstance(providers, dict):
                raise ValueError("provider must be a native config object")
            providerConfig = providers.get(provider)
            if providerConfig is None:
                providerConfig = {}
                providers[provider] = providerConfig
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
            providerOptions["baseURL"] = self._gateway.baseUrl
            if self._gateway.apiKeyEnv is not None:
                apiKey = environment.get(self._gateway.apiKeyEnv)
                if not apiKey:
                    raise RuntimeError(
                        "Missing API key environment variable: "
                        f"{self._gateway.apiKeyEnv}"
                    )
                providerOptions["apiKey"] = apiKey
                environment.pop(self._gateway.apiKeyEnv, None)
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
        if self._model is not None:
            command.extend(["--model", self._model])
        session = context.productSessionID
        if session is not None:
            if not self._cfg.exec.persistSessions:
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
        if version.status != "exited" or version.returncode != 0:
            self._status = (
                "cancelled" if version.status == "cancelled" else "failed"
            )
            self._returncode, self._stderr = version.returncode, version.stderr
            self._error = (
                "OpenCode version probe timed out after 10 seconds"
                if version.status == "timed_out"
                else version.error or "OpenCode version probe failed"
            )
            return
        if version.stdout.strip() != "1.19.4":
            raise ValueError(
                "Only the verified OpenCode 1.19.4 CLI is supported"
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
        self._returncode, self._stderr = process.returncode, process.stderr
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
