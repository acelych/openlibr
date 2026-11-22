"""Thin public orchestration for LibView's OpenLibr business administration."""

from __future__ import annotations

from ..monitor import MonitorService
from ..system import SystemProbe
from .agent import AgentSettingsService
from .binding import ConfigurationState
from .checks import ChecksService
from .configuration import ConfigurationEditor
from .library import (
    LibraryInspector,
    LibraryLifecycle,
    LibraryPathPolicy,
)
from .paths import PathSafety
from .settings import RunStateFacts, SettingsProjector
from .version import PathProbe, VersionProbe


class OpenLibrAdminService:
    """Project and edit the OpenLibr business configuration bound by the monitor.

    Agent-owned configuration, the model cache and contexts are managed by the
    separate :class:`AgentSettingsService`; this service only reads the Agent
    boundary when it must validate an OpenLibr model selection or resolve the
    Agent-owned directory for library overlap checks.
    """

    def __init__(
        self,
        monitor: MonitorService,
        agent: AgentSettingsService | None = None,
    ) -> None:
        state = ConfigurationState(monitor)
        safety = PathSafety()
        self._agent = agent if agent is not None else AgentSettingsService()
        libraryPaths = LibraryPathPolicy(self._agent, safety)
        libraryInspector = LibraryInspector(monitor, safety)
        self._settings = SettingsProjector(
            state,
            libraryInspector,
            RunStateFacts(SystemProbe()),
        )
        self._editor = ConfigurationEditor(state, self._agent, libraryPaths)
        self._checks = ChecksService(
            state, VersionProbe(), PathProbe(), safety,
        )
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

    def initializeLibrary(self, body: dict) -> dict:
        result = self._library.initialize(body)
        result["settings"] = self._settings.view()
        return result

    def resetLibrary(self, body: dict) -> dict:
        result = self._library.reset(body)
        result["settings"] = self._settings.view()
        return result
