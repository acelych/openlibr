"""Context assembly UML contracts; detailed data schemas remain to be defined."""

from dataclasses import dataclass, field


class ContextSource:
    """Source declaration; unresolved schema types deliberately remain object."""

    reference: object
    purpose: str
    loadMode: object
    required: bool
    revisionHint: object


class ContextProfile:
    role: object
    systemPromptReference: object
    methodReferences: object
    projectBackgroundReferences: object
    boundaryReferences: object
    alwaysOnSources: list[ContextSource]


@dataclass
class ContextBlock:
    sourceReference: object
    resolvedRevision: object
    contentKind: object
    loadedRange: object
    content: object


@dataclass
class AlwaysOnContext:
    """Own ordered content blocks, following the UML composition."""

    blocks: list[ContextBlock]


@dataclass
class StartupMessage:
    content: str
    role: str = field(default="user", init=False)


@dataclass
class ContextManifest:
    sourceStates: object
    loadDecisions: object
    unresolvedReferences: object


@dataclass
class ContextPlan:
    id: str
    assemblyStatus: object
    budgetAssessment: object
    alwaysOnContext: AlwaysOnContext
    startupMessage: StartupMessage
    manifest: ContextManifest


class ContextAssembler:
    def assemble(self, invocation, profile: ContextProfile | None = None) -> ContextPlan:
        # The caller supplies already resolved sources for now. Full profile /
        # reference loading remains separate from native harness adaptation.
        plan = invocation.contextPlan
        if not isinstance(plan, ContextPlan) or plan.id != invocation.id:
            raise ValueError("Invocation must carry its own ContextPlan")
        if plan.assemblyStatus != "ready" or plan.manifest.unresolvedReferences:
            raise ValueError("ContextPlan is not executable")
        if plan.startupMessage.role != "user" or not isinstance(plan.startupMessage.content, str) or not plan.startupMessage.content.strip():
            raise ValueError("A nonempty user message is required")
        if any(not isinstance(block.content, str) for block in plan.alwaysOnContext.blocks):
            raise ValueError("Only resolved text blocks are supported")
        return plan


class ReferenceResolver:
    def resolve(self, source):
        raise NotImplementedError
