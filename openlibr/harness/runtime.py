"""One invocation-owned abstract runtime, including state and resource lifetime."""

from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Mapping
import math
from pathlib import Path
from threading import Event, Lock
from time import monotonic
from typing import final

from .exec.environment import ExecutionEnvironment


class HarnessRuntime(ABC):
    """Native products implement only the protected execution step.

    A runtime is single-use. Public results are read-only ordinary values, not
    native requests, capability objects, events or execution records. Observers
    receive two strings: (kind, content). Structured tool/native diagnostics are
    explicitly JSON text, never a product-specific Python object.
    """

    _knownFeatures = frozenset({
        "alwaysOn", "sessionResume", "nativeTools", "timeout", "cancellation",
        "streaming", "scopedEnvironment", "loopback",
    })
    _terminalStates = frozenset({"succeeded", "failed", "timed_out", "cancelled", "unsupported"})

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if "run" in cls.__dict__:
            raise TypeError("Override _executeNative, not the shared run lifecycle")

    def __init__(
        self, environment: ExecutionEnvironment, *, features: Collection[str] = (), timeout: float = 120,
    ) -> None:
        if not isinstance(environment, ExecutionEnvironment):
            raise TypeError("A bound ExecutionEnvironment is required")
        self._validateTimeout(timeout)
        if isinstance(features, str) or set(features) - self._knownFeatures:
            raise ValueError("Unknown runtime feature")
        self._environment = environment
        self._features = frozenset(features)
        self._defaultTimeout = timeout
        self._runLock = Lock()
        self._cancelSignal = Event()
        self._externalCancellation = None
        self._runEnvironment = None
        self._onEvent = None
        self._variables = {}
        self._invocationId = ""
        self._status = "created"
        self._text = ""
        self._sessionID = None
        self._error = None
        self._stderr = ""
        self._returncode = None
        self._artifacts = {}

    @property
    def invocationId(self) -> str:
        return self._invocationId

    @property
    def status(self) -> str:
        return self._status

    @property
    def succeeded(self) -> bool:
        return self._status == "succeeded"

    @property
    def text(self) -> str:
        return self._text

    @property
    def sessionID(self) -> str | None:
        return self._sessionID

    @property
    def error(self) -> str | None:
        return self._error

    @property
    def stderr(self) -> str:
        return self._stderr

    @property
    def returncode(self) -> int | None:
        return self._returncode

    @property
    def artifacts(self) -> dict[str, Path]:
        return dict(self._artifacts)

    def supports(self, feature: str) -> bool:
        if feature not in self._knownFeatures:
            raise ValueError(f"Unknown runtime feature: {feature}")
        policy = self._environment.policy
        if feature == "loopback":
            return policy.mode == "host" or policy.network
        if feature == "sessionResume" and not policy.persistSessions:
            return False
        return feature in self._features

    def cancel(self) -> None:
        self._cancelSignal.set()

    @final
    def run(
        self, invocationId: str, alwaysOnText: str, message: str, *,
        sessionID: str | None = None, timeout: float | None = None,
        cancellation: Event | None = None, environment: Mapping[str, str] | None = None,
        requiredFeatures: Collection[str] = (), onEvent: Callable[[str, str], None] | None = None,
    ) -> None:
        if not isinstance(invocationId, str) or not invocationId:
            raise ValueError("An invocation id is required")
        if not isinstance(alwaysOnText, str) or not isinstance(message, str) or not message.strip():
            raise ValueError("Resolved context text and a nonempty message are required")
        if sessionID is not None and (not isinstance(sessionID, str) or not sessionID):
            raise ValueError("sessionID must be a nonempty string or None")
        if timeout is not None:
            self._validateTimeout(timeout)
        if cancellation is not None and not isinstance(cancellation, Event):
            raise TypeError("cancellation must be a threading.Event")
        variables = dict(environment or {})
        if any(not isinstance(k, str) or not isinstance(v, str) for k, v in variables.items()):
            raise ValueError("Environment must map strings to strings")
        if onEvent is not None and not callable(onEvent):
            raise TypeError("onEvent must be callable")
        if isinstance(requiredFeatures, str):
            raise ValueError("requiredFeatures must be a collection of feature names")
        required = set(requiredFeatures)
        for feature in required:
            self.supports(feature)
        if not self._runLock.acquire(blocking=False):
            raise RuntimeError("Runtime is single-use and cannot run concurrently")
        try:
            if self._status != "created":
                raise RuntimeError("Runtime is single-use; construct a new instance")
            self._invocationId = invocationId
            self._alwaysOnText, self._message = alwaysOnText, message
            self._sessionID = sessionID
            self._variables, self._onEvent = variables, onEvent
            self._externalCancellation = cancellation
            self._deadline = monotonic() + (self._defaultTimeout if timeout is None else timeout)
            self._status = "running"
            for condition, name in (
                (bool(alwaysOnText), "alwaysOn"), (sessionID is not None, "sessionResume"),
                (timeout is not None, "timeout"), (cancellation is not None, "cancellation"),
                (onEvent is not None, "streaming"), (self._environment.policy.mode == "sandbox", "scopedEnvironment"),
            ):
                if condition:
                    required.add(name)
            if self._cancelled():
                self._status = "cancelled"
                return
            missing = sorted(name for name in required if not self.supports(name))
            if missing:
                self._status, self._error = "unsupported", "Unsupported features: " + ", ".join(missing)
                return
            self.__runWithScope()
        finally:
            self._runEnvironment = None
            self._onEvent = None
            self._externalCancellation = None
            self._variables = {}
            self._alwaysOnText = self._message = ""
            self._runLock.release()

    def __runWithScope(self) -> None:
        try:
            with self._environment.open(self._invocationId) as scope:
                self._runEnvironment = scope
                try:
                    self._remainingTimeout()
                    if self._executeNative() is not None:
                        raise TypeError("_executeNative must update runtime state and return None")
                    if self._status in {"running", "succeeded"}:
                        self._remainingTimeout()
                    if self._status == "running":
                        self._status = "succeeded"
                    if self._status not in self._terminalStates:
                        raise ValueError("Native execution produced an invalid terminal state")
                except KeyboardInterrupt:
                    self._status = "cancelled"
                except TimeoutError as error:
                    self._status, self._error = "timed_out", str(error)
                except Exception as error:
                    self._status, self._error = "failed", f"{type(error).__name__}: {error}"
                except BaseException as error:
                    self._status, self._error = "failed", f"{type(error).__name__}: {error}"
                    raise
                finally:
                    if self._cancelled():
                        self._status = "cancelled"
                    artifacts, self._artifacts = self._artifacts, {}
                    try:
                        self._artifacts = scope.finish(artifacts, success=self.succeeded)
                    except Exception as error:
                        self._status = "failed"
                        self._error = f"{self._error + '; ' if self._error else ''}Artifact preservation failed: {error}"
                        self._artifacts = scope.finish({}, success=False)
        except KeyboardInterrupt:
            self._status = "cancelled"
        except Exception as error:
            self._status = "failed"
            self._error = f"{self._error + '; ' if self._error else ''}{type(error).__name__}: {error}"

    @abstractmethod
    def _executeNative(self) -> None:
        """Use protected invocation values and scope; do not close the scope."""
        raise NotImplementedError

    def _cancelled(self) -> bool:
        return self._cancelSignal.is_set() or (
            self._externalCancellation is not None and self._externalCancellation.is_set()
        )

    def _remainingTimeout(self) -> float:
        remaining = self._deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("Runtime deadline exceeded")
        return remaining

    def _emit(self, kind: str, content: str) -> None:
        if not isinstance(kind, str) or not isinstance(content, str):
            raise TypeError("Event observation uses string kind and content")
        if self._onEvent is not None:
            self._onEvent(kind, content)

    @staticmethod
    def _validateTimeout(value: float) -> None:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError("timeout must be finite and positive")
