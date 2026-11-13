"""Thin public orchestration for LibView's explicit administration."""

from __future__ import annotations

from ..monitor import MonitorService
from ..system import SystemProbe
from .binding import ConfigurationState
from .checks import ChecksService
from .configuration import ConfigurationEditor
from .harnesses import HarnessCatalog, HarnessSettings
from .library import (
    LibraryInspector,
    LibraryLifecycle,
    LibraryPathPolicy,
)
from .paths import PathSafety
from .settings import RunStateFacts, SettingsProjector
from .version import PathProbe, VersionProbe


class AdminService:
    """Project and edit one configuration already bound by the monitor."""

    def __init__(self, monitor: MonitorService) -> None:
        state = ConfigurationState(monitor)
        safety = PathSafety()
        harnesses = HarnessSettings()
        libraryPaths = LibraryPathPolicy(harnesses, safety)
        libraryInspector = LibraryInspector(monitor, safety)
        self._settings = SettingsProjector(
            state,
            harnesses,
            libraryInspector,
            RunStateFacts(SystemProbe()),
        )
        self._editor = ConfigurationEditor(state, harnesses, libraryPaths)
        self._checks = ChecksService(
            state, harnesses, VersionProbe(), PathProbe(), safety,
        )
        self._catalog = HarnessCatalog(state, harnesses)
        self._library = LibraryLifecycle(state, libraryPaths, safety)

    def settings(self) -> dict:
        return self._settings.view()

    def updateSettings(self, body: dict) -> dict:
        self._editor.update(body)
        return self._settings.view()

    def createConfig(self, body: dict) -> dict:
        self._editor.create(body)
        return self._settings.view()

    def checks(self) -> dict:
        return self._checks.view()

    def models(self, harness: str | None) -> dict:
        return self._catalog.view(harness)

    def initializeLibrary(self, body: dict) -> dict:
        result = self._library.initialize(body)
        result["settings"] = self._settings.view()
        return result

    def resetLibrary(self, body: dict) -> dict:
        result = self._library.reset(body)
        result["settings"] = self._settings.view()
        return result
