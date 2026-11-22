"""Execution scope projected from one AgentConfig.

The exec layer only projects what ``cfg.env`` declares: the actual workspace,
an exact ``(Path, bool)`` whitelist, explicit environment values and a mode.
It never guesses interpreter, package or client resources, never maps a source
to a different target and never creates a resource the caller did not declare
as already existing. One scope owns the private per-run home, temporary root
and context directory, and releases them together when the run ends.
"""

from pathlib import Path
import os
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import Mapping

from ..utils.config import AgentConfig


class EnvironmentUnavailable(RuntimeError):
    """The requested execution mode cannot be provided on this host."""


class ExecutionEnvironment:
    """One Agent's execution binding; owns only private per-run roots."""

    DEFAULT_PATH = "/usr/local/bin:/usr/bin:/bin"
    _DEFAULT_XDG = {
        "XDG_CONFIG_HOME": ".config",
        "XDG_DATA_HOME": ".local/share",
        "XDG_STATE_HOME": ".local/state",
        "XDG_CACHE_HOME": ".cache",
    }

    def __init__(self, cfg: AgentConfig) -> None:
        if not isinstance(cfg, AgentConfig):
            raise TypeError("ExecutionEnvironment requires an AgentConfig")
        self.cfg = cfg
        self.env = cfg.env
        if self.env.mode not in {"host", "sandbox"}:
            raise ValueError("Execution mode must be host or sandbox")
        self._closed = False
        self._active = False
        self._backend: str | None = None
        self._root: TemporaryDirectory | None = None
        self._home: Path | None = None
        self._tmp: Path | None = None
        self._context: Path | None = None
        self._run_inputs: dict[str, str] = {}
        try:
            self._validateWorkspace()
            self._validateDeclarations()
            if self.env.mode == "sandbox":
                backend = shutil.which("bwrap")
                if backend is None:
                    raise EnvironmentUnavailable(
                        "Sandbox backend not found: bwrap"
                    )
                self._backend = backend
                self._probe()
        except BaseException:
            self.close()
            raise

    def _validateWorkspace(self) -> None:
        workspace = self.env.workspace
        if not isinstance(workspace, Path):
            raise TypeError("EnvConfig.workspace must be a Path")
        if not workspace.is_dir():
            raise NotADirectoryError(workspace)

    def _validateDeclarations(self) -> None:
        for entry in self.env.paths:
            if (
                not isinstance(entry, tuple)
                or len(entry) != 2
                or not isinstance(entry[0], Path)
                or not isinstance(entry[1], bool)
            ):
                raise TypeError(
                    "EnvConfig.paths entries must be (Path, bool) tuples"
                )
            if self.env.mode == "host":
                # Host access is unrestricted; the sandbox whitelist is not a
                # host precondition and its targets need not exist here.
                continue
            path, _writable = entry
            self._safeTarget(path)
            resolved = self._resolveResource(path)
            if not (resolved.is_file() or resolved.is_dir()):
                raise ValueError(
                    f"EnvConfig.paths may only reference regular files or "
                    f"directories: {path}"
                )

    @staticmethod
    def _resolveResource(path: Path) -> Path:
        try:
            return path.resolve(strict=True)
        except FileNotFoundError as error:
            raise FileNotFoundError(path) from error

    @staticmethod
    def _safeTarget(path: Path) -> None:
        if path in {Path("/proc"), Path("/dev")}:
            raise ValueError(
                f"Cannot replace sandbox devices or /proc: {path}"
            )

    def _probe(self) -> None:
        # This probe only verifies namespace availability. Task commands start
        # from an empty root and receive exactly the declared bindings.
        try:
            probe = subprocess.run(
                [
                    self._backend, "--unshare-user", "--unshare-pid",
                    "--die-with-parent", "--ro-bind", "/", "/", "/bin/true",
                ],
                capture_output=True, text=True, timeout=5,
            )
        except subprocess.TimeoutExpired as error:
            raise EnvironmentUnavailable(
                "Sandbox namespace probe timed out after 5 seconds"
            ) from error
        if probe.returncode != 0:
            raise EnvironmentUnavailable(
                "Sandbox namespaces unavailable: " + probe.stderr.strip()
            )

    def __enter__(self) -> "ExecutionEnvironment":
        if self._closed:
            raise RuntimeError("ExecutionEnvironment is closed")
        if self._active or self._root is not None:
            raise RuntimeError("ExecutionEnvironment is already active")
        temporary = TemporaryDirectory(prefix="agent-run-")
        root = Path(temporary.name)
        home = root / "home"
        tmp = root / "tmp"
        context = root / "context"
        try:
            for path in (
                home, tmp, context,
                home / ".config", home / ".cache",
                home / ".local/share", home / ".local/state",
            ):
                path.mkdir(parents=True, exist_ok=True)
        except BaseException:
            temporary.cleanup()
            raise
        self._root = temporary
        self._home = home
        self._tmp = tmp
        self._context = context
        self._active = True
        return self

    def __exit__(self, *args) -> None:
        temporary = self._root
        self._active = False
        self._run_inputs = {}
        if temporary is not None:
            temporary.cleanup()
        self._root = None
        self._home = None
        self._tmp = None
        self._context = None

    def _setRunInputs(self, values: Mapping[str, str]) -> None:
        self._run_inputs = dict(values)

    def _clearRunInputs(self) -> None:
        self._run_inputs = {}

    def environment(
        self, overrides: Mapping[str, str] | None = None,
    ) -> dict[str, str]:
        self._requireActive()
        sandbox = self.env.mode == "sandbox"
        values = {} if sandbox else dict(os.environ)
        values.update(self.env.env_vals)
        values.update(self._run_inputs)
        if overrides is not None:
            values.update(overrides)
        if sandbox:
            # An isolated run must not inherit the ambient user identity.
            values.setdefault("PATH", self.DEFAULT_PATH)
            values.setdefault("HOME", str(self._home))
            for name, relative in self._DEFAULT_XDG.items():
                values.setdefault(name, str(self._home / relative))
            values.update({
                "TMPDIR": "/tmp", "TMP": "/tmp", "TEMP": "/tmp",
            })
        values["PWD"] = str(self.env.workspace)
        return values

    def _command(self, command: list[str]) -> list[str]:
        self._requireActive()
        if self.env.mode == "host":
            return list(command)
        prefix = [
            self._backend, "--die-with-parent", "--unshare-user",
            "--unshare-pid", "--unshare-ipc", "--unshare-uts",
            "--cap-drop", "ALL",
        ]
        # The application authorization list is only ``(original path,
        # writable)``; source resolution and bwrap arguments are produced here
        # while the scope is active, never stored as a projected table.
        mounts: list[tuple[Path, str, Path]] = [
            (self._home, "--bind", self._home),
            (self._context, "--ro-bind", self._context),
            (Path("/tmp"), "--bind", self._tmp),
        ]
        for path, writable in ((self.env.workspace, True), *self.env.paths):
            mounts.append((
                path.absolute(),
                "--bind" if writable else "--ro-bind",
                self._resolveResource(path),
            ))
        # Parent mounts must precede child mounts so a granted ``/`` or the
        # private ``/tmp`` is available before workspace and declared paths
        # are laid over it. Most-specific (deepest) mounts therefore win.
        emitted: dict[Path, tuple[str, Path]] = {}
        for target, option, source in sorted(
            mounts, key=lambda item: (len(item[0].parts), str(item[0])),
        ):
            if target in {Path("/proc"), Path("/dev")}:
                raise ValueError(
                    f"Cannot replace sandbox devices or /proc: {target}"
                )
            previous = emitted.get(target)
            if previous is not None:
                if previous != (option, source):
                    raise ValueError(f"Conflicting bindings for {target}")
                continue
            emitted[target] = (option, source)
            prefix.extend([option, str(source), str(target)])
        # Private devices and /proc are created after caller mounts so even an
        # explicitly granted "/" cannot replace them with host instances.
        prefix.extend(["--proc", "/proc", "--dev", "/dev"])
        prefix.extend(["--chdir", str(self.env.workspace)])
        return [*prefix, "--", *command]

    def _contextPath(self, filename: str) -> Path:
        self._requireActive()
        if Path(filename).name != filename:
            raise ValueError("Context resource must be a single filename")
        return self._context / filename

    def _requireActive(self) -> None:
        if not self._active:
            raise RuntimeError("ExecutionEnvironment is not active")

    def close(self) -> None:
        if self._closed:
            return
        if self._active:
            raise RuntimeError("Cannot close an active execution environment")
        if self._root is not None:
            self.__exit__()
        self._closed = True
