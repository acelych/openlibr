"""The public workflow entry consumes its invocation before any work."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from openlibr.workflows.controller import WorkflowRequest
from openlibr.workflows.invocation import WorkflowInvocation

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("first,second,workflow_request", [
    ("runAdd", "runAsk", WorkflowRequest(operation="ask", question="why?")),
    ("runAsk", "runAdd", WorkflowRequest(operation="add", text="observation")),
])
def test_wrong_operation_consumes_invocation(first, second, workflow_request):
    invocation = WorkflowInvocation(None, workflow_request)
    with pytest.raises(ValueError, match="requires"):
        getattr(invocation, first)()
    with pytest.raises(RuntimeError, match="already been consumed"):
        getattr(invocation, second)()


@pytest.mark.parametrize("error", [ValueError("preflight"), KeyboardInterrupt()])
def test_failure_or_cancellation_consumes_invocation(monkeypatch, error):
    invocation = WorkflowInvocation(None, WorkflowRequest(operation="add", text="observation"))

    def fail():
        raise error

    monkeypatch.setattr(invocation, "_prepare", fail)
    with pytest.raises(type(error)):
        invocation.runAdd()
    with pytest.raises(RuntimeError, match="already been consumed"):
        invocation.runAdd()


def test_concurrent_entry_rejected_before_first_finishes(monkeypatch):
    invocation = WorkflowInvocation(None, WorkflowRequest(operation="add", text="observation"))
    entered, release = Event(), Event()

    def execute():
        entered.set()
        assert release.wait(5)
        return "finished"

    monkeypatch.setattr(invocation, "_execute", execute)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(invocation.runAdd)
        try:
            assert entered.wait(5)
            second = pool.submit(invocation.runAsk)
            with pytest.raises(RuntimeError, match="already been consumed"):
                second.result(timeout=5)
        finally:
            release.set()
        assert first.result(timeout=5) == "finished"
    with pytest.raises(RuntimeError, match="already been consumed"):
        invocation.runAdd()
