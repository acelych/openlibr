"""Receipt validation is synchronous and tied to the active invocation."""

import json
import os
import subprocess
import sys

import pytest
import yaml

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
            submit({**channel.environment(), "OPENLIBR_INVOCATION_ID": "old"}, {"result": 3})
        assert channel.receipt == receipt


def test_cli_rejection_and_retry_reach_current_agent():
    with SubmissionChannel("current", validator) as channel:
        environment = {**os.environ, **channel.environment()}
        rejected = subprocess.run(
            [sys.executable, "-m", "openlibr", "submit", "--json", '{"wrong":1}'],
            env=environment, capture_output=True, text=True, timeout=10,
        )
        assert rejected.returncode == 1
        assert "result field" in rejected.stderr
        accepted = subprocess.run(
            [sys.executable, "-m", "openlibr", "submit", "--json", '{"result":1}'],
            env=environment, capture_output=True, text=True, timeout=10,
        )
        assert accepted.returncode == 0
        assert yaml.safe_load(accepted.stdout)["receiptId"] == channel.receipt.receiptId


def test_wrong_token_and_untrusted_text_are_not_receipts():
    with SubmissionChannel("current") as channel:
        with pytest.raises(ValueError, match="token"):
            submit({**channel.environment(), "OPENLIBR_SUBMISSION_TOKEN": "wrong"}, {})
        assert channel.receipt is None
    assert not AgentResult("current", "succeeded", text="I successfully submitted").complete
    with pytest.raises(TypeError):
        AgentResult("current", "succeeded", submission={"accepted": True})


@pytest.mark.unit
def test_receipt_is_preserved_but_not_complete_after_crash():
    channel = SubmissionChannel("current")
    receipt = channel.accept("current", {"result": 1})
    result = AgentResult("current", "failed", submission=receipt)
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
