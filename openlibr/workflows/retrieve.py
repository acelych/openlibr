"""Read-only retrieval request construction; writes are never implied."""

from .controller import WorkflowRequest


def askRequest(question: str, materials=()) -> WorkflowRequest:
    return WorkflowRequest(
        operation="ask", question=question, materials=tuple(str(path) for path in materials),
    )
