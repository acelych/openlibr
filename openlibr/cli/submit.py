"""Neutral submission client adapter for the generic Agent channel.

The upstream channel is business-neutral and exposes ``AGENT_*`` variables.
OpenLibr's workflow channel keeps its existing ``OPENLIBR_*`` business
variables; this adapter lets the generic submit command keep working when
only the old names are present, without teaching the harness about them.
"""

from __future__ import annotations

from openlibr.agent import SubmissionReceipt, submit as _submit


_VARIABLES = {
    "AGENT_SUBMISSION_URL": "OPENLIBR_SUBMISSION_URL",
    "AGENT_SUBMISSION_TOKEN": "OPENLIBR_SUBMISSION_TOKEN",
    "AGENT_INVOCATION_ID": "OPENLIBR_INVOCATION_ID",
}


def clientEnvironment(environment: dict[str, str]) -> dict[str, str]:
    """Prefer neutral names and adapt legacy invocation variables if needed."""
    values = dict(environment)
    for neutral, legacy in _VARIABLES.items():
        if not values.get(neutral) and values.get(legacy):
            values[neutral] = values[legacy]
    return values


def submit(environment: dict[str, str], payload) -> SubmissionReceipt:
    return _submit(clientEnvironment(environment), payload)
