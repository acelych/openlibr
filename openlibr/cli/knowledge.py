"""Agent-facing CLI clients for the invocation-bound task and query routes."""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from ..core.experience import JsonValue
from ..workflows.controller import SubmissionResult, WorkflowError, WorkflowTask


class WorkflowClientError(Exception):
    """A loopback workflow rejection with its command-segment location."""

    def __init__(
        self, problem: str, *, stage: int | None = None,
        command: str | None = None, operation: str | None = None,
    ) -> None:
        super().__init__(problem)
        self.stage = stage
        self.command = command
        self.operation = operation


class WorkflowClient:
    """Invocation-bound task and query client with its own environment snapshot."""

    def __init__(self, environment: dict[str, str] | None = None) -> None:
        self.environment = dict(os.environ if environment is None else environment)

    def _base(self) -> str:
        value = self.environment.get("OPENLIBR_SUBMISSION_URL")
        if not value:
            raise WorkflowClientError(
                "No workflow invocation is active (missing OPENLIBR_SUBMISSION_URL)",
                command="workflow", operation="request",
            )
        return value.rstrip("/")

    def _request(
        self, path: str, *, body: dict | None = None, operation: str,
    ) -> dict:
        headers = {
            "Authorization": "Bearer " + self.environment.get("OPENLIBR_SUBMISSION_TOKEN", ""),
            "Content-Type": "application/json",
        }
        request = Request(
            self._base() + path,
            data=json.dumps(body, allow_nan=False).encode("utf-8") if body is not None else None,
            headers=headers,
            method="POST" if body is not None else "GET",
        )
        try:
            with build_opener(ProxyHandler({})).open(request, timeout=10) as response:
                value = json.load(response)
        except HTTPError as error:
            try:
                value = json.load(error)
            except ValueError:
                value = {"error": {"problem": "Workflow request rejected"}}
            detail = value.get("error") if isinstance(value, dict) else None
            if isinstance(detail, dict):
                problem = detail.get("problem")
                if not isinstance(problem, str) or not problem:
                    problem = "Workflow request rejected"
                raise WorkflowClientError(
                    problem,
                    stage=detail.get("stage") if isinstance(detail.get("stage"), int) else None,
                    command=detail.get("command") if isinstance(detail.get("command"), str) else None,
                    operation=detail.get("operation") if isinstance(detail.get("operation"), str) else operation,
                ) from error
            if isinstance(detail, str) and detail:
                raise WorkflowClientError(
                    detail, command="workflow", operation=operation,
                ) from error
            raise WorkflowClientError(
                "Workflow request rejected", command="workflow", operation=operation,
            ) from error
        if not isinstance(value, dict):
            raise WorkflowClientError(
                "Invalid workflow response", command="workflow", operation=operation,
            )
        return value

    def taskGet(self) -> WorkflowTask | SubmissionResult:
        value = self._request("/task", operation="task --get")
        raw = value.get("task")
        if raw is not None and not isinstance(raw, dict):
            raise WorkflowClientError(
                "Invalid task response", command="task", operation="task --get",
            )
        stateComplete = bool(value.get("stateComplete", False))
        finished = bool(value.get("finished", False))
        if raw is None:
            if not (stateComplete or finished):
                raise WorkflowClientError(
                    "Workflow returned no current task",
                    command="task", operation="task --get",
                )
            return SubmissionResult(
                "", stateComplete=stateComplete, finished=finished,
            )
        try:
            task = WorkflowTask.fromDict(raw)
        except (KeyError, TypeError, ValueError) as error:
            raise WorkflowClientError(
                f"Invalid task response: {error}",
                command="task", operation="task --get",
            ) from error
        taskFile = self.environment.get("OPENLIBR_TASK_FILE")
        if taskFile and task.taskId:
            Path(taskFile).write_text(task.taskId, encoding="utf-8")
        # A completion query has no task id, but it must not erase the last
        # submitted task: a retry of that final submission still needs the old
        # binding in order to replay the cached result.
        return task

    def taskSet(self, payload: JsonValue) -> SubmissionResult:
        taskFile = self.environment.get("OPENLIBR_TASK_FILE")
        taskId = None
        if taskFile:
            path = Path(taskFile)
            try:
                taskId = path.read_text(encoding="utf-8").strip() or None
            except FileNotFoundError:
                taskId = None
        if taskId is None:
            raise WorkflowClientError(
                "No task is bound; run task --get before task --set",
                command="task", operation="task --set",
            )
        # Keep the submitted task id in the binding file. A transport retry runs
        # the same command again and must replay the old task instead of consuming
        # the task named in a previously received response. The next task is
        # bound by an explicit task --get, which also allows adjacent tasks to use
        # the same answer.
        value = self._request("/task", body={
            "invocationId": self.environment.get("OPENLIBR_INVOCATION_ID"),
            "payload": payload,
            "taskId": taskId,
        }, operation="task --set")
        receipt = value.get("receipt")
        if not isinstance(receipt, dict):
            raise WorkflowClientError(
                "Invalid submission response", command="task", operation="task --set",
            )
        try:
            return SubmissionResult.fromDict(receipt)
        except (KeyError, TypeError, ValueError, WorkflowError) as error:
            raise WorkflowClientError(
                f"Invalid submission response: {error}",
                command="task", operation="task --set",
            ) from error

    def runQuery(self, chain: list[dict]) -> dict:
        value = self._request("/query", body={
            "invocationId": self.environment.get("OPENLIBR_INVOCATION_ID"),
            "chain": chain,
        }, operation="query")
        result = value.get("result")
        if not isinstance(result, dict):
            raise WorkflowClientError(
                "Invalid query response", command="query", operation="query",
            )
        return result


def taskGet(environment: dict[str, str]) -> WorkflowTask | SubmissionResult:
    return WorkflowClient(environment).taskGet()


def taskSet(environment: dict[str, str], payload: JsonValue) -> SubmissionResult:
    return WorkflowClient(environment).taskSet(payload)


def runQuery(environment: dict[str, str], chain: list[dict]) -> dict:
    return WorkflowClient(environment).runQuery(chain)
