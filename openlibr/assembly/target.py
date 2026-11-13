"""Resolved paths for one workflow preflight or Agent construction."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from .snapshot import ConfigSnapshot


class WorkflowTarget:
    """Own the knowledge library, materials, workspace and task directories."""

    def __init__(
        self, snapshot: ConfigSnapshot, *,
        workDirectory: Path | None = None,
        materialPaths: Iterable[Path] = (),
        taskDirectory: Path | None = None,
        libraryRoot: Path | None = None,
    ) -> None:
        value = (
            libraryRoot if libraryRoot is not None
            else snapshot.getPath("library")
        )
        if value is None:
            raise ValueError(
                "Workflow execution requires a configured knowledge library"
            )
        self._libraryRoot = Path(value).expanduser().resolve()
        self._materials = tuple(
            Path(path).expanduser().resolve() for path in materialPaths
        )
        self._workDirectory = (
            None if workDirectory is None
            else Path(workDirectory).expanduser().resolve()
        )
        self._taskDirectory = (
            None if taskDirectory is None
            else Path(taskDirectory).expanduser().resolve()
        )

    @property
    def libraryRoot(self) -> Path:
        return self._libraryRoot

    @property
    def materials(self) -> tuple[Path, ...]:
        return self._materials

    @property
    def workDirectory(self) -> Path | None:
        return self._workDirectory

    @property
    def taskDirectory(self) -> Path | None:
        return self._taskDirectory
