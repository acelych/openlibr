"""OpenLibr's JSON configuration and named-resource manager."""

from collections.abc import Mapping
from contextlib import contextmanager
from copy import deepcopy
import fcntl
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .agent.harness import HarnessProducts


_REVISION_UNSET = object()


class ConfigBusyError(OSError):
    """Another writer currently owns this configuration path."""


class Config:
    """Own configuration location, resource paths and external settings.

    Loading creates only the configuration file and its parent directory.
    Resource directories and subprocesses are not created implicitly.
    """

    def __init__(
        self, configFile: str | Path, values: dict, *,
        implementations: Mapping[str, type] | None = None,
    ) -> None:
        self._config_file = Path(configFile)
        self._implementations = dict(
            HarnessProducts.mapping()
            if implementations is None else implementations
        )
        self._values = self._validate(
            self._merge(self.defaults(implementations), values)
        )

    @staticmethod
    def _agentConfigFile() -> Path:
        """Resolve the Agent configuration hint through its single owner."""
        return Config.agentDirectory() / "config.json"

    @staticmethod
    def agentDirectory(environment: Mapping[str, str] | None = None) -> Path:
        """Interpret the application adapter-directory override at the boundary."""
        values = os.environ if environment is None else environment
        value = values.get("OPENLIBR_AGENT_DIR")
        return Path(value) if value else Path.home() / ".agents" / "adapter"

    @staticmethod
    def defaults(
        implementations: Mapping[str, type] | None = None,
    ) -> dict:
        """Return independent defaults, also written in full on first startup.

        An explicit implementation mapping that does not contain ``opencode``
        selects its first product instead of hard-coding a name that the same
        mapping will reject.
        """
        harness = "opencode"
        if implementations is not None and harness not in implementations:
            harness = next(iter(implementations), None)
        return {
            "harness": harness,
            "model": None,
            "paths": {
                "library": str(Path.home() / ".config" / "openlibr" / "library"),
                "workspace": None,
                "alwaysOn": None,
                "temporary": "tmp",
                "artifacts": "artifacts",
                "logs": "logs",
                "state": "state.json",
            },
            "logging": {"level": "INFO"},
        }

    @classmethod
    def load(
        cls, configFile: str | Path | None = None, *,
        implementations: Mapping[str, type] | None = None,
    ) -> "Config":
        location = (
            Path(configFile) if configFile is not None
            else Path.home() / ".config" / "openlibr" / "config.json"
        )
        if not location.exists():
            values = cls.defaults(implementations)
            cls(
                location, values, implementations=implementations,
            )._write(createOnly=True)
        try:
            values = json.loads(
                location.read_text(encoding="utf-8"),
                parse_constant=cls._invalidConstant,
            )
            return cls(location, values, implementations=implementations)
        except (ValueError, TypeError) as error:
            raise ValueError(f"Invalid OpenLibr configuration {location}: {error}") from error

    @staticmethod
    def revision(configFile: str | Path) -> str | None:
        """Return the raw file sha256, or None when the configuration is absent."""
        try:
            data = Path(configFile).read_bytes()
        except FileNotFoundError:
            return None
        return hashlib.sha256(data).hexdigest()

    @staticmethod
    @contextmanager
    def lockFile(configFile: str | Path):
        """Hold a nonblocking exclusive lock beside one configuration path."""
        path = Path(configFile)
        lockFile = path.with_name(f".{path.name}.lock")
        lockFile.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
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
        return self._config_file

    @property
    def configDirectory(self) -> Path:
        return self._config_file.parent

    @property
    def implementations(self) -> dict[str, type]:
        """Return the explicit harness mapping this configuration validates."""
        return dict(self._implementations)

    @property
    def harness(self) -> str | None:
        """Return the OpenLibr-selected adapter product name, if any."""
        return self._values["harness"]

    def harnessImplementation(self, implementations: Mapping[str, type] | None = None) -> type:
        """Return the selected implementation from the application's product catalogue."""
        if self.harness is None:
            raise ValueError("OpenLibr harness is not configured")
        products = self._implementations if implementations is None else implementations
        impl = products.get(self.harness)
        if not isinstance(impl, type):
            raise ValueError(f"Unknown OpenLibr harness: {self.harness}")
        return impl

    @property
    def model(self) -> str | None:
        """Return the OpenLibr-owned default model selector, if any."""
        return self._values["model"]

    def toDict(self) -> dict:
        return deepcopy(self._values)

    def getPath(self, name: str) -> Path | None:
        """Return the configured path as a plain ``Path`` value.

        The configured spelling is preserved: relative values stay relative and
        ``~`` is not expanded. Only an explicit ``ensureDirectory`` creates a
        resource directory.
        """
        if name not in self._values["paths"]:
            raise KeyError(f"Unknown resource path: {name}")
        value = self._values["paths"][name]
        if value is None:
            return None
        return Path(value)

    def ensureDirectory(self, name: str) -> Path:
        """Create a named resource directory only when explicitly requested."""
        path = self.getPath(name)
        if path is None:
            raise ValueError(f"Resource path is not configured: paths.{name}")
        path.mkdir(parents=True, exist_ok=True)
        return path

    def getLoggingSettings(self) -> dict:
        return deepcopy(self._values["logging"])

    def update(
        self, patch: dict, *,
        implementations: Mapping[str, type] | None = None,
    ) -> None:
        """Merge object keys, replace scalar/list values, then validate atomically.

        ``implementations`` optionally replaces the explicit harness mapping used
        for this and subsequent validation; omitting it keeps the loaded mapping.
        """
        mapping = (
            self._implementations
            if implementations is None else dict(implementations)
        )
        candidate = self._merge(self._values, patch)
        validated = self._validate(candidate, mapping)
        self._implementations = dict(mapping)
        self._values = validated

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
    def _invalidConstant(value: str):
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

    def _validate(
        self, values: dict,
        implementations: Mapping[str, type] | None = None,
    ) -> dict:
        mapping = (
            self._implementations
            if implementations is None else implementations
        )
        allowed = {"harness", "model", "paths", "logging"}
        removed = set(values) & {
            "defaultHarness", "harnesses", "environment", "executionEnvironment",
        }
        if removed:
            raise ValueError(
                "Agent-owned configuration sections are no longer stored in "
                f"{sorted(removed)}; keep the selected adapter name in harness, "
                f"Agent configuration lives at {Config._agentConfigFile()}, "
                "supply workspace, environment and exec as assembly-time runtime "
                "inputs, and keep business paths, logging and the default model "
                "here; the original file is not rewritten automatically"
            )
        if set(values) != allowed:
            raise ValueError(f"unknown or missing configuration sections: {set(values) ^ allowed}")
        harness = values["harness"]
        if harness is not None:
            if not isinstance(harness, str) or not harness.strip() or "\0" in harness:
                raise ValueError("harness must be a nonempty adapter name or null")
            if harness not in mapping:
                candidates = sorted(mapping)
                raise ValueError(
                    f"unknown harness {harness!r}; available harnesses: "
                    f"{candidates}"
                )
        # Reject non-JSON objects and non-finite numbers, including update() input.
        json.dumps(values, allow_nan=False)
        for section in ("paths", "logging"):
            if not isinstance(values[section], dict):
                raise ValueError(f"{section} must be an object")
        removedPaths = set(values["paths"]) & {
            "workDirectory", "opencodeConfig", "opencodeDatabase",
            "opencodeAlwaysOn",
        }
        if removedPaths:
            raise ValueError(
                "Agent-owned resource paths are no longer stored in "
                f"paths {sorted(removedPaths)}; pass runtime workspace and "
                "environment inputs at assembly time, then retry. The "
                "original file is not rewritten automatically"
            )
        model = values["model"]
        if model is not None and (
            not isinstance(model, str) or not model.strip() or "\0" in model
        ):
            raise ValueError("model must be a nonempty selector string or null")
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
        return values
