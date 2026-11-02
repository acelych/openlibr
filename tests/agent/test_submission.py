"""Receipt validation is synchronous and tied to the active invocation."""

import pytest

from openlibr.agent.submission import SubmissionChannel, submit
from openlibr.agent.executor import AgentResult


pytestmark = pytest.mark.integration


def validator(payload):
    if not isinstance(payload, dict) or set(payload) != {"result"}:
        raise ValueError("Expected exactly the result field")


def test_rejected_payload_can_be_fixed_inside_same_invocation():
    with SubmissionChannel("current", validator) as channel:
        with pytest.raises(ValueError, match="result field"):
            submit(channel.environment(), {"wrong": 1})
        assert channel.receipt is None
        receipt = submit(channel.environment(), {"result": 2})
        assert channel.receipt == receipt
        assert receipt.invocationId == "current"
        with pytest.raises(ValueError, match="different invocation"):
            submit({**channel.environment(), "AGENT_INVOCATION_ID": "old"}, {"result": 3})
        assert channel.receipt == receipt


def test_channel_uses_neutral_environment_names_only():
    with SubmissionChannel("current") as channel:
        environment = channel.environment()
    assert set(environment) == {
        "AGENT_SUBMISSION_URL", "AGENT_SUBMISSION_TOKEN", "AGENT_INVOCATION_ID",
    }
    assert all(not name.startswith("OPENLIBR_") for name in environment)


def test_wrong_token_and_untrusted_text_are_not_receipts():
    with SubmissionChannel("current") as channel:
        with pytest.raises(ValueError, match="token"):
            submit(
                {**channel.environment(), "AGENT_SUBMISSION_TOKEN": "wrong"}, {},
            )
        assert channel.receipt is None

    result = AgentResult("current", "succeeded", text="I successfully submitted")
    assert result.submitted is False and result.complete is True
    assert AgentResult(
        "current", "succeeded", text="done", requireSubmission=True,
    ).complete is False
    with pytest.raises(TypeError):
        AgentResult("current", "succeeded", submission={"accepted": True})


@pytest.mark.unit
def test_receipt_is_preserved_but_not_complete_after_crash():
    channel = SubmissionChannel("current")
    receipt = channel.accept("current", {"result": 1})
    result = AgentResult("current", "failed", submission=receipt, requireSubmission=True)
    assert result.submitted
    assert not result.complete


@pytest.mark.unit
def test_result_rejects_foreign_receipts_and_copies_accepted_payload():
    receipt = SubmissionChannel("current").accept("current", {"result": 1})
    with pytest.raises(ValueError, match="different invocation"):
        AgentResult("other", "succeeded", submission=receipt)
    result = AgentResult("current", "succeeded", submission=receipt)
    receipt.payload["result"] = 2
    assert result.submission.payload == {"result": 1}


@pytest.mark.unit
def test_validator_cannot_silently_accept_false_or_rewrite_payload():
    rejected = SubmissionChannel("current", lambda payload: False)
    with pytest.raises(TypeError, match="return None"):
        rejected.accept("current", {"result": 1})
    assert rejected.receipt is None

    def mutate(payload):
        payload["result"] = 99

    channel = SubmissionChannel("current", mutate)
    assert channel.accept("current", {"result": 1}).payload == {"result": 1}
