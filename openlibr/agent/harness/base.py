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
from ..utils.config import (
    AgentConfig,
    HarnessConfig,
    ModelSpec,
    ProviderConfig,
)
from ..utils.context import AgentContext
from .serializer import ContextSerializer

if TYPE_CHECKING:
    from ..utils.configbuilder import AgentConfigBuilder


class Harness(ABC):
    """Configuration, context holding and one serial run at a time."""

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
        "_validateProviderContract", "tokenUsage", "validate",
    )

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        for method in Harness._lifecycleMethods:
            if method in cls.__dict__:
                raise TypeError(
                    f"Override _executeNative, not the shared {method} lifecycle"
                )
        name = cls.__dict__.get("name", "")
        if name and not isinstance(name, str):
            raise TypeError("Harness name must be text")
        providerRequired = cls.__dict__.get("providerRequired", False)
        if not isinstance(providerRequired, bool):
            raise TypeError("Harness providerRequired must be a boolean")
        providerId = cls.__dict__.get("providerId", None)
        if providerId is not None:
            if not providerRequired:
                raise TypeError(
                    "Harness providerId requires providerRequired=True"
                )
            try:
                ProviderConfig._validateProvider(providerId)
            except ValueError as error:
                raise TypeError(
                    f"Harness providerId is invalid: {error}"
                ) from None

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
        environment = {**cfg.environment, **cfg.harness.environment}
        impl._configure(
            copied,
            environment=environment,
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
        impl.validateConfig(harness.options)
        impl._validateProviderContract(cfg)
        impl._validateFixedConfig(cfg)
        impl.validateConfigFile(harness.config_file, harness.options)
        if harness.executable is not None:
            impl.validateExecutable(Harness._configuredExecutable(cfg))
        impl.validateExecutionPolicy(cfg.exec)

    @staticmethod
    def _configuredExecutable(cfg: AgentConfig) -> str | None:
        """Resolve an explicit command using only the configured environment."""
        executable = cfg.harness.executable
        if executable is None:
            return None
        environment = {**cfg.environment, **cfg.harness.environment}
        executable = os.path.expanduser(executable)
        if os.sep in executable:
            if not Path(executable).is_file():
                raise FileNotFoundError(
                    f"Executable not found: {executable}"
                )
            if not os.access(executable, os.X_OK):
                raise PermissionError(executable)
            return os.path.abspath(executable)
        path = environment.get("PATH")
        if path is None:
            raise FileNotFoundError(
                "Executable resolution requires PATH in the configured Agent "
                f"environment: {executable}"
            )
        resolved = shutil.which(executable, path=path)
        if resolved is None:
            raise FileNotFoundError(
                f"Executable not found in configured PATH: {executable}"
            )
        return os.path.abspath(resolved)

    @classmethod
    def _validateProviderContract(cls, cfg: AgentConfig) -> None:
        """Enforce the provider requirement declared by ``providerRequired``.

        Third-party adapters only declare ``providerRequired`` and
        ``providerId``; the base class applies the same rule to every harness
        instead of asking each product to repeat a fixed-config hook.
        """
        harness = cfg.harness
        provider = None if harness is None else harness.provider
        label = cls.name or cls.__name__
        label = label[:1].upper() + label[1:]
        if cls.providerRequired and provider is None:
            raise ValueError(
                f"{label} requires a provider configuration"
            )
        if cls.providerId is None:
            return
        if provider is None:
            raise ValueError(
                f"{label} requires provider id {cls.providerId!r}"
            )
        if provider.provider != cls.providerId:
            raise ValueError(
                f"{label} provider id must be {cls.providerId!r}, "
                f"found {provider.provider!r}"
            )

    @classmethod
    def _validateFixedConfig(cls, cfg: AgentConfig) -> None:
        """Check product rules spanning the fixed configuration fields."""
        return None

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
    def requiredSettings(cls) -> tuple[str, ...]:
        """Return optional downstream setting names declared by this adapter.

        No production consumer currently enforces this declaration; it is
        optional metadata for downstream integrations.
        """
        return ()

    @classmethod
    def pathSettings(cls) -> tuple[str, ...]:
        """Return optional downstream ``paths`` keys declared by this adapter.

        No production consumer currently reads this declaration; it is optional
        metadata for downstream integrations and does not grant edit access.
        """
        return ()

    @classmethod
    def configPathSettings(cls) -> tuple[str, ...]:
        """Return optional ``paths`` keys that name an adapter config file.

        No production consumer currently reads this declaration.
        """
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
    def formatModel(cls, model: ModelSpec) -> str:
        """Render one discovered model for downstream display."""
        return f"{model.provider}/{model.name}"

    def __init__(self, config: AgentConfig) -> None:
        if not isinstance(config, AgentConfig):
            raise TypeError("Harness requires an AgentConfig")
        self._cfg = config
        self._runner = ProcessRunner()
        self.validate(config)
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
