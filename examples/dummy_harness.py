"""A minimal adapter: only the public Harness contract is implemented.

The feature set covers what the workflow runner requests from an Agent
context: stable always-on material, a cancellation event and the loopback
task channel. ``scopedEnvironment`` lets the same adapter run under the
workflow's sandbox policy.
"""

from openlibr.agent import Harness, ModelSpec


class DummyHarness(Harness):
    """Echo adapter used to show that no pipeline or UI branch is required."""

    name = "dummy"
    features = (
        "alwaysOn", "cancellation", "loopback", "scopedEnvironment",
    )

    @classmethod
    def commandOptions(cls):
        return {}

    @classmethod
    def parseModel(cls, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("model must be a nonempty string")
        return ModelSpec(cls.name, value)

    def listModels(self) -> list[ModelSpec]:
        return [ModelSpec(self.name, "dummy-model")]

    def execute(self) -> None:
        if self.cancellationRequested():
            self.cancel()
            return
        self.context.appendAssistant("dummy")
        self.complete("dummy")
