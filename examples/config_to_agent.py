"""Application-level Config -> createAgent example without a real model.

Run from the project root with ``python -m examples.config_to_agent``. The
example shows the whole downstream path: build a Config, let the application
pipeline create the Agent, reuse one context across turns, retry after a
synthetic failure and read ``AgentResult.turns``.
"""

from pathlib import Path
from tempfile import TemporaryDirectory

from openlibr import Config
from openlibr.agent import (
    AgentConfig,
    AgentConfigBuilder,
    EnvironmentPolicy,
)
from openlibr.pipeline import createAgent

from .dummy_harness import DummyHarness


class FlakyDummyHarness(DummyHarness):
    """Fail the first run, then behave like the dummy adapter."""

    name = "flaky-dummy"

    def __init__(self, config, runtime) -> None:
        super().__init__(config, runtime)
        self._attempts = 0

    def execute(self) -> None:
        self._attempts += 1
        if self._attempts == 1:
            raise RuntimeError("synthetic first-attempt failure")
        super().execute()


class ConfigToAgentExample:
    """Own the temporary Config, Agent and context of one demonstration."""

    def __init__(self, root: Path) -> None:
        self._root = root
        work = root / "work"
        work.mkdir()
        directory = AgentConfig.adapterDirectory(root / "agent")
        self._implementations = {
            FlakyDummyHarness.name: FlakyDummyHarness,
            DummyHarness.name: DummyHarness,
        }
        builder = AgentConfigBuilder()
        builder.paths.workspace(work)
        builder.paths.adapter(directory)
        builder.exec.policy(EnvironmentPolicy(mode="host", inherit_home=True))
        builder.harness(FlakyDummyHarness)
        builder.build().saveTo(directory, expectedRevision=None)
        self._directory = directory
        self._config = Config.load(
            root / "config.json", implementations=self._implementations,
        )
        self._config.update({
            "model": "dummy-model",
            "paths": {"workDirectory": str(work)},
        })

    def run(self) -> None:
        agent = createAgent(
            self._config,
            agentDirectory=self._directory,
            implementations=self._implementations,
        )
        context = agent.newContext()
        context.setAlwaysOnText(
            "Keep this durable instruction for every turn.", mode="replace",
        )

        first = agent.run(context, "first attempt")
        print(
            "attempt 1:",
            f"status={first.status}",
            f"error={first.error}",
            f"turns={first.turns}",
        )

        retry = agent.run(context, "retry the same context")
        print(
            "attempt 2:",
            f"status={retry.status}",
            f"text={retry.text}",
            f"turns={retry.turns}",
            f"contextTurns={len(context.turnIds())}",
        )

        followUp = agent.run(context, "continue in the same context")
        print(
            "attempt 3:",
            f"status={followUp.status}",
            f"text={followUp.text}",
            f"turns={followUp.turns}",
            f"contextTurns={len(context.turnIds())}",
        )


def main() -> None:
    with TemporaryDirectory(prefix="openlibr-config-agent-") as root:
        ConfigToAgentExample(Path(root)).run()


if __name__ == "__main__":
    main()
