"""The shared harness lifecycle; products implement only the native step."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Mapping
from functools import wraps
from pathlib import Path
from threading import Event, Lock, local
from types import MappingProxyType
from typing import TYPE_CHECKING

from ..exec.environment import ExecutionEnvironment
from ..exec.process import ProcessRunner
from ..utils.config import (
    AgentConfig,
    ModelSpec,
    ProviderConfig,
)
from ..utils.context import AgentContext
from .serializer import ContextSerializer

if TYPE_CHECKING:
    from ..utils.configbuilder import AgentConfigBuilder


class Harness(ABC):
    """Configuration, context holding and one serial run at a time.

    Product extension hooks are pinned by callable kind and enforced in
    ``__init_subclass__``: class-level hooks (``parseModel``, ``modelSelector``,
    ``formatModel``, ``prerequisitePaths``,
    ``_validateOptions``, ``_validateFixedConfig``, ``validateExecutionPolicy``,
    ``default`` and ``_configure``) must be ``@classmethod``; instance-level
    hooks (``_createSerializer``, ``listModels`` and ``execute``) must be
    normal instance methods.
    """

    name: str = ""
    supportedVersion: str | None = None
    providerRequired: bool = False
    providerId: str | None = None
    features: tuple[str, ...] = ()
    contextStages: tuple[str, ...] = ("beforeRequest",)
    _knownFeatures = frozenset({
        "alwaysOn", "sessionResume", "nativeTools", "cancellation",
        "streaming", "scopedEnvironment", "loopback",
    })
    _terminalStates = frozenset({"succeeded", "failed", "cancelled", "unsupported"})

    _lifecycleMethods = (
        "_runInContext", "_runLocked", "_startRun",
        "_validateContext", "_validateRunArguments", "_executeWithScope",
        "_validateProviderContract", "_listModelsGuarded", "tokenUsage",
        "validate", "complete", "fail", "cancel",
    )

    _class_hook_names = (
        "parseModel", "modelSelector", "formatModel",
        "prerequisitePaths", "commandOptions", "runtimePaths", "_validateOptions", "_validateFixedConfig",
        "validateExecutionPolicy", "default", "_configure",
    )

    _instance_hook_names = (
        "_createSerializer", "listModels", "execute",
    )

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        for method in Harness._lifecycleMethods:
            if method in cls.__dict__:
                raise TypeError(
                    f"Override execute, not the shared {method} lifecycle"
                )
        for hook in Harness._class_hook_names:
            if hook not in cls.__dict__:
                continue
            if not isinstance(cls.__dict__[hook], classmethod):
                raise TypeError(
                    f"Harness hook {hook} is a class-level hook and must be "
                    "declared with @classmethod"
                )
        for hook in Harness._instance_hook_names:
            if hook not in cls.__dict__:
                continue
            member = cls.__dict__[hook]
            if isinstance(member, (classmethod, staticmethod)):
                raise TypeError(
                    f"Harness hook {hook} is an instance-level hook and must "
                    "be a normal instance method"
                )
        if "listModels" in cls.__dict__:
            # Model discovery shares the run lock so a discovery call and a
            # run on the same instance never overlap. The guard is reentrant:
            # a subclass may call ``super().listModels()`` while already inside
            # its own guarded discovery.
            original = cls.__dict__["listModels"]

            @wraps(original)
            def listModels(self, *args, **kwargs):
                return self._listModelsGuarded(original, args, kwargs)

            cls.listModels = listModels
        name = cls.__dict__.get("name", "")
        if name and not isinstance(name, str):
            raise TypeError("Harness name must be text")
        providerRequired = getattr(cls, "providerRequired", False)
        if not isinstance(providerRequired, bool):
            raise TypeError("Harness providerRequired must be a boolean")
        providerId = getattr(cls, "providerId", None)
        if providerId is not None:
            if not providerRequired:
                raise TypeError(
                    "Harness providerId requires providerRequired=True"
                )
            try:
                ProviderConfig.validateName(providerId)
            except ValueError as error:
                raise TypeError(
                    f"Harness providerId is invalid: {error}"
                ) from None

    @classmethod
    def default(cls, cfg: "AgentConfigBuilder") -> None:
        """Fill product defaults into the builder; only explicit calls run this."""
        return None

    @classmethod
    def _configure(
        cls, rootBuilder: "AgentConfigBuilder", *,
        environment: Mapping[str, str] | None = None,
        paths: Mapping[str, object] | None = None,
        configDirectory: Path | None = None,
        settings: Mapping[str, object] | None = None,
    ) -> None:
        """Fill in installation configuration; the base adapter needs none.

        The optional arguments are the downstream application's generic
        assembly inputs: merged environment, raw named path settings and the
        directory those paths are anchored to. Product-specific interpretation
        stays inside each adapter.
        """
        return None

    @staticmethod
    def prepare(
        builder: "AgentConfigBuilder", *,
        paths: Mapping[str, object] | None = None,
        configDirectory: Path | None = None,
        settings: Mapping[str, object] | None = None,
    ) -> AgentConfig:
        """Copy and prepare optional product installation config without validating.

        This is not part of Agent construction. It composes a frozen snapshot
        after the product's ``_configure`` hook runs; callers that need the
        static contract must call ``AgentConfigBuilder.build()`` or
        ``Harness.validate()``. OpenLibr's pipeline and LibView read the
        already-saved Agent configuration and do not call this helper.
        """
        cfg = builder._compose()
        harness = cfg.harness
        if harness is None or harness.impl is None:
            raise ValueError("Harness impl must be bound before preparation")
        copied = cfg.toBuilder()
        impl = harness.impl
        if not isinstance(impl, type) or not issubclass(impl, Harness):
            raise TypeError("Harness implementation must be a Harness subclass")
        impl._configure(
            copied,
            environment=dict(cfg.env.env_vals),
            paths=paths,
            configDirectory=configDirectory,
            settings=settings,
        )
        return copied._compose()

    @classmethod
    def validate(cls, cfg: AgentConfig) -> None:
        """Dispatch every static installation check through the bound adapter.

        The entry stays on the base class and always uses the configured impl,
        so calling it generically cannot fall back to the base no-op hooks.
        """
        harness = cfg.harness
        if harness is None or harness.impl is None:
            raise ValueError(
                "Harness impl must be bound before installation validation"
            )
        impl = harness.impl
        if not isinstance(impl, type) or not issubclass(impl, Harness):
            raise ValueError(
                "Harness impl must be a Harness subclass before validation"
            )
        if cls is not Harness and not issubclass(impl, cls):
            raise ValueError(
                f"Harness impl {impl.name!r} does not match {cls.name!r}"
            )
        impl._validateProviderContract(cfg)
        impl._validateOptions(harness.options)
        impl._validateFixedConfig(cfg)

    @classmethod
    def _validateProviderContract(cls, cfg: AgentConfig) -> None:
        """Enforce the provider requirement declared by ``providerRequired``.

        Third-party adapters only declare ``providerRequired`` and
        ``providerId``; the base class applies the same rule to every harness
        instead of asking each product to repeat a fixed-config hook.
        """
        providers = cfg.provider_config.providers
        label = cls.name or cls.__name__
        label = label[:1].upper() + label[1:]
        if cls.providerRequired and not providers:
            raise ValueError(
                f"{label} requires a provider configuration"
            )
        if cls.providerId is None:
            return
        if cls.providerId not in providers:
            raise ValueError(
                f"{label} requires provider id {cls.providerId!r}"
            )

    @classmethod
    def _validateFixedConfig(cls, cfg: AgentConfig) -> None:
        """Check product rules spanning the fixed configuration fields."""
        return None

    @classmethod
    def _validateOptions(cls, options: object) -> None:
        """Reject product options this adapter does not interpret.

        The public layer only guarantees a frozen JSON shape; each harness owns
        the meaning and therefore the valid keys. The base adapter accepts no
        keys so an unknown option fails closed.
        """
        if not options:
            return
        try:
            keys = sorted(options)
        except TypeError:
            keys = [options]
        raise ValueError(
            f"Unsupported {cls.name or cls.__name__} harness options: {keys}"
        )

    @classmethod
    def parseModel(cls, value: object) -> ModelSpec:
        """Resolve one configured model selector into the product identity."""
        if not isinstance(value, str) or not value.strip():
            raise ValueError("model must be a nonempty string")
        if "/" in value:
            provider, name = value.split("/", 1)
            if not provider.strip() or not name.strip():
                raise ValueError("model must use provider/name")
            return ModelSpec(provider, name)
        return ModelSpec(cls.name, value)

    @classmethod
    def prerequisitePaths(
        cls, cfg: AgentConfig,
    ) -> tuple[tuple[str, Path], ...]:
        """Return named installed resources the adapter needs at run time.

        Labels are user-facing categories such as ``HTTP worker``; downstream
        checks report a missing path without knowing the adapter product.
        """
        return ()

    @classmethod
    def commandOptions(cls) -> Mapping[str, object] | None:
        """Declare the options needed for a native command tool, if supported."""
        return None

    @classmethod
    def runtimePaths(
        cls, environment: Mapping[str, str],
    ) -> tuple[tuple[Path, bool], ...]:
        """Declare product resources; the caller decides whether to grant them."""
        return ()

    @classmethod
    def validateExecutionPolicy(cls, env: object) -> None:
        """Reject an execution environment the adapter cannot honour."""
        return None

    @classmethod
    def modelSelector(cls, model: ModelSpec) -> str:
        """Return the stable selector downstream stores for this model."""
        return f"{model.provider}/{model.name}"

    @classmethod
    def formatModel(cls, model: ModelSpec) -> str:
        """Render one discovered model for downstream display."""
        return f"{model.provider}/{model.name}"

    def __init__(self, config: AgentConfig) -> None:
        if not isinstance(config, AgentConfig):
            raise TypeError("Harness requires an AgentConfig")
        self._cfg = config
        self.validate(config)
        harness = config.harness
        if harness is not None and harness.impl is not None:
            harness.impl.validateExecutionPolicy(config.env)
        self._execution = ExecutionEnvironment(config)
        try:
            self._runner = ProcessRunner(self._execution)
            self._serializer = self._createSerializer()
            self._run_lock = Lock()
            self._thread_state = local()
            self._external_cancellation = None
            self._on_event = None
            self._variables: dict[str, str] = {}
            self._context: AgentContext | None = None
            self._status = "created"
            self._text = ""
            self._error: str | None = None
            self._error_kind: str | None = None
            self._artifacts: dict[str, Path] = {}
            self._closed = False
            self._closing = False
        except BaseException:
            self._execution.close()
            raise

    @property
    def cfg(self) -> AgentConfig:
        return self._cfg

    @property
    def context(self) -> AgentContext:
        if self._context is None:
            raise RuntimeError(
                "Harness context is only available during execution"
            )
        return self._context

    def _contextPath(self, filename: str) -> Path:
        """Return a private per-run file path visible inside the sandbox."""
        return self._execution._contextPath(filename)

    @property
    def runInputs(self) -> Mapping[str, str]:
        return MappingProxyType(dict(self._variables))

    @property
    def runner(self) -> ProcessRunner:
        return self._runner

    @property
    def serializer(self) -> ContextSerializer:
        return self._serializer

    def close(self) -> None:
        """Release this harness's execution binding; idempotent.

        The AgentConfig (including ``EnvConfig``) is owned by the caller; the
        harness only reclaims the execution facilities it created.
        """
        if not self._run_lock.acquire(blocking=False):
            raise RuntimeError("Cannot close a harness while it is running")
        try:
            if self._closed:
                return
            self._closing = True
            self._execution.close()
            self._closed = True
        finally:
            self._run_lock.release()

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
    def error(self) -> str | None:
        return self._error

    @property
    def errorKind(self) -> str | None:
        return self._error_kind

    @property
    def artifacts(self) -> dict[str, Path]:
        return dict(self._artifacts)

    def _requireRunning(self, action: str) -> None:
        if self._status != "running":
            raise RuntimeError(
                f"Harness {action} is only valid during a run, not {self._status}"
            )

    @staticmethod
    def _terminalArtifacts(
        artifacts: Mapping[str, Path] | None,
    ) -> dict[str, Path]:
        if artifacts is None:
            return {}
        if not isinstance(artifacts, Mapping):
            raise TypeError("Harness artifacts must be a mapping or None")
        values: dict[str, Path] = {}
        for name, path in artifacts.items():
            if not isinstance(name, str) or not name:
                raise ValueError("Artifact names must be nonempty strings")
            if not isinstance(path, (str, Path)):
                raise TypeError("Artifact paths must be path values")
            values[name] = Path(path)
        return values

    def complete(
        self, text: str = "", *, artifacts: Mapping[str, Path] | None = None,
    ) -> None:
        self._requireRunning("complete")
        if not isinstance(text, str):
            raise TypeError("Harness result text must be a string")
        self._text = text
        self._artifacts = self._terminalArtifacts(artifacts)
        self._error = None
        self._error_kind = None
        self._status = "succeeded"

    def fail(
        self, error: str, *, text: str = "",
        artifacts: Mapping[str, Path] | None = None,
    ) -> None:
        self._requireRunning("fail")
        if not isinstance(error, str) or not error.strip():
            raise ValueError("Harness failure error must be nonempty text")
        if not isinstance(text, str):
            raise TypeError("Harness result text must be a string")
        self._text = text
        self._artifacts = self._terminalArtifacts(artifacts)
        self._error = error
        self._error_kind = "harness"
        self._status = "failed"

    def cancel(
        self, *, text: str = "",
        artifacts: Mapping[str, Path] | None = None,
    ) -> None:
        self._requireRunning("cancel")
        if not isinstance(text, str):
            raise TypeError("Harness result text must be a string")
        self._text = text
        self._artifacts = self._terminalArtifacts(artifacts)
        self._error = None
        self._error_kind = "cancelled"
        self._status = "cancelled"

    def _supports(self, feature: str) -> bool:
        if feature not in self._knownFeatures:
            raise ValueError(f"Unknown harness feature: {feature}")
        return feature in self.features

    def _validateContext(self, context: AgentContext) -> None:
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

    def _validateRunArguments(
        self,
        cancellation: Event | None,
        environment: Mapping[str, str] | None,
        requiredFeatures: Collection[str],
        onEvent: Callable[[str, str], None] | None,
    ) -> dict[str, str]:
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
        return variables

    def _failAttempt(self, error: BaseException) -> None:
        self._status = "failed"
        self._error = f"{type(error).__name__}: {error}"
        self._error_kind = "harness"
        self._text = ""
        self._artifacts = {}

    def _validateRunInputs(
        self,
        context: AgentContext, *,
        cancellation: Event | None = None,
        environment: Mapping[str, str] | None = None,
        requiredFeatures: Collection[str] = (),
        onEvent: Callable[[str, str], None] | None = None,
    ) -> dict[str, str]:
        """Validate caller inputs without mutating the Agent or context.

        The Agent calls this before appending the user turn, so caller errors
        (wrong context, environment, cancellation or unknown capability) raise
        before any run state changes. Support gaps for declared features stay
        runtime results instead.
        """
        variables = self._validateRunArguments(
            cancellation, environment, requiredFeatures, onEvent,
        )
        self._validateContext(context)
        for feature in requiredFeatures:
            self._supports(feature)
        return variables

    def _runInContext(
        self, context: AgentContext, *,
        cancellation: Event | None = None,
        environment: Mapping[str, str] | None = None,
        requiredFeatures: Collection[str] = (),
        onEvent: Callable[[str, str], None] | None = None,
    ) -> None:
        try:
            variables = self._validateRunInputs(
                context,
                cancellation=cancellation,
                environment=environment,
                requiredFeatures=requiredFeatures,
                onEvent=onEvent,
            )
        except BaseException as error:
            self._failAttempt(error)
            raise
        if not self._run_lock.acquire(blocking=False):
            raise RuntimeError("Harness is already running")
        try:
            if self._closed or self._closing:
                raise RuntimeError("Cannot run a closed harness")
            self._thread_state.running = True
            self._context = context
            self._runLocked(
                variables, cancellation, requiredFeatures, onEvent,
            )
        finally:
            self._context = None
            self._thread_state.running = False
            self._run_lock.release()

    def _runLocked(
        self, variables: dict[str, str],
        cancellation: Event | None,
        requiredFeatures: Collection[str],
        onEvent: Callable[[str, str], None] | None,
    ) -> None:
        try:
            try:
                if self._context is None:
                    raise RuntimeError(
                        "Harness requires a loaded context before running"
                    )
                self._startRun(variables, cancellation, onEvent)
                required = set(requiredFeatures)
                for feature in required:
                    self._supports(feature)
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
                if self._cfg.env.mode == "sandbox":
                    required.add("scopedEnvironment")
                if self._cancelled():
                    self._status = "cancelled"
                    self._error_kind = "cancelled"
                    return
                missing = sorted(
                    feature for feature in required if not self._supports(feature)
                )
                if missing:
                    self._status = "unsupported"
                    self._error_kind = "unsupported"
                    self._error = "Unsupported features: " + ", ".join(missing)
                    return
                self._executeWithScope()
                if self.succeeded and "afterTurn" in self.contextStages:
                    try:
                        self._context.applyAfterTurn()
                    except Exception as error:
                        self._status = "failed"
                        self._error_kind = "harness"
                        prefix = f"{self._error}; " if self._error else ""
                        self._error = f"{prefix}{type(error).__name__}: {error}"
            except BaseException as error:
                self._status = "failed"
                self._error_kind = "harness"
                self._error = f"{type(error).__name__}: {error}"
                raise
        finally:
            self._execution._clearRunInputs()
            self._external_cancellation = None
            self._on_event = None
            self._variables = {}

    def _startRun(
        self, variables: dict[str, str],
        cancellation: Event | None,
        onEvent: Callable[[str, str], None] | None,
    ) -> None:
        self._variables = variables
        self._execution._setRunInputs(variables)
        self._external_cancellation = cancellation
        self._on_event = onEvent
        self._status = "running"
        self._text = ""
        self._error = None
        self._error_kind = None
        self._artifacts = {}

    def _executeWithScope(self) -> None:
        try:
            with self._execution:
                try:
                    self.execute()
                    if self._status not in self._terminalStates:
                        raise ValueError(
                            "Harness execute must call complete, fail or cancel"
                        )
                except KeyboardInterrupt:
                    self._status = "cancelled"
                    self._error_kind = "cancelled"
                except Exception as error:
                    self._status = "failed"
                    self._error_kind = "harness"
                    self._error = f"{type(error).__name__}: {error}"
                except BaseException as error:
                    self._status = "failed"
                    self._error_kind = "harness"
                    self._error = f"{type(error).__name__}: {error}"
                    raise
                finally:
                    if self._cancelled():
                        self._status = "cancelled"
                        self._error_kind = "cancelled"
        except KeyboardInterrupt:
            self._status = "cancelled"
            self._error_kind = "cancelled"
        except Exception as error:
            self._status = "failed"
            self._error_kind = "harness"
            prefix = f"{self._error}; " if self._error else ""
            self._error = f"{prefix}{type(error).__name__}: {error}"

    def tokenUsage(self, context: AgentContext, unit: str):
        return self._serializer.countTokens(context, unit)

    def _listModelsGuarded(self, original, args, kwargs):
        """Run one concrete discovery step under the shared serial lock.

        Nested discovery on the same thread (``super().listModels()``) reuses
        the already-held lock. A run or another thread's discovery owns the
        lock, so execution can never start discovery reentrantly.
        """
        depth = getattr(self._thread_state, "discoveryDepth", 0)
        if depth:
            self._thread_state.discoveryDepth = depth + 1
            try:
                return original(self, *args, **kwargs)
            finally:
                self._thread_state.discoveryDepth = depth
        if getattr(self._thread_state, "running", False):
            raise RuntimeError("Harness is already executing a run")
        with self._run_lock:
            if self._closed or self._closing:
                raise RuntimeError(
                    "Cannot discover models on a closed harness"
                )
            self._thread_state.discoveryDepth = 1
            try:
                return original(self, *args, **kwargs)
            finally:
                self._thread_state.discoveryDepth = 0

    @abstractmethod
    def listModels(self) -> list[ModelSpec]:
        """Discover the product model catalog; every harness must implement.

        A harness without model discovery must still implement this method and
        raise ``NotImplementedError`` explicitly; Agent construction requires
        this contract.
        """
        raise NotImplementedError(
            f"Model listing is not supported by {self.name}"
        )

    def _createSerializer(self) -> ContextSerializer:
        return ContextSerializer()

    def _cancelled(self) -> bool:
        return (
            self._external_cancellation is not None
            and self._external_cancellation.is_set()
        )

    def cancellationRequested(self) -> bool:
        return self._cancelled()

    def _emit(self, kind: str, content: str) -> None:
        if not isinstance(kind, str) or not isinstance(content, str):
            raise TypeError("Event observation uses string kind and content")
        if self._on_event is not None:
            self._on_event(kind, content)

    def emit(self, kind: str, content: str) -> None:
        self._emit(kind, content)

    @abstractmethod
    def execute(self) -> None:
        """Perform one run inside the base-owned context and run scope."""
        raise NotImplementedError
