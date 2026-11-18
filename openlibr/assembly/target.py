"""Resolved paths for one workflow preflight or Agent construction."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable


class WorkflowTarget:
    """Own the knowledge library, materials, workspace and task directories."""

    def __init__(
        self, *, libraryRoot: Path | str | None,
        workDirectory: Path | None = None,
        materialPaths: Iterable[Path] = (),
        taskDirectory: Path | None = None,
    ) -> None:
        if libraryRoot is None:
            raise ValueError(
                "Workflow execution requires a configured knowledge library"
            )
        self._library_root = Path(libraryRoot).expanduser().resolve()
        self._materials = tuple(
            Path(path).expanduser().resolve() for path in materialPaths
        )
        self._work_directory = (
            None if workDirectory is None
            else Path(workDirectory).expanduser().resolve()
        )
        self._task_directory = (
            None if taskDirectory is None
            else Path(taskDirectory).expanduser().resolve()
        )

    @property
    def libraryRoot(self) -> Path:
        return self._library_root

    @property
    def materials(self) -> tuple[Path, ...]:
        return self._materials

    @property
    def workDirectory(self) -> Path | None:
        return self._work_directory

    @property
    def taskDirectory(self) -> Path | None:
        return self._task_directory
