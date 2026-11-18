"""Build-time environment policy and run-owned resource lifetimes."""

from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import Mapping
from uuid import uuid4

from ..utils.config import AgentRuntime, EnvironmentPolicy, PathBinding


class EnvironmentUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class EnvironmentRequirements:
    """Resources declared by a runtime, not guessed from its vendor config."""

    workDirectory: Path | None = None
    executable: str | None = None
    readOnlyPaths: tuple[Path, ...] = ()
    statePaths: Mapping[str, Path] = field(default_factory=dict)
    environment: Mapping[str, str] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if self.workDirectory is not None and not isinstance(self.workDirectory, Path):
            raise TypeError("workDirectory must be a Path or None")
        if self.executable is not None and not isinstance(self.executable, (str, Path)):
            raise TypeError("executable must be text, a Path or None")
        if isinstance(self.executable, str) and not self.executable:
            raise ValueError("executable must be a nonempty string or None")
        paths = tuple(self.readOnlyPaths)
        if not all(isinstance(path, Path) for path in paths):
            raise TypeError("readOnlyPaths must contain Path values")
        statePaths = dict(self.statePaths)
        if not all(
            isinstance(name, str) and name and isinstance(path, Path)
            for name, path in statePaths.items()
        ):
            raise TypeError("statePaths must map nonempty names to Path values")
        environment = dict(self.environment)
        if not all(
            isinstance(name, str) and name and isinstance(value, str)
            for name, value in environment.items()
        ):
            raise TypeError("environment must map nonempty names to text values")
        object.__setattr__(self, "readOnlyPaths", paths)
        object.__setattr__(self, "statePaths", statePaths)
        object.__setattr__(self, "environment", environment)


class BindingTargets:
    """Resolve ``PathBinding`` targets against one concrete run context.

    The exec layer owns placeholder semantics. Downstream preflight code passes
    its known home/workspace/run paths and never reimplements the replacement
    or validation rules.
    """

    def __init__(self, *, home: Path, workspace: Path, run: Path) -> None:
        self._home = Path(home)
        self._workspace = Path(workspace)
        self._run = Path(run)

    def resolve(self, target: str | None) -> Path | None:
        if target is None:
            return None
        value = str(target)
        for key, path in (
            ("HOME", self._home),
            ("WORKSPACE", self._workspace),
            ("RUN", self._run),
        ):
            value = value.replace("${" + key + "}", str(path))
        if "${" in value:
            raise ValueError(
                f"Unsupported binding target placeholder: {target}"
            )
        path = Path(value).expanduser()
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError(
                "Binding target must be absolute or use "
                "HOME/WORKSPACE/RUN placeholders"
            )
        return path


class ExecutionEnvironment:
    """A build-time binding. The only resource deleted is a run-owned temp root."""

    def __init__(
        self,
        runtime: AgentRuntime,
        requirements: EnvironmentRequirements | None = None,
    ):
        if not isinstance(runtime, AgentRuntime):
            raise TypeError("ExecutionEnvironment requires an AgentRuntime")
        self.runtime = runtime
        policy = runtime.exec
        self.requirements = requirements or EnvironmentRequirements()
        self._backend = None
        for path in (*policy.read_only_paths, *(binding.source for binding in policy.bindings if not binding.writable), *self.requirements.readOnlyPaths):
            if not path.exists():
                raise FileNotFoundError(path)
        if self.requirements.workDirectory is not None and not self.requirements.workDirectory.is_dir():
            raise NotADirectoryError(self.requirements.workDirectory)
        static = []
        if self.requirements.workDirectory is not None:
            static.append((self.requirements.workDirectory.resolve(), self.requirements.workDirectory.resolve(), policy.workspace_access == "read-write"))
        static.extend((path.resolve(), path.resolve(), False) for path in policy.read_only_paths)
        static.extend((path.resolve(), path.resolve(), True) for path in policy.writable_paths)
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
            self._backend = shutil.which(policy.backend_executable)
            if self._backend is None:
                raise EnvironmentUnavailable(f"Sandbox backend not found: {policy.backend_executable}")
            # This harmless probe tests namespace availability, not the task's
            # filesystem policy. Actual commands start with an empty root.
            try:
                probe = subprocess.run(
                    [self._backend, "--unshare-user", "--unshare-pid", "--die-with-parent", "--ro-bind", "/", "/", "/bin/true"],
                    capture_output=True, text=True, timeout=5,
                )
            except subprocess.TimeoutExpired as error:
                raise EnvironmentUnavailable(
                    "Sandbox namespace probe timed out after 5 seconds"
                ) from error
            if probe.returncode != 0:
                raise EnvironmentUnavailable("Sandbox namespaces unavailable: " + probe.stderr.strip())

    def open(self) -> "RunEnvironment":
        return RunEnvironment(self)


