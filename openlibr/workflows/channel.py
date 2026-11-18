"""Invocation-bound loopback channel for read queries and ``task`` CLI calls."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, Lock, Thread

from ..core.derived import DerivedExperience
from ..core.factual import FactualExperience
from ..storage.derived import encodeDerived
from ..storage.factual import encodeFactual
from .controller import WorkflowController, WorkflowError


class _QueryEncoder:
    """Project controller query objects into JSON-compatible views."""

    def encode(self, result: dict) -> dict:
        kind = result["kind"]
        if kind == "tags":
            return {
                "kind": kind, "source": result["source"],
                "tags": [self._tag(tag) for tag in result["tags"]],
            }
        if kind == "tag":
            return {
                "kind": kind, "source": result["source"], "tag": self._tag(result["tag"]),
                "experiences": [
                    {"id": experience.id, "title": experience.title, "cue": experience.cue}
                    for experience in result["experiences"]
                ],
            }
        if kind == "experience":
            return {
                "kind": kind, "source": result["source"],
                "experience": self._experience(result["experience"]),
            }
        if kind == "history":
            return {
                "kind": kind, "source": result["source"], "records": result["records"],
            }
        raise WorkflowError(f"Unknown query result: {kind}")

    @staticmethod
    def _tag(tag) -> dict:
        return {"id": tag.id, "name": tag.name}

    @staticmethod
    def _experience(experience) -> dict:
        if isinstance(experience, FactualExperience):
            body = encodeFactual(experience)[experience.id]
        elif isinstance(experience, DerivedExperience):
            body = encodeDerived(experience)[experience.id]
        else:  # pragma: no cover - graph only holds the two subclasses
            raise TypeError(f"Unknown experience type: {type(experience).__name__}")
        body["tagAsso"] = [
            {
                "tag": association.tag.id,
                "name": association.tag.name,
                "relation": association.relation.value,
                "reason": association.reason,
            }
            for association in experience.tagAssociations
        ]
        return {"id": experience.id, **body}


class WorkflowChannel:
    """Serve the current invocation's task and query routes with one credential."""

    _CORRECTABLE = (ValueError, KeyError, TypeError)

    def __init__(
        self,
        invocationId: str,
        controller: WorkflowController,
        cancellation: Event | None = None,
    ) -> None:
        if cancellation is not None and not isinstance(cancellation, Event):
            raise TypeError("cancellation must be a threading.Event")
        self.invocation_id = invocationId
        self.controller = controller
        self.cancellation = cancellation
        self._token = secrets.token_urlsafe(32)
        self._lock = Lock()
        self._query_encoder = _QueryEncoder()
        self._fatal_reason: str | None = None
        self._task_file = Path(
            NamedTemporaryFile(prefix="openlibr-task-", delete=False).name
        )
        self._server: ThreadingHTTPServer | None = None
        self._thread: Thread | None = None

    @property
    def taskFile(self) -> Path:
        return self._task_file

    @property
    def fatalReason(self) -> str | None:
        with self._lock:
            return self._fatal_reason

    def _fatalCause(self, error: BaseException) -> BaseException | None:
        """Find an internal failure behind a workflow error wrapper.

        The controller attaches the original exception with ``raise ... from``.
        User-correctable format, hash and type errors are not fatal; I/O, memory
        and unexpected internal exceptions are. Keeping the cause avoids adding
        temporary attributes to domain errors.
        """
        current: BaseException | None = error
        seen: set[int] = set()
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            if isinstance(current, (OSError, MemoryError)):
                return current
            if not isinstance(current, (WorkflowError, *self._CORRECTABLE)):
                if isinstance(current, Exception):
                    return current
            current = current.__cause__
        return None

    def _problemText(self, error: BaseException) -> str:
        cause = self._fatalCause(error)
        value = cause if cause is not None else error
        text = str(value).strip()
        return text or type(value).__name__

    def _noteFatal(self, error: BaseException) -> bool:
        faulted = bool(getattr(self.controller, "faulted", False))
        cause = self._fatalCause(error)
        if cause is None and not faulted:
            return False
        reason = "workflow_faulted" if faulted else type(cause).__name__
        with self._lock:
            if self._fatal_reason is None:
                self._fatal_reason = reason
        if self.cancellation is not None:
            self.cancellation.set()
        return True

    def environment(self) -> dict[str, str]:
        base = f"http://127.0.0.1:{self._server.server_port}/workflow"
        return {
            "OPENLIBR_SUBMISSION_URL": base,
            "OPENLIBR_SUBMISSION_TOKEN": self._token,
            "OPENLIBR_INVOCATION_ID": self.invocation_id,
            "OPENLIBR_TASK_FILE": str(self._task_file),
        }

    def __enter__(self):
        channel = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if not self._authorized():
                    return
                try:
                    with channel._lock:
                        if self.path == "/workflow/task":
                            self._task()
                        else:
                            self._fail(404, None, "request", "request", "Unknown workflow endpoint")
                except Exception as error:
                    fatal = channel._noteFatal(error)
                    self._fail(
                        500 if fatal else 422, error, "task", "task --get",
                        channel._problemText(error),
                    )

            def do_POST(self):
                if not self._authorized():
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if size <= 0 or size > 8 * 1024 * 1024:
                        raise ValueError("Invalid workflow body size")
                    body = json.loads(self.rfile.read(size))
                    if not isinstance(body, dict):
                        raise ValueError("Workflow body must be a JSON object")
                    if self.path == "/workflow/task":
                        self._submit(body)
                    elif self.path == "/workflow/query":
                        self._query(body)
                    else:
                        self._fail(404, None, "request", "request", "Unknown workflow endpoint")
                except Exception as error:
                    fatal = channel._noteFatal(error)
                    self._fail(
                        500 if fatal else 422, error, "request", "request",
                        channel._problemText(error),
                    )

            def _task(self):
                task = channel.controller.task()
                self.reply(200, {
                    "task": task.toDict() if task is not None else None,
                    "stateComplete": channel.controller.stateComplete,
                    "finished": channel.controller.finished,
                })

            def _submit(self, body):
                try:
                    if set(body) != {"invocationId", "payload", "taskId"}:
                        raise ValueError("Expected invocationId, payload and taskId")
                    if body["invocationId"] != channel.invocation_id:
                        raise ValueError("Submission belongs to a different invocation")
                    with channel._lock:
                        result = channel.controller.submit(
                            body["payload"], body["taskId"],
                        )
                except Exception as error:
                    fatal = channel._noteFatal(error)
                    self._fail(
                        500 if fatal else 422, error, "task", "task --set",
                        channel._problemText(error),
                    )
                    return
                self.reply(200, {"receipt": result.toDict()})

            def _query(self, body):
                command = "query"
                try:
                    if set(body) != {"invocationId", "chain"}:
                        raise ValueError("Expected invocationId and chain")
                    if body["invocationId"] != channel.invocation_id:
                        raise ValueError("Query belongs to a different invocation")
                    chain = body["chain"]
                    if not isinstance(chain, list):
                        raise ValueError("Query chain must be an array")
                    if chain and isinstance(chain[0], dict):
                        first = chain[0].get("command")
                        if isinstance(first, str):
                            command = first
                    with channel._lock:
                        result = channel.controller.query(chain)
                except Exception as error:
                    fatal = channel._noteFatal(error)
                    self._fail(
                        500 if fatal else 422, error, command, "query",
                        channel._problemText(error),
                    )
                    return
                self.reply(200, {"result": channel._query_encoder.encode(result)})

            def _authorized(self):
                if not secrets.compare_digest(
                    self.headers.get("Authorization", ""), "Bearer " + channel._token
                ):
                    self._fail(403, None, "request", "request", "Invalid workflow token")
                    return False
                return True

            def _fail(self, status, error, command, operation, problem):
                stage = getattr(error, "stage", None)
                located = getattr(error, "command", None)
                self.reply(status, {"error": {
                    "stage": stage,
                    "command": located or command,
                    "operation": operation,
                    "problem": problem,
                }})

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
        self._task_file.unlink(missing_ok=True)
