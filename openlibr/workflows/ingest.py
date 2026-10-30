"""Request builders for text ingestion and organizing existing facts."""

from .controller import WorkflowRequest


def addRequest(text: str, directories=()) -> WorkflowRequest:
    """Build an ingest request; directories are read-only material references."""
    return WorkflowRequest(operation="add", text=text, materials=tuple(str(path) for path in directories))


def mergeRequest(expIds) -> WorkflowRequest:
    """Build an organization request over existing factual experiences."""
    return WorkflowRequest(operation="merge", mergeIds=tuple(expIds))
