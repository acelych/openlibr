"""Claude Code product family; native integration is not implemented."""

from .interfaces import (
    HarnessContextAdapter, HarnessFactory, HarnessResultAdapter, HarnessRuntime,
)


class ClaudeCodeContextAdapter(HarnessContextAdapter):
    def normalizeIteration(self, nativeInput):
        raise NotImplementedError

    def prepare(self, contextPlan):
        raise NotImplementedError


class ClaudeCodeRuntime(HarnessRuntime):
    def capabilities(self):
        raise NotImplementedError

    def execute(self, nativeRequest):
        raise NotImplementedError


class ClaudeCodeResultAdapter(HarnessResultAdapter):
    def normalize(self, submittedResult, executionState):
        raise NotImplementedError


class ClaudeCodeHarnessFactory(HarnessFactory):
    def createContextAdapter(self, config) -> ClaudeCodeContextAdapter:
        raise NotImplementedError

    def createRuntime(self, config) -> ClaudeCodeRuntime:
        raise NotImplementedError

    def createResultAdapter(self, config) -> ClaudeCodeResultAdapter:
        raise NotImplementedError
