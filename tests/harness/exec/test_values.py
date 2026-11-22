"""Exec result values own their declared shape and invariants."""

import pytest

from openlibr.agent.exec.process import ProcessExecution


pytestmark = pytest.mark.unit


def test_process_execution_validates_its_result_shape():
    assert ProcessExecution("exited", 0).stdout == ""
    with pytest.raises(ValueError, match="status"):
        ProcessExecution("unknown", None)
    with pytest.raises(TypeError, match="returncode"):
        ProcessExecution("exited", True)
    with pytest.raises(TypeError, match="output"):
        ProcessExecution("exited", 0, stdout=None)
    with pytest.raises(TypeError, match="error"):
        ProcessExecution("failed", None, error=3)
