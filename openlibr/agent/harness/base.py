"""The shared harness lifecycle; products implement only the native step."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Mapping
import os
from pathlib import Path
import shutil
from threading import Event, Lock
from typing import TYPE_CHECKING

from ..exec.environment import (
    EnvironmentRequirements,
    ExecutionEnvironment,
)
from ..exec.process import ProcessRunner
from ..utils.configuration import AgentConfig, HarnessConfig, ModelConfig
from ..utils.context import AgentContext
from .serializer import ContextSerializer

if TYPE_CHECKING:
    from ..configuration import AgentConfigBuilder


class Harness(ABC):
    """Configuration, context holding and one serial run at a time."""

    name: str = ""
    supportedVersion: str | None = None
    features: tuple[str, ...] = ()
    contextStages: tuple[str, ...] = ("beforeRequest",)
    _registry: dict[str, type["Harness"]] = {}
    _entryLoaded = False
    _entryError: BaseException | None = None
    _knownFeatures = frozenset({
        "alwaysOn", "sessionResume", "nativeTools", "cancellation",
        "streaming", "scopedEnvironment", "loopback",
    })
    _terminalStates = frozenset({"succeeded", "failed", "cancelled", "unsupported"})

    _lifecycleMethods = (
        "_runInContext", "_runLocked", "_startRun",
        "_validateContext", "_validateRunArguments", "_executeWithScope",
        "tokenUsage", "validateInstallation",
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
    def _loadEntry(cls) -> None:
        if cls._entryLoaded:
            return
        if cls._entryError is not None:
            raise cls._entryError
        try:
            from . import entry  # noqa: F401
        except BaseException as error:
            cls._entryError = error
            raise
        cls._entryLoaded = True

    @classmethod
    def implementations(cls) -> dict[str, type["Harness"]]:
        """Return the named harness catalog for application configuration."""
        cls._loadEntry()
        return dict(cls._registry)

    @classmethod
    def names(cls) -> tuple[str, ...]:
        cls._loadEntry()
        return tuple(cls._registry)

    @classmethod
    def unregister(cls, name: str) -> None:
        """Remove a named harness from the process registry.

        Entry harnesses stay registered for the process lifetime. This is for
        adapters installed temporarily by a caller, such as an isolated test,
        so they do not leak into later harness discovery.
        """
        cls._loadEntry()
        try:
            del cls._registry[name]
        except KeyError as error:
            raise KeyError(name) from error

    @classmethod
    def configSchema(cls) -> tuple[str, ...]:
        return ()

    @classmethod
    def validateConfig(cls, options: Mapping) -> None:
        if not isinstance(options, Mapping):
            raise ValueError("Harness options must be a mapping")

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
        """Copy, prepare and freeze one configuration without executing it."""
        cfg = builder.build()
        copied = cfg.toBuilder()
        impl = cfg.harness.impl
        if not isinstance(impl, type) or not issubclass(impl, Harness):
            raise TypeError("Harness implementation must be a Harness subclass")
        environment = {**cfg.environment, **cfg.harness.environment}
        impl._configure(
            copied,
            environment=environment,
            paths=paths,
            configDirectory=configDirectory,
            settings=settings,
        )
        return copied.build()

    @classmethod
    def validateInstallation(cls, cfg: AgentConfig) -> None:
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
        impl.validateConfig(harness.options)
        impl._validateFixedConfig(cfg)
        impl.validateConfigFile(harness.config_file, harness.options)
        if harness.executable is not None:
            impl.validateExecutable(Harness._configuredExecutable(cfg))
        impl.validateExecutionPolicy(cfg.exec)

    @staticmethod
    def _configuredExecutable(cfg: AgentConfig) -> str | None:
        """Resolve an explicit command using the same PATH as execution."""
        executable = cfg.harness.executable
        if executable is None:
            return None
        environment = {**cfg.environment, **cfg.harness.environment}
        executable = os.path.expanduser(executable)
        resolved = shutil.which(
            executable, path=environment.get("PATH", os.environ.get("PATH")),
        )
        if resolved is None:
            if Path(executable).is_file() and not os.access(executable, os.X_OK):
                raise PermissionError(executable)
            raise FileNotFoundError(
                f"Executable not found in configured PATH: {executable}"
            )
        return os.path.abspath(resolved)

    @classmethod
    def _validateFixedConfig(cls, cfg: AgentConfig) -> None:
        """Check product rules spanning the fixed configuration fields."""
        return None

    @classmethod
    def parseModel(cls, value: object) -> ModelConfig:
        """Resolve one configured model selector into the product identity."""
        if not isinstance(value, str) or not value.strip():
            raise ValueError("model must be a nonempty string")
        if "/" in value:
            provider, name = value.split("/", 1)
            if not provider.strip() or not name.strip():
                raise ValueError("model must use provider/name")
            return ModelConfig(provider, name)
        return ModelConfig(cls.name, value)

    @classmethod
    def requiredSettings(cls) -> tuple[str, ...]:
        """Return downstream settings names this adapter requires before use."""
        return ()

    @classmethod
    def pathSettings(cls) -> tuple[str, ...]:
        """Return downstream ``paths`` keys owned by this adapter.

        LibView uses this declaration to decide which mapped configuration
        resources may be edited; it does not branch on product names.
        """
        return ()

    @classmethod
    def configPathSettings(cls) -> tuple[str, ...]:
        """Return ``paths`` keys that point at an adapter configuration file."""
        return ()

    @classmethod
    def protectedPaths(
        cls, cfg: HarnessConfig, *,
        environment: Mapping[str, str] | None = None,
    ) -> tuple[Path, ...]:
        """Return installation resources the downstream must not expose.

        Adapters include their config, database and authentication resources
        here so downstream protection and overlap checks stay product-neutral.
        ``environment`` is the complete assembly environment (root common,
        harness-scoped values and this invocation's explicit overrides) so an
        adapter resolves the same roots it used during ``_configure``.
        """
        return ()

    @classmethod
    def prerequisitePaths(
        cls, cfg: HarnessConfig,
    ) -> tuple[tuple[str, Path], ...]:
        """Return named installed resources the adapter needs at run time.

        Labels are user-facing categories such as ``HTTP worker``; downstream
        checks report a missing path without knowing the adapter product.
        """
        return ()

    @classmethod
    def validateConfigFile(cls, configFile: Path | None, options: Mapping) -> None:
        """Validate an adapter-owned config file; most adapters do not use one."""
        return None

    @classmethod
    def validateExecutable(cls, value: str) -> str:
        """Validate an adapter executable; most adapters defer to the runner."""
        return value

    @classmethod
    def validateExecutionPolicy(cls, policy: object) -> None:
        """Reject execution policies the adapter cannot honour."""
        return None

    @classmethod
    def formatModel(cls, model: ModelConfig) -> str:
        """Render one discovered model for downstream display."""
        return f"{model.provider}/{model.name}"

    def __init__(self, config: AgentConfig) -> None:
        if not isinstance(config, AgentConfig):
            raise TypeError("Harness requires an AgentConfig")
        self._cfg = config
        self._runner = ProcessRunner()
        self.validateInstallation(config)
        requirements = self._requirements()
        self._execution = ExecutionEnvironment(config, requirements)
        self._serializer = self._createSerializer()
        self._runLock = Lock()
        self._externalCancellation = None
        self._onEvent = None
        self._variables: dict[str, str] = {}
        self._runEnvironment = None
        self._context: AgentContext | None = None
        self._status = "created"
        self._text = ""
        self._error: str | None = None
        self._artifacts: dict[str, Path] = {}

    @property
    def cfg(self) -> AgentConfig:
        return self._cfg

    def _environment(self) -> dict[str, str]:
        return {**self._cfg.environment, **self._cfg.harness.environment}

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
    def artifacts(self) -> dict[str, Path]:
        return dict(self._artifacts)

    def _supports(self, feature: str) -> bool:
        if feature not in self._knownFeatures:
            raise ValueError(f"Unknown harness feature: {feature}")
        policy = self._cfg.exec
        if feature == "loopback":
            return policy.mode == "host" or policy.network
        if feature == "sessionResume" and not policy.persist_sessions:
            return False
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
        self._text = ""
        self._artifacts = {}

    def _runInContext(
        self, context: AgentContext, *,
        cancellation: Event | None = None,
        environment: Mapping[str, str] | None = None,
        requiredFeatures: Collection[str] = (),
        onEvent: Callable[[str, str], None] | None = None,
    ) -> None:
        try:
            variables = self._validateRunArguments(
                cancellation, environment, requiredFeatures, onEvent,
            )
        except BaseException as error:
            self._failAttempt(error)
            raise
        if not self._runLock.acquire(blocking=False):
            raise RuntimeError("Harness is already running")
        try:
            try:
                self._validateContext(context)
            except BaseException as error:
                self._failAttempt(error)
                raise
            self._context = context
            self._runLocked(
                variables, cancellation, requiredFeatures, onEvent,
            )
        finally:
            self._runLock.release()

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
                if self._cfg.exec.mode == "sandbox":
                    required.add("scopedEnvironment")
                if self._cancelled():
                    self._status = "cancelled"
                    return
                missing = sorted(
                    feature for feature in required if not self._supports(feature)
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
            except BaseException as error:
                self._status = "failed"
                self._error = f"{type(error).__name__}: {error}"
                raise
        finally:
            self._runEnvironment = None
            self._externalCancellation = None
            self._onEvent = None
            self._variables = {}

    def _startRun(
        self, variables: dict[str, str],
        cancellation: Event | None,
        onEvent: Callable[[str, str], None] | None,
    ) -> None:
        self._variables = variables
        self._externalCancellation = cancellation
        self._onEvent = onEvent
        self._status = "running"
        self._text = ""
        self._error = None
        self._artifacts = {}

    def _executeWithScope(self) -> None:
        try:
            with self._execution.open() as scope:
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

    @abstractmethod
    def listModels(self) -> list[ModelConfig]:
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

    def _requirements(self) -> EnvironmentRequirements:
        return EnvironmentRequirements()

    def _cancelled(self) -> bool:
        return (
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
