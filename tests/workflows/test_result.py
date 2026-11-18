"""WorkflowResult owns the final outcome shape returned to the CLI."""

import pytest

from openlibr.workflows.runner import WorkflowResult


pytestmark = pytest.mark.unit


def test_workflow_result_snapshots_counts_and_validates_outcome():
    counts = {"facts": 1}
    result = WorkflowResult("succeeded", "initialize_experience", "prepare_input", counts=counts)
    counts["facts"] = 2
    assert result.counts == {"facts": 1}

    with pytest.raises(ValueError, match="status"):
        WorkflowResult("done", None, None)
    with pytest.raises(TypeError, match="activity"):
        WorkflowResult("succeeded", 1, None)
    with pytest.raises(TypeError, match="answer"):
        WorkflowResult("succeeded", None, None, answer=[])
    with pytest.raises(TypeError, match="counts"):
        WorkflowResult("failed", None, None, counts=[])
    with pytest.raises(TypeError, match="reason"):
        WorkflowResult("failed", None, None, reason=1)
