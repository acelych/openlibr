"""Agent-facing CLI clients for the invocation-bound task/seek routes."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import ProxyHandler, Request, build_opener

from ..core.experience import JsonValue


def _base(environment: dict[str, str]) -> str:
    value = environment.get("OPENLIBR_SUBMISSION_URL")
    if not value:
        raise ValueError("No workflow invocation is active (missing OPENLIBR_SUBMISSION_URL)")
    return value.rstrip("/")


def _request(environment: dict[str, str], path: str, *, body: dict | None = None) -> dict:
    headers = {
        "Authorization": "Bearer " + environment.get("OPENLIBR_SUBMISSION_TOKEN", ""),
        "Content-Type": "application/json",
    }
    request = Request(
        _base(environment) + path,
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
            value = {"error": "Workflow request rejected"}
        raise ValueError(value.get("error", "Workflow request rejected")) from error
    if not isinstance(value, dict):
        raise ValueError("Invalid workflow response")
    return value


def taskGet(environment: dict[str, str]) -> str:
    value = _request(environment, "/task")
    taskId = value.get("taskId")
    taskFile = environment.get("OPENLIBR_TASK_FILE")
    if taskFile and isinstance(taskId, str) and taskId:
        Path(taskFile).write_text(taskId, encoding="utf-8")
    # A completion query has no next task id, but it must not erase the last
    # submitted task: a retry of that final submission still needs the old
    # binding in order to replay the cached result.
    return str(value.get("text", ""))


def taskSet(environment: dict[str, str], payload: JsonValue) -> str:
    taskFile = environment.get("OPENLIBR_TASK_FILE")
    taskId = None
    if taskFile:
        path = Path(taskFile)
        try:
            taskId = path.read_text(encoding="utf-8").strip() or None
        except FileNotFoundError:
            taskId = None
    if taskId is None:
        raise ValueError("No task is bound; run task --get before task --set")
    # Keep the submitted task id in the binding file. A transport retry runs
    # the same command again and must replay the old task instead of consuming
    # the task named in a previously received response. The next task is
    # bound by an explicit task --get, which also allows adjacent tasks to use
    # the same answer.
    value = _request(environment, "/task", body={
        "invocationId": environment.get("OPENLIBR_INVOCATION_ID"),
        "payload": payload,
        "taskId": taskId,
    })
    return str(value.get("text", ""))


def seekTags(environment: dict[str, str], tag: str | None = None) -> str:
    if tag is None:
        return str(_request(environment, "/seek/tags").get("text", ""))
    return str(_request(environment, "/seek/tag?name=" + quote(tag)).get("text", ""))


def seekExperience(environment: dict[str, str], expId: str) -> str:
    return str(_request(environment, "/seek/exp?id=" + quote(expId)).get("text", ""))
