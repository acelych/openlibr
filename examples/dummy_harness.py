"""A minimal adapter: only the public Harness contract is implemented.

The feature set covers what the workflow runner requests from an Agent
context: stable always-on material, a cancellation event and the loopback
task channel. ``scopedEnvironment`` lets the same adapter run under the
workflow's sandbox policy.
"""

from openlibr.agent import Harness, ModelConfig


class DummyHarness(Harness):
    """Echo adapter used to show that no pipeline or UI branch is required."""

    name = "dummy"
    features = (
        "alwaysOn", "cancellation", "loopback", "scopedEnvironment",
    )

    @classmethod
    def assembleConfig(
        cls, cfg, *, environment=None, paths=None, configDirectory=None,
        settings=None,
    ) -> None:
        return None

    @classmethod
    def parseModel(cls, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("model must be a nonempty string")
        return ModelConfig(cls.name, value)

    def listModels(self) -> list[ModelConfig]:
        return [ModelConfig(self.name, "dummy-model")]

    def _executeNative(self) -> None:
        if self._cancelled():
            self._status = "cancelled"
            return
        self._text = "dummy"
        self._context.appendAssistant(self._text)
