"""Minimal downstream orchestration without a real model.

The example constructs one Agent from a local fake harness, reuses a single
context across turns, retries after a synthetic failure and prints the
``AgentResult.turns`` values reported for each run.
"""

from pathlib import Path
from tempfile import TemporaryDirectory

from openlibr.agent import Agent, AgentConfigBuilder

from .dummy_harness import DummyHarness


class FlakyHarness(DummyHarness):
    """Fail once, then behave like the dummy adapter."""

    name = "flaky"

    def __init__(self, config) -> None:
        super().__init__(config)
        self._attempts = 0

    def _executeNative(self) -> None:
        self._attempts += 1
        if self._attempts == 1:
            raise RuntimeError("synthetic first-attempt failure")
        super()._executeNative()


def main() -> None:
    with TemporaryDirectory() as root:
        builder = AgentConfigBuilder()
        builder.paths.workspace(root)
        builder.paths.adapter(Path(root) / "adapter")
        builder.exec.mode("host")
        builder.harness.name(FlakyHarness.name)
        agent = Agent(builder)

        context = agent.newContext()
        context.setAlwaysOnText(
            "Reuse this context across every turn.", mode="replace",
        )
        first = agent.run(context, "first attempt")
        print(first.status, first.error, first.turns)

        retry = agent.run(context, "retry the same context")
        print(retry.status, retry.text, retry.turns, len(context.turnIds()))

        followUp = agent.run(context, "follow-up turn")
        print(followUp.status, followUp.text, followUp.turns, len(context.turnIds()))


if __name__ == "__main__":
    main()
