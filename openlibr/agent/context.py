"""Context declarations, source resolution and plan assembly."""

from __future__ import annotations

from collections.abc import Callable, Mapping
import hashlib
import os
from pathlib import Path
import stat
from typing import Literal, TypeAlias

from dataclasses import dataclass, field


JsonValue: TypeAlias = (
    str | int | float | bool | None | list["JsonValue"] | dict[str, "JsonValue"]
)

LoadMode = Literal["full", "reference"] | tuple[Literal["excerpt"], int, int]


@dataclass(frozen=True)
class ContextSource:
    """An explicitly declared source; declaration alone grants no permission."""

    reference: str
    purpose: str
    loadMode: LoadMode
    required: bool = True
    revisionHint: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.reference, str) or not self.reference:
            raise ValueError("Context source reference must be a nonempty string")
        if not isinstance(self.purpose, str) or not self.purpose:
            raise ValueError("Context source purpose must be a nonempty string")
        if type(self.required) is not bool:
            raise ValueError("Context source required flag must be an explicit boolean")
        if self.revisionHint is not None and not isinstance(self.revisionHint, str):
            raise ValueError("Context source revision hint must be text")
        mode = self.loadMode
        if mode in ("full", "reference"):
            return
        if (
            isinstance(mode, tuple) and len(mode) == 3 and mode[0] == "excerpt"
            and type(mode[1]) is int and type(mode[2]) is int
            and mode[1] >= 1 and mode[2] >= mode[1]
        ):
            return
        raise ValueError("Context source load mode is invalid")


@dataclass(frozen=True)
class ContextProfile:
    """Role and source declarations for one business state."""

    role: str
    systemPromptReference: ContextSource | None = None
    projectBackgroundReferences: tuple[ContextSource, ...] = ()
    alwaysOnSources: tuple[ContextSource, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.role, str) or not self.role:
            raise ValueError("Context profile role must be a nonempty string")
        if self.systemPromptReference is not None and not isinstance(
            self.systemPromptReference, ContextSource,
        ):
            raise TypeError("System prompt declaration must be a ContextSource")
        object.__setattr__(
            self, "projectBackgroundReferences",
            self._sources(self.projectBackgroundReferences),
        )
        object.__setattr__(self, "alwaysOnSources", self._sources(self.alwaysOnSources))
        if any(source.purpose == "startup" for source in self.alwaysOnSources):
            raise ValueError(
                "Startup templates must not be mixed into alwaysOnSources; "
                "pass startupSource separately"
            )

    @staticmethod
    def _sources(values) -> tuple[ContextSource, ...]:
        sources = tuple(values)
        if any(not isinstance(source, ContextSource) for source in sources):
            raise TypeError("Context profile sources must be ContextSource declarations")
        return sources


@dataclass(frozen=True)
class ContextBlock:
    sourceReference: str
    resolvedRevision: str
    contentKind: Literal["text"]
    loadedRange: Literal["full", "none"] | tuple[int, int]
    content: str


@dataclass(frozen=True)
class AlwaysOnContext:
    """Ordered stable content blocks; startup text is kept separate."""

    blocks: tuple[ContextBlock, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "blocks", tuple(self.blocks))


@dataclass(frozen=True)
class StartupMessage:
    content: str
    role: str = field(default="user", init=False)


@dataclass(frozen=True)
class ContextManifest:
    sourceStates: tuple[Mapping[str, str], ...]
    loadDecisions: tuple[Mapping[str, str], ...]
    unresolvedReferences: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "sourceStates", tuple(self.sourceStates))
        object.__setattr__(self, "loadDecisions", tuple(self.loadDecisions))
        object.__setattr__(self, "unresolvedReferences", tuple(self.unresolvedReferences))


@dataclass(frozen=True)
class ContextPlan:
    id: str
    assemblyStatus: Literal["ready", "failed"]
    alwaysOnContext: AlwaysOnContext
    startupMessage: StartupMessage
    manifest: ContextManifest


