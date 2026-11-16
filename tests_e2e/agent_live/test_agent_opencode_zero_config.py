"""Zero-configuration live OpenCode test through the public ``openlibr.agent`` API.

The builder is given only the project workspace and the OpenCode installation
assembler. Execution policy, native configuration and the session database come
from the host OpenCode installation; host authentication and sessions remain
native to OpenCode. The test verifies this zero-configuration host assembly path
and does not make always-on prompt assertions. Run explicitly with::

    OPENLIBR_LIVE=1 python -m pytest \
        tests_e2e/agent_live/test_agent_opencode_zero_config.py -q -s
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import assertCleanImport, preflight  # noqa: E402

from openlibr.agent import Agent, AgentConfigBuilder, Harness  # noqa: E402
from openlibr.agent.harness.entry import OpenCodeHarness  # noqa: E402


pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

REPO = Path(__file__).resolve().parents[2]


def test_agent_opencode_zero_config(tmp_path):
    preflight(requireSandbox=False)
    assertCleanImport(REPO)
    project = tmp_path / "project"
    project.mkdir()

    builder = AgentConfigBuilder().paths.workspace(project)
    builder.harness(OpenCodeHarness)
    prepared = Harness.prepare(builder)
    agent = Agent(prepared.toBuilder())
    context = agent.newContext(project)

    result = agent.run(context, "Reply with exactly PONG and nothing else.")

    assert result.status == "succeeded", result.error
    assert "PONG" in result.text
    assert context.productSessionID is not None
    assert context.productSessionID.startswith("ses_")
