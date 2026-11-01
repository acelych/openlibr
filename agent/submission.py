"""Per-invocation submission channel. Validation happens inside the live call."""

from copy import deepcopy
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
from threading import Lock, Thread
from typing import Callable, TypeAlias
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, build_opener
from uuid import uuid4


JsonValue: TypeAlias = (
    str | int | float | bool | None | list["JsonValue"] | dict[str, "JsonValue"]
)


def _invalid_number(value: str):
    raise ValueError("Invalid JSON number")


@dataclass(frozen=True)
class SubmissionReceipt:
    invocationId: str
    receiptId: str
    payload: JsonValue

    def toDict(self) -> dict:
        return {"invocationId": self.invocationId, "receiptId": self.receiptId, "payload": deepcopy(self.payload)}


class SubmissionChannel:
    """One ephemeral loopback endpoint; no sidecar storage or native parsing.

    The caller supplies the stage's deterministic validator. Invalid requests
    return errors immediately and never erase an earlier accepted receipt.
    """

    def __init__(self, invocationId: str, validator: Callable[[JsonValue], None] | None = None):
        self.invocationId = invocationId
        self.validator = validator
        self._receipt = None
        self._lock = Lock()
        self._token = secrets.token_urlsafe(32)

    @property
    def receipt(self) -> SubmissionReceipt | None:
        with self._lock:
            return deepcopy(self._receipt)

    def accept(self, invocationId: str, payload: JsonValue) -> SubmissionReceipt:
        if invocationId != self.invocationId:
            raise ValueError("Submission belongs to a different invocation")
        # JSON serialization is deterministic format checking, not LLM review.
        json.dumps(payload, allow_nan=False)
        payload = deepcopy(payload)
        with self._lock:
            if self.validator is not None:
                if self.validator(deepcopy(payload)) is not None:
                    raise TypeError("Validator must return None on success and raise on failure")
            self._receipt = SubmissionReceipt(invocationId, uuid4().hex, deepcopy(payload))
            return deepcopy(self._receipt)

    def __enter__(self):
        channel = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                if self.path != "/submit":
                    self.reply(404, {"error": "Unknown submission endpoint"})
                    return
                if not secrets.compare_digest(self.headers.get("Authorization", ""), "Bearer " + channel._token):
                    self.reply(403, {"error": "Invalid submission token"})
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if size <= 0 or size > 8 * 1024 * 1024:
                        raise ValueError("Invalid submission body size")
                    body = json.loads(self.rfile.read(size), parse_constant=_invalid_number)
                    if not isinstance(body, dict) or set(body) != {"invocationId", "payload"}:
                        raise ValueError("Expected invocationId and payload")
                    receipt = channel.accept(body["invocationId"], body["payload"])
                except (ValueError, TypeError, KeyError) as error:
                    self.reply(422, {"error": str(error)})
                    return
                except Exception:
                    self.reply(500, {"error": "Submission validator failed"})
                    return
                self.reply(200, receipt.toDict())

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

    def environment(self) -> dict[str, str]:
        return {
            "AGENT_SUBMISSION_URL": f"http://127.0.0.1:{self._server.server_port}/submit",
            "AGENT_SUBMISSION_TOKEN": self._token,
            "AGENT_INVOCATION_ID": self.invocationId,
        }

    def __exit__(self, *args):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()


def submit(environment: dict[str, str], payload: JsonValue) -> SubmissionReceipt:
    """CLI client; errors are returned to the current Agent, never deferred."""
    request = Request(
        environment["AGENT_SUBMISSION_URL"],
        data=json.dumps({"invocationId": environment["AGENT_INVOCATION_ID"], "payload": payload}, allow_nan=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + environment["AGENT_SUBMISSION_TOKEN"]},
        method="POST",
    )
    try:
        # The channel is local; ambient HTTP proxy settings must not route its
        # invocation token or payload through a provider proxy.
        with build_opener(ProxyHandler({})).open(request, timeout=10) as response:
            result = json.load(response)
    except HTTPError as error:
        body = json.load(error)
        raise ValueError(body.get("error", "Submission rejected")) from error
    return SubmissionReceipt(result["invocationId"], result["receiptId"], result["payload"])
