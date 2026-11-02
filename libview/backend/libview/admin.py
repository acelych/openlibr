"""Explicit configuration, environment and library administration.

Management writes reuse OpenLibr's Config, RunLog and KnowledgeLibrary
primitives. LibView projects redacted values and field-level errors; it never
returns native configuration or authentication material.
"""

from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys

from openlibr.agent.harness.entry.opencode import OpenCodeConfig
from openlibr.agent.harness.native import NativeConfig
from openlibr.agent.harness.native.runtime import TRANSPORT_PATH

from openlibr.pipeline import environmentPolicyFromConfig, openCodeNativePaths
from openlibr.config import Config, ConfigBusyError
from openlibr.logging import (
    RunAlreadyActive,
    RunCheckpointConflict,
    RunLog,
    RunLogError,
)
from openlibr.storage.library import (
    KnowledgeLibrary,
    LibraryBusyError,
    LibraryGitError,
    LibraryManagementError,
)

from .monitor import ApiError, MonitorService
from .library import GitMetadata, GitUnavailable
from .runs import ConfigBinding, loadConfig
from .system import SystemProbe


_TOP_LEVEL_PATCH_KEYS = {
    "defaultHarness", "harnesses", "paths", "logging", "environment",
    "executionEnvironment",
}
_EDITABLE_PATHS = {"library", "opencodeConfig"}
# Descriptor options backed by dedicated paths/environment mappings. Exposing
# them through harnesses.<name> would create a second storage source.
_STRUCTURED_HARNESS_OPTIONS = {
    "configFile", "database", "alwaysOnFile", "workDirectory", "environment",
}
_KNOWLEDGE_FILES = ("tag.jsonl", "fact.jsonl", "deriv.jsonl")
_LIBRARY_ENTRIES = {*_KNOWLEDGE_FILES, ".git", ".openlibr.lock"}
_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._:+-]*$")
_SENSITIVE_NAME = re.compile(
    r"(token|secret|password|passwd|credential|api[-_]?key|access[-_]?key|"
    r"private[-_]?key|auth)",
    re.IGNORECASE,
)
_REDACTED_PLACEHOLDER = re.compile(r"^(?:\*{3,}|<redacted>)$", re.IGNORECASE)
_CHECK_STATUSES = {"ready", "missing", "unsupported", "unavailable"}
_VERSION = re.compile(r"\b(\d+)\.(\d+)\.(\d+)\b")
_QUOTED_TEXT = re.compile(r"'[^']*'|\"[^\"]*\"")
_ENVIRONMENT_PATH = re.compile(r"^(?:environment|harnesses\.[^.]+\.environment)$")
_NATIVE_REQUIRED = ("model", "baseUrl")


def _sanitizedMessage(error: object, limit: int = 200) -> str:
    text = " ".join(str(error).split())
    text = _QUOTED_TEXT.sub("'?'", text)
    return text[:limit]


def _supportedVersion(description: str) -> str | None:
    match = _VERSION.search(description or "")
    return match.group(0) if match is not None else None


def _isEnvironmentPath(path: str) -> bool:
    return _ENVIRONMENT_PATH.fullmatch(path) is not None


def _redactEnvironment(values: dict, prefix: str, fields: list[str]) -> dict:
    result: dict = {}
    for key, value in values.items():
        path = f"{prefix}.{key}"
        if isinstance(value, dict):
            result[key] = _redactEnvironment(value, path, fields)
        else:
            fields.append(path)
            result[key] = None
    return result


def _redactSequence(values: list, prefix: str, fields: list[str]) -> list:
    result: list = []
    for index, value in enumerate(values):
        path = f"{prefix}.{index}"
        if isinstance(value, dict):
            result.append(_redact(value, path, fields))
        elif isinstance(value, list):
            result.append(_redactSequence(value, path, fields))
        else:
            result.append(deepcopy(value))
    return result


def _redact(values: dict, prefix: str = "", fields: list[str] | None = None) -> dict:
    """Return a copy with environment values and credential-like fields nulled."""
    fields = [] if fields is None else fields
    result: dict = {}
    for key, value in values.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if _SENSITIVE_NAME.search(str(key)):
            fields.append(path)
            result[key] = None
            continue
        if isinstance(value, dict):
            result[key] = (
                _redactEnvironment(value, path, fields)
                if _isEnvironmentPath(path)
                else _redact(value, path, fields)
            )
        elif isinstance(value, list):
            result[key] = _redactSequence(value, path, fields)
        else:
            result[key] = deepcopy(value)
    return result


def _rejectEnvironmentPlaceholders(environment: dict, prefix: str) -> None:
    for scope, values in environment.items():
        if not isinstance(values, dict):
            continue
        for name, value in values.items():
            if value is None or (
                isinstance(value, str) and _REDACTED_PLACEHOLDER.fullmatch(value)
            ):
                raise ApiError(
                    400,
                    f"{prefix}.{scope}.{name} must be omitted, not sent as a "
                    "redacted placeholder",
                )


