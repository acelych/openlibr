"""Build-time environment policy and invocation-owned resource lifetimes."""

from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Mapping
from uuid import uuid4


class EnvironmentUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class PathBinding:
    source: Path
    target: str | None = None
    writable: bool = False


@dataclass(frozen=True)
class EnvironmentRequirements:
    """Resources declared by a runtime, not guessed from its vendor config."""

    workDirectory: Path | None = None
    executable: str | None = None
    readOnlyPaths: tuple[Path, ...] = ()
    statePaths: Mapping[str, Path] = field(default_factory=dict)
    environment: Mapping[str, str] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class EnvironmentPolicy:
    mode: str = "sandbox"
    backendExecutable: str = "bwrap"
    tempRoot: Path = field(default_factory=lambda: Path.home() / ".config/openlibr/tmp")
    artifactDirectory: Path = field(default_factory=lambda: Path.home() / ".config/openlibr/artifacts")
    workspaceAccess: str = "read-only"
    inheritEnvironment: tuple[str, ...] = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ")
    readOnlyPaths: tuple[Path, ...] = ()
    writablePaths: tuple[Path, ...] = ()
    bindings: tuple[PathBinding, ...] = ()
    protectedRoots: tuple[Path, ...] = ()
    runtimePaths: tuple[Path, ...] = tuple(Path(path) for path in (
        "/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc/ssl/certs",
        "/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf", "/etc/localtime",
    ))
    network: bool = True
    persistSessions: bool = True
    retainOnFailure: bool = False

    def __post_init__(self):
        if self.mode not in {"sandbox", "host"}:
            raise ValueError("Environment mode must be sandbox or host")
        if self.workspaceAccess not in {"none", "read-only", "read-write"}:
            raise ValueError("workspaceAccess must be none, read-only or read-write")
        if not isinstance(self.tempRoot, Path) or not isinstance(self.artifactDirectory, Path):
            raise ValueError("Temporary and artifact resource directories must be configured")
        if not isinstance(self.backendExecutable, str) or not self.backendExecutable:
            raise ValueError("backendExecutable must be a nonempty string")
        for value in (self.network, self.persistSessions, self.retainOnFailure):
            if not isinstance(value, bool):
                raise ValueError("Environment switches must be booleans")
        if any(not isinstance(name, str) or not name for name in self.inheritEnvironment):
            raise ValueError("inheritEnvironment must contain variable names")
        if not all(isinstance(binding, PathBinding) for binding in self.bindings):
            raise ValueError("bindings must contain PathBinding values")
        for paths in (self.readOnlyPaths, self.writablePaths, self.runtimePaths,
                      self.protectedRoots):
            if not all(isinstance(path, Path) for path in paths):
                raise ValueError("environment paths must be Path values")

    @classmethod
    def fromConfig(cls, config):
        values = config.getExecutionEnvironment()
        allowed = {"mode", "backendExecutable", "workspaceAccess", "inheritEnvironment", "readOnlyPaths", "writablePaths", "bindings", "runtimePaths", "network", "persistSessions", "retainOnFailure"}
        if set(values) - allowed:
            raise ValueError(f"Unknown executionEnvironment settings: {set(values) - allowed}")
        for key in ("readOnlyPaths", "writablePaths"):
            values[key] = tuple(config.resolvePath(path) for path in values[key])
        # Preserve lexical system aliases (/bin, /lib) as guest destinations.
        values["runtimePaths"] = tuple(
            Path(path).expanduser() if Path(path).expanduser().is_absolute()
            else config.configDirectory / path for path in values["runtimePaths"]
        )
        values["inheritEnvironment"] = tuple(values["inheritEnvironment"])
        mounts = []
        for binding in values["bindings"]:
            if not isinstance(binding, dict) or not {"source"} <= set(binding) or set(binding) - {"source", "target", "writable"}:
                raise ValueError("Bindings require source, optional target and writable")
            if not isinstance(binding.get("writable", False), bool):
                raise ValueError("Binding writable must be boolean")
            mounts.append(PathBinding(config.resolvePath(binding["source"]), binding.get("target"), binding.get("writable", False)))
        values["bindings"] = tuple(mounts)
        return cls(tempRoot=config.getPath("temporary"), artifactDirectory=config.getPath("artifacts"), **values)


