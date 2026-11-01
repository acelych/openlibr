"""Invocation orchestration. HarnessRuntime is the only harness boundary type."""

from collections.abc import Callable, Collection, Mapping
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass, field, replace
import math
from pathlib import Path
from threading import Event, Lock
from uuid import uuid4

from .harness import HarnessRuntime
from .context import ContextAssembler, ContextBlock, ContextPlan, ContextProfile, ContextSource
from .prompts import referenceLocation
from .submission import JsonValue, SubmissionChannel, SubmissionReceipt


_UNSET = object()


@dataclass(frozen=True)
class AgentInvocation:
    id: str
    message: str | None = None
    contextPlan: ContextPlan | None = None
    profile: ContextProfile | None = None
    startupSource: ContextSource | None = None
    startupData: Mapping[str, JsonValue] = field(default_factory=dict)
    sessionID: str | None = None
    requiredCapabilities: frozenset[str] = frozenset()
    requireSubmission: bool = False
    validateSubmission: Callable[[JsonValue], None] | None = None
    cancellation: Event | None = None
    environment: dict[str, str] = field(default_factory=dict, repr=False)

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("Invocation id must be a nonempty string")
        if self.message is not None:
            if not isinstance(self.message, str) or not self.message.strip():
                raise ValueError("Invocation message must be a nonempty string or None")
        if self.contextPlan is not None and not isinstance(self.contextPlan, ContextPlan):
            raise TypeError("Invocation context plan must be a ContextPlan")
        if self.profile is not None and not isinstance(self.profile, ContextProfile):
            raise TypeError("Invocation profile must be a ContextProfile")
        if self.startupSource is not None and not isinstance(
            self.startupSource, ContextSource,
        ):
            raise TypeError("Invocation startup source must be a ContextSource")
        if self.contextPlan is not None and self.contextPlan.id != self.id:
            raise ValueError("Invocation and ContextPlan ids must match")
        if not isinstance(self.startupData, Mapping):
            raise TypeError("Invocation startup data must be a mapping")
        if any(not isinstance(key, str) for key in self.startupData):
            raise ValueError("Invocation startup data keys must be strings")
        startupData = dict(self.startupData)
        _validateJsonValue(startupData, "Invocation startup data", set())
        object.__setattr__(self, "startupData", startupData)
        if self.sessionID is not None and (
            not isinstance(self.sessionID, str) or not self.sessionID
        ):
            raise ValueError("Invocation sessionID must be a nonempty string or None")
        if isinstance(self.requiredCapabilities, str):
            raise ValueError("requiredCapabilities must be a collection of feature names")
        capabilities = frozenset(self.requiredCapabilities)
        if any(not isinstance(name, str) or not name for name in capabilities):
            raise ValueError("requiredCapabilities must contain nonempty strings")
        object.__setattr__(self, "requiredCapabilities", capabilities)
        if type(self.requireSubmission) is not bool:
            raise ValueError("requireSubmission must be an explicit boolean")
        if self.validateSubmission is not None and not callable(self.validateSubmission):
            raise TypeError("validateSubmission must be callable or None")
        if self.cancellation is not None and not isinstance(self.cancellation, Event):
            raise TypeError("cancellation must be a threading.Event")
        if not isinstance(self.environment, Mapping):
            raise TypeError("Invocation environment must be a mapping")
        environment = dict(self.environment)
        if any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in environment.items()
        ):
            raise ValueError("Invocation environment must map strings to strings")
        object.__setattr__(self, "environment", environment)


def _validateJsonValue(value, location: str, seen: set[int]) -> None:
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{location} must use finite JSON numbers")
        return
    if isinstance(value, (list, dict)):
        identity = id(value)
        if identity in seen:
            raise ValueError(f"{location} contains a cycle")
        seen.add(identity)
        try:
            if isinstance(value, list):
                for index, item in enumerate(value):
                    _validateJsonValue(item, f"{location}[{index}]", seen)
            else:
                for key, item in value.items():
                    if not isinstance(key, str):
                        raise ValueError(f"{location} keys must be strings")
                    _validateJsonValue(item, f"{location}.{key}", seen)
        finally:
            seen.discard(identity)
        return
    raise ValueError(f"{location} is not a JSON value")


