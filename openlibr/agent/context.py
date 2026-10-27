"""Context assembly UML contracts; detailed data schemas remain to be defined."""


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


class ContextBlock:
    sourceReference: object
    resolvedRevision: object
    contentKind: object
    loadedRange: object
    content: object


class AlwaysOnContext:
    """Owns ordered ContextBlocks; concrete representation is not yet fixed."""


class StartupMessage:
    role: str = "user"
    content: str


class ContextManifest:
    sourceStates: object
    loadDecisions: object
    unresolvedReferences: object


class ContextPlan:
    id: str
    assemblyStatus: object
    budgetAssessment: object


class ContextAssembler:
    def assemble(self, invocation, profile: ContextProfile, capabilities) -> ContextPlan:
        raise NotImplementedError


class ReferenceResolver:
    def resolve(self, source):
        raise NotImplementedError
