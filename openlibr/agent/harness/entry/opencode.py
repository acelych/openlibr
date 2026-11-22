"""OpenCode's harness entry and native step; lifecycle belongs to the base."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
import re
import shutil
import stat
import subprocess
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from ..base import Harness
from ...utils.config import AgentConfig, ModelSpec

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
        "streaming", "scopedEnvironment", "loopback",
    )
    _OPTION_KEYS = frozenset({"agent", "promptMode", "permissions"})
    _PERMISSION_VALUES = frozenset({"allow", "deny", "ask"})
    _PROMPT_MODES = frozenset({"append", "replace"})
    _VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
    _VERSION_TIMEOUT = 10.0
    _STATIC_VERSION_TIMEOUT = 5.0

    @classmethod
    def _validateOptions(cls, options: object) -> None:
        if options is None:
            return
        if not isinstance(options, Mapping):
            raise ValueError("OpenCode harness options must be a JSON object")
        unknown = sorted(set(options) - cls._OPTION_KEYS)
        if unknown:
            raise ValueError(
                f"Unsupported OpenCode harness options: {unknown}"
            )
        if "agent" in options:
            agent = options["agent"]
            if not isinstance(agent, str) or not agent.strip():
                raise ValueError(
                    "OpenCode agent must be a nonempty native agent name"
                )
        if "promptMode" in options:
            mode = options["promptMode"]
            if not isinstance(mode, str) or mode not in cls._PROMPT_MODES:
                raise ValueError(
                    "OpenCode promptMode must be append or replace"
                )
        if "permissions" in options:
            cls._validatePermissions(options["permissions"])

    @classmethod
    def _validatePermissions(cls, value: object, *, path: str = "permissions") -> None:
        if isinstance(value, str):
            if value not in cls._PERMISSION_VALUES:
                raise ValueError(
                    f"OpenCode {path} must be allow, deny or ask"
                )
            return
        if isinstance(value, Mapping):
            for key, item in value.items():
                if not isinstance(key, str) or not key:
                    raise ValueError(
                        f"OpenCode {path} keys must be nonempty strings"
                    )
                cls._validatePermissions(item, path=f"{path}.{key}")
            return
        raise ValueError(
            f"OpenCode {path} must be allow, deny, ask or a native object"
        )

    @staticmethod
    def _plain(value: object) -> object:
        if isinstance(value, Mapping):
            return {key: OpenCodeHarness._plain(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [OpenCodeHarness._plain(item) for item in value]
        return value

    def _configuredEnvironment(self) -> dict[str, str]:
        """Return the configured values used for native configuration reads."""
        values = {} if self._cfg.env.mode == "sandbox" else dict(os.environ)
        values.update(self._cfg.env.env_vals)
        return values

    @classmethod
    def _validateFixedConfig(cls, cfg) -> None:
        providers = cfg.provider_config.providers
        model = cfg.model()
        if model is not None and providers and model.provider not in providers:
            raise ValueError(
                "Configured provider does not match the model provider: "
                f"expected one of {sorted(providers)}, found {model.provider}"
            )
        cls._validateInstalledVersion(cfg)

    @classmethod
    def _versionNumber(cls, value: str) -> tuple[int, int, int] | None:
        match = cls._VERSION.fullmatch(value.strip())
        if match is None:
            return None
        return tuple(int(part) for part in match.groups())

    @classmethod
    def _requireSupportedVersion(cls, output: str) -> None:
        detected = cls._versionNumber(output)
        if detected is None:
            raise ValueError(
                "The OpenCode CLI version could not be determined as a "
                "stable numeric version"
            )
        minimum = cls._versionNumber(cls.supportedVersion or "")
        if minimum is None:
            raise ValueError(
                "The OpenCode supported version is not a numeric version"
            )
        if detected < minimum:
            found = ".".join(str(part) for part in detected)
            raise ValueError(
                f"Only OpenCode {cls.supportedVersion} or newer is supported; "
                f"detected {found}"
            )

    @classmethod
    def _resolveCli(cls, cfg: AgentConfig) -> Path | None:
        configured = cfg.env.env_vals.get("PATH")
        found = (
            shutil.which("opencode", path=configured)
            if configured is not None else shutil.which("opencode")
        )
        return None if found is None else Path(found)

    @classmethod
    def _validateInstalledVersion(cls, cfg: AgentConfig) -> None:
        if cfg.env.mode != "host":
            # Host-side probing must not stand in for the sandboxed product.
            # Discovery and execution verify the CLI inside their exec scope.
            return
        executable = cls._resolveCli(cfg)
        if executable is None:
            # A missing CLI is reported by prerequisitePaths at the static
            # management boundary and fails the run-time version probe.
            return
        environment = dict(os.environ)
        environment.update(cfg.env.env_vals)
        try:
            process = subprocess.run(
                [str(executable), "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=cls._STATIC_VERSION_TIMEOUT,
                env=environment,
            )
        except subprocess.TimeoutExpired as error:
            raise ValueError(
                "OpenCode version probe timed out after 5 seconds"
            ) from error
        except OSError as error:
            raise ValueError(
                "OpenCode version probe failed: "
                f"{type(error).__name__}"
            ) from error
        if process.returncode != 0:
            raise ValueError(
                "OpenCode version probe exited with status "
                f"{process.returncode}"
            )
        cls._requireSupportedVersion(process.stdout or process.stderr)

    @classmethod
    def parseModel(cls, value: object) -> ModelSpec:
        if not isinstance(value, str) or "/" not in value:
            raise ValueError("model must use provider/name")
        return super().parseModel(value)

    @classmethod
    def default(cls, cfg: "AgentConfigBuilder") -> None:
        return None

    @classmethod
    def prerequisitePaths(
        cls, cfg: AgentConfig,
    ) -> tuple[tuple[str, Path], ...]:
        executable = cls._resolveCli(cfg)
        return ((
            "CLI executable",
            executable if executable is not None else Path("opencode"),
        ),)

    @classmethod
    def commandOptions(cls) -> Mapping[str, object]:
        return {}

    @classmethod
    def runtimePaths(
        cls, environment: Mapping[str, str],
    ) -> tuple[tuple[Path, bool], ...]:
        found = shutil.which("opencode", path=environment.get("PATH"))
        if found is None or not Path(found).is_absolute() or not Path(found).is_file():
            raise FileNotFoundError(
                "OpenCode CLI executable is not available through the passed environment PATH: "
                + (found or "opencode")
            )
        entries = [(Path(found), False)]
        value = environment.get("OPENCODE_CONFIG")
        if value:
            path = cls._runtimeAbsolutePath("OPENCODE_CONFIG", value)
            if not path.exists():
                raise FileNotFoundError(f"OpenCode configuration file is missing: {path}")
            if not path.is_file():
                raise ValueError(f"OpenCode configuration must be a regular file: {path}")
            entries.append((path, False))
        value = environment.get("OPENCODE_DB")
        if value and value != ":memory:":
            path = cls._runtimeAbsolutePath("OPENCODE_DB", value)
            if path.name in {"", ".", ".."}:
                raise ValueError(f"OPENCODE_DB must name a state file: {value}")
            directory = path.parent
            if not directory.exists():
                raise FileNotFoundError(f"OpenCode state directory is missing: {directory}")
            if directory.is_symlink():
                raise ValueError(f"OpenCode state directory must not be a symlink: {directory}")
            for ancestor in path.parents:
                if ancestor.is_symlink():
                    raise ValueError(f"OpenCode state directory must not have a symlink ancestor: {ancestor}")
            if not directory.is_dir():
                raise NotADirectoryError(f"OpenCode state parent must be a directory: {directory}")
            allowed = {path.name, *(path.name + suffix for suffix in ("-wal", "-shm", "-journal"))}
            for entry in sorted(directory.iterdir()):
                if entry.is_dir():
                    raise ValueError(f"OpenCode state directory contains a subdirectory: {entry}")
                if entry.is_symlink() or not stat.S_ISREG(entry.lstat().st_mode):
                    raise ValueError(f"OpenCode state directory contains a non-regular file: {entry}")
                if entry.name not in allowed:
                    raise ValueError(f"OpenCode state directory contains an undeclared file: {entry}")
            entries.append((directory, True))
        return tuple(entries)

    @staticmethod
    def _runtimeAbsolutePath(name: str, value: str) -> Path:
        path = Path(value)
        if not path.is_absolute():
            raise ValueError(f"{name} must be an absolute path: {value}")
        return path

    def __init__(self, config) -> None:
        configFile = config.env.env_vals.get("OPENCODE_CONFIG")
        self._config_file = (
            None if not configFile
            else Path(configFile).expanduser().resolve()
        )
        options = dict(config.harness.options or {})
        self._agent = options.get("agent", "build")
        self._prompt_mode = options.get("promptMode", "append")
        self._permissions = self._plain(options.get("permissions"))
        super().__init__(config)

    def listModels(self) -> list[ModelSpec]:
        return self._listModels()

    def _applyProviderConfig(
        self, overlay: dict, environment: dict, model: ModelSpec | None,
    ) -> None:
        providers = self._cfg.provider_config.providers
        if not providers:
            return
        if model is None:
            # Discovery without a selected default still exposes every
            # configured provider so the cache can offer their models.
            for provider, entry in providers.items():
                self._applyProviderEntry(overlay, provider, entry)
            return
        provider = model.provider
        entry = self._cfg.provider_config.get(provider)
        if entry is None:
            raise ValueError(
                "Configured provider does not match the model provider: "
                f"expected one of {sorted(providers)}, found {provider}"
            )
        self._applyProviderEntry(overlay, provider, entry)

    @staticmethod
    def _applyProviderEntry(overlay: dict, provider: str, entry) -> None:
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

    def _runVersionProbe(self, environment, *, cancellation=None):
        return self.runner.run(
            ["opencode", "--version"],
            environment=environment,
            input="",
            timeout=self._VERSION_TIMEOUT,
            cancellation=cancellation,
        )

    @classmethod
    def _requireVersionProbe(cls, process) -> None:
        if process.status == "timed_out":
            raise RuntimeError(
                "OpenCode version probe timed out after "
                f"{int(cls._VERSION_TIMEOUT)} seconds"
            )
        if process.status == "failed":
            raise RuntimeError(
                process.error or "OpenCode version probe failed"
            )
        if process.status != "exited":
            raise RuntimeError(
                "OpenCode version probe ended with status: "
                f"{process.status}"
            )
        if process.returncode != 0:
            raise RuntimeError(
                "OpenCode version probe exited with code "
                f"{process.returncode}"
            )
        try:
            cls._requireSupportedVersion(process.stdout or process.stderr)
        except ValueError as error:
            raise RuntimeError(str(error)) from error

    def _listModels(self) -> list[ModelSpec]:
        configured = self._configuredEnvironment()
        model = self._cfg.model()
        overrides: dict[str, str] = {}
        if self._cfg.provider_config.providers:
            overlay = json.loads(
                configured.get("OPENCODE_CONFIG_CONTENT") or "{}"
            )
            if not isinstance(overlay, dict):
                raise ValueError(
                    "OPENCODE_CONFIG_CONTENT must be a native config object"
                )
            self._applyProviderConfig(overlay, configured, model)
            overrides["OPENCODE_CONFIG_CONTENT"] = json.dumps(overlay)
        version = self._runVersionProbe(overrides or None)
        self._requireVersionProbe(version)
        process = self.runner.run(
            ["opencode", "models"],
            environment=overrides or None,
            input="",
            timeout=10,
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

    def execute(self) -> None:
        context = self.context
        workspace = self._cfg.env.workspace
        model = self._cfg.model()
        if self._cfg.provider_config.providers and model is None:
            raise ValueError(
                "OpenCode provider configuration requires a model with provider/name"
            )
        if (
            self._cfg.env.mode == "sandbox" and model is None
            and self._config_file is None
        ):
            raise ValueError(
                "Private OpenCode environments require an explicit model or "
                "native config file"
            )
        modelId = (
            None if model is None else f"{model.provider}/{model.name}"
        )
        environment = self._configuredEnvironment()
        database = environment.get("OPENCODE_DB")
        if database == ":memory:":
            database = None
        overlay = json.loads(environment.get("OPENCODE_CONFIG_CONTENT") or "{}")
        if not isinstance(overlay, dict):
            raise ValueError(
                "OPENCODE_CONFIG_CONTENT must be a native config object"
            )
        self._applyProviderConfig(overlay, environment, model)
        serialized = self.serializer.serialize(context)
        if self._prompt_mode == "append":
            alwaysOn = self._contextPath("AGENTS.md").expanduser().resolve()
            self._writeText(alwaysOn, serialized.always_on_text)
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
            agent.update({"mode": "primary", "system": serialized.always_on_text})
        if self._permissions is not None:
            overlay["permission"] = self._permissions
        overrides = {"OPENCODE_CONFIG_CONTENT": json.dumps(overlay)}
        command = ["opencode", "run", "--format", "json"]
        if self._prompt_mode == "replace":
            command.extend(["--agent", self._agent])
        command.extend(["--dir", str(workspace)])
        if modelId is not None:
            command.extend(["--model", modelId])
            if model.reasoning is not None:
                command.extend(["--variant", model.reasoning])
        session = context.productSessionID
        if session is not None:
            if not session.startswith("ses_"):
                raise ValueError("Invalid native session id")
            command.extend(["--session", session])
        version = self._runVersionProbe(
            overrides, cancellation=self.cancellationRequested,
        )
        if version.status == "cancelled":
            self.cancel()
            return
        self._requireVersionProbe(version)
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
            if error:
                event_error = error
            self.emit(kind, content)

        process = self.runner.run(
            command,
            environment=overrides,
            input=serialized.message,
            cancellation=self.cancellationRequested,
            onLine=receive,
        )
        result = "\n".join(text)
        artifacts = (
            {"database": Path(database)} if database is not None else {}
        )
        if process.status == "cancelled":
            if result:
                context.appendAssistant(result)
            self.cancel(text=result, artifacts=artifacts)
            return
        if (
            process.status == "exited" and process.returncode == 0
            and event_count and event_error is None
        ):
            if result:
                context.appendAssistant(result)
            self.complete(result, artifacts=artifacts)
            return
        error = process.error or event_error or (
            "No OpenCode events received" if not event_count else None
        )
        if result:
            context.appendAssistant(result)
        self.fail(
            error or "OpenCode run failed",
            text=result,
            artifacts=artifacts,
        )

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