def _blockText(block: ContextBlock) -> str:
    if block.loadedRange == "none":
        return referenceLocation(block.sourceReference, block.loadedRange)
    return block.content


@dataclass(frozen=True)
class AgentResult:
    invocationId: str
    status: str
    text: str = ""
    sessionID: str | None = None
    error: str | None = None
    stderr: str = ""
    returncode: int | None = None
    artifacts: dict[str, Path] = field(default_factory=dict)
    submission: SubmissionReceipt | None = None
    requireSubmission: bool = False

    def __post_init__(self):
        if self.submission is not None:
            if not isinstance(self.submission, SubmissionReceipt):
                raise TypeError("Expected an accepted SubmissionReceipt")
            if self.submission.invocationId != self.invocationId:
                raise ValueError("Submission belongs to a different invocation")
        object.__setattr__(self, "artifacts", dict(self.artifacts))
        object.__setattr__(self, "submission", deepcopy(self.submission))

    @property
    def submitted(self) -> bool:
        return self.submission is not None

    @property
    def complete(self) -> bool:
        return self.status == "succeeded" and (
            not self.requireSubmission or self.submitted
        )


class Agent:
    """A configured work subject; each run creates a fresh HarnessRuntime.

    Binding settings are frozen at construction. ``buildRuntime`` is the
    advanced construction path for tests or custom binding; it cannot be mixed
    with ordinary harness settings.
    """

    def __init__(
        self,
        *,
        harness: str | None = None,
        workspace: str | Path | None = None,
        model: str | None = None,
        harnessOptions: Mapping | None = None,
        environmentPolicy=None,
        registry=None,
        profile: ContextProfile | None = None,
        assembler: ContextAssembler | None = None,
        buildRuntime: Callable[[], HarnessRuntime] | None = None,
    ) -> None:
        bindingValues = (
            harness, workspace, model, harnessOptions, environmentPolicy, registry,
        )
        if buildRuntime is not None:
            if any(value is not None for value in bindingValues):
                raise ValueError(
                    "Explicit buildRuntime cannot be combined with harness binding settings"
                )
            if not callable(buildRuntime):
                raise TypeError("buildRuntime must be callable")
            self._buildRuntime = buildRuntime
        else:
            from .bootstrap import bindRuntime

            self._buildRuntime = bindRuntime(
                harness=harness if harness is not None else "opencode",
                workspace=workspace,
                model=model,
                harnessOptions=harnessOptions,
                environmentPolicy=environmentPolicy,
                registry=registry,
            )
        if not callable(self._buildRuntime):
            raise TypeError("Runtime binding must return a callable")
        if profile is not None and not isinstance(profile, ContextProfile):
            raise TypeError("profile must be a ContextProfile or None")
        if assembler is not None and not isinstance(assembler, ContextAssembler):
            raise TypeError("assembler must be a ContextAssembler or None")
        self._profile = profile
        self._assembler = assembler if assembler is not None else ContextAssembler()
        self._runLock = Lock()

    @property
    def profile(self) -> ContextProfile | None:
        return self._profile

    @property
    def assembler(self) -> ContextAssembler:
        return self._assembler

    def run(
        self,
        message: str | AgentInvocation | None = None,
        *,
        session: str | None = None,
        profile: ContextProfile | None | object = _UNSET,
        contextPlan: ContextPlan | None = None,
        startupSource: ContextSource | None = None,
        startupData: Mapping[str, JsonValue] | None = None,
        invocationId: str | None = None,
        requiredCapabilities: Collection[str] | object = _UNSET,
        environment: Mapping[str, str] | None = None,
        cancellation: Event | None = None,
        onEvent: Callable[[str, str], None] | None = None,
        requireSubmission: bool | object = _UNSET,
        validateSubmission: Callable[[JsonValue], None] | None = None,
    ) -> AgentResult:
        if isinstance(message, AgentInvocation):
            mixed = (
                session is not None
                or profile is not _UNSET
                or contextPlan is not None
                or startupSource is not None
                or startupData is not None
                or invocationId is not None
                or requiredCapabilities is not _UNSET
                or environment is not None
                or cancellation is not None
                or requireSubmission is not _UNSET
                or validateSubmission is not None
            )
            if mixed:
                raise ValueError(
                    "AgentInvocation input cannot be combined with run control arguments"
                )
            effectiveProfile = (
                self._profile if message.profile is None else message.profile
            )
            invocation = (
                message
                if effectiveProfile is message.profile
                else replace(message, profile=effectiveProfile)
            )
        else:
            if message is not None and not isinstance(message, str):
                raise TypeError("message must be text, an AgentInvocation, or None")
            if not isinstance(startupData, Mapping) and startupData is not None:
                raise TypeError("startupData must be a mapping or None")
            if profile is _UNSET:
                effectiveProfile = self._profile
            elif profile is None or isinstance(profile, ContextProfile):
                effectiveProfile = profile
            else:
                raise TypeError("profile must be a ContextProfile or None")
            capabilities = (
                () if requiredCapabilities is _UNSET else requiredCapabilities
            )
            submission = (
                False if requireSubmission is _UNSET else requireSubmission
            )
            invocation = AgentInvocation(
                invocationId if invocationId is not None else uuid4().hex,
                message=message,
                contextPlan=contextPlan,
                profile=effectiveProfile,
                startupSource=startupSource,
                startupData=startupData if startupData is not None else {},
                sessionID=session,
                requiredCapabilities=capabilities,
                requireSubmission=submission,
                validateSubmission=validateSubmission,
                cancellation=cancellation,
                environment=environment if environment is not None else {},
            )

        if not self._runLock.acquire(blocking=False):
            raise RuntimeError("Agent does not support overlapping runs")
        try:
            return self._execute(invocation, onEvent)
        finally:
            self._runLock.release()

    def _execute(
        self,
        invocation: AgentInvocation,
        onEvent: Callable[[str, str], None] | None,
    ) -> AgentResult:
        plan = self._assembler.assemble(invocation, invocation.profile)
        runtime = self._buildRuntime()
        if not isinstance(runtime, HarnessRuntime):
            raise TypeError("Runtime constructor must return HarnessRuntime")
        channel = (
            SubmissionChannel(invocation.id, invocation.validateSubmission)
            if invocation.requireSubmission
            else None
        )
        required = set(invocation.requiredCapabilities)
        if channel is not None:
            required.add("loopback")
        with (channel if channel is not None else nullcontext()):
            runtime.run(
                invocation.id,
                "\n\n".join(_blockText(block) for block in plan.alwaysOnContext.blocks),
                plan.startupMessage.content,
                sessionID=invocation.sessionID,
                cancellation=invocation.cancellation,
                requiredFeatures=required,
                onEvent=onEvent,
                environment={
                    **invocation.environment,
                    **(channel.environment() if channel is not None else {}),
                },
            )
            if runtime.invocationId != invocation.id:
                raise ValueError("Runtime belongs to a different invocation")
            return AgentResult(
                invocationId=invocation.id,
                status=runtime.status,
                text=runtime.text,
                sessionID=runtime.sessionID,
                error=runtime.error,
                stderr=runtime.stderr,
                returncode=runtime.returncode,
                artifacts=runtime.artifacts,
                submission=channel.receipt if channel is not None else None,
                requireSubmission=invocation.requireSubmission,
            )
