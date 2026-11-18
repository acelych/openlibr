"""CLI adapters for add/ask and the Agent-facing task/seek routes."""

from __future__ import annotations

from functools import partial
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ..pipeline import createWorkflowAgent, validateWorkflowResources
from ..config import Config
from ..logging import RunLog
from ..storage.library import KnowledgeLibrary, LibraryGitError
from ..workflows.controller import (
    WorkflowController, WorkflowError, WorkflowRequest, requestKey,
)
from ..workflows.runner import WorkflowResult, WorkflowRunner


_PREPARING_COMMIT = "preparing_commit"
_COMMITTING_KNOWLEDGE = "committing_knowledge"
_CONFIRMING_COMMIT = "confirming_commit"


class WorkflowInvocation:
    """One add or ask workflow with its config, prepared request and run."""

    def __init__(
        self, config: Config, request: WorkflowRequest, run: RunLog | None = None,
    ) -> None:
        self.config = config
        self.request = request
        self.run = run
        self._prepared: tuple[list[Path], str] | None = None

    def prepare(self) -> "WorkflowInvocation":
        if self._prepared is None:
            materials = self._resolveMaterials(
                [Path(path) for path in self.request.materials],
            )
            validateWorkflowResources(
                self.config, materials, self.config.getPath("library"),
                environment=os.environ,
            )
            self._prepared = (materials, requestKey(self.request))
        return self

    @property
    def materials(self) -> list[Path]:
        prepared = self.prepare()._prepared
        assert prepared is not None
        return prepared[0]

    @property
    def requestKey(self) -> str:
        prepared = self.prepare()._prepared
        assert prepared is not None
        return prepared[1]

    def bind(self, run: RunLog | None) -> "WorkflowInvocation":
        self.run = run
        return self

    def runAdd(self) -> WorkflowResult:
        return self._runUpdate(self.materials)

    def runAsk(self) -> WorkflowResult:
        return self._run(self.materials)

    def _runUpdate(self, resolvedMaterials: list[Path]) -> WorkflowResult:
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
                else self._runController(controller, resolvedMaterials)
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

    def _run(self, resolvedMaterials: list[Path]) -> WorkflowResult:
        library = KnowledgeLibrary.load(self.config)
        controller = WorkflowController(library, self.request)
        return self._runController(controller, resolvedMaterials)

    def _runController(
        self, controller: WorkflowController, resolvedMaterials: list[Path],
    ) -> WorkflowResult:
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
            agentFactory = partial(
                createWorkflowAgent,
                self.config, work, resolvedMaterials, taskDirectory,
                controller.library.root,
                environment=os.environ,
            )
            return WorkflowRunner(
                controller, taskDirectory=taskDirectory, materialsFile=materialsFile,
                materialPaths=tuple(resolvedMaterials), workDirectory=work,
            ).run(agentFactory, self.run)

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

    def _resolveMaterials(self, materials: list[Path]) -> list[Path]:
        resolved = []
        for material in materials:
            path = material.resolve()
            if not (path.is_file() or path.is_dir()):
                raise ValueError(
                    f"Material path must be a regular file or directory: {material}"
                )
            resolved.append(path)
        return resolved


def runAdd(
    config: Config, request: WorkflowRequest, run: RunLog | None,
) -> WorkflowResult:
    return WorkflowInvocation(config, request, run).runAdd()


def runAsk(
    config: Config, request: WorkflowRequest, run: RunLog | None,
) -> WorkflowResult:
    return WorkflowInvocation(config, request, run).runAsk()
