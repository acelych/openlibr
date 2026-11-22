"""One add/ask workflow: its real inputs, preflight and per-state Agents."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from openlibr.agent import Agent, AgentConfig, AgentConfigBuilder
from openlibr.agent.harness.entry import NativeHarness

from ..config import Config
from ..logging import RunLog
from ..storage.library import KnowledgeLibrary, LibraryGitError
from .client import ClientResources
from .controller import (
    WorkflowController, WorkflowError, WorkflowRequest, requestKey,
)
from .runner import WorkflowResult, WorkflowRunner


_PREPARING_COMMIT = "preparing_commit"
_COMMITTING_KNOWLEDGE = "committing_knowledge"
_CONFIRMING_COMMIT = "confirming_commit"


class WorkflowInvocation:
    """One add or ask workflow with its config, materials and environment."""

    config: Config
    request: WorkflowRequest
    run: RunLog | None
    materials: tuple[Path, ...]
    _seed: AgentConfigBuilder
    _locations: dict[str, Path]
    _request_key: str | None

    def __init__(
        self, config: Config, request: WorkflowRequest, run: RunLog | None = None,
        *, environment: dict[str, str] | None = None,
        implementations: Mapping[str, type] | None = None,
    ) -> None:
        self.config = config
        self.request = request
        self.run = run
        self._seed, self._locations = self._settingsForRequest(
            config, environment, implementations, None,
        )
        self.materials = tuple(
            self._path(path, "material path") for path in request.materials
        )
        self._request_key = None

    @property
    def requestKey(self) -> str:
        self.prepare()
        assert self._request_key is not None
        return self._request_key

    def prepare(self) -> "WorkflowInvocation":
        if self._request_key is None:
            builder = AgentConfigBuilder(self._seed)
            builder.env.paths(
                self._grants(builder, self.materials, self._locations)
            )
            builder.validate()
            self._request_key = requestKey(self.request)
        return self

    def bind(self, run: RunLog | None) -> "WorkflowInvocation":
        self.run = run
        return self

    def runAdd(self) -> WorkflowResult:
        self.prepare()
        return self._runUpdate()

    def runAsk(self) -> WorkflowResult:
        self.prepare()
        return self._run()

    def _runController(self, controller: WorkflowController) -> WorkflowResult:
        request = controller.request
        with TemporaryDirectory(
            prefix="workflow-", dir=self.config.ensureDirectory("temporary"),
        ) as temporary:
            work = Path(temporary)
            taskDirectory = work / "task"
            taskDirectory.mkdir(parents=True, exist_ok=True)
            materialsFile = None
            if request.text:
                materialsFile = work / "materials.txt"
                materialsFile.write_text(request.text, encoding="utf-8")

            def newAgent() -> Agent:
                builder = AgentConfigBuilder(self._seed)
                builder.env.workspace(work)
                builder.env.paths(
                    self._grants(
                        builder, self.materials, self._locations, taskDirectory,
                    )
                )
                return Agent(builder)

            return WorkflowRunner(
                controller, taskDirectory=taskDirectory, materialsFile=materialsFile,
                materialPaths=self.materials, workspace=work,
            ).run(newAgent, self.run)

    def _runUpdate(self) -> WorkflowResult:
        library = KnowledgeLibrary.load(self.config)
        with library.lock():
            # The library was opened before the writer lock. Another config may
            # have committed in between, so refresh both raw files, graph and base
            # version only after the lock is held.
            library.reload()
            checkpoint = self.run.previousCheckpoint if self.run is not None else None
            if checkpoint is not None and checkpoint.get("finalize"):
                return self._finishCheckpoint(library, checkpoint)
            if checkpoint is not None:
                controller = WorkflowController.recover(
                    library, self.request, checkpoint,
                    persist=self.run.setCheckpoint if self.run is not None else None,
                    checkpointKey=self.run.checkpointKey if self.run is not None else None,
                )
            else:
                library.assertIterationStart()
                controller = WorkflowController(
                    library, self.request,
                    persist=self.run.setCheckpoint if self.run is not None else None,
                    baseVersion=library.version(),
                )
            result = (
                self._resultFromController(controller)
                if controller.finished
                else self._runController(controller)
            )
            if result.status != "succeeded":
                return result
            resultPayload = {
                "status": "succeeded",
                "activity": result.activity,
                "action": result.action,
                "answer": result.answer,
                "counts": result.counts,
                "reason": None,
            }
            try:
                self._publishFinalizing(
                    _PREPARING_COMMIT,
                    activity=result.activity, action=result.action, counts=result.counts,
                )
                controller.prepareFinalize(resultPayload)
                finalize = controller.checkpoint()["finalize"]
                self._publishFinalizing(
                    _COMMITTING_KNOWLEDGE,
                    activity=result.activity, action=result.action, counts=result.counts,
                )
                marker = library.finalizeIteration(finalize)
                self._publishFinalizing(
                    _CONFIRMING_COMMIT,
                    activity=result.activity, action=result.action, counts=result.counts,
                )
                controller.recordCommit(marker)
            except LibraryGitError as error:
                return WorkflowResult(
                    "failed", result.activity, result.action, result.answer,
                    result.counts, str(error),
                )
            return result

    def _run(self) -> WorkflowResult:
        library = KnowledgeLibrary.load(self.config)
        controller = WorkflowController(library, self.request)
        return self._runController(controller)

    def _finishCheckpoint(
        self, library: KnowledgeLibrary, checkpoint: dict,
    ) -> WorkflowResult:
        if checkpoint.get("libraryRoot") != str(library.root):
            raise WorkflowError("Checkpoint belongs to a different knowledge library")
        if checkpoint.get("request") != self.request.toDict():
            raise WorkflowError(
                "A different request has an unfinished checkpoint; refusing to overwrite it"
            )
        finalize = checkpoint["finalize"]
        result = finalize.get("result") if isinstance(finalize, dict) else None
        if not isinstance(result, dict):
            return WorkflowResult(
                "failed", None, None, reason="Checkpoint has no final result",
            )
        activity = result.get("activity")
        action = result.get("action")
        counts = result.get("counts", {})
        try:
            self._publishFinalizing(
                _COMMITTING_KNOWLEDGE,
                activity=activity, action=action, counts=counts,
            )
            marker = library.finalizeIteration(finalize)
            self._publishFinalizing(
                _CONFIRMING_COMMIT,
                activity=activity, action=action, counts=counts,
            )
        except LibraryGitError as error:
            return WorkflowResult(
                "failed", activity, action,
                result.get("answer"), counts, str(error),
            )
        if self.run is not None:
            marked = {**checkpoint, "commit": {**marker, "committed": True}}
            self.run.setCheckpoint(marked)
        return WorkflowResult(
            "succeeded", activity, action,
            result.get("answer"), counts, None,
        )

    def _resultFromController(self, controller: WorkflowController) -> WorkflowResult:
        return WorkflowResult(
            "succeeded", controller.activity, controller.action,
            controller.answer, controller.counts(), None,
        )

    def _publishFinalizing(
        self, phase: str, *, activity, action, counts,
    ) -> None:
        """Publish the real closing phase before its business action starts."""
        if self.run is None:
            return
        self.run.publish(
            "finalizing",
            activity=activity,
            action=action,
            current={"processingStage": phase},
            progress=counts if isinstance(counts, dict) else {},
            trigger=phase,
        )

    @classmethod
    def _settingsForRequest(
        cls, config: Config, environment, implementations, library,
    ):
        """Open the Agent archive once and return its builder seed and paths."""
        settings = AgentConfig.open(
            impl=config.harnessImplementation(implementations),
        )
        environment = dict(os.environ if environment is None else environment)
        library = (
            config.getPath("library") if library is None
            else cls._path(library, "library root")
        )
        if library is None:
            raise ValueError(
                "Workflow execution requires a configured knowledge library"
            )
        return (
            cls._seedFor(config, settings, environment),
            cls._businessPaths(config, settings, library),
        )

    @staticmethod
    def _seedFor(config: Config, settings: AgentConfig, environment) -> AgentConfigBuilder:
        """The OpenLibr-owned sandbox, environment, model and tool policy."""
        builder = settings.toBuilder()
        impl = builder.harness.impl()
        builder.env.mode("sandbox")
        builder.env.env_vals.update(environment)
        if config.model is not None:
            builder.model(impl.parseModel(config.model))
        if impl is NativeHarness:
            builder.harness.options({"allowedTools": ["run_command"]})
        return builder

    @staticmethod
    def _businessPaths(
        config: Config, settings: AgentConfig, library: Path,
    ) -> dict[str, Path]:
        """The configured resources and real owners used only for isolation checks."""
        locations = {
            name: path for name in config.toDict()["paths"]
            if (path := config.getPath(name)) is not None
        }
        locations["config"] = config.configFile
        locations["agent"] = settings.adapter_home
        locations["library"] = library
        return locations

    @classmethod
    def _grants(
        cls, builder: AgentConfigBuilder, material_paths, locations,
        task_directory=None,
    ) -> list[tuple[Path, bool]]:
        """Declare and check the exact sandbox grants for one Agent."""
        impl = builder.harness.impl()
        environment = builder.env.env_vals()
        workspace = builder.env.workspace()
        materials = tuple(
            cls._path(path, "material path") for path in material_paths
        )
        task_directory = (
            None if task_directory is None
            else cls._path(task_directory, "task directory")
        )
        grants = ClientResources().runtimePaths(impl, environment)
        grants.extend((material, False) for material in materials)
        if task_directory is not None:
            grants.append((task_directory, True))
        cls._assertWorkflowPaths(
            locations, workspace, task_directory, materials, grants,
        )
        return grants

    @classmethod
    def _assertWorkflowPaths(
        cls, locations: dict[str, Path], workspace: Path | None,
        task_directory: Path | None, materials: tuple[Path, ...],
        grants: list[tuple[Path, bool]],
    ) -> None:
        library = cls._resolved(locations["library"])
        protected = cls._protect(locations, library)
        workspaceResolved = None if workspace is None else cls._resolved(workspace)

        inputs = [("Material path", material, True) for material in materials]
        if workspace is not None:
            inputs.append(("Workspace", workspace, False))
        if task_directory is not None:
            inputs.append(("Task metadata directory", task_directory, False))
        for label, path, rejectSymlink in inputs:
            cls._assertInput(label, path, rejectSymlink=rejectSymlink)
            cls._assertProtected(label, path, protected, library)
        for label, path in (
            ("Workspace", workspace),
            ("Task metadata directory", task_directory),
        ):
            if path is None:
                continue
            for material in materials:
                cls._assertNotMaterial(label, path, material)

        authorized: dict[Path, bool] = {}
        for path, writable in grants:
            if not path.is_absolute():
                raise ValueError(f"Whitelist entry must be absolute: {path}")
            resolved = cls._resolved(path)
            if authorized.setdefault(resolved, writable) != writable:
                raise ValueError(
                    "Conflicting workflow path authorization: " + str(path)
                )
            cls._assertProtected("Whitelist entry", path, protected, library)
            if resolved == workspaceResolved:
                raise ValueError(
                    "Workspace must not also be a workflow whitelist path: "
                    + str(path)
                )
            if writable:
                for material in materials:
                    cls._assertNotMaterial("Writable path", path, material)

    @classmethod
    def _protect(
        cls, locations: dict[str, Path], library: Path,
    ) -> tuple[Path, ...]:
        """Keep every configured business resource outside the library."""
        for name, path in locations.items():
            if name == "library":
                continue
            cls._assertOutsideLibrary("paths." + name, path, library)
        roots = [library]
        for name in ("config", "state", "logs", "artifacts", "agent"):
            path = locations.get(name)
            if path is not None:
                roots.append(cls._resolved(path))
        return tuple(dict.fromkeys(roots))

    @classmethod
    def _assertOutsideLibrary(cls, label: str, path: Path, library: Path) -> None:
        resolved = cls._resolved(path)
        if cls._overlaps(resolved, library):
            raise ValueError(
                f"{label} must not overlap the knowledge library: {resolved}"
            )

    @classmethod
    def _assertProtected(
        cls, label: str, path: Path, protected: tuple[Path, ...], library: Path,
    ) -> None:
        resolved = cls._resolved(path)
        for root in protected:
            if not cls._overlaps(resolved, root):
                continue
            if root == library:
                raise ValueError(
                    f"{label} must not overlap the knowledge library: {resolved}"
                )
            raise ValueError(
                f"{label} must not overlap protected resource {root}: {resolved}"
            )

    @classmethod
    def _assertNotMaterial(cls, label: str, path: Path, material: Path) -> None:
        resolved = cls._resolved(path)
        if cls._overlaps(resolved, cls._resolved(material)):
            raise ValueError(
                f"{label} must not overlap material directory: {resolved}"
            )

    @staticmethod
    def _assertInput(
        label: str, path: Path, *, rejectSymlink: bool = False,
    ) -> None:
        value = Path(path)
        if not value.is_absolute():
            raise ValueError(f"{label} must be absolute: {value}")
        if rejectSymlink and value.is_symlink():
            raise ValueError(f"{label} must not be a symlink: {value}")
        for ancestor in value.absolute().parents:
            if ancestor.is_symlink():
                raise ValueError(
                    f"{label} must not have a symlink ancestor: {ancestor}"
                )

    @staticmethod
    def _resolved(path: Path) -> Path:
        try:
            return Path(path).resolve()
        except OSError:
            return Path(path).absolute()

    @staticmethod
    def _overlaps(path: Path, root: Path) -> bool:
        return (
            path == root or path.is_relative_to(root)
            or root.is_relative_to(path)
        )

    @staticmethod
    def _path(value: str | Path, name: str) -> Path:
        if not isinstance(value, (str, Path)):
            raise TypeError(f"{name} must be a path")
        return Path(value)


def validateWorkflowResources(
    config: Config, materialPaths: Iterable[str | Path] = (),
    libraryRoot: str | Path | None = None, *,
    workspace: str | Path | None = None,
    implementations: Mapping[str, type] | None = None,
    environment: Mapping[str, str] | None = None,
) -> None:
    """Check the workflow inputs before opening the run log and library."""
    builder, locations = WorkflowInvocation._settingsForRequest(
        config, environment, implementations, libraryRoot,
    )
    builder.env.workspace(workspace)
    builder.env.paths(
        WorkflowInvocation._grants(builder, materialPaths, locations)
    )
    builder.validate()


def createWorkflowAgent(
    config: Config, workspace: str | Path,
    materialPaths: Iterable[str | Path] = (),
    taskDirectory: str | Path | None = None, libraryRoot: str | Path | None = None, *,
    implementations: Mapping[str, type] | None = None,
    environment: Mapping[str, str] | None = None,
) -> Agent:
    """Create the Agent for the next business state, using its actual work directories."""
    builder, locations = WorkflowInvocation._settingsForRequest(
        config, environment, implementations, libraryRoot,
    )
    workspace = WorkflowInvocation._path(workspace, "workspace")
    builder.env.workspace(workspace)
    builder.env.paths(
        WorkflowInvocation._grants(
            builder, materialPaths, locations, taskDirectory,
        )
    )
    return Agent(builder)
