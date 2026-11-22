"""Thin CLI adapters over the workflow invocation business object."""

from __future__ import annotations

from ..config import Config
from ..logging import RunLog
from ..workflows.controller import WorkflowRequest
from ..workflows.invocation import WorkflowInvocation
from ..workflows.runner import WorkflowResult


def runAdd(
    config: Config, request: WorkflowRequest, run: RunLog | None,
) -> WorkflowResult:
    return WorkflowInvocation(config, request, run).runAdd()


def runAsk(
    config: Config, request: WorkflowRequest, run: RunLog | None,
) -> WorkflowResult:
    return WorkflowInvocation(config, request, run).runAsk()
