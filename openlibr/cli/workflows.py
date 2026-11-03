"""CLI adapters for add/ask and the Agent-facing task/seek routes."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from ..pipeline import createWorkflowExecutor, validateWorkflowResources
from ..config import Config
from ..logging import RunLog
from ..storage.library import KnowledgeLibrary, LibraryGitError
from ..workflows.controller import WorkflowController, WorkflowError, WorkflowRequest
from ..workflows.runner import WorkflowResult, WorkflowRunner


_PREPARING_COMMIT = "preparing_commit"
_COMMITTING_KNOWLEDGE = "committing_knowledge"
_CONFIRMING_COMMIT = "confirming_commit"


def _publishFinalizing(
    run: RunLog | None, phase: str, *, activity, action, counts,
) -> None:
    """Publish the real closing phase before its business action starts."""
    if run is None:
        return
    run.publish(
        "finalizing",
        activity=activity,
        action=action,
        current={"processingStage": phase},
        progress=counts if isinstance(counts, dict) else {},
        trigger=phase,
    )


def runAdd(config: Config, request: WorkflowRequest, run: RunLog) -> WorkflowResult:
    return _runUpdate(config, request, run, materials=[Path(path) for path in request.materials])


def runAsk(config: Config, request: WorkflowRequest, run: RunLog) -> WorkflowResult:
    return _run(config, request, run, materials=[Path(path) for path in request.materials])


def _runUpdate(
    config: Config, request: WorkflowRequest, run: RunLog, *, materials: list[Path],
) -> WorkflowResult:
    resolvedMaterials = _resolveMaterials(materials)
    validateWorkflowResources(config, resolvedMaterials, config.getPath("library"))
    library = KnowledgeLibrary.load(config)
    with library.lock():
        # The library was opened before the writer lock. Another config may
        # have committed in between, so refresh both raw files, graph and base
        # version only after the lock is held.
        library.reload()
        checkpoint = run.previousCheckpoint if run is not None else None
        if checkpoint is not None and checkpoint.get("finalize"):
            return _finishCheckpoint(library, request, checkpoint, run)
        if checkpoint is not None:
            controller = WorkflowController.recover(
                library, request, checkpoint,
                persist=run.setCheckpoint if run is not None else None,
                checkpointKey=run.checkpointKey if run is not None else None,
            )
        else:
            library.assertIterationStart()
            controller = WorkflowController(
                library, request,
                persist=run.setCheckpoint if run is not None else None,
                baseVersion=library.version(),
            )
        result = (
            _resultFromController(controller)
            if controller.finished
            else _runController(config, controller, resolvedMaterials, run)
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
            _publishFinalizing(
                run, _PREPARING_COMMIT,
                activity=result.activity, action=result.action, counts=result.counts,
            )
            controller.prepareFinalize(resultPayload)
            finalize = controller.checkpoint()["finalize"]
            _publishFinalizing(
                run, _COMMITTING_KNOWLEDGE,
                activity=result.activity, action=result.action, counts=result.counts,
            )
            marker = library.finalizeIteration(finalize)
            _publishFinalizing(
                run, _CONFIRMING_COMMIT,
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
    library: KnowledgeLibrary, request: WorkflowRequest, checkpoint: dict,
    run: RunLog | None,
) -> WorkflowResult:
    if checkpoint.get("libraryRoot") != str(library.root):
        raise WorkflowError("Checkpoint belongs to a different knowledge library")
    if checkpoint.get("request") != request.toDict():
        raise WorkflowError(
            "A different request has an unfinished checkpoint; refusing to overwrite it"
        )
    finalize = checkpoint["finalize"]
    result = finalize.get("result") if isinstance(finalize, dict) else None
    if not isinstance(result, dict):
        return WorkflowResult("failed", None, None, reason="Checkpoint has no final result")
    activity = result.get("activity")
    action = result.get("action")
    counts = result.get("counts", {})
    try:
        _publishFinalizing(
            run, _COMMITTING_KNOWLEDGE,
            activity=activity, action=action, counts=counts,
        )
        marker = library.finalizeIteration(finalize)
        _publishFinalizing(
            run, _CONFIRMING_COMMIT,
            activity=activity, action=action, counts=counts,
        )
    except LibraryGitError as error:
        return WorkflowResult(
            "failed", activity, action,
            result.get("answer"), counts, str(error),
        )
    if run is not None:
        marked = {**checkpoint, "commit": {**marker, "committed": True}}
        run.setCheckpoint(marked)
    return WorkflowResult(
        "succeeded", activity, action,
        result.get("answer"), counts, None,
    )


def _resultFromController(controller: WorkflowController) -> WorkflowResult:
    return WorkflowResult(
        "succeeded", controller.activity, controller.action,
        controller.answer, controller.counts(), None,
    )


def _run(
    config: Config, request: WorkflowRequest, run: RunLog, *, materials: list[Path],
) -> WorkflowResult:
    resolvedMaterials = _resolveMaterials(materials)
    validateWorkflowResources(config, resolvedMaterials, config.getPath("library"))
    library = KnowledgeLibrary.load(config)
    controller = WorkflowController(library, request)
    return _runController(config, controller, resolvedMaterials, run)


def _runController(
    config: Config, controller: WorkflowController,
    resolvedMaterials: list[Path], run: RunLog | None,
) -> WorkflowResult:
    request = controller.request
    with TemporaryDirectory(prefix="workflow-", dir=config.ensureDirectory("temporary")) as temporary:
        work = Path(temporary)
        taskDirectory = work / "task"
        taskDirectory.mkdir(parents=True, exist_ok=True)
        materialsFile = None
        if request.text:
            materialsFile = work / "materials.txt"
            materialsFile.write_text(request.text, encoding="utf-8")
        executor = createWorkflowExecutor(
            config, work, resolvedMaterials, taskDirectory, controller.library.root,
        )
        return WorkflowRunner(
            controller, taskDirectory=taskDirectory, materialsFile=materialsFile,
            materialPaths=tuple(resolvedMaterials), workDirectory=work,
        ).run(executor, run)


def _resolveMaterials(materials: list[Path]) -> list[Path]:
    resolved = []
    for material in materials:
        path = material.resolve()
        if not (path.is_file() or path.is_dir()):
            raise ValueError(f"Material path must be a regular file or directory: {material}")
        resolved.append(path)
    return resolved
