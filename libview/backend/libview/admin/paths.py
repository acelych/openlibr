"""Path anchoring, symlink rejection and overlap rules for administration."""

from __future__ import annotations

import os
from pathlib import Path
import stat

from openlibr.config import Config

from ..library import KNOWLEDGE_FILES
from ..monitor import ApiError


LIBRARY_ENTRIES = frozenset({*KNOWLEDGE_FILES, ".git", ".openlibr.lock"})


class PathSafety:
    """The path rules shared by settings, checks and library lifecycle."""

    @staticmethod
    def overlaps(first: Path, second: Path) -> bool:
        return first == second or first in second.parents or second in first.parents

    @staticmethod
    def configuredPath(config: Config, value: str) -> Path:
        """Anchor a configured path without following its final symlink."""
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = config.configDirectory / path
        return Path(os.path.abspath(path))

    @staticmethod
    def assertNoSymlink(path: Path) -> None:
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
    def assertDedicatedLibrary(path: Path) -> None:
        if not path.exists():
            return
        if path.is_symlink() or not path.is_dir():
            raise ApiError(400, "The library path must be a regular directory")
        for entry in path.iterdir():
            if entry.name not in LIBRARY_ENTRIES:
                raise ApiError(
                    400,
                    "The library directory contains entries outside the knowledge library",
                )
            if entry.is_symlink():
                raise ApiError(400, "The library directory contains a symlink")