class ContextAssembler:
    """Build a plan from declared sources, message or explicit plan.

    The optional ``composeStartup`` callback receives a resolved template body
    and invocation data. The assembler never interprets business data keys and
    never reads a downstream prompt directory.
    """

    def __init__(
        self,
        composeStartup: Callable[[str, Mapping[str, JsonValue]], str] | None = None,
    ) -> None:
        if composeStartup is not None and not callable(composeStartup):
            raise TypeError("composeStartup must be callable or None")
        self.composeStartup = composeStartup

    def assemble(self, invocation, profile: ContextProfile | None = None) -> ContextPlan:
        if not isinstance(getattr(invocation, "id", None), str):
            raise TypeError("Expected an AgentInvocation")

        explicit = profile
        invocationProfile = getattr(invocation, "profile", None)
        if explicit is not None and not isinstance(explicit, ContextProfile):
            raise TypeError("Explicit profile must be a ContextProfile")
        if invocationProfile is not None and not isinstance(invocationProfile, ContextProfile):
            raise TypeError("Invocation profile must be a ContextProfile")
        if (
            explicit is not None and invocationProfile is not None
            and explicit != invocationProfile
        ):
            raise ValueError("Explicit and invocation profiles differ")

        effectiveProfile = explicit if explicit is not None else invocationProfile
        candidate = getattr(invocation, "contextPlan", None)
        message = getattr(invocation, "message", None)
        startupSource = getattr(invocation, "startupSource", None)
        startupData = getattr(invocation, "startupData", None)
        if not isinstance(startupData, Mapping):
            raise ValueError("Invocation startup data must be a mapping")

        if effectiveProfile is not None:
            candidatePlan = None
            if candidate is not None:
                candidatePlan = self._validatePlan(candidate, invocation.id)
                if message is None and startupSource is None:
                    message = candidatePlan.startupMessage.content
            plan = self._assembleProfile(
                invocation, effectiveProfile, message, startupSource, startupData,
            )
            if candidatePlan is not None and candidatePlan != plan:
                raise ValueError(
                    "Explicit context plan does not match the profile assembly"
                )
            return plan

        if candidate is not None:
            plan = self._validatePlan(candidate, invocation.id)
            if startupSource is not None:
                raise ValueError(
                    "An explicit context plan cannot be combined with startupSource"
                )
            if startupData:
                raise ValueError("An explicit context plan does not use startupData")
            if message is not None:
                if not isinstance(message, str) or not message.strip():
                    raise ValueError("A nonempty message is required")
                if message != plan.startupMessage.content:
                    raise ValueError(
                        "Message does not match the explicit context plan"
                    )
            return plan

        return self._assembleMessage(invocation, message, startupSource, startupData)

    def _assembleMessage(
        self, invocation, message, startupSource, startupData: Mapping,
    ) -> ContextPlan:
        resolver = ReferenceResolver()
        sourceStates: list[Mapping[str, str]] = []
        loadDecisions: list[Mapping[str, str]] = []
        unresolved: list[str] = []
        content = self._startupContent(
            message, startupSource, startupData,
            resolver, sourceStates, loadDecisions, unresolved,
        )
        return self._plan(
            invocation, (), content, sourceStates, loadDecisions, unresolved,
        )

    def _assembleProfile(
        self, invocation, profile: ContextProfile, message, startupSource, startupData: Mapping,
    ) -> ContextPlan:
        blocks: list[ContextBlock] = []
        sourceStates: list[Mapping[str, str]] = []
        loadDecisions: list[Mapping[str, str]] = []
        unresolved: list[str] = []
        resolver = ReferenceResolver()

        if profile.systemPromptReference is not None:
            block = self._resolve(
                resolver, profile.systemPromptReference, sourceStates, loadDecisions, unresolved,
            )
            if block is not None:
                _requireBody(profile.systemPromptReference, block, system=True)
                blocks.append(block)
        for source in profile.projectBackgroundReferences:
            block = self._resolve(resolver, source, sourceStates, loadDecisions, unresolved)
            if block is not None:
                blocks.append(block)
        for source in profile.alwaysOnSources:
            if source.purpose == "startup":
                raise ValueError(
                    "Startup templates must not be mixed into alwaysOnSources; "
                    "pass startupSource separately"
                )
            block = self._resolve(resolver, source, sourceStates, loadDecisions, unresolved)
            if block is not None:
                _requireBody(source, block)
                blocks.append(block)

        content = self._startupContent(
            message, startupSource, startupData,
            resolver, sourceStates, loadDecisions, unresolved,
        )
        return self._plan(
            invocation, tuple(blocks), content, sourceStates, loadDecisions, unresolved,
        )

    def _startupContent(
        self, message, startupSource, startupData: Mapping,
        resolver: ReferenceResolver,
        sourceStates: list[Mapping[str, str]],
        loadDecisions: list[Mapping[str, str]], unresolved: list[str],
    ) -> str:
        if startupSource is not None:
            if message is not None:
                raise ValueError(
                    "A startup source cannot be combined with a direct message"
                )
            if not isinstance(startupSource, ContextSource):
                raise TypeError("Invocation startup source must be a ContextSource")
            template = self._resolve(
                resolver, startupSource, sourceStates, loadDecisions, unresolved,
            )
            if template is None:
                raise ValueError("A startup template is required")
            return self._compose(startupSource, template, startupData)

        if startupData:
            raise ValueError("Startup data is unused without a startup source")
        if message is None:
            raise ValueError("A message, startup source, or context plan is required")
        if not isinstance(message, str) or not message.strip():
            raise ValueError("A nonempty message is required")
        return message

    @staticmethod
    def _plan(
        invocation, blocks, content: str,
        sourceStates: list[Mapping[str, str]],
        loadDecisions: list[Mapping[str, str]], unresolved: list[str],
    ) -> ContextPlan:
        return ContextPlan(
            invocation.id,
            "ready",
            AlwaysOnContext(tuple(blocks)),
            StartupMessage(content),
            ContextManifest(tuple(sourceStates), tuple(loadDecisions), tuple(unresolved)),
        )

    @staticmethod
    def _resolve(
        resolver: ReferenceResolver, source: ContextSource,
        sourceStates: list[Mapping[str, str]],
        loadDecisions: list[Mapping[str, str]], unresolved: list[str],
    ) -> ContextBlock | None:
        try:
            block = resolver.resolve(source)
        except FileNotFoundError:
            if source.required:
                raise
            unresolved.append(source.reference)
            sourceStates.append({
                "source": source.reference,
                "purpose": source.purpose,
                "state": "unresolved",
                "required": "false",
                "revision": "",
                "kind": "text",
                "range": "none",
            })
            loadDecisions.append({
                "source": source.reference,
                "decision": "skip",
                "reason": "not found",
            })
            return None
        sourceStates.append({
            "source": block.sourceReference,
            "purpose": source.purpose,
            "state": _stateOf(block),
            "revision": block.resolvedRevision,
            "kind": block.contentKind,
            "range": _rangeOf(block),
        })
        loadDecisions.append({
            "source": block.sourceReference,
            "decision": "include",
            "reason": source.purpose,
        })
        return block

    def _compose(
        self, source: ContextSource, template: ContextBlock, startupData: Mapping,
    ) -> str:
        if self.composeStartup is None:
            raise ValueError(
                "A startup source requires an explicit composeStartup callback"
            )
        if template.loadedRange == "none" or not template.content.strip():
            raise ValueError(f"Startup template has no text body: {source.reference}")
        try:
            content = self.composeStartup(template.content, startupData)
        except Exception as error:
            raise ValueError(f"Startup message composition failed: {error}") from error
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Startup message composition produced empty text")
        return content

    @staticmethod
    def _validatePlan(plan: ContextPlan, invocationId: str) -> ContextPlan:
        if not isinstance(plan, ContextPlan):
            raise TypeError("Invocation context plan must be a ContextPlan")
        if plan.id != invocationId:
            raise ValueError("Invocation and ContextPlan ids must match")
        if plan.assemblyStatus != "ready":
            raise ValueError("ContextPlan is not executable")
        if not isinstance(plan.alwaysOnContext, AlwaysOnContext):
            raise TypeError("ContextPlan alwaysOnContext must be an AlwaysOnContext")
        if not isinstance(plan.startupMessage, StartupMessage):
            raise TypeError("ContextPlan startupMessage must be a StartupMessage")
        if not isinstance(plan.manifest, ContextManifest):
            raise TypeError("ContextPlan manifest must be a ContextManifest")
        message = plan.startupMessage
        if (
            message.role != "user" or not isinstance(message.content, str)
            or not message.content.strip()
        ):
            raise ValueError("A nonempty user message is required")
        for index, block in enumerate(plan.alwaysOnContext.blocks):
            if not isinstance(block, ContextBlock):
                raise TypeError(f"ContextPlan block {index} must be a ContextBlock")
            if not isinstance(block.content, str):
                raise ValueError("Only resolved text blocks are supported")
        ContextAssembler._validateManifest(plan.manifest)
        return plan

    @staticmethod
    def _validateManifest(manifest: ContextManifest) -> None:
        unresolved: list[str] = []
        for reference in manifest.unresolvedReferences:
            if not isinstance(reference, str) or not reference:
                raise ValueError("Unresolved context references must be nonempty strings")
            unresolved.append(reference)
        sourceStates: dict[str, list[Mapping[str, str]]] = {}
        for index, state in enumerate(manifest.sourceStates):
            if not isinstance(state, Mapping):
                raise TypeError(f"Context manifest source state {index} must be a mapping")
            reference = state.get("source")
            if not isinstance(reference, str) or not reference:
                raise ValueError(f"Context manifest source state {index} needs a source")
            sourceStates.setdefault(reference, []).append(state)
        loadDecisions: dict[str, list[Mapping[str, str]]] = {}
        for index, decision in enumerate(manifest.loadDecisions):
            if not isinstance(decision, Mapping):
                raise TypeError(f"Context manifest load decision {index} must be a mapping")
            reference = decision.get("source")
            if not isinstance(reference, str) or not reference:
                raise ValueError(f"Context manifest load decision {index} needs a source")
            loadDecisions.setdefault(reference, []).append(decision)

        unresolvedSet = set(unresolved)
        for reference in unresolved:
            optional = any(
                state.get("state") == "unresolved"
                and state.get("required") == "false"
                for state in sourceStates.get(reference, ())
            )
            skipped = any(
                decision.get("decision") == "skip"
                for decision in loadDecisions.get(reference, ())
            )
            if not optional or not skipped:
                raise ValueError(
                    f"Unresolved context source is not an optional skip: {reference}"
                )
        for reference, states in sourceStates.items():
            if (
                any(state.get("state") == "unresolved" for state in states)
                and reference not in unresolvedSet
            ):
                raise ValueError(f"Unresolved context source is incomplete: {reference}")
        for reference, decisions in loadDecisions.items():
            if (
                any(decision.get("decision") == "skip" for decision in decisions)
                and reference not in unresolvedSet
            ):
                raise ValueError(
                    f"Skipped context source is not recorded as unresolved: {reference}"
                )