class RunEnvironment:
    def __init__(self, owner: ExecutionEnvironment):
        self.owner = owner
        self.runtime = owner.runtime
        self.requirements = owner.requirements
        self._active = False
        self.root = None
        self.home = None
        self.tmp = None
        self.context_directory = None
        self.work_directory = None
        self._bindings: list[tuple[Path, Path, bool]] = []
        self._protected_roots = tuple(
            path.expanduser().resolve() for path in self.runtime.exec.protected_roots
        )
        self._declared_state_paths = {
            path.expanduser().resolve()
            for path in self.requirements.statePaths.values()
        }
        self._states: dict[str, Path] = {}
        self._temporary: TemporaryDirectory | None = None

    def __enter__(self):
        # Reject protected write locations before creating any directory.
        self._assertOutsideProtected(self.runtime.exec.temp_root, target=False)
        self.runtime.exec.temp_root.mkdir(parents=True, exist_ok=True)
        self._temporary = TemporaryDirectory(prefix="run-", dir=self.runtime.exec.temp_root)
        self.root = Path(self._temporary.name).resolve()
        self.home = self.root / "home"
        self.tmp = self.root / "tmp"
        self.context_directory = self.root / "context"
        self._states = {}
        self._active = True
        try:
            for path in (self.home, self.tmp, self.context_directory, self.home / ".config", self.home / ".cache", self.home / ".local/share", self.home / ".local/state"):
                path.mkdir(parents=True, exist_ok=True)
            source_work = self.root / "work"
            source_work.mkdir()
            self.work_directory = self.requirements.workDirectory or source_work
            if self.requirements.workDirectory is not None and self.runtime.exec.workspace_access != "none":
                source_work = self.requirements.workDirectory
            self._bind(source_work, self.work_directory, self.requirements.workDirectory is None or self.runtime.exec.workspace_access in {"read-write", "none"})
            for path in self.runtime.exec.runtime_paths:
                if path.exists():
                    self._bind(path.resolve(), path.absolute(), False)
            if self.owner._executable is not None:
                self._bind(self.owner._executable, self.owner._executable, False)
            for path in self.requirements.readOnlyPaths:
                resolved = path.resolve()
                self._assertDeclaredResource(resolved)
                self._bind(
                    resolved, path.absolute(), False, allowedProtected={resolved},
                )
            for path in self.runtime.exec.read_only_paths:
                self._bind(path.resolve(), path.absolute(), False)
            for path in self.runtime.exec.writable_paths:
                self._assertOutsideProtected(path, target=False)
                if not path.exists():
                    path.mkdir(parents=True)
                self._bind(path.resolve(), path.resolve(), True)
            for name, path in self.requirements.statePaths.items():
                if self.runtime.exec.persist_sessions:
                    parent = path.expanduser().resolve().parent
                    self._assertStateParentSafe(parent)
                    parent.mkdir(parents=True, exist_ok=True)
                    self._bind(
                        parent, parent, True, allowedProtected=self._declared_state_paths,
                    )
                    self._states[name] = path.resolve()
                else:
                    folder = self.root / "state" / uuid4().hex
                    folder.mkdir(parents=True)
                    self._states[name] = folder / path.name
            # Private directories override any broader caller mounts.
            self._bind(self.root, self.root, True)
            self._bind(self.context_directory, self.context_directory, False)
            self._bind(self.tmp, Path("/tmp") if self.runtime.exec.mode == "sandbox" else self.tmp, True)
            for binding in self.runtime.exec.bindings:
                if binding.writable:
                    self._assertOutsideProtected(binding.source, target=False)
                if binding.writable and not binding.source.exists():
                    binding.source.mkdir(parents=True)
                target = self._target(binding)
                if self.runtime.exec.mode == "host" and target != binding.source.resolve():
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
        if binding.target is None:
            return binding.source.resolve()
        targets = BindingTargets(
            home=self.home, workspace=self.work_directory, run=self.root,
        )
        return targets.resolve(binding.target)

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
        if target and self.runtime.exec.mode == "sandbox" and resolved == Path("/tmp"):
            return
        allowed = allowedProtected or ()
        for root in self._protected_roots:
            if root in allowed:
                continue
            if resolved == root or resolved.is_relative_to(root) or root.is_relative_to(resolved):
                raise ValueError(
                    f"Projection overlaps a protected root: {resolved} ({root})"
                )

    def _assertDeclaredResource(self, path: Path) -> None:
        """A native file may be exposed only at its exact declared location."""
        for root in self._protected_roots:
            if not (path == root or path.is_relative_to(root) or root.is_relative_to(path)):
                continue
            if path != root:
                raise ValueError(
                    f"Declared resource would expose a protected root: {path} ({root})"
                )

    def _assertStateParentSafe(self, parent: Path) -> None:
        """In protected runs, a state parent may only hold declared state files."""
        for root in self._protected_roots:
            if not (parent == root or parent.is_relative_to(root) or root.is_relative_to(parent)):
                continue
            if root not in self._declared_state_paths:
                raise ValueError(
                    f"State path parent would expose a protected root: {parent} ({root}); "
                    "use a dedicated session directory"
                )
        if not self._protected_roots or not parent.exists():
            return
        if not parent.is_dir():
            raise ValueError(
                f"State path parent is not a directory: {parent}; "
                "use a dedicated session directory"
            )
        sidecars = {
            Path(str(path) + suffix)
            for path in self._declared_state_paths
            for suffix in ("-wal", "-shm", "-journal")
        }
        for entry in parent.iterdir():
            if entry.is_symlink():
                raise ValueError(
                    f"State path parent contains an undeclared symbolic link {entry.name}; "
                    "use a dedicated session directory"
                )
            if entry.resolve() in self._declared_state_paths and entry.is_file():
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
        values = {key: os.environ[key] for key in self.runtime.exec.inherit_environment if key in os.environ}
        values.update(self.requirements.environment)
        for override in overrides:
            values.update(override)
        # These directories belong to this run, rather than the ambient user.
        # A host run may explicitly inherit the ambient user's home and XDG
        # directories; temporary locations and the working directory stay
        # scoped to the run in every mode.
        if self.runtime.exec.mode == "host" and self.runtime.exec.inherit_home:
            home = os.environ.get("HOME") or str(Path.home())
            values.update({
                "HOME": home,
                "XDG_CONFIG_HOME": os.environ.get("XDG_CONFIG_HOME")
                or str(Path(home) / ".config"),
                "XDG_DATA_HOME": os.environ.get("XDG_DATA_HOME")
                or str(Path(home) / ".local/share"),
                "XDG_STATE_HOME": os.environ.get("XDG_STATE_HOME")
                or str(Path(home) / ".local/state"),
                "XDG_CACHE_HOME": os.environ.get("XDG_CACHE_HOME")
                or str(Path(home) / ".cache"),
            })
        else:
            values.update({
                "HOME": str(self.home),
                "XDG_CONFIG_HOME": str(self.home / ".config"),
                "XDG_DATA_HOME": str(self.home / ".local/share"),
                "XDG_STATE_HOME": str(self.home / ".local/state"),
                "XDG_CACHE_HOME": str(self.home / ".cache"),
            })
        values.update({
            "TMPDIR": str(self.tmp), "TMP": str(self.tmp),
            "TEMP": str(self.tmp), "PWD": str(self.work_directory),
        })
        return values

    def statePath(self, name: str) -> Path | None:
        self._check()
        return self._states.get(name)

    def contextPath(self, filename: str) -> Path:
        self._check()
        if Path(filename).name != filename:
            raise ValueError("Context resource must be a single filename")
        return self.context_directory / filename

    def launch(self, command: list[str], cwd: Path, environment: Mapping[str, str]):
        self._check()
        if self.runtime.exec.mode == "host":
            return command, cwd, dict(environment)
        prefix = [self.owner._backend, "--die-with-parent", "--unshare-user", "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--cap-drop", "ALL", "--proc", "/proc", "--dev", "/dev"]
        if not self.runtime.exec.network:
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
        exported = {}
        destination = self.runtime.exec.artifact_directory / uuid4().hex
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
        if not success and self.runtime.exec.retain_on_failure:
            # Diagnostics never include the private HOME: mounted authentication
            # and native caches may be present there. Retain only run-owned work
            # and generated context, which are the materials needed to diagnose
            # a run without exporting credentials.
            retained = destination / "environment"
            retained.mkdir(parents=True, exist_ok=True)
            if self.context_directory.is_dir():
                shutil.copytree(self.context_directory, retained / "context", symlinks=True)
            if self.work_directory.is_relative_to(self.root) and self.work_directory.is_dir():
                shutil.copytree(self.work_directory, retained / "work", symlinks=True)
            exported["runEnvironment"] = retained
        return exported

    def _check(self):
        if not self._active:
            raise RuntimeError("RunEnvironment is not active")

    def __exit__(self, *args):
        self._active = False
        self._temporary.cleanup()
