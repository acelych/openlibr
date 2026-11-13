"""One frozen Config view shared by every assembly collaborator."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from ..config import Config


class ConfigSnapshot:
    """Freeze one Config document and expose its named-resource accessors.

    The snapshot is created once by ``WorkflowAssembly`` and passed to Agent
    assembly, so one workflow invocation never freezes two Config states.
    """

    def __init__(self, config: Config) -> None:
        self._config = Config(config.configFile, config.toDict())
        self._document = self._config.toDict()

    @property
    def configFile(self) -> Path:
        return self._config.configFile

    @property
    def directory(self) -> Path:
        return self._config.configDirectory

    def document(self) -> dict:
        return deepcopy(self._document)

    def paths(self) -> dict:
        return deepcopy(self._document["paths"])

    def harnessNames(self) -> tuple[str, ...]:
        return tuple(self._document["harnesses"])

    def defaultHarness(self) -> str:
        return self._config.defaultHarness

    def executionEnvironment(self) -> dict:
        return self._config.getExecutionEnvironment()

    def commonEnvironment(self) -> dict[str, str]:
        return dict(self._document["environment"].get("common", {}))

    def resolvePath(self, value: str | Path) -> Path:
        return self._config.resolvePath(value)

    def getPath(self, name: str) -> Path | None:
        return self._config.getPath(name)

    def workspace(
        self, projectDirectory: Path | None, overrides: dict,
    ) -> Path:
        if projectDirectory is not None:
            workspace = projectDirectory
        elif "workDirectory" in overrides:
            workspace = overrides["workDirectory"]
        else:
            workspace = self.getPath("workDirectory")
            if workspace is None:
                workspace = Path.cwd()
        return Path(workspace).expanduser().resolve()
