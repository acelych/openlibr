"""Minimal downstream orchestration without a real model.

The example constructs one Agent from a local fake harness, reuses a single
context across turns, retries after a synthetic failure, prints the
``AgentResult.turns`` values reported for each run and closes the Agent.
"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from openlibr.agent import Agent, AgentConfig, AgentConfigBuilder

from .dummy_harness import DummyHarness


class FlakyHarness(DummyHarness):
    """Fail once, then behave like the dummy adapter."""

    name = "flaky"

    def __init__(self, config) -> None:
        super().__init__(config)
        self._attempts = 0

    def execute(self) -> None:
        self._attempts += 1
        if self._attempts == 1:
            raise RuntimeError("synthetic first-attempt failure")
        super().execute()


def main() -> None:
    with TemporaryDirectory() as root:
        rootPath = Path(root)
        previousAdapter = os.environ.get(AgentConfig.ENVIRONMENT)
        os.environ[AgentConfig.ENVIRONMENT] = str(rootPath / "adapter")
        try:
            builder = AgentConfigBuilder()
            builder.env.workspace(rootPath)
            builder.env.mode("host")
            builder.harness(FlakyHarness)
            agent = Agent(builder)
            try:
                context = agent.newContext()
                context.setAlwaysOnText(
                    "Reuse this context across every turn.", mode="replace",
                )
                first = agent.run(context, "first attempt")
                print(first.status, first.error, first.turns)

                retry = agent.run(context, "retry the same context")
                print(retry.status, retry.text, retry.turns, len(context.turnIds()))

                followUp = agent.run(context, "follow-up turn")
                print(
                    f"{followUp.status} {followUp.text} {followUp.turns} "
                    f"{len(context.turnIds())}",
                )
            finally:
                agent.close()
        finally:
            if previousAdapter is None:
                os.environ.pop(AgentConfig.ENVIRONMENT, None)
            else:
                os.environ[AgentConfig.ENVIRONMENT] = previousAdapter


if __name__ == "__main__":
    main()