class ExecutionEnvironment:
    """A build-time binding. The only resource deleted is a run-owned temp root."""

    def __init__(self, policy: EnvironmentPolicy, requirements: EnvironmentRequirements | None = None):
        self.policy = policy
        self.requirements = requirements or EnvironmentRequirements()
        self._backend = None
        for path in (*policy.readOnlyPaths, *(binding.source for binding in policy.bindings if not binding.writable), *self.requirements.readOnlyPaths):
            if not path.exists():
                raise FileNotFoundError(path)
        if self.requirements.workDirectory is not None and not self.requirements.workDirectory.is_dir():
            raise NotADirectoryError(self.requirements.workDirectory)
        static = []
        if self.requirements.workDirectory is not None:
            static.append((self.requirements.workDirectory.resolve(), self.requirements.workDirectory.resolve(), policy.workspaceAccess == "read-write"))
        static.extend((path.resolve(), path.resolve(), False) for path in policy.readOnlyPaths)
        static.extend((path.resolve(), path.resolve(), True) for path in policy.writablePaths)
        static.extend((binding.source.resolve(), Path(binding.target), binding.writable) for binding in policy.bindings if binding.target is not None and "${" not in binding.target)
        targets = {}
        for source, target, writable in static:
            if target in {Path("/"), Path("/proc"), Path("/dev")}:
                raise ValueError(f"Cannot replace sandbox root or devices: {target}")
            if target in targets and targets[target] != (source, writable):
                raise ValueError(f"Conflicting bindings for {target}")
            targets[target] = (source, writable)
        self._executable = None
        if self.requirements.executable:
            value = shutil.which(self.requirements.executable, path=self.requirements.environment.get("PATH", os.environ.get("PATH")))
            if value is None:
                raise EnvironmentUnavailable(f"Executable not found: {self.requirements.executable}")
            self._executable = Path(value).resolve()
        if policy.mode == "sandbox":
            self._backend = shutil.which(policy.backendExecutable)
            if self._backend is None:
                raise EnvironmentUnavailable(f"Sandbox backend not found: {policy.backendExecutable}")
            # This harmless probe tests namespace availability, not the task's
            # filesystem policy. Actual commands start with an empty root.
            probe = subprocess.run(
                [self._backend, "--unshare-user", "--unshare-pid", "--die-with-parent", "--ro-bind", "/", "/", "/bin/true"],
                capture_output=True, text=True, timeout=5,
            )
            if probe.returncode != 0:
                raise EnvironmentUnavailable("Sandbox namespaces unavailable: " + probe.stderr.strip())

    def open(self, invocationId: str) -> "RunEnvironment":
        return RunEnvironment(self, invocationId)


