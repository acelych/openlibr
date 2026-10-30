"""Invocation orchestration. HarnessRuntime is the only harness boundary type."""

from collections.abc import Callable, Mapping
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass, field
import math
from pathlib import Path
from threading import Event

from ..harness import HarnessRuntime
from ..core.experience import JsonValue
from ..prompts import referenceLocation
from .context import ContextAssembler, ContextBlock, ContextPlan, ContextProfile
from .submission import SubmissionChannel, SubmissionReceipt


@dataclass(frozen=True)
class AgentInvocation:
    id: str
    contextPlan: ContextPlan | None = None
    profile: ContextProfile | None = None
    startupData: Mapping[str, JsonValue] = field(default_factory=dict)
    sessionID: str | None = None
    requiredCapabilities: frozenset[str] = frozenset()
    requireSubmission: bool = True
    validateSubmission: Callable[[JsonValue], None] | None = None
    timeout: float | None = None
    cancellation: Event | None = None
    environment: dict[str, str] = field(default_factory=dict, repr=False)

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("Invocation id must be a nonempty string")
        if self.contextPlan is not None and not isinstance(self.contextPlan, ContextPlan):
            raise TypeError("Invocation context plan must be a ContextPlan")
        if self.profile is not None and not isinstance(self.profile, ContextProfile):
            raise TypeError("Invocation profile must be a ContextProfile")
        if self.contextPlan is None and self.profile is None:
            raise ValueError("An invocation needs a context plan or context profile")
        if self.contextPlan is not None and self.contextPlan.id != self.id:
            raise ValueError("Invocation and ContextPlan ids must match")
        if not isinstance(self.startupData, Mapping):
            raise TypeError("Invocation startup data must be a mapping")
        if any(not isinstance(key, str) for key in self.startupData):
            raise ValueError("Invocation startup data keys must be strings")
        startupData = dict(self.startupData)
        _validateJsonValue(startupData, "Invocation startup data", set())
        object.__setattr__(self, "startupData", startupData)
        if self.timeout is not None and (
            isinstance(self.timeout, bool) or not isinstance(self.timeout, (int, float))
            or not math.isfinite(self.timeout) or self.timeout <= 0
        ):
            raise ValueError("Invocation timeout must be finite and positive")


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
    requireSubmission: bool = True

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
        return self.status == "succeeded" and (not self.requireSubmission or self.submitted)


class AgentExecutor:
    def __init__(self, assembler: ContextAssembler, buildRuntime: Callable[[], HarnessRuntime]):
        self.assembler = assembler
        self._buildRuntime = buildRuntime

    def run(
        self, invocation: AgentInvocation, *, onEvent: Callable[[str, str], None] | None = None,
    ) -> AgentResult:
        if not isinstance(invocation, AgentInvocation):
            raise TypeError("Expected AgentInvocation")
        plan = self.assembler.assemble(invocation, invocation.profile)
        runtime = self._buildRuntime()
        if not isinstance(runtime, HarnessRuntime):
            raise TypeError("Runtime constructor must return HarnessRuntime")
        channel = SubmissionChannel(invocation.id, invocation.validateSubmission) if invocation.requireSubmission else None
        required = set(invocation.requiredCapabilities)
        if channel is not None:
            required.add("loopback")
        with (channel if channel is not None else nullcontext()):
            runtime.run(
                invocation.id, "\n\n".join(_blockText(block) for block in plan.alwaysOnContext.blocks),
                plan.startupMessage.content, sessionID=invocation.sessionID, timeout=invocation.timeout,
                cancellation=invocation.cancellation, requiredFeatures=required, onEvent=onEvent,
                environment={**invocation.environment, **(channel.environment() if channel else {})},
            )
            if runtime.invocationId != invocation.id:
                raise ValueError("Runtime belongs to a different invocation")
            return AgentResult(
                invocationId=invocation.id, status=runtime.status, text=runtime.text,
                sessionID=runtime.sessionID, error=runtime.error, stderr=runtime.stderr,
                returncode=runtime.returncode, artifacts=runtime.artifacts,
                submission=channel.receipt if channel else None, requireSubmission=invocation.requireSubmission,
            )
