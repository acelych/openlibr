"""Explicit settings and ordinary registration for the native harness.

Only an OpenAI-compatible chat completion endpoint is supported. The model,
base URL and tool authorization are explicit; an API key is read from an
already declared environment variable at execution time and never from the
OpenCode configuration or a host history file.
"""

from copy import deepcopy
from dataclasses import dataclass, field
import math
from pathlib import Path
import re
import sys
import sysconfig
from urllib.parse import urlsplit

from ..registry import HarnessDescriptor, HarnessOption
from ...exec.environment import (
    EnvironmentPolicy,
    EnvironmentRequirements,
    ExecutionEnvironment,
)
from .runtime import NativeRuntime, TRANSPORT_PATH
from .sessions import SessionStore
from .tools import KNOWN_TOOLS


_ENVIRONMENT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_ALLOWED_SETTINGS = frozenset({
    "model", "baseUrl", "apiKeyEnv", "requestTimeout", "allowedTools",
    "workDirectory", "environment",
})


def _baseUrl(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("baseUrl must be a nonempty HTTP or HTTPS URL")
    if any(character.isspace() or ord(character) < 32 for character in value):
        raise ValueError("baseUrl must not contain whitespace or control characters")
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


def _tools(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise ValueError("allowedTools must be an array of tool names")
    tools: list[str] = []
    for name in value:
        if not isinstance(name, str) or name not in KNOWN_TOOLS:
            raise ValueError(f"Unknown native tool: {name!r}")
        if name in tools:
            raise ValueError(f"Duplicate native tool: {name}")
        tools.append(name)
    return tuple(tools)


def _requestTimeout(value: object) -> float:
    if (
        isinstance(value, bool) or not isinstance(value, (int, float))
        or not math.isfinite(value) or value <= 0
    ):
        raise ValueError("requestTimeout must be a finite positive number")
    return float(value)


def _environment(value: object) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("environment must map nonempty strings to strings")
    for key, item in value.items():
        if not isinstance(key, str) or not key or not isinstance(item, str):
            raise ValueError("environment must map nonempty strings to strings")
        if "=" in key or "\x00" in key:
            raise ValueError("environment variable names must not contain '=' or NUL")
        if "\x00" in item:
            raise ValueError("environment variable values must not contain NUL")
    return {key: item for key, item in value.items()}


def _path(value: object, name: str) -> Path:
    if not isinstance(value, (str, Path)) or not str(value):
        raise ValueError(f"{name} must be a nonempty path string or Path")
    return Path(value).expanduser().resolve()


@dataclass(frozen=True)
class NativeConfig:
    model: str
    baseUrl: str
    apiKeyEnv: str | None = None
    requestTimeout: float = 60.0
    allowedTools: tuple[str, ...] = ()
    workDirectory: Path = field(default_factory=Path.cwd)
    environment: dict[str, str] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.model, str):
            raise ValueError("model must be a nonempty string")
        model = self.model.strip()
        if not model:
            raise ValueError("model must be a nonempty string")
        object.__setattr__(self, "model", model)
        if not isinstance(self.baseUrl, str):
            raise ValueError("baseUrl must be a nonempty HTTP or HTTPS URL")
        object.__setattr__(self, "baseUrl", _baseUrl(self.baseUrl))
        if self.apiKeyEnv is not None and (
            not isinstance(self.apiKeyEnv, str)
            or _ENVIRONMENT_NAME.fullmatch(self.apiKeyEnv) is None
        ):
            raise ValueError("apiKeyEnv must be an environment variable name or null")
        object.__setattr__(self, "requestTimeout", _requestTimeout(self.requestTimeout))
        object.__setattr__(self, "allowedTools", _tools(self.allowedTools))
        if not isinstance(self.workDirectory, Path):
            raise ValueError("workDirectory must be a Path")
        object.__setattr__(self, "workDirectory", self.workDirectory.expanduser().resolve())
        object.__setattr__(self, "environment", _environment(self.environment))

    @property
    def endpoint(self) -> str:
        return self.baseUrl.rstrip("/") + "/chat/completions"

    @property
    def fingerprint(self) -> tuple:
        return (
            self.model, self.baseUrl, str(self.workDirectory),
            self.allowedTools, self.apiKeyEnv,
        )


def _mergeSettings(settings: dict, overrides: dict) -> dict:
    if not isinstance(settings, dict) or not isinstance(overrides, dict):
        raise TypeError("Native settings and overrides must be mappings")
    unknown = (set(settings) | set(overrides)) - _ALLOWED_SETTINGS
    if unknown:
        raise ValueError(f"Unknown native settings: {sorted(unknown)}")
    merged = deepcopy(dict(settings))
    for key, value in overrides.items():
        if key == "environment" and isinstance(value, dict) and isinstance(
            merged.get(key), dict,
        ):
            merged[key] = {**merged[key], **deepcopy(value)}
        else:
            merged[key] = deepcopy(value)
    return merged


def _lexicalPath(value: object) -> Path:
    path = Path(value)
    return path if path.is_absolute() else path.absolute()


def _pythonResources() -> tuple[Path, ...]:
    executable = _lexicalPath(sys.executable)
    candidates: list[Path] = [TRANSPORT_PATH, executable, executable.resolve()]
    for name in ("stdlib", "platstdlib"):
        value = sysconfig.get_path(name)
        if value:
            path = _lexicalPath(value)
            if path.exists():
                candidates.append(path)
                dynamic = _lexicalPath(path / "lib-dynload")
                if dynamic.exists():
                    candidates.append(dynamic)
    libdir = sysconfig.get_config_var("LIBDIR")
    if libdir:
        directory = _lexicalPath(libdir)
        for name in ("LDLIBRARY", "INSTSONAME", "LIBRARY", "PY3LIBRARY"):
            value = sysconfig.get_config_var(name)
            if not value:
                continue
            library = _lexicalPath(directory / value)
            if library.exists():
                candidates.extend((library, library.resolve()))
    unique: list[Path] = []
    seen: set[Path] = set()
    for path in candidates:
        lexical = _lexicalPath(path)
        if not lexical.exists() or lexical in seen:
            continue
        seen.add(lexical)
        unique.append(lexical)
    return tuple(unique)


def buildRuntime(
    settings: dict, projectDirectory: Path | None, overrides: dict,
    environmentPolicy: EnvironmentPolicy | None = None,
    sessions: SessionStore | None = None,
) -> NativeRuntime:
    """Build one native runtime from explicit settings.

    This advanced path owns a fresh process-local SessionStore when
    ``sessions`` is omitted. The ordinary descriptor holds one store for its
    registration lifetime and passes it to every Agent runtime; no global or
    persistent store is created here.
    """
    values = _mergeSettings(settings, overrides)
    if projectDirectory is not None:
        project = _path(projectDirectory, "workDirectory")
        configured = values.get("workDirectory")
        if configured is not None and _path(configured, "workDirectory") != project:
            raise ValueError(
                "projectDirectory conflicts with settings.workDirectory"
            )
        values["workDirectory"] = project
    elif values.get("workDirectory") is None:
        values["workDirectory"] = Path.cwd().resolve()
    else:
        values["workDirectory"] = _path(values["workDirectory"], "workDirectory")
    if not TRANSPORT_PATH.is_file():
        raise FileNotFoundError(
            f"Native HTTP transport resource is missing: {TRANSPORT_PATH}"
        )
    try:
        config = NativeConfig(**values)
    except (TypeError, ValueError, OSError) as error:
        raise ValueError(f"Invalid native settings: {error}") from error
    policy = environmentPolicy if environmentPolicy is not None else EnvironmentPolicy()
    if not isinstance(policy, EnvironmentPolicy):
        raise TypeError("environmentPolicy must be an EnvironmentPolicy")
    if policy.mode == "host" and not policy.network:
        raise ValueError(
            "Native HTTP cannot enforce network=False in host mode"
        )
    requirements = EnvironmentRequirements(
        workDirectory=config.workDirectory,
        executable=sys.executable,
        readOnlyPaths=_pythonResources(),
        environment=config.environment,
    )
    return NativeRuntime(
        config, ExecutionEnvironment(policy, requirements),
        sessions if sessions is not None else SessionStore(),
    )


def nativeDescriptor(sessions: SessionStore | None = None) -> HarnessDescriptor:
    """Register the ordinary native entry with one descriptor-owned store.

    Sessions are process-local and survive only while this descriptor lives.
    Supplying ``sessions`` is an internal testing seam; the default registry
    uses the store held by its single normal registration.
    """
    store = sessions if sessions is not None else SessionStore()

    def build(
        settings: dict, projectDirectory: Path | None, overrides: dict,
        environmentPolicy: EnvironmentPolicy | None = None,
    ) -> NativeRuntime:
        return buildRuntime(
            settings, projectDirectory, overrides, environmentPolicy, store,
        )

    return HarnessDescriptor(
        "native", build,
        options=(
            HarnessOption("model", "OpenAI-compatible model name", "string"),
            HarnessOption(
                "baseUrl",
                "OpenAI-compatible base URL; /chat/completions is appended",
                "string",
            ),
            HarnessOption(
                "apiKeyEnv",
                "Declared environment variable containing the bearer token",
                "string", nullable=True,
            ),
            HarnessOption(
                "requestTimeout", "Bounded HTTP request timeout in seconds",
                "number",
            ),
            HarnessOption(
                "allowedTools", "Authorized native system tool names", "json",
            ),
            HarnessOption(
                "workDirectory", "Native working directory", "path", nullable=True,
            ),
            HarnessOption("environment", "Environment overrides", "json", nullable=True),
        ),
        description="OpenAI-compatible non-streaming chat completions",
    )