class RunEnvironment:
    def __init__(self, owner: ExecutionEnvironment, invocationId: str):
        self.owner = owner
        self.policy = owner.policy
        self.requirements = owner.requirements
        self.invocationId = invocationId
        self._active = False
        self._success = False
        self._bindings: list[tuple[Path, Path, bool]] = []
        self._protectedRoots = tuple(
            path.expanduser().resolve() for path in self.policy.protectedRoots
        )
        self._declaredStatePaths = {
            path.expanduser().resolve()
            for path in self.requirements.statePaths.values()
        }

    def __enter__(self):
        # Reject protected write locations before creating any directory.
        self._assertOutsideProtected(self.policy.tempRoot, target=False)
        self.policy.tempRoot.mkdir(parents=True, exist_ok=True)
        self._temporary = TemporaryDirectory(prefix="run-", dir=self.policy.tempRoot)
        self.root = Path(self._temporary.name).resolve()
        self.home = self.root / "home"
        self.tmp = self.root / "tmp"
        self.contextDirectory = self.root / "context"
        self._states = {}
        self._active = True
        try:
            for path in (self.home, self.tmp, self.contextDirectory, self.home / ".config", self.home / ".cache", self.home / ".local/share", self.home / ".local/state"):
                path.mkdir(parents=True, exist_ok=True)
            source_work = self.root / "work"
            source_work.mkdir()
            self.workDirectory = self.requirements.workDirectory or source_work
            if self.requirements.workDirectory is not None and self.policy.workspaceAccess != "none":
                source_work = self.requirements.workDirectory
            self._bind(source_work, self.workDirectory, self.requirements.workDirectory is None or self.policy.workspaceAccess in {"read-write", "none"})
            for path in self.policy.runtimePaths:
                if path.exists():
                    self._bind(path.resolve(), path.absolute(), False)
            # Python and this package are needed by the generic submission CLI.
            for path in (Path(sys.base_prefix) / "lib", Path(sys.executable), Path(sys.executable).resolve(), Path(__file__).resolve().parents[2]):
                if path.exists():
                    self._bind(path.resolve(), path.absolute(), False)
            if self.owner._executable is not None:
                self._bind(self.owner._executable, self.owner._executable, False)
            for path in self.requirements.readOnlyPaths:
                resolved = path.resolve()
                self._assertDeclaredResource(resolved)
                self._bind(resolved, resolved, False, allowedProtected={resolved})
            for path in self.policy.readOnlyPaths:
                self._bind(path.resolve(), path.resolve(), False)
            for path in self.policy.writablePaths:
                self._assertOutsideProtected(path, target=False)
                if not path.exists():
                    path.mkdir(parents=True)
                self._bind(path.resolve(), path.resolve(), True)
            for name, path in self.requirements.statePaths.items():
                if self.policy.persistSessions:
                    parent = path.expanduser().resolve().parent
                    self._assertStateParentSafe(parent)
                    parent.mkdir(parents=True, exist_ok=True)
                    self._bind(
                        parent, parent, True, allowedProtected=self._declaredStatePaths,
                    )
                    self._states[name] = path.resolve()
                else:
                    folder = self.root / "state" / uuid4().hex
                    folder.mkdir(parents=True)
                    self._states[name] = folder / path.name
            # Private directories override any broader caller mounts.
            self._bind(self.root, self.root, True)
            self._bind(self.contextDirectory, self.contextDirectory, False)
            self._bind(self.tmp, Path("/tmp") if self.policy.mode == "sandbox" else self.tmp, True)
            for binding in self.policy.bindings:
                if binding.writable:
                    self._assertOutsideProtected(binding.source, target=False)
                if binding.writable and not binding.source.exists():
                    binding.source.mkdir(parents=True)
                target = self._target(binding)
                if self.policy.mode == "host" and target != binding.source.resolve():
                    if not target.is_relative_to(self.root):
                        raise ValueError("Host-mode projections may only target the run's private directory")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.symlink_to(binding.source.resolve(), target_is_directory=binding.source.is_dir())
                self._bind(binding.source.resolve(), target, binding.writable)
            return self
        except BaseException:
            self._temporary.cleanup()
            self._active = False
            raise

    def _target(self, binding: PathBinding) -> Path:
        value = str(binding.target) if binding.target is not None else str(binding.source.resolve())
        for key, path in (("HOME", self.home), ("WORKSPACE", self.workDirectory), ("RUN", self.root)):
            value = value.replace("${" + key + "}", str(path))
        target = Path(value)
        if not target.is_absolute() or ".." in target.parts or "${" in value:
            raise ValueError("Binding target must be absolute or use HOME/WORKSPACE/RUN placeholders")
        return target

    def _bind(
        self, source: Path, target: Path, writable: bool,
        *, allowedProtected: set[Path] | frozenset[Path] | None = None,
    ):
        if target == Path("/") or target == Path("/proc") or target == Path("/dev"):
            raise ValueError(f"Cannot replace sandbox root or devices: {target}")
        self._assertOutsideProtected(source, target=False, allowedProtected=allowedProtected)
        self._assertOutsideProtected(target, target=True, allowedProtected=allowedProtected)
        if target.is_relative_to(self.root):
            target.parent.mkdir(parents=True, exist_ok=True)
        for existing_source, existing_target, existing_mode in self._bindings:
            if target == existing_target:
                if source == existing_source and writable == existing_mode:
                    return
                raise ValueError(f"Conflicting bindings for {target}")
        self._bindings.append((source, target, writable))

    def _assertOutsideProtected(
        self, path: Path, *, target: bool,
        allowedProtected: set[Path] | frozenset[Path] | None = None,
    ) -> None:
        try:
            resolved = Path(path).expanduser().resolve()
        except OSError:
            resolved = Path(path).expanduser().absolute()
        # /tmp is remapped to this run's private temporary directory in a
        # sandbox; the guest path is not the host /tmp protected-root location.
        if target and self.policy.mode == "sandbox" and resolved == Path("/tmp"):
            return
        allowed = allowedProtected or ()
        for root in self._protectedRoots:
            if root in allowed:
                continue
            if resolved == root or resolved.is_relative_to(root) or root.is_relative_to(resolved):
                raise ValueError(
                    f"Projection overlaps a protected root: {resolved} ({root})"
                )

    def _assertDeclaredResource(self, path: Path) -> None:
        """A native file may be exposed only at its exact declared location."""
        for root in self._protectedRoots:
            if not (path == root or path.is_relative_to(root) or root.is_relative_to(path)):
                continue
            if path != root:
                raise ValueError(
                    f"Declared resource would expose a protected root: {path} ({root})"
                )

    def _assertStateParentSafe(self, parent: Path) -> None:
        """In protected runs, a state parent may only hold declared state files."""
        for root in self._protectedRoots:
            if not (parent == root or parent.is_relative_to(root) or root.is_relative_to(parent)):
                continue
            if root not in self._declaredStatePaths:
                raise ValueError(
                    f"State path parent would expose a protected root: {parent} ({root}); "
                    "use a dedicated session directory"
                )
        if not self._protectedRoots or not parent.exists():
            return
        if not parent.is_dir():
            raise ValueError(
                f"State path parent is not a directory: {parent}; "
                "use a dedicated session directory"
            )
        sidecars = {
            Path(str(path) + suffix)
            for path in self._declaredStatePaths
            for suffix in ("-wal", "-shm", "-journal")
        }
        for entry in parent.iterdir():
            if entry.is_symlink():
                raise ValueError(
                    f"State path parent contains an undeclared symbolic link {entry.name}; "
                    "use a dedicated session directory"
                )
            if entry.resolve() in self._declaredStatePaths and entry.is_file():
                continue
            if entry.resolve() in sidecars and entry.is_file():
                continue
            kind = "directory" if entry.is_dir() else "entry"
            raise ValueError(
                f"State path parent contains an undeclared {kind} {entry.name}; "
                "use a dedicated session directory"
            )

    def environment(self, *overrides: Mapping[str, str]) -> dict[str, str]:
        self._check()
        values = {key: os.environ[key] for key in self.policy.inheritEnvironment if key in os.environ}
        values.update(self.requirements.environment)
        for override in overrides:
            values.update(override)
        # These directories belong to this run, rather than the ambient user.
        values.update({
            "HOME": str(self.home), "TMPDIR": str(self.tmp), "TMP": str(self.tmp), "TEMP": str(self.tmp),
            "PWD": str(self.workDirectory), "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local/share"), "XDG_STATE_HOME": str(self.home / ".local/state"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
        })
        return values

    def statePath(self, name: str) -> Path | None:
        self._check()
        return self._states.get(name)

    def contextPath(self, filename: str) -> Path:
        self._check()
        if Path(filename).name != filename:
            raise ValueError("Context resource must be a single filename")
        return self.contextDirectory / filename

    def launch(self, command: list[str], cwd: Path, environment: Mapping[str, str]):
        self._check()
        if self.policy.mode == "host":
            return command, cwd, dict(environment)
        prefix = [self.owner._backend, "--die-with-parent", "--unshare-user", "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--cap-drop", "ALL", "--proc", "/proc", "--dev", "/dev"]
        if not self.policy.network:
            prefix.append("--unshare-net")
        # Parent mounts first, explicit child projections last. The empty root
        # has no host /home, /etc or /var except these enumerated bindings.
        for source, target, writable in sorted(self._bindings, key=lambda item: len(item[1].parts)):
            prefix.extend(["--bind" if writable else "--ro-bind", str(source), str(target)])
        prefix.extend(["--chdir", str(cwd)])
        command = list(command)
        if self.owner._executable is not None and command[0] == self.requirements.executable:
            command[0] = str(self.owner._executable)
        return [*prefix, "--", *command], self.root, dict(environment)

    def finish(self, artifacts: Mapping[str, Path], *, success: bool) -> dict[str, Path]:
        self._check()
        self._success = success
        exported = {}
        destination = self.policy.artifactDirectory / uuid4().hex
        ephemeral_state = self.root / "state"
        for name, path in artifacts.items():
            path = path.resolve()
            if not any(
                path == target or path.is_relative_to(target)
                for _, target, writable in self._bindings if writable
            ):
                raise PermissionError(f"Artifact is outside writable resources: {path}")
            if not path.exists():
                continue
            if path.is_relative_to(ephemeral_state):
                continue
            if path.is_relative_to(self.root):
                destination.mkdir(parents=True, exist_ok=True)
                target = destination / f"{len(exported)}-{path.name}"
                if path.is_dir():
                    shutil.copytree(path, target, symlinks=True)
                else:
                    shutil.copy2(path, target)
                exported[name] = target
            else:
                # Only declared resources can become returned local artifacts.
                exported[name] = path
        if not success and self.policy.retainOnFailure:
            # Diagnostics never include the private HOME: mounted authentication
            # and native caches may be present there. Retain only run-owned work
            # and generated context, which are the materials needed to diagnose
            # an invocation without exporting credentials.
            retained = destination / "environment"
            retained.mkdir(parents=True, exist_ok=True)
            if self.contextDirectory.is_dir():
                shutil.copytree(self.contextDirectory, retained / "context", symlinks=True)
            if self.workDirectory.is_relative_to(self.root) and self.workDirectory.is_dir():
                shutil.copytree(self.workDirectory, retained / "work", symlinks=True)
            exported["runEnvironment"] = retained
        return exported

    def _check(self):
        if not self._active:
            raise RuntimeError("RunEnvironment is not active")

    def __exit__(self, *args):
        self._active = False
        self._temporary.cleanup()
