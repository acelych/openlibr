"""The shared harness lifecycle; products implement only the native step."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from threading import Event, Lock
from typing import final

from ..exec.environment import (
    EnvironmentRequirements,
    ExecutionEnvironment,
)
from ..exec.process import ProcessRunner
from ..utils.configuration import (
    AgentConfig,
    HarnessConfig,
    HarnessConfigBuilder,
    ModelConfig,
)
from ..utils.context import AgentContext
from .serializer import ContextSerializer


class Harness(ABC):
    """Configuration, context loading and one serial run at a time."""

    name: str = ""
    features: tuple[str, ...] = ()
    contextStages: tuple[str, ...] = ("beforeRequest",)
    _registry: dict[str, type["Harness"]] = {}
    _entryLoaded = False
    _knownFeatures = frozenset({
        "alwaysOn", "sessionResume", "nativeTools", "cancellation",
        "streaming", "scopedEnvironment", "loopback",
    })
    _terminalStates = frozenset({"succeeded", "failed", "cancelled", "unsupported"})

    _lifecycleMethods = (
        "run", "load", "eject", "_executeWithScope", "tokenUsage",
    )

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        for method in Harness._lifecycleMethods:
            if method in cls.__dict__:
                raise TypeError(
                    f"Override _executeNative, not the shared {method} lifecycle"
                )
        name = cls.__dict__.get("name", "")
        if not name:
            return
        if not isinstance(name, str):
            raise TypeError("Harness name must be text")
        if name in Harness._registry:
            raise TypeError(f"Harness already registered: {name}")
        Harness._registry[name] = cls

    @classmethod
    def resolve(cls, name: str) -> type["Harness"]:
        if not cls._entryLoaded:
            cls._entryLoaded = True
            from . import entry  # noqa: F401
        try:
            return cls._registry[name]
        except KeyError as error:
            raise KeyError(name) from error

    @classmethod
    def names(cls) -> tuple[str, ...]:
        return tuple(cls._registry)

    @classmethod
    def configSchema(cls) -> tuple[str, ...]:
        return ()

    @classmethod
    def validateConfig(cls, options: Mapping) -> None:
        if not isinstance(options, Mapping):
            raise ValueError("Harness options must be a mapping")

    @classmethod
    @abstractmethod
    def assembleConfig(cls, cfg: HarnessConfigBuilder) -> None:
        """Fill in the harness installation configuration; subclasses must implement."""
        raise NotImplementedError

    def __init__(self, config: AgentConfig) -> None:
        if not isinstance(config, AgentConfig):
            raise TypeError("Harness requires an AgentConfig")
        self._cfg = config
        self._runner = ProcessRunner()
        self.validateConfig(config.harness.options)
        requirements = self._requirements()
        self._execution = ExecutionEnvironment(config, requirements)
        self._serializer = self._createSerializer()
        self._runLock = Lock()
        self._running = False
        self._cancelSignal = Event()
        self._externalCancellation = None
        self._onEvent = None
        self._variables: dict[str, str] = {}
        self._runEnvironment = None
        self._context: AgentContext | None = None
        self._invocationId = ""
        self._status = "created"
        self._text = ""
        self._error: str | None = None
        self._stderr = ""
        self._returncode: int | None = None
        self._artifacts: dict[str, Path] = {}

    @property
    def cfg(self) -> AgentConfig:
        return self._cfg

    @property
    def group(self) -> HarnessConfig:
        return self._cfg.harness

    def _environment(self) -> dict[str, str]:
        return {**self._cfg.environment, **self._cfg.harness.environment}

    @property
    def status(self) -> str:
        return self._status

    @property
    def invocationId(self) -> str:
        return self._invocationId

    @property
    def succeeded(self) -> bool:
        return self._status == "succeeded"

    @property
    def text(self) -> str:
        return self._text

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
            raise ValueError(f"Unknown harness feature: {feature}")
        policy = self._cfg.exec
        if feature == "loopback":
            return policy.mode == "host" or policy.network
        if feature == "sessionResume" and not policy.persist_sessions:
            return False
        return feature in self.features

    def cancel(self) -> None:
        self._cancelSignal.set()

    def load(self, context: AgentContext) -> None:
        if not self._runLock.acquire(blocking=False):
            raise RuntimeError("Cannot load a context while the harness is running")
        try:
            if not isinstance(context, AgentContext):
                raise TypeError("Harness context must be an AgentContext")
            context.validate()
            unsupported = [
                stage for stage in context.requiredStages()
                if stage not in self.contextStages
            ]
            if unsupported:
                raise ValueError(
                    f"Harness {self.name} does not support context stage: "
                    f"{unsupported[0]}"
                )
            self._context = context
        finally:
            self._runLock.release()

    def eject(self) -> None:
        if not self._runLock.acquire(blocking=False):
            raise RuntimeError("Cannot eject a context while the harness is running")
        try:
            self._context = None
        finally:
            self._runLock.release()

    @final
    def run(
        self, *, invocationId: str,
        cancellation: Event | None = None,
        environment: Mapping[str, str] | None = None,
        requiredFeatures: Collection[str] = (),
        onEvent: Callable[[str, str], None] | None = None,
    ) -> None:
        if self._context is None:
            raise RuntimeError("Harness requires a loaded context before running")
        if not isinstance(invocationId, str) or not invocationId:
            raise ValueError("An invocation id is required")
        if cancellation is not None and not isinstance(cancellation, Event):
            raise TypeError("cancellation must be a threading.Event")
        if isinstance(requiredFeatures, str):
            raise ValueError("requiredFeatures must be a collection of feature names")
        if onEvent is not None and not callable(onEvent):
            raise TypeError("onEvent must be callable")
        variables = dict(environment or {})
        if any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in variables.items()
        ):
            raise ValueError("Environment must map strings to strings")
        if not self._runLock.acquire(blocking=False):
            raise RuntimeError("Harness is already running")
        self._running = True
        try:
            self._startRun(invocationId, variables, cancellation, onEvent)
            required = set(requiredFeatures)
            for feature in required:
                self.supports(feature)
            body = self._context._body
            if (
                any(
                    entry.section == "alwaysOn"
                    for entry in body.entries()
                )
                or body.eachTurnEntries()
            ):
                required.add("alwaysOn")
            if self._context.productSessionID is not None:
                required.add("sessionResume")
            if cancellation is not None:
                required.add("cancellation")
            if onEvent is not None:
                required.add("streaming")
            if self._cfg.exec.mode == "sandbox":
                required.add("scopedEnvironment")
            if self._cancelled():
                self._status = "cancelled"
                return
            missing = sorted(
                feature for feature in required if not self.supports(feature)
            )
            if missing:
                self._status = "unsupported"
                self._error = "Unsupported features: " + ", ".join(missing)
                return
            self._executeWithScope()
            if self.succeeded and "afterTurn" in self.contextStages:
                try:
                    self._context.applyAfterTurn()
                except Exception as error:
                    self._status = "failed"
                    prefix = f"{self._error}; " if self._error else ""
                    self._error = f"{prefix}{type(error).__name__}: {error}"
        finally:
            self._runEnvironment = None
            self._externalCancellation = None
            self._onEvent = None
            self._variables = {}
            self._running = False
            self._runLock.release()

    def _startRun(
        self, invocationId: str, variables: dict[str, str],
        cancellation: Event | None,
        onEvent: Callable[[str, str], None] | None,
    ) -> None:
        self._invocationId = invocationId
        self._variables = variables
        self._externalCancellation = cancellation
        self._onEvent = onEvent
        self._cancelSignal = Event()
        self._status = "running"
        self._text = ""
        self._error = None
        self._stderr = ""
        self._returncode = None
        self._artifacts = {}

    def _executeWithScope(self) -> None:
        try:
            with self._execution.open(self._invocationId) as scope:
                self._runEnvironment = scope
                try:
                    if self._executeNative() is not None:
                        raise TypeError(
                            "_executeNative must update harness state and return None"
                        )
                    if self._status == "running":
                        self._status = "succeeded"
                    if self._status not in self._terminalStates:
                        raise ValueError("Native execution produced an invalid state")
                except KeyboardInterrupt:
                    self._status = "cancelled"
                except Exception as error:
                    self._status = "failed"
                    self._error = f"{type(error).__name__}: {error}"
                except BaseException as error:
                    self._status = "failed"
                    self._error = f"{type(error).__name__}: {error}"
                    raise
                finally:
                    if self._cancelled():
                        self._status = "cancelled"
                    artifacts, self._artifacts = self._artifacts, {}
                    try:
                        self._artifacts = scope.finish(
                            artifacts, success=self.succeeded,
                        )
                    except Exception as error:
                        self._status = "failed"
                        prefix = f"{self._error}; " if self._error else ""
                        self._error = f"{prefix}Artifact preservation failed: {error}"
                        self._artifacts = scope.finish({}, success=False)
        except KeyboardInterrupt:
            self._status = "cancelled"
        except Exception as error:
            self._status = "failed"
            prefix = f"{self._error}; " if self._error else ""
            self._error = f"{prefix}{type(error).__name__}: {error}"

    def tokenUsage(self, context: AgentContext, unit: str):
        return self._serializer.countTokens(context, unit)

    def listModels(self):
        raise NotImplementedError(
            f"Model listing is not supported by {self.name}"
        )

    def _createSerializer(self) -> ContextSerializer:
        return ContextSerializer()

    def _requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements()

    def _cancelled(self) -> bool:
        return self._cancelSignal.is_set() or (
            self._externalCancellation is not None
            and self._externalCancellation.is_set()
        )

    def _emit(self, kind: str, content: str) -> None:
        if not isinstance(kind, str) or not isinstance(content, str):
            raise TypeError("Event observation uses string kind and content")
        if self._onEvent is not None:
            self._onEvent(kind, content)

    @abstractmethod
    def _executeNative(self) -> None:
        """Use protected run values and scope; do not close the scope."""
        raise NotImplementedError