class ReferenceResolver:
    """Resolve declared files without discovery, summarization or truncation."""

    def resolve(self, source: ContextSource) -> ContextBlock:
        if not isinstance(source, ContextSource):
            raise TypeError("Expected a ContextSource")
        path = _readablePath(source.reference)
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError(f"Context source is not UTF-8: {source.reference}") from error
        revision = hashlib.sha256(raw).hexdigest()
        if source.revisionHint is not None and source.revisionHint != revision:
            raise ValueError(f"Context source revision does not match: {source.reference}")

        mode = source.loadMode
        if mode == "full":
            return ContextBlock(source.reference, revision, "text", "full", text)
        if mode == "reference":
            return ContextBlock(source.reference, revision, "text", "none", "")
        _, start, end = mode
        lines = text.splitlines()
        if end > len(lines):
            raise ValueError(
                f"Context source excerpt is out of range: {source.reference}"
            )
        excerpt = "\n".join(lines[start - 1:end])
        return ContextBlock(source.reference, revision, "text", (start, end), excerpt)


def _requireBody(source: ContextSource, block: ContextBlock, *, system: bool = False) -> None:
    if system:
        required = source.required and source.loadMode == "full"
    else:
        required = (
            source.purpose == "auxiliary" and source.required
            and block.loadedRange != "none"
        )
    if required and not block.content.strip():
        raise ValueError(f"Required context source is empty: {source.reference}")


def _readablePath(reference: str) -> Path:
    declared = Path(reference)
    if not declared.is_absolute():
        declared = Path.cwd() / declared
    candidate = Path(declared.anchor)
    for part in declared.parts[1:]:
        candidate = candidate / part
        if candidate.is_symlink():
            raise ValueError(f"Context source path is a symlink: {reference}")
    path = Path(os.path.abspath(declared))
    try:
        status = path.stat()
    except FileNotFoundError as error:
        raise FileNotFoundError(reference) from error
    except NotADirectoryError as error:
        raise ValueError(
            f"Context source ancestor is not a directory: {reference}"
        ) from error
    if not stat.S_ISREG(status.st_mode):
        raise ValueError(f"Context source is not a regular file: {reference}")
    return path


def _stateOf(block: ContextBlock) -> str:
    if block.loadedRange == "full":
        return "loaded"
    if block.loadedRange == "none":
        return "reference"
    return "excerpt"


def _rangeOf(block: ContextBlock) -> str:
    if isinstance(block.loadedRange, tuple):
        return f"{block.loadedRange[0]}-{block.loadedRange[1]}"
    return block.loadedRange
