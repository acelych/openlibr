"""Static version and path probes used by administration checks."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess


class Check:
    """One stable check result with the HTTP status vocabulary."""

    _STATUSES = {"ready", "missing", "unsupported", "unavailable"}

    def __init__(self, name: str, status: str, detail: str) -> None:
        self.name = name
        self.status = status if status in self._STATUSES else "unavailable"
        self.detail = detail

    def asDict(self) -> dict:
        return {"name": self.name, "status": self.status, "detail": self.detail}


class VersionProbe:
    """Bounded ``--version`` probing against one harness contract version."""

    _VERSION = re.compile(r"\b(\d+)\.(\d+)\.(\d+)\b")

    def check(
        self, name: str, executable: str, supported: str | None = None,
        *, environment: dict[str, str] | None = None,
    ) -> Check:
        resolved, problem = self._resolve(executable, environment)
        if resolved is None:
            return Check(name, "missing", problem)
        try:
            result = self._bounded([resolved, "--version"], 5.0, environment)
        except subprocess.TimeoutExpired:
            return Check(name, "unavailable", "Version probe timed out")
        except (OSError, ValueError) as error:
            return Check(
                name, "unavailable",
                f"Version probe failed: {type(error).__name__}",
            )
        if result.returncode != 0:
            return Check(
                name, "unavailable",
                f"Version probe exited with status {result.returncode}",
            )
        version = self._firstLine(result.stdout) or self._firstLine(result.stderr) or "version unknown"
        if supported is not None:
            match = self._VERSION.search(version)
            if match is None:
                return Check(
                    name, "unavailable",
                    "The detected version could not be determined",
                )
            detected = match.group(0)
            if detected != supported:
                return Check(
                    name, "unsupported",
                    f"Detected {detected}; supported version is {supported}",
                )
        return Check(name, "ready", version)

    @staticmethod
    def _resolve(
        executable: str, environment: dict[str, str] | None,
    ) -> tuple[str | None, str | None]:
        expanded = os.path.expanduser(executable)
        if os.sep in expanded:
            path = Path(expanded)
            if not path.is_file():
                return None, f"Executable not found: {executable}"
            if not os.access(path, os.X_OK):
                return None, f"Executable is not executable: {executable}"
            return os.path.abspath(path), None
        pathValue = None if environment is None else environment.get("PATH")
        if environment is not None and pathValue is None:
            return None, (
                "Executable resolution requires PATH in the configured Agent "
                f"environment: {executable}"
            )
        resolved = shutil.which(expanded, path=pathValue)
        if resolved is None:
            return None, f"Executable not found: {executable}"
        return resolved, None

    def _bounded(
        self, command: list[str], timeout: float,
        env: dict[str, str] | None = None,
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

    @staticmethod
    def _firstLine(text: str, limit: int = 200) -> str:
        for line in text.splitlines():
            cleaned = "".join(character for character in line if character.isprintable())
            if cleaned:
                return cleaned[:limit]
        return ""


class PathProbe:
    """Writability and resource-kind checks for configured paths."""

    @staticmethod
    def check(name: str, path: Path | None, kind: str) -> Check:
        if path is None:
            return Check(name, "unsupported", "The path is not configured")
        if path.is_symlink():
            return Check(name, "unavailable", "The path is a symlink")
        target = path
        if kind == "file":
            target = path.parent
        if path.exists() and kind == "file" and not path.is_file():
            return Check(name, "unavailable", "The path is not a regular file")
        if path.exists() and kind == "directory" and not path.is_dir():
            return Check(name, "unavailable", "The path is not a directory")
        if target.exists() and not os.access(target, os.W_OK):
            return Check(name, "unavailable", "The path is not writable")
        if target.exists():
            return Check(name, "ready", "Available")
        parent = target
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        if parent.exists() and os.access(parent, os.W_OK):
            return Check(name, "ready", "Will be created on first use")
        return Check(name, "unavailable", "The parent directory is not writable")
