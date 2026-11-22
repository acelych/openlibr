"""One add/ask workflow: its real inputs, preflight and per-state Agents."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from openlibr.agent import Agent, AgentConfigBuilder

from ..config import Config
from ..logging import RunLog
from ..storage.library import KnowledgeLibrary, LibraryGitError
from .client import ClientResources
from .controller import (
    WorkflowController, WorkflowError, WorkflowRequest, _RequestIdentity, requestKey,
)
from .runner import WorkflowResult, WorkflowRunner


_PREPARING_COMMIT = "preparing_commit"
_COMMITTING_KNOWLEDGE = "committing_knowledge"
_CONFIRMING_COMMIT = "confirming_commit"


class WorkflowInvocation:
    """One add or ask workflow with its config, materials and environment."""

    config: Config
    request: WorkflowRequest
    _runlog: RunLog
    materials: tuple[Path, ...]
    _seed: AgentConfigBuilder | None
    _locations: dict[str, Path]
    _request_key: str | None
    _consumed: bool

    def __init__(
        self, config: Config, request: WorkflowRequest,
        *, environment: dict[str, str] | None = None,
        implementations: Mapping[str, type] | None = None,
    ) -> None:
        self.config = config
        self.request = request
        self._environment = dict(os.environ if environment is None else environment)
        self._implementations = implementations
        self._seed = None
        self._locations = {}
        self.materials = tuple(
            self._path(path, "material path") for path in request.materials
        )
        self._request_key = None
        self._consumed = False
        self._entry_lock = Lock()

    def _prepare(self) -> None:
        if self._request_key is None:
            key = requestKey(self.request)
            library = self.config.getPath("library")
            temporary = self.config.getPath("temporary")
            if library is None or temporary is None:
                raise ValueError("Workflow requires configured library and temporary paths")
            locations = {
                name: path for name in self.config.toDict()["paths"]
                if (path := self.config.getPath(name)) is not None
            }
            locations.update(config=self.config.configFile, library=library,
                             agent=Config.agentDirectory(self._environment))
            protected = self._protect(locations, self._resolved(library))
            self._assertProtected("Temporary directory", temporary, protected, self._resolved(library))
            for material in self.materials:
                self._assertInput("Material path", material, rejectSymlink=True)
                self._assertProtected("Material path", material, protected, self._resolved(library))
                if self._resolved(temporary).is_relative_to(self._resolved(material)):
                    raise ValueError(
                        f"Temporary directory must not overlap material directory: {temporary}"
                    )
            self._request_key = key

    def _prepareAgent(self) -> None:
        if self._seed is None:
            seed, locations = self._settingsForRequest(
                self.config, self._environment, self._implementations, None,
            )
            self._seed, self._locations = seed, locations

    def runAdd(self) -> WorkflowResult:
        self._consume()
        if self.request.operation not in {"add", "merge"}:
            raise ValueError("runAdd requires an add or merge request")
        return self._execute()

    def runAsk(self) -> WorkflowResult:
        self._consume()
        if self.request.operation != "ask":
            raise ValueError("runAsk requires an ask request")
        return self._execute()

    def _consume(self) -> None:
        with self._entry_lock:
            if self._consumed:
                raise RuntimeError("WorkflowInvocation has already been consumed")
            self._consumed = True

    def _execute(self) -> WorkflowResult:
        self._prepare()
        with RunLog.open(
            self.config, self.request.operation,
            checkpointKey=self._request_key if self.request.operation != "ask" else None,
        ) as run:
            self._runlog = run
            result = self._run() if self.request.operation == "ask" else self._runUpdate()
            if self.request.operation == "ask" and result.status == "succeeded" and result.answer is None:
                result = WorkflowResult(
                    "incomplete", result.activity, result.action, counts=result.counts,
                    reason="ask incomplete: no answer submitted",
                )
            run.finish(
                result.status,
                reason=None if result.status == "succeeded" else {"code": f"workflow_{result.status}"},
            )
        return result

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
                self._prepareAgent()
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
            ).run(newAgent, self._runlog)

    def _runUpdate(self) -> WorkflowResult:
        library = KnowledgeLibrary.load(self.config)
        with library.lock():
            # The library was opened before the writer lock. Another config may
            # have committed in between, so refresh both raw files, graph and base
            # version only after the lock is held.
            library.reload()
            checkpoint = self._runlog.previousCheckpoint
            if checkpoint is not None and checkpoint.get("finalize"):
                return self._finishCheckpoint(library, checkpoint)
            if checkpoint is not None:
                controller = WorkflowController.recover(
                    library, self.request, checkpoint,
                    persist=self._runlog.setCheckpoint,
                    checkpointKey=self._runlog.checkpointKey,
                )
            else:
                library.assertIterationStart()
                controller = WorkflowController(
                    library, self.request,
                    persist=self._runlog.setCheckpoint,
                    baseVersion=library.version(),
                    checkpointKey=self._runlog.checkpointKey,
                )
                self._runlog.publish(
                    "running", activity=controller.activity, action=controller.action,
                    progress=controller.counts(), trigger="workflow_started",
                )
                self._runlog.setCheckpoint(controller.checkpoint())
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
        self._runlog.publish("running", activity=controller.activity, action=controller.action,
                             progress=controller.counts(), trigger="workflow_started")
        return self._runController(controller)

    def _finishCheckpoint(
        self, library: KnowledgeLibrary, checkpoint: dict,
    ) -> WorkflowResult:
        WorkflowController.validateCheckpointStructure(checkpoint, library.root)
        if checkpoint.get("libraryRoot") != str(library.root):
            raise WorkflowError("Checkpoint belongs to a different knowledge library")
        if checkpoint.get("request") != self.request.toDict():
            raise WorkflowError(
                "A different request has an unfinished checkpoint; refusing to overwrite it"
            )
        identity = _RequestIdentity(self.request)
        if (checkpoint.get("key") != identity.key
                or checkpoint.get("materialManifest") != identity.manifest):
            raise WorkflowError("Checkpoint material inputs changed; refusing to recover")
        if self._runlog.checkpointKey != checkpoint.get("key"):
            raise WorkflowError("Checkpoint belongs to a different request identity")
        finalize = checkpoint["finalize"]
        if (not isinstance(finalize, dict)
                or checkpoint.get("pending") is not None
                or checkpoint.get("knowledge") != finalize.get("snapshot")
                or library.contents() != finalize.get("snapshot")):
            raise WorkflowError("Checkpoint knowledge baseline is invalid or changed")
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
            recorded = checkpoint.get("commit")
            if recorded is None:
                marker = library.finalizeIteration(finalize)
            else:
                if not library.verifyCommittedIteration(finalize, recorded):
                    raise WorkflowError("Checkpoint commit marker does not match Git")
                marker = {key: value for key, value in recorded.items() if key != "committed"}
            self._publishFinalizing(
                _CONFIRMING_COMMIT,
                activity=activity, action=action, counts=counts,
            )
        except LibraryGitError as error:
            return WorkflowResult(
                "failed", activity, action,
                result.get("answer"), counts, str(error),
            )
        marked = {**checkpoint, "commit": {**marker, "committed": True}}
        self._runlog.setCheckpoint(marked)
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
        self._runlog.publish(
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
        environment = dict(os.environ if environment is None else environment)
        settings = AgentConfigBuilder.loadFrom(
            Config.agentDirectory(environment),
            impl=config.harnessImplementation(implementations),
        )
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
    def _seedFor(config: Config, settings: AgentConfigBuilder, environment) -> AgentConfigBuilder:
        """The OpenLibr-owned sandbox, environment, model and tool policy."""
        builder = AgentConfigBuilder(settings)
        impl = builder.harness.impl()
        builder.env.mode("sandbox")
        builder.env.env_vals.update(environment)
        if config.model is not None:
            builder.model(impl.parseModel(config.model))
        options = impl.commandOptions()
        if options is None:
            raise ValueError("Selected harness does not support the required command tool")
        current = dict(builder.harness.options())
        for key, value in options.items():
            if key in current and current[key] != value:
                raise ValueError(f"Conflicting harness command option: {key}")
            current[key] = value
        builder.harness.options(current)
        return builder

    @staticmethod
    def _businessPaths(
        config: Config, settings: AgentConfigBuilder, library: Path,
    ) -> dict[str, Path]:
        """The configured resources and real owners used only for isolation checks."""
        locations = {
            name: path for name in config.toDict()["paths"]
            if (path := config.getPath(name)) is not None
        }
        locations["config"] = config.configFile
        locations["agent"] = settings.directory()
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
    """Check the Agent resources required for workflow execution."""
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
