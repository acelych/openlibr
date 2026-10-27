"""OpenCode product family; native integration is not implemented."""

from .interfaces import (
    HarnessContextAdapter, HarnessFactory, HarnessResultAdapter, HarnessRuntime,
)


class OpenCodeContextAdapter(HarnessContextAdapter):
    def normalizeIteration(self, nativeInput):
        raise NotImplementedError

    def prepare(self, contextPlan):
        raise NotImplementedError


class OpenCodeRuntime(HarnessRuntime):
    def capabilities(self):
        raise NotImplementedError

    def execute(self, nativeRequest):
        raise NotImplementedError


class OpenCodeResultAdapter(HarnessResultAdapter):
    def normalize(self, submittedResult, executionState):
        raise NotImplementedError


class OpenCodeHarnessFactory(HarnessFactory):
    def createContextAdapter(self, config) -> OpenCodeContextAdapter:
        raise NotImplementedError

    def createRuntime(self, config) -> OpenCodeRuntime:
        raise NotImplementedError

    def createResultAdapter(self, config) -> OpenCodeResultAdapter:
        raise NotImplementedError
