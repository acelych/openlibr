"""CLI adapters for add/ask and the Agent-facing task/seek routes."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from ..bootstrap import createWorkflowExecutor, validateWorkflowResources
from ..config import Config
from ..logging import RunLog
from ..storage.library import KnowledgeLibrary
from ..workflows.controller import WorkflowController, WorkflowRequest
from ..workflows.runner import WorkflowResult, WorkflowRunner


def runAdd(config: Config, request: WorkflowRequest, run: RunLog) -> WorkflowResult:
    return _run(config, request, run, materials=[Path(path) for path in request.materials])


def runAsk(config: Config, request: WorkflowRequest, run: RunLog) -> WorkflowResult:
    return _run(config, request, run, materials=[])


def _run(
    config: Config, request: WorkflowRequest, run: RunLog, *, materials: list[Path],
) -> WorkflowResult:
    resolvedMaterials = []
    for material in materials:
        path = material.expanduser().resolve()
        if not path.is_dir():
            raise ValueError(f"Material directory is not a directory: {material}")
        resolvedMaterials.append(path)
    validateWorkflowResources(config, resolvedMaterials, config.getPath("library"))
    library = KnowledgeLibrary.load(config)
    controller = WorkflowController(library, request)
    with TemporaryDirectory(prefix="workflow-", dir=config.ensureDirectory("temporary")) as temporary:
        work = Path(temporary)
        taskDirectory = work / "task"
        taskDirectory.mkdir(parents=True, exist_ok=True)
        materialsFile = None
        if request.text:
            materialsFile = work / "materials.txt"
            materialsFile.write_text(request.text, encoding="utf-8")
        executor = createWorkflowExecutor(
            config, work, resolvedMaterials, taskDirectory, library.root,
        )
        return WorkflowRunner(
            controller, taskDirectory=taskDirectory, materialsFile=materialsFile,
            materialDirectories=tuple(resolvedMaterials), workDirectory=work,
            pythonPath=Path(__file__).resolve().parents[2],
        ).run(executor, run)
