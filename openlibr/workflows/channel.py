"""Invocation-bound loopback channel for ``task`` and ``seek`` CLI calls."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock, Thread
from urllib.parse import parse_qs, urlparse

import yaml

from .controller import WorkflowController, WorkflowError, WorkflowTask


def formatTask(task: WorkflowTask) -> str:
    """Render one task as terminal YAML, with its example kept as JSON."""
    document: dict = {
        "任务": {
            "activity": task.activity,
            "action": task.action,
            "item": task.itemId,
        },
        "说明": task.instruction,
    }
    if task.details:
        document["范围"] = list(task.details)
    lines = yaml.safe_dump(
        document, allow_unicode=True, sort_keys=False,
        default_flow_style=False, default_style='"', indent=2,
    ).rstrip("\n").splitlines()
    if task.example is not None:
        lines.append("提交格式（task --set 使用 JSON）:")
        example = json.dumps(task.example, ensure_ascii=False, indent=2)
        lines.extend("  " + line for line in example.splitlines())
    return "\n".join(lines)


def taskText(controller: WorkflowController) -> str:
    """Terminal text for a task GET, including state-boundary messages."""
    if controller.finished:
        return "任务完成。"
    if controller.stateComplete:
        return "当前状态工作完成。"
    task = controller.task()
    if task is None:
        raise WorkflowError("No current task")
    return formatTask(task)


class WorkflowChannel:
    """Serves the current invocation's task/seek routes with one credential."""

    def __init__(
        self,
        invocationId: str,
        controller: WorkflowController,
        submissionTexts: dict[str, str] | None = None,
    ) -> None:
        self.invocationId = invocationId
        self.controller = controller
        self._token = secrets.token_urlsafe(32)
        self._lock = Lock()
        self._submissionTexts = submissionTexts if submissionTexts is not None else {}
        self._taskFile = Path(
            NamedTemporaryFile(prefix="openlibr-task-", delete=False).name
        )

    @property
    def taskFile(self) -> Path:
        return self._taskFile

    def submissionText(self, taskId: str, result) -> str:
        """Materialize a submission receipt once, then replay it verbatim.

        The controller caches the consumed result by task id, while the next
        task text belongs to this interface. Caching the rendered text keeps a
        replay of an old submission from reading the controller's newer task.
        """
        cached = self._submissionTexts.get(taskId)
        if cached is not None:
            return cached
        text = result.text
        if result.nextTaskId is not None:
            task = self.controller.task()
            if task is not None and task.taskId == result.nextTaskId:
                text = text + "\n" + formatTask(task)
        self._submissionTexts[taskId] = text
        return text

    def environment(self) -> dict[str, str]:
        base = f"http://127.0.0.1:{self._server.server_port}/workflow"
        return {
            "OPENLIBR_SUBMISSION_URL": base,
            "OPENLIBR_SUBMISSION_TOKEN": self._token,
            "OPENLIBR_INVOCATION_ID": self.invocationId,
            "OPENLIBR_TASK_FILE": str(self._taskFile),
        }

    def __enter__(self):
        channel = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if not self._authorized():
                    return
                url = urlparse(self.path)
                try:
                    with channel._lock:
                        if url.path == "/workflow/task":
                            task = channel.controller.task()
                            text = taskText(channel.controller)
                            self.reply(200, {
                                "text": text,
                                "taskId": task.taskId if task is not None else None,
                                "stateComplete": channel.controller.stateComplete,
                                "finished": channel.controller.finished,
                            })
                        elif url.path == "/workflow/seek/tags":
                            self.reply(200, {"text": channel.controller.seekTags()})
                        elif url.path == "/workflow/seek/tag":
                            name = parse_qs(url.query).get("name", [""])[0]
                            self.reply(200, {"text": channel.controller.seekTag(name)})
                        elif url.path == "/workflow/seek/exp":
                            expId = parse_qs(url.query).get("id", [""])[0]
                            self.reply(200, {"text": channel.controller.seekExperience(expId)})
                        else:
                            self.reply(404, {"error": "Unknown workflow endpoint"})
                except (WorkflowError, ValueError, KeyError) as error:
                    self.reply(422, {"error": str(error)})

            def do_POST(self):
                if not self._authorized():
                    return
                if urlparse(self.path).path != "/workflow/task":
                    self.reply(404, {"error": "Unknown workflow endpoint"})
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if size <= 0 or size > 8 * 1024 * 1024:
                        raise ValueError("Invalid submission body size")
                    body = json.loads(self.rfile.read(size))
                    if not isinstance(body, dict) or set(body) != {"invocationId", "payload", "taskId"}:
                        raise ValueError("Expected invocationId, payload and taskId")
                    if body["invocationId"] != channel.invocationId:
                        raise ValueError("Submission belongs to a different invocation")
                    with channel._lock:
                        result = channel.controller.submit(body["payload"], body["taskId"])
                        # A repeated request for an old task must return the
                        # cached response, not the task that is current now.
                        self.reply(200, {
                            "text": channel.submissionText(body["taskId"], result),
                            "taskId": result.nextTaskId,
                            "stateComplete": result.stateComplete,
                            "finished": result.finished,
                        })
                except (WorkflowError, ValueError, KeyError) as error:
                    self.reply(422, {"error": str(error)})
                except Exception:
                    self.reply(500, {"error": "Workflow request failed"})

            def _authorized(self):
                if not secrets.compare_digest(
                    self.headers.get("Authorization", ""), "Bearer " + channel._token
                ):
                    self.reply(403, {"error": "Invalid workflow token"})
                    return False
                return True

            def reply(self, status, value):
                content = json.dumps(value, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *args):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()
        self._taskFile.unlink(missing_ok=True)
