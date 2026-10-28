"""OpenCode's ordinary entry and native step; lifecycle belongs to the base."""

from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..runtime import HarnessRuntime
from ..exec.process import ProcessRunner
from ..registry import HarnessDescriptor, HarnessOption
from ...config import Config
from ..exec.environment import EnvironmentPolicy, EnvironmentRequirements, ExecutionEnvironment


@dataclass(frozen=True)
class OpenCodeConfig:
    """Transport settings, not a replacement for opencode.json/jsonc.

    Native configuration loading (including providers, plugins and credentials)
    remains OpenCode's responsibility. Paths and permissions are independent.
    None means use the native configuration/default, not deny or isolate it.

    promptMode="append" writes always-on text as AGENTS.md and references it via
    OpenCode instructions, preserving the native base prompt. "replace" sets the
    selected agent's prompt slot, replacing only that base-prompt slot; OpenCode
    still appends its environment, instructions and skills.
    """

    model: str | None = None
    executable: str = "opencode"
    timeout: float = 120.0
    configFile: Path | None = None
    workDirectory: Path = field(default_factory=Path.cwd)
    database: Path | None = None
    permissions: str | dict[str, str | dict[str, str]] | None = None
    agent: str = "openlibr"
    promptMode: str = "append"
    alwaysOnFile: Path | None = None
    environment: dict[str, str] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if self.model is not None and (
            "/" not in self.model or any(not part for part in self.model.split("/", 1))
        ):
            raise ValueError("model must be provider/model, or None for native configuration")
        if isinstance(self.timeout, bool) or not isinstance(self.timeout, (int, float)) or not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("timeout must be finite and positive")
        if not self.agent:
            raise ValueError("agent must not be empty")
        if self.promptMode not in {"append", "replace"}:
            raise ValueError("promptMode must be 'append' or 'replace'")
        if self.alwaysOnFile is not None and not isinstance(self.alwaysOnFile, Path):
            raise ValueError("alwaysOnFile must be a path or null")
        if self.configFile is not None and not self.configFile.is_file():
            raise FileNotFoundError(self.configFile)
        if self.permissions is not None:
            actions = {"allow", "deny", "ask"}
            if isinstance(self.permissions, str):
                if self.permissions not in actions:
                    raise ValueError("permissions must be allow, deny, ask, or a native permission object")
            elif isinstance(self.permissions, dict):
                for name, rule in self.permissions.items():
                    values = rule.values() if isinstance(rule, dict) else [rule]
                    if not isinstance(name, str) or any(not isinstance(value, str) or value not in actions for value in values):
                        raise ValueError("Invalid native permission rule")
            else:
                raise ValueError("permissions must use OpenCode V1 permission syntax")

    @classmethod
    def fromFile(
        cls, path: str | Path, **transportSettings,
    ) -> "OpenCodeConfig":
        """Pass a native JSON/JSONC file to OpenCode without rewriting it.

        OpenCode performs schema validation, relative resource resolution and
        its documented global/project/explicit configuration merge. We do not
        extract providers or read auth.json ourselves.
        """
        return cls(configFile=Path(path).expanduser().resolve(), **transportSettings)


