"""Request builders for text ingestion and organizing existing facts."""

from .controller import WorkflowRequest


def addRequest(text: str, materials=()) -> WorkflowRequest:
    """Build an ingest request with read-only file or directory references."""
    return WorkflowRequest(operation="add", text=text, materials=tuple(str(path) for path in materials))


def mergeRequest(expIds) -> WorkflowRequest:
    """Build an organization request over existing factual experiences."""
    return WorkflowRequest(operation="merge", mergeIds=tuple(expIds))
