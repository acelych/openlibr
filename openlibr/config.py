"""OpenLibr's JSON configuration and named-resource manager."""

from contextlib import contextmanager
from copy import deepcopy
import fcntl
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


_REVISION_UNSET = object()


class ConfigBusyError(OSError):
    """Another writer currently owns this configuration path."""


class Config:
    """Own configuration location, resource paths and external settings.

    Loading creates only the configuration file and its parent directory.
    Resource directories and subprocesses are not created implicitly.
    """

    def __init__(self, configFile: str | Path, values: dict) -> None:
        self._configFile = Path(configFile).expanduser().resolve()
        self._values = self._validate(self._merge(self.defaults(), values))

    @staticmethod
    def defaults() -> dict:
        """Return independent defaults, also written in full on first startup."""
        return {
            "defaultHarness": "opencode",
            "paths": {
                "library": "library",
                "workDirectory": None,
                "alwaysOn": None,
                "opencodeAlwaysOn": None,
                "opencodeConfig": None,
                "opencodeDatabase": "sessions/opencode.db",
                "temporary": "tmp",
                "artifacts": "artifacts",
                "logs": "logs",
                "state": "state.json",
            },
            "logging": {"level": "INFO"},
            "environment": {"common": {}, "opencode": {"OPENCODE_DISABLE_PROJECT_CONFIG": "true"}},
            "executionEnvironment": {
                "mode": "sandbox", "backendExecutable": "bwrap",
                "workspaceAccess": "read-only",
                "inheritEnvironment": ["PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ"],
                "readOnlyPaths": [], "writablePaths": [], "bindings": [],
                "runtimePaths": ["/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc/ssl/certs", "/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf", "/etc/localtime"],
                "network": True, "persistSessions": True, "retainOnFailure": False,
            },
            "harnesses": {
                "opencode": {
                    "executable": "opencode",
                    "model": None,
                    "agent": "openlibr",
                    "promptMode": "append",
                    "permissions": None,
                },
            },
        }

    @classmethod
    def load(cls, configFile: str | Path | None = None) -> "Config":
        location = (
            Path(configFile).expanduser().resolve() if configFile is not None
            else Path.home() / ".config" / "openlibr" / "config.json"
        )
        if not location.exists():
            cls(location, cls.defaults())._write(createOnly=True)
        try:
            values = json.loads(
                location.read_text(encoding="utf-8"),
                parse_constant=cls._invalid_constant,
            )
            return cls(location, values)
        except (ValueError, TypeError) as error:
            raise ValueError(f"Invalid OpenLibr configuration {location}: {error}") from error

    @staticmethod
    def revision(configFile: str | Path) -> str | None:
        """Return the raw file sha256, or None when the configuration is absent."""
        try:
            data = Path(configFile).expanduser().read_bytes()
        except FileNotFoundError:
            return None
        return hashlib.sha256(data).hexdigest()

    @staticmethod
    @contextmanager
    def lockFile(configFile: str | Path):
        """Hold a nonblocking exclusive lock beside one configuration path."""
        path = Path(configFile).expanduser()
        lockFile = path.with_name(f".{path.name}.lock")
        lockFile.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(lockFile, flags, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ConfigBusyError(
                    "This configuration is being changed by another writer"
                ) from None
            yield path
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    @property
    def configFile(self) -> Path:
        return self._configFile

    @property
    def configDirectory(self) -> Path:
        return self._configFile.parent

    @property
    def defaultHarness(self) -> str:
        return self._values["defaultHarness"]

    def toDict(self) -> dict:
        return deepcopy(self._values)

    def resolvePath(self, value: str | Path) -> Path:
        """Expand ~ and anchor relative resource paths at the config directory."""
        path = Path(value).expanduser()
        return (path if path.is_absolute() else self.configDirectory / path).resolve()

    def getPath(self, name: str) -> Path | None:
        if name not in self._values["paths"]:
            raise KeyError(f"Unknown resource path: {name}")
        value = self._values["paths"][name]
        return None if value is None else self.resolvePath(value)

    def ensureDirectory(self, name: str) -> Path:
        """Create a named resource directory only when explicitly requested."""
        path = self.getPath(name)
        if path is None:
            raise ValueError(f"Resource path is not configured: paths.{name}")
        path.mkdir(parents=True, exist_ok=True)
        return path

    def getEnvironment(self, scope: str = "common") -> dict[str, str]:
        """Return configured overrides, without modifying os.environ."""
        scopes = self._values["environment"]
        common = scopes.get("common", {})
        return {**common, **scopes.get(scope, {})}

    def getHarnessSettings(self, name: str | None = None) -> dict:
        name = name if name is not None else self.defaultHarness
        if name not in self._values["harnesses"]:
            raise KeyError(f"Unknown harness: {name}")
        return deepcopy(self._values["harnesses"][name])

    def getExecutionEnvironment(self) -> dict:
        return deepcopy(self._values["executionEnvironment"])

    def getLoggingSettings(self) -> dict:
        return deepcopy(self._values["logging"])

    def update(self, patch: dict) -> None:
        """Merge object keys, replace scalar/list values, then validate atomically."""
        candidate = self._merge(self._values, patch)
        self._values = self._validate(candidate)

    def save(self, *, expectedRevision: str | None | object = _REVISION_UNSET) -> None:
        """Persist atomically under the config lock.

        Without ``expectedRevision`` the save still serializes with every other
        writer but does not compare against a previously read revision. Passing
        None requires the file to be absent; passing a digest requires the raw
        file bytes to still match it.

        The optional revision is checked once on entering the lock and again
        after the temporary file is complete, immediately before publication.
        This narrows but does not eliminate the final replace window; it is not
        an atomic compare-and-swap against arbitrary external writers.
        """
        self._validate(self._values)
        provided = expectedRevision is not _REVISION_UNSET
        createOnly = provided and expectedRevision is None
        with self.lockFile(self.configFile):
            if provided:
                self._checkRevision(expectedRevision)
            self._write(
                createOnly=createOnly,
                verify=(
                    (lambda: self._checkRevision(expectedRevision))
                    if provided else None
                ),
                reportExisting=createOnly,
            )

    def _checkRevision(self, expected: str | None) -> None:
        current = self.revision(self.configFile)
        if current != expected:
            expectedLabel = expected or "an absent file"
            actualLabel = current or "an absent file"
            raise ValueError(
                "Configuration changed since it was read: "
                f"expected revision {expectedLabel}, found {actualLabel}"
            )

    def _write(self, *, createOnly: bool, verify=None, reportExisting: bool = False) -> None:
        self.configDirectory.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.configDirectory,
                prefix=f".{self.configFile.name}.", delete=False,
            ) as stream:
                temporary = Path(stream.name)
                json.dump(self._values, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            if verify is not None:
                verify()
            if createOnly:
                try:
                    # Publish complete defaults atomically without replacing a
                    # file another process/user created in the meantime.
                    os.link(temporary, self.configFile)
                except FileExistsError:
                    if reportExisting:
                        raise ValueError(
                            "Configuration appeared between validation and "
                            "publication; it was not overwritten"
                        ) from None
            else:
                os.replace(temporary, self.configFile)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    @staticmethod
    def _invalid_constant(value: str):
        raise ValueError(f"Non-JSON numeric constant: {value}")

    @classmethod
    def _merge(cls, base: dict, patch: dict) -> dict:
        if not isinstance(patch, dict):
            raise ValueError("configuration must be a JSON object")
        result = deepcopy(base)
        for key, value in patch.items():
            if isinstance(value, dict) and isinstance(result.get(key), dict):
                result[key] = cls._merge(result[key], value)
            else:
                result[key] = deepcopy(value)
        return result

    @staticmethod
    def _validate(values: dict) -> dict:
        allowed = {"defaultHarness", "paths", "environment", "harnesses", "executionEnvironment", "logging"}
        if set(values) != allowed:
            raise ValueError(f"unknown or missing configuration sections: {set(values) ^ allowed}")
        # Reject non-JSON objects and non-finite numbers, including update() input.
        json.dumps(values, allow_nan=False)
        for section in ("paths", "environment", "harnesses", "executionEnvironment", "logging"):
            if not isinstance(values[section], dict):
                raise ValueError(f"{section} must be an object")
        settings = values["logging"]
        if set(settings) != {"level"} or settings["level"] not in (
            "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL",
        ):
            raise ValueError("logging must contain a valid level: DEBUG, INFO, WARNING, ERROR or CRITICAL")
        for name, path in values["paths"].items():
            if not isinstance(name, str) or not name or name in {"configFile", "configDirectory"}:
                raise ValueError("paths keys must name resources, not configuration location")
            if path is not None and (not isinstance(path, str) or not path or "\0" in path):
                raise ValueError(f"paths.{name} must be a nonempty path string or null")
        for scope, environment in values["environment"].items():
            if not isinstance(scope, str) or not scope or not isinstance(environment, dict):
                raise ValueError("environment scopes must be named objects")
            for name, value in environment.items():
                if (
                    not isinstance(name, str) or not name or "=" in name or "\0" in name
                    or not isinstance(value, str) or "\0" in value
                ):
                    raise ValueError(f"environment.{scope} must map variable names to strings")
        for name, settings in values["harnesses"].items():
            if not isinstance(name, str) or not name or not isinstance(settings, dict):
                raise ValueError("harnesses must map names to settings objects")
            if name == "opencode" and "timeout" in settings:
                raise ValueError(
                    "harnesses.opencode.timeout has been removed; remove the timeout field"
                )
        selected = values["defaultHarness"]
        if not isinstance(selected, str) or not selected or selected not in values["harnesses"]:
            raise ValueError("defaultHarness must name a configured harness")
        return values