class OpenCodeRuntime(HarnessRuntime):
    def __init__(
        self, config: OpenCodeConfig, environment: ExecutionEnvironment, runner: ProcessRunner | None = None,
    ) -> None:
        super().__init__(environment, features={
            "alwaysOn", "sessionResume", "nativeTools", "timeout", "cancellation", "streaming", "scopedEnvironment",
        }, timeout=config.timeout)
        self._config = config
        self._runner = runner if runner is not None else ProcessRunner()

    def _executeNative(self) -> None:
        config = self._config
        scope = self._runEnvironment
        workspace = scope.workDirectory
        database = scope.statePath("database")
        environment = scope.environment(config.environment, self._variables)
        environment["PWD"] = str(workspace)
        if config.configFile is not None:
            # Preserve native loading/merge behavior, including authentication
            # plugins; no provider-specific code or credential copying.
            environment["OPENCODE_CONFIG"] = str(config.configFile.expanduser().resolve())
        if database is not None:
            environment["OPENCODE_DB"] = str(database)
        overlay = json.loads(environment.get("OPENCODE_CONFIG_CONTENT") or "{}")
        if not isinstance(overlay, dict):
            raise ValueError("OPENCODE_CONFIG_CONTENT must be a native config object")
        # Preserve all native options. Only the always-on delivery channel and
        # an explicitly supplied permission policy are overlaid.
        if config.promptMode == "append":
            always_on = scope.statePath("alwaysOn") or scope.contextPath("AGENTS.md")
            always_on = always_on.expanduser().resolve()
            self._writeText(always_on, self._alwaysOnText)
            instructions = overlay.get("instructions", [])
            if not isinstance(instructions, list) or any(
                not isinstance(item, str) for item in instructions
            ):
                raise ValueError("instructions must be an array of path or URL strings")
            if str(always_on) not in instructions:
                instructions = [*instructions, str(always_on)]
            overlay["instructions"] = instructions
        else:
            agents = overlay.setdefault("agents", {})
            if not isinstance(agents, dict):
                raise ValueError("agents must be a native config object")
            agent = agents.setdefault(config.agent, {})
            if not isinstance(agent, dict):
                raise ValueError(f"agents.{config.agent} must be a native config object")
            agent.update({"mode": "primary", "system": self._alwaysOnText})
        if config.permissions is not None:
            # 1.19.4's CLI runs its V1 engine. V2 action/resource/effect rules
            # parse in the schema but are explicitly rejected by that engine.
            overlay["permission"] = config.permissions
        environment["OPENCODE_CONFIG_CONTENT"] = json.dumps(overlay)
        command = [config.executable, "run", "--format", "json"]
        if config.promptMode == "replace":
            command.extend(["--agent", config.agent])
        command.extend(["--dir", str(workspace)])
        if config.model is not None:
            command.extend(["--model", config.model])
        if self._sessionID is not None:
            if not self._sessionID.startswith("ses_"):
                raise ValueError("Invalid native session id")
            command.extend(["--session", self._sessionID])
        version = self._runner.run(
            [config.executable, "--version"], cwd=workspace, environment=environment,
            input="", timeout=min(self._remainingTimeout(), 10), cancellation=self._cancelled,
            runEnvironment=scope,
        )
        if version.status != "exited" or version.returncode != 0:
            self._status = version.status if version.status in {"timed_out", "cancelled"} else "failed"
            self._returncode, self._stderr = version.returncode, version.stderr
            self._error = version.error or "OpenCode version probe failed"
            return
        if version.stdout.strip() != "1.19.4":
            raise ValueError("Only the verified OpenCode 1.19.4 CLI is supported")
        event_count, event_error = 0, None
        text = []

        def receive(line: str):
            nonlocal event_count, event_error
            if line.strip():
                value = json.loads(line)
                kind, content, session, error = self._decodeEvent(value)
                event_count += 1
                if session:
                    self._sessionID = session
                if kind == "text":
                    text.append(content)
                    self._text = "\n".join(text)
                if error:
                    event_error = error
                self._emit(kind, content)

        process = self._runner.run(
            command, cwd=workspace, environment=environment, input=self._message,
            timeout=self._remainingTimeout(), cancellation=self._cancelled, onLine=receive,
            runEnvironment=scope,
        )
        self._status = process.status if process.status in {"cancelled", "timed_out"} else "failed"
        if process.status == "exited" and process.returncode == 0 and event_count and event_error is None:
            self._status = "succeeded"
        self._returncode, self._stderr = process.returncode, process.stderr
        self._error = process.error or event_error or ("No OpenCode events received" if not event_count else None)
        self._artifacts = {"database": database} if database is not None else {}

    @staticmethod
    def _decodeEvent(value: object) -> tuple[str, str, str | None, str | None]:
        if not isinstance(value, dict) or not isinstance(value.get("type"), str):
            raise ValueError("Invalid OpenCode event shape")
        kinds = {"text": "text", "reasoning": "reasoning", "tool_use": "tool",
                 "step_start": "step_start", "step_finish": "step_finish", "error": "error"}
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
                "name": part.get("tool", "unknown"), "status": state.get("status", "unknown"),
                "arguments": state.get("input", {}), "output": state.get("output"), "error": state.get("error"),
            }, ensure_ascii=False)
        error = None
        if kind == "error":
            body = value.get("error", {})
            if not isinstance(body, dict) or not isinstance(body.get("data", {}), dict):
                raise ValueError("Invalid OpenCode error")
            error = body.get("data", {}).get("message") or body.get("message") or body.get("name") or "OpenCode error"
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