def _nativeSettingsValues(settings: dict) -> dict:
    values = deepcopy(settings)
    workDirectory = values.get("workDirectory")
    if workDirectory is None:
        values.pop("workDirectory", None)
    else:
        if not isinstance(workDirectory, (str, Path)) or not str(workDirectory):
            raise ValueError("workDirectory must be a nonempty path string or Path")
        values["workDirectory"] = Path(workDirectory).expanduser()
    return values


def _nativeConfig(settings: dict) -> NativeConfig:
    return NativeConfig(**_nativeSettingsValues(settings))


def _overlaps(first: Path, second: Path) -> bool:
    return first == second or first in second.parents or second in first.parents


def _modelIdentifiers(text: str) -> list[str]:
    models: set[str] = set()
    for line in text.splitlines():
        token = line.strip().split()[0] if line.strip() else ""
        if token and _MODEL_ID.fullmatch(token):
            models.add(token)
    return sorted(models)


def _bounded(
    command: list[str], timeout: float, env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=dict(os.environ) if env is None else env,
    )


def _firstLine(text: str, limit: int = 200) -> str:
    for line in text.splitlines():
        cleaned = "".join(character for character in line if character.isprintable())
        if cleaned:
            return cleaned[:limit]
    return ""


class AdminService:
    """Project and edit one configuration already bound by the monitor."""

    def __init__(self, monitor: MonitorService) -> None:
        self._monitor = monitor
        self._probe = SystemProbe()

    # ------------------------------------------------------------- settings
    def _binding(self) -> ConfigBinding:
        return self._monitor.binding()

    @staticmethod
    def _safeConfig(binding: ConfigBinding) -> Config:
        if binding.config is not None:
            return binding.config
        return Config(binding.path, Config.defaults())

    @staticmethod
    def _harnessViews() -> list[dict]:
        from openlibr.agent.harness.entry import registry

        return sorted(
            (
                {"name": descriptor.name, "description": descriptor.description}
                for descriptor in registry.descriptors()
            ),
            key=lambda item: item["name"],
        )

    def _stateFacts(self, binding: ConfigBinding) -> tuple[bool, str | None, bool | None]:
        if binding.config is None or binding.statePath is None:
            return False, None, None
        statePath = binding.statePath
        snapshot = None
        problem = None
        if statePath.exists():
            try:
                snapshot = RunLog.readSnapshot(statePath)
            except RunCheckpointConflict:
                problem = "The run state checkpoint is invalid"
            except (OSError, ValueError, TypeError):
                problem = "The run state file could not be read"
        lockHeld = None
        try:
            liveness = self._probe.observeOwner(statePath, snapshot, binding)
            lockHeld = liveness.get("lockHeld")
        except Exception:  # observation must not make settings unusable
            lockHeld = None
        checkpoint = snapshot.get("checkpoint") if isinstance(snapshot, dict) else None
        return checkpoint is not None, problem, lockHeld

    def _libraryView(self, binding: ConfigBinding, config: Config) -> tuple[dict, str | None]:
        path = config.getPath("library")
        view = {
            "path": None if path is None else str(path),
            "exists": False,
            "counts": None,
            "git": False,
            "checkpointPresent": False,
        }
        if path is None:
            return view, None
        rawValue = config.toDict()["paths"].get("library")
        if isinstance(rawValue, str):
            try:
                self._assertNoSymlink(self._configuredPath(config, rawValue))
            except ApiError as error:
                return view, error.message
        problem = None
        try:
            if path.is_symlink():
                return view, "The configured library path is a symlink"
            if path.exists() and not path.is_dir():
                return view, "The configured library path is not a directory"
            if not path.exists():
                return view, None
            entries = list(path.iterdir())
        except OSError:
            return view, "The configured library path could not be inspected"
        names = {entry.name for entry in entries}
        view["exists"] = bool(names & set(_KNOWLEDGE_FILES)) or ".git" in names
        if view["exists"]:
            view["counts"] = self._monitor.libraryCounts(binding)
            try:
                view["git"] = GitMetadata(path).ownRoot()
            except GitUnavailable:
                view["git"] = False
        if names - _LIBRARY_ENTRIES:
            problem = "The library directory contains entries outside the knowledge library"
        elif any(entry.is_symlink() for entry in entries):
            problem = "The library directory contains a symlink"
        return view, problem

    def settings(self) -> dict:
        binding = self._binding()
        if not binding.available and not binding.missing:
            raise ApiError(
                422,
                _sanitizedMessage(binding.error or "The OpenLibr configuration is invalid"),
            )
        config = self._safeConfig(binding)
        raw = config.toDict()
        redactedFields: list[str] = []
        values = _redact(raw, "", redactedFields)
        library, libraryProblem = self._libraryView(binding, config)
        checkpointPresent = False
        blocked: list[str] = []
        if binding.config is not None:
            checkpointPresent, stateProblem, lockHeld = self._stateFacts(binding)
            library["checkpointPresent"] = checkpointPresent
            if stateProblem is not None:
                blocked.append(stateProblem)
            if checkpointPresent:
                blocked.append("An unfinished run checkpoint is retained")
            if lockHeld:
                blocked.append("An OpenLibr run currently holds the state lock")
        writable = True
        if not binding.missing and not binding.available:
            writable = False
        if binding.available:
            try:
                if not os.access(config.configDirectory, os.W_OK):
                    writable = False
                    blocked.append("The configuration directory is not writable")
            except OSError:
                writable = False
                blocked.append("The configuration directory is not writable")
        elif binding.missing:
            parent = config.configDirectory
            while not parent.exists() and parent != parent.parent:
                parent = parent.parent
            if not parent.exists() or not os.access(parent, os.W_OK):
                writable = False
                blocked.append("The configuration parent directory is not writable")
        if blocked:
            writable = False
        libraryBlocked = [*blocked]
        if binding.missing:
            libraryBlocked.append("The configuration does not exist")
        elif not binding.available:
            libraryBlocked.append("The OpenLibr configuration is invalid")
        if libraryProblem is not None:
            libraryBlocked.append(libraryProblem)
        if library["path"] is None:
            libraryBlocked.append("paths.library is not configured")
        library["writable"] = not libraryBlocked
        library["blockedReason"] = "; ".join(libraryBlocked) if libraryBlocked else None
        return {
            "configPath": str(binding.path),
            "exists": binding.available,
            "revision": binding.sourceRevision,
            "values": values,
            "redactedFields": redactedFields,
            "harnesses": self._harnessViews(),
            "library": library,
            "writable": writable,
            "blockedReason": "; ".join(blocked) if blocked else None,
        }

    # --------------------------------------------------------- config write
    @staticmethod
    def _rejectUnknown(body: dict, allowed: set[str]) -> None:
        unknown = set(body) - allowed
        if unknown:
            raise ApiError(400, f"Unsupported request fields: {sorted(unknown)}")

    @staticmethod
    def _patchProblem(message: str) -> str:
        lowered = message.lower()
        for field in (
            "defaultHarness", "harnesses", "paths", "logging", "environment",
            "executionEnvironment",
        ):
            if field.lower() in lowered:
                return field
        return "configuration"

    @staticmethod
    def _editableHarnessOptions(descriptor) -> dict:
        """Transport options this adapter accepts, excluding dedicated mappings."""
        return {
            option.name: option
            for option in descriptor.options
            if option.name not in _STRUCTURED_HARNESS_OPTIONS
        }

    def _validatePatch(self, config: Config, patch: dict) -> Config:
        if not isinstance(patch, dict):
            raise ApiError(400, "patch must be a JSON object")
        unknown = set(patch) - _TOP_LEVEL_PATCH_KEYS
        if unknown:
            raise ApiError(400, f"Unsupported configuration fields: {sorted(unknown)}")
        if isinstance(patch.get("paths"), dict):
            unknownPaths = set(patch["paths"]) - _EDITABLE_PATHS
            if unknownPaths:
                raise ApiError(
                    400,
                    "Only paths.library and paths.opencodeConfig are editable: "
                    + ", ".join(sorted(unknownPaths)),
                )
        environment = patch.get("environment")
        if isinstance(environment, dict):
            _rejectEnvironmentPlaceholders(environment, "environment")
        harnesses = patch.get("harnesses")
        if isinstance(harnesses, dict):
            from openlibr.agent.harness.entry import registry

            registered = {item["name"] for item in self._harnessViews()}
            for name, settings in harnesses.items():
                if name not in registered:
                    raise ApiError(400, f"harnesses.{name} is not a registered harness")
                if not isinstance(settings, dict):
                    raise ApiError(400, f"harnesses.{name} must be an object")
                settingsEnvironment = settings.get("environment")
                if isinstance(settingsEnvironment, dict):
                    _rejectEnvironmentPlaceholders(
                        settingsEnvironment, f"harnesses.{name}.environment",
                    )
                allowed = set(self._editableHarnessOptions(registry.get(name)))
                unknownSettings = set(settings) - allowed
                if unknownSettings:
                    raise ApiError(
                        400,
                        f"harnesses.{name} contains unsupported fields: "
                        + ", ".join(sorted(unknownSettings)),
                    )
        candidate = Config(config.configFile, config.toDict())
        try:
            candidate.update(patch)
        except (ValueError, TypeError, KeyError) as error:
            field = self._patchProblem(str(error))
            raise ApiError(422, f"Invalid {field}: {_sanitizedMessage(error)}") from None
        try:
            environmentPolicyFromConfig(candidate)
        except (ValueError, TypeError, KeyError, OSError):
            raise ApiError(422, "Invalid executionEnvironment settings") from None
        if isinstance(harnesses, dict):
            self._validateHarnessSettings(candidate, harnesses)
        if "defaultHarness" in patch:
            self._validateHarnessSettings(
                candidate, {candidate.defaultHarness: candidate.getHarnessSettings(candidate.defaultHarness)},
            )
        paths = patch.get("paths")
        if isinstance(paths, dict) and {"library", "opencodeConfig"} & set(paths):
            self._validateLibraryChange(config, candidate)
        return candidate

    @classmethod
    def _validateHarnessSettings(cls, candidate: Config, changed: dict) -> None:
        from openlibr.agent.harness.entry import registry

        for name in changed:
            try:
                descriptor = registry.get(name)
            except KeyError:
                raise ApiError(400, f"harnesses.{name} is not configured") from None
            try:
                settings = candidate.getHarnessSettings(name)
            except KeyError:
                raise ApiError(400, f"harnesses.{name} is not configured") from None
            options = {option.name: option for option in descriptor.options}
            editable = cls._editableHarnessOptions(descriptor)
            # A loaded native configuration may contain runtime-owned fields
            # such as environment or workDirectory. They remain writable only
            # through their dedicated mappings, but must not make an otherwise
            # valid configuration unsaveable.
            allowed = set(options) if name == "native" else set(editable)
            unknown = set(settings) - allowed
            if unknown:
                raise ApiError(
                    400,
                    f"harnesses.{name} contains unsupported fields: "
                    + ", ".join(sorted(unknown)),
                )
            for key, value in settings.items():
                try:
                    options[key].validate(value)
                except ValueError as error:
                    raise ApiError(
                        422,
                        f"Invalid harnesses.{name}.{key}: {_sanitizedMessage(error)}",
                    ) from None
            if name == "opencode":
                try:
                    OpenCodeConfig(
                        model=settings.get("model"),
                        executable=settings.get("executable", "opencode"),
                        agent=settings.get("agent", "openlibr"),
                        promptMode=settings.get("promptMode", "append"),
                        permissions=settings.get("permissions"),
                    )
                except (ValueError, TypeError, OSError):
                    raise ApiError(422, f"Invalid harnesses.{name} settings") from None
            elif name == "native":
                missing = [
                    field for field in _NATIVE_REQUIRED
                    if settings.get(field) is None
                ]
                if missing:
                    raise ApiError(
                        422,
                        "Invalid harnesses.native: missing required "
                        + ", ".join(f"harnesses.native.{field}" for field in missing),
                    )
                try:
                    _nativeConfig(settings)
                except (ValueError, TypeError) as error:
                    raise ApiError(
                        422,
                        f"Invalid harnesses.{name} settings: {_sanitizedMessage(error)}",
                    ) from None

    @staticmethod
    def _authResources(config: Config) -> list[Path]:
        home = Path.home()
        resources = [
            home / ".config" / "opencode",
            home / ".config" / "opencode" / "auth.json",
            home / ".local" / "share" / "opencode",
            home / ".local" / "share" / "opencode" / "auth.json",
        ]
        native, _database = openCodeNativePaths(config)
        if native is not None:
            resources.append(native)
        return resources

    @staticmethod
    def _assertNoSymlink(path: Path) -> None:
        for candidate in (*reversed(path.parents), path):
            try:
                info = candidate.lstat()
            except FileNotFoundError:
                continue
            except OSError:
                raise ApiError(400, "The library path could not be inspected") from None
            if stat.S_ISLNK(info.st_mode):
                raise ApiError(400, "The library path contains or is a symlink")
            if candidate != path and not stat.S_ISDIR(info.st_mode):
                raise ApiError(400, "The library path has a non-directory ancestor")

    @staticmethod
    def _assertDedicatedLibrary(path: Path) -> None:
        if not path.exists():
            return
        if path.is_symlink() or not path.is_dir():
            raise ApiError(400, "The library path must be a regular directory")
        for entry in path.iterdir():
            if entry.name not in _LIBRARY_ENTRIES:
                raise ApiError(
                    400,
                    "The library directory contains entries outside the knowledge library",
                )
            if entry.is_symlink():
                raise ApiError(400, "The library directory contains a symlink")

    @staticmethod
    def _configuredPath(config: Config, value: str) -> Path:
        """Anchor a configured path without following its final symlink."""
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = config.configDirectory / path
        return Path(os.path.abspath(path))

    @staticmethod
    def _protectedResources(config: Config) -> list[Path | None]:
        _native, database = openCodeNativePaths(config)
        return [
            config.configFile,
            config.getPath("state"),
            config.getPath("logs"),
            config.getPath("temporary"),
            config.getPath("artifacts"),
            config.getPath("workDirectory"),
            database,
            *AdminService._authResources(config),
        ]

    @classmethod
    def _assertLibraryOverlap(cls, config: Config, path: Path) -> None:
        for resource in cls._protectedResources(config):
            if resource is None:
                continue
            if _overlaps(path, resource):
                raise ApiError(
                    400,
                    "The library path overlaps the configuration, state, logs or "
                    "authentication resources",
                )

    def _validateLibraryChange(self, current: Config, candidate: Config) -> None:
        rawOld = current.toDict()["paths"]["library"]
        rawValue = candidate.toDict()["paths"]["library"]
        oldPath = current.getPath("library")
        newPath = candidate.getPath("library")
        if newPath is None:
            if oldPath is None:
                return
            raise ApiError(422, "paths.library must not be null")
        rawNew = self._configuredPath(candidate, rawValue)
        self._assertLibraryOverlap(candidate, newPath)
        native, _database = openCodeNativePaths(candidate, resolve=False)
        if native is not None and _overlaps(rawNew, native):
            raise ApiError(
                400,
                "The native configuration path and library path overlap",
            )
        if rawOld == rawValue:
            return
        self._assertNoSymlink(rawNew)
        self._assertDedicatedLibrary(newPath)
        if oldPath is not None and _overlaps(newPath, oldPath):
            raise ApiError(400, "The new and old library paths overlap")

    def updateSettings(self, body: dict) -> dict:
        self._rejectUnknown(body, {"revision", "patch"})
        revision = body.get("revision")
        if not isinstance(revision, str) or not revision:
            raise ApiError(400, "revision must be the revision returned by GET settings")
        patch = body.get("patch")
        binding = self._binding()
        if binding.missing:
            raise ApiError(409, "The configuration does not exist; create it first")
        if not binding.available:
            raise ApiError(409, "The configuration is invalid and was not modified")
        if binding.sourceRevision != revision:
            raise ApiError(409, "The configuration changed since it was read")
        config = binding.config
        candidate = self._validatePatch(config, patch)
        try:
            with RunLog.maintenance(config):
                try:
                    candidate.save(expectedRevision=revision)
                except ConfigBusyError:
                    raise ApiError(
                        409, "The configuration is being changed by another writer",
                    ) from None
                except (ValueError, RuntimeError, OSError) as error:
                    if Config.revision(config.configFile) != revision:
                        raise ApiError(
                            409, "The configuration changed since it was read",
                        ) from None
                    raise ApiError(500, f"Configuration could not be saved: {error}") from None
        except (RunAlreadyActive, RunCheckpointConflict, RunLogError, BlockingIOError):
            raise ApiError(
                409, "An OpenLibr run is active or a checkpoint is retained",
            ) from None
        self._monitor.invalidateAll()
        return self.settings()

    def createConfig(self, body: dict) -> dict:
        self._rejectUnknown(body, {"revision"})
        if body.get("revision") is not None:
            raise ApiError(400, "revision must be null when creating a configuration")
        binding = self._binding()
        location = binding.path
        defaults = Config(location, Config.defaults())
        try:
            with Config.lockFile(location):
                if location.exists():
                    raise ApiError(409, "A configuration already exists")
                try:
                    with RunLog.maintenance(defaults):
                        Config.load(location)
                except (RunAlreadyActive, RunCheckpointConflict, RunLogError, BlockingIOError):
                    raise ApiError(
                        409, "An OpenLibr run is active or a checkpoint is retained",
                    ) from None
        except (ApiError, BlockingIOError):
            raise
        except ConfigBusyError:
            raise ApiError(
                409, "The configuration is being changed by another writer",
            ) from None
        except ValueError:
            raise ApiError(
                409, "A configuration appeared but is invalid; it was not replaced",
            ) from None
        except OSError as error:
            raise ApiError(500, f"Configuration could not be created: {error}") from None
        self._monitor.invalidateAll()
        return self.settings()

    # ------------------------------------------------------------- checks
    @staticmethod
    def _check(name: str, status: str, detail: str) -> dict:
        if status not in _CHECK_STATUSES:
            status = "unavailable"
        return {"name": name, "status": status, "detail": detail}

    @staticmethod
    def _versionCheck(
        name: str, executable: str, supported: str | None = None,
    ) -> dict:
        resolved = shutil.which(executable)
        if resolved is None:
            return AdminService._check(name, "missing", f"Executable not found: {executable}")
        try:
            result = _bounded([resolved, "--version"], 5.0)
        except subprocess.TimeoutExpired:
            return AdminService._check(name, "unavailable", "Version probe timed out")
        except (OSError, ValueError) as error:
            return AdminService._check(
                name, "unavailable", f"Version probe failed: {type(error).__name__}",
            )
        if result.returncode != 0:
            return AdminService._check(
                name, "unavailable", f"Version probe exited with status {result.returncode}",
            )
        version = _firstLine(result.stdout) or _firstLine(result.stderr) or "version unknown"
        if supported is not None:
            match = _VERSION.search(version)
            if match is None:
                return AdminService._check(
                    name, "unavailable", "The detected version could not be determined",
                )
            detected = match.group(0)
            if detected != supported:
                return AdminService._check(
                    name, "unsupported",
                    f"Detected {detected}; supported version is {supported}",
                )
        return AdminService._check(name, "ready", version)

    @staticmethod
    def _pathCheck(name: str, path: Path | None, kind: str) -> dict:
        if path is None:
            return AdminService._check(name, "unsupported", "The path is not configured")
        if path.is_symlink():
            return AdminService._check(name, "unavailable", "The path is a symlink")
        target = path
        if kind == "file":
            target = path.parent
        if path.exists() and kind == "file" and not path.is_file():
            return AdminService._check(name, "unavailable", "The path is not a regular file")
        if path.exists() and kind == "directory" and not path.is_dir():
            return AdminService._check(name, "unavailable", "The path is not a directory")
        if target.exists() and not os.access(target, os.W_OK):
            return AdminService._check(name, "unavailable", "The path is not writable")
        if target.exists():
            return AdminService._check(name, "ready", "Available")
        parent = target
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        if parent.exists() and os.access(parent, os.W_OK):
            return AdminService._check(name, "ready", "Will be created on first use")
        return AdminService._check(name, "unavailable", "The parent directory is not writable")

    @staticmethod
    def _nativeConfigCheck(config: Config) -> dict:
        path, _database = openCodeNativePaths(config, resolve=False)
        if path is None:
            return AdminService._check(
                "sandbox.nativeConfig", "unsupported",
                "No native OpenCode configuration is configured",
            )
        if path.is_symlink():
            return AdminService._check(
                "sandbox.nativeConfig", "unavailable",
                "The native OpenCode configuration is a symlink",
            )
        try:
            if not path.exists():
                return AdminService._check(
                    "sandbox.nativeConfig", "missing",
                    "The native OpenCode configuration file is missing",
                )
            if not path.is_file():
                return AdminService._check(
                    "sandbox.nativeConfig", "unavailable",
                    "The native OpenCode configuration is not a regular file",
                )
            if not os.access(path, os.R_OK):
                return AdminService._check(
                    "sandbox.nativeConfig", "unavailable",
                    "The native OpenCode configuration is not readable",
                )
        except OSError:
            return AdminService._check(
                "sandbox.nativeConfig", "unavailable",
                "The native OpenCode configuration could not be inspected",
            )
        return AdminService._check(
            "sandbox.nativeConfig", "ready",
            "The native OpenCode configuration file is readable",
        )

    @staticmethod
    def _nativeHarnessCheck(
        config: Config, settings: dict, policy: object | None,
    ) -> dict:
        name = "harness.native"
        missing = [
            field for field in _NATIVE_REQUIRED if settings.get(field) is None
        ]
        if missing:
            return AdminService._check(
                name, "missing",
                "Required native settings are missing: "
                + ", ".join(f"harnesses.native.{field}" for field in missing),
            )
        try:
            native = _nativeConfig(settings)
        except (ValueError, TypeError) as error:
            return AdminService._check(
                name, "unavailable",
                f"Invalid native settings: {_sanitizedMessage(error)}",
            )
        if not TRANSPORT_PATH.is_file():
            return AdminService._check(
                name, "unavailable", "The native HTTP worker resource is missing",
            )
        if native.apiKeyEnv is not None:
            effective: dict[str, str] = {
                variable: os.environ[variable]
                for variable in getattr(policy, "inheritEnvironment", ())
                if variable in os.environ
            }
            harnessEnvironment = settings.get("environment")
            if isinstance(harnessEnvironment, dict):
                effective.update(harnessEnvironment)
            effective.update(config.getEnvironment("native"))
            if not effective.get(native.apiKeyEnv):
                return AdminService._check(
                    name, "missing",
                    "Declared API key environment variable is missing or empty: "
                    + native.apiKeyEnv,
                )
        return AdminService._check(
            name, "ready",
            "Native settings, Python HTTP worker and declared environment are valid; "
            "no model request was made",
        )

    def checks(self) -> dict:
        binding = self._binding()
        if not binding.available and not binding.missing:
            raise ApiError(
                422,
                _sanitizedMessage(binding.error or "The OpenLibr configuration is invalid"),
            )
        config = self._safeConfig(binding)
        checks: list[dict] = []
        if sys.version_info >= (3, 11):
            checks.append(self._check(
                "python", "ready", f"Python {sys.version_info.major}.{sys.version_info.minor}",
            ))
        else:
            checks.append(self._check(
                "python", "unsupported", "Python 3.11 or newer is required",
            ))
        checks.append(self._versionCheck("git", "git"))
        try:
            policy = environmentPolicyFromConfig(config)
        except (ValueError, TypeError, KeyError, OSError):
            policy = None
        from openlibr.agent.harness.entry import registry

        selected = config.defaultHarness
        try:
            descriptor = registry.get(selected)
        except KeyError:
            descriptor = None
        try:
            settings = config.getHarnessSettings(selected)
        except KeyError:
            settings = None
        if descriptor is None:
            checks.append(self._check(
                f"harness.{selected}", "unavailable",
                "The selected harness is not registered",
            ))
        elif selected == "native":
            if settings is None:
                checks.append(self._check(
                    "harness.native", "missing",
                    "The selected native harness is not configured",
                ))
            else:
                checks.append(self._nativeHarnessCheck(config, settings, policy))
        else:
            settings = settings or {}
            executable = settings.get("executable")
            if not isinstance(executable, str) or not executable:
                executable = selected
            result = self._versionCheck(
                f"harness.{selected}",
                executable,
                _supportedVersion(descriptor.description),
            )
            if result["status"] == "ready":
                result["detail"] += "; version check only, no model request was made"
            checks.append(result)
        if policy is None:
            checks.append(self._check(
                "executionEnvironment", "unavailable", "The execution environment is invalid",
            ))
        else:
            checks.append(self._check(
                "executionEnvironment", "ready",
                f"Mode {policy.mode}, network {'enabled' if policy.network else 'disabled'}",
            ))
        if policy is not None:
            if policy.mode == "sandbox":
                checks.append(self._versionCheck("bwrap", policy.backendExecutable))
            else:
                checks.append(self._check(
                    "bwrap", "unsupported", "Host mode does not use a sandbox backend",
                ))
            required = [
                *policy.readOnlyPaths,
                *(binding.source for binding in policy.bindings if not binding.writable),
            ]
            missingPaths = [path for path in required if not path.exists()]
            if missingPaths:
                checks.append(self._check(
                    "sandbox.paths", "missing",
                    f"{len(missingPaths)} configured sandbox source path(s) are missing",
                ))
            else:
                checks.append(self._check(
                    "sandbox.paths", "ready", "Configured sandbox source paths are available",
                ))
        else:
            checks.append(self._check("bwrap", "unavailable", "Sandbox policy is invalid"))
            checks.append(self._check(
                "sandbox.paths", "unavailable", "Sandbox policy is invalid",
            ))
        if config.defaultHarness == "opencode":
            nativeCheck = self._nativeConfigCheck(config)
            checks.append(nativeCheck)
        if (
            policy is not None and policy.mode == "sandbox"
            and config.defaultHarness == "opencode"
        ):
            try:
                settings = config.getHarnessSettings(config.defaultHarness)
            except KeyError:
                settings = {}
            model = settings.get("model")
            if model is not None:
                checks.append(self._check(
                    "sandbox.model", "ready", "An explicit model is configured",
                ))
            elif nativeCheck["status"] == "ready":
                checks.append(self._check(
                    "sandbox.model", "ready",
                    "The readable native configuration supplies the default model",
                ))
            elif nativeCheck["status"] == "unsupported":
                checks.append(self._check(
                    "sandbox.model", "unsupported",
                    "Sandboxed native default model needs paths.opencodeConfig",
                ))
            else:
                checks.append(self._check(
                    "sandbox.model", "unavailable",
                    "The configured native OpenCode configuration is not usable",
                ))
        checks.append(self._pathCheck("path.config", config.configDirectory, "directory"))
        checks.append(self._pathCheck("path.library", config.getPath("library"), "directory"))
        checks.append(self._pathCheck("path.state", config.getPath("state"), "file"))
        checks.append(self._pathCheck("path.logs", config.getPath("logs"), "directory"))
        checks.append(self._pathCheck("path.temporary", config.getPath("temporary"), "directory"))
        checks.append(self._pathCheck("path.artifacts", config.getPath("artifacts"), "directory"))
        return {"checks": checks}

    # ------------------------------------------------------------- models
    @staticmethod
    def _modelsEnvironment(config: Config, harness: str) -> dict[str, str]:
        environment = dict(os.environ)
        environment.update(config.getEnvironment(harness))
        native, _database = openCodeNativePaths(config, environment, harness)
        if native is not None:
            environment["OPENCODE_CONFIG"] = str(native)
        return environment

    def models(self, harness: str | None) -> dict:
        if not harness:
            raise ApiError(400, "harness is required")
        binding = self._binding()
        if not binding.available and not binding.missing:
            raise ApiError(
                422,
                _sanitizedMessage(binding.error or "The OpenLibr configuration is invalid"),
            )
        registered = {item["name"] for item in self._harnessViews()}
        if harness not in registered:
            raise ApiError(404, f"Harness is not registered: {harness}")
        if harness != "opencode":
            return {
                "harness": harness,
                "available": False,
                "models": [],
                "reason": "This harness has no native model query",
            }
        config = self._safeConfig(binding)
        try:
            settings = config.getHarnessSettings(harness)
        except KeyError:
            settings = {}
        executable = settings.get("executable")
        if not isinstance(executable, str) or not executable:
            executable = harness
        resolved = shutil.which(executable)
        if resolved is None:
            return {
                "harness": harness,
                "available": False,
                "models": [],
                "reason": "The harness executable was not found",
            }
        try:
            result = _bounded(
                [resolved, "models"], 10.0,
                self._modelsEnvironment(config, harness),
            )
        except subprocess.TimeoutExpired:
            return {
                "harness": harness,
                "available": False,
                "models": [],
                "reason": "The native model query timed out",
            }
        except (OSError, ValueError) as error:
            return {
                "harness": harness,
                "available": False,
                "models": [],
                "reason": f"The native model query failed: {type(error).__name__}",
            }
        if result.returncode != 0:
            return {
                "harness": harness,
                "available": False,
                "models": [],
                "reason": f"The native model query exited with status {result.returncode}",
            }
        return {
            "harness": harness,
            "available": True,
            "models": _modelIdentifiers(result.stdout),
            "reason": None,
        }

    # ------------------------------------------------------------ library
    @staticmethod
    def _revisionUnderLock(location: Path, revision: object) -> Config:
        if not isinstance(revision, str) or not revision:
            raise ApiError(400, "revision must be the revision returned by GET settings")
        if not location.exists():
            raise ApiError(409, "The configuration does not exist")
        binding = loadConfig(location)
        if not binding.available:
            raise ApiError(409, "The configuration is invalid and was not modified")
        if binding.sourceRevision != revision:
            raise ApiError(409, "The configuration changed since it was read")
        return binding.config

    def _libraryOperation(self, body: dict, confirmation: bool) -> dict:
        allowed = {"revision", "confirmation"} if confirmation else {"revision"}
        self._rejectUnknown(body, allowed)
        revision = body.get("revision")
        binding = self._binding()
        location = binding.path
        if binding.missing:
            raise ApiError(409, "The configuration does not exist")
        try:
            with Config.lockFile(location):
                config = self._revisionUnderLock(location, revision)
                libraryPath = config.getPath("library")
                if libraryPath is None:
                    raise ApiError(422, "paths.library is not configured")
                rawValue = config.toDict()["paths"]["library"]
                self._assertNoSymlink(self._configuredPath(config, rawValue))
                if confirmation:
                    expected = body.get("confirmation")
                    if not isinstance(expected, str) or expected != str(libraryPath):
                        raise ApiError(
                            400,
                            "confirmation must equal the resolved current library path",
                        )
                self._assertNoSymlink(libraryPath)
                self._assertDedicatedLibrary(libraryPath)
                self._assertLibraryOverlap(config, libraryPath)
                try:
                    with RunLog.maintenance(config):
                        if confirmation:
                            result = KnowledgeLibrary.reset(libraryPath)
                        else:
                            result = KnowledgeLibrary.initialize(libraryPath)
                except (RunAlreadyActive, RunCheckpointConflict, RunLogError, BlockingIOError):
                    raise ApiError(
                        409, "An OpenLibr run is active or a checkpoint is retained",
                    ) from None
        except (ApiError, BlockingIOError):
            raise
        except ConfigBusyError:
            raise ApiError(
                409, "The configuration is being changed by another writer",
            ) from None
        except LibraryBusyError as error:
            raise ApiError(409, str(error)) from None
        except LibraryManagementError as error:
            raise ApiError(409, f"Library operation refused: {error}") from None
        except LibraryGitError as error:
            raise ApiError(500, f"Library operation failed: {error}") from None
        except ValueError as error:
            raise ApiError(409, f"Library operation refused: {error}") from None
        except OSError as error:
            raise ApiError(500, f"Library operation failed: {error}") from None
        self._monitor.invalidateAll()
        payload = dict(result) if isinstance(result, dict) else {}
        payload["settings"] = self.settings()
        return payload

    def initializeLibrary(self, body: dict) -> dict:
        return self._libraryOperation(body, confirmation=False)

    def resetLibrary(self, body: dict) -> dict:
        return self._libraryOperation(body, confirmation=True)