def _configure(config: Config, projectDirectory: Path | None, overrides: dict) -> OpenCodeConfig:
    """Native option/resource mapping belongs to this product, not bootstrap."""
    settings = config.getHarnessSettings("opencode")
    expected = {"executable", "model", "timeout", "agent", "promptMode", "permissions"}
    if set(settings) - expected:
        raise ValueError(f"Unknown harnesses.opencode settings: {set(settings) - expected}")
    for key in ("executable", "agent"):
        if not isinstance(settings[key], str) or not settings[key]:
            raise ValueError(f"harnesses.opencode.{key} must be a nonempty string")
    if isinstance(settings["timeout"], bool) or not isinstance(settings["timeout"], (int, float)):
        raise ValueError("harnesses.opencode.timeout must be a number")
    if settings["model"] is not None and not isinstance(settings["model"], str):
        raise ValueError("harnesses.opencode.model must be a string or null")
    environment = {**config.getEnvironment("opencode"), **overrides.get("environment", {})}
    native_config = config.getPath("opencodeConfig")
    database = config.getPath("opencodeDatabase")
    work = config.getPath("workDirectory")
    for variable in ("OPENCODE_CONFIG", "OPENCODE_DB", "PWD"):
        if variable in environment and not environment[variable]:
            raise ValueError(f"environment.opencode.{variable} must not be empty")
    if "OPENCODE_CONFIG" in environment:
        native_config = config.resolvePath(environment["OPENCODE_CONFIG"])
    if "OPENCODE_DB" in environment:
        database = None if environment["OPENCODE_DB"] == ":memory:" else config.resolvePath(environment["OPENCODE_DB"])
    if "PWD" in environment:
        work = config.resolvePath(environment["PWD"])
    settings.update({
        "configFile": native_config, "database": database,
        "alwaysOnFile": config.getPath("opencodeAlwaysOn"),
        "workDirectory": projectDirectory if projectDirectory is not None else work or Path.cwd(),
        "environment": environment,
    })
    settings.update({key: value for key, value in overrides.items() if key != "environment"})
    for key in ("configFile", "alwaysOnFile", "database", "workDirectory"):
        if settings.get(key) is not None:
            settings[key] = Path(settings[key]).expanduser().resolve()
    try:
        return OpenCodeConfig(**settings)
    except (TypeError, ValueError, OSError) as error:
        raise ValueError(f"Invalid harnesses.opencode settings: {error}") from error


def buildRuntime(
    config: Config, projectDirectory: Path | None, overrides: dict,
    environmentPolicy: EnvironmentPolicy | None = None,
) -> HarnessRuntime:
    settings = _configure(config, projectDirectory, overrides)
    policy = environmentPolicy if environmentPolicy is not None else EnvironmentPolicy.fromConfig(config)
    if policy.mode == "sandbox" and settings.model is None and settings.configFile is None:
        raise ValueError("Private OpenCode environments require an explicit model or native config file")
    state = {}
    if settings.database is not None:
        state["database"] = settings.database
    if settings.alwaysOnFile is not None:
        state["alwaysOn"] = settings.alwaysOnFile
    requirements = EnvironmentRequirements(
        workDirectory=settings.workDirectory, executable=settings.executable,
        readOnlyPaths=(settings.configFile,) if settings.configFile is not None else (),
        statePaths=state, environment=settings.environment,
    )
    return OpenCodeRuntime(settings, ExecutionEnvironment(policy, requirements))


def openCodeDescriptor() -> HarnessDescriptor:
    return HarnessDescriptor(
        "opencode", buildRuntime,
        options=(
            HarnessOption("model", "Native provider/model override", "string", nullable=True),
            HarnessOption("executable", "OpenCode executable", "string"),
            HarnessOption("agent", "Replace-mode target agent", "string"),
            HarnessOption("timeout", "Default process timeout in seconds", "number"),
            HarnessOption("promptMode", "OpenCode-only always-on delivery", "string", choices=("append", "replace")),
            HarnessOption("permissions", "OpenCode V1 permission string/object", nullable=True),
            HarnessOption("configFile", "Native JSON/JSONC file", "path", nullable=True),
            HarnessOption("database", "Native SQLite path", "path", nullable=True),
            HarnessOption("alwaysOnFile", "Append-mode AGENTS.md output", "path", nullable=True),
            HarnessOption("workDirectory", "Native working directory", "path"),
            HarnessOption("environment", "Environment overrides"),
        ),
        description="OpenCode CLI 1.19.4",
    )
