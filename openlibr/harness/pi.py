"""Pi product family; native integration is not implemented."""

from .interfaces import (
    HarnessContextAdapter, HarnessFactory, HarnessResultAdapter, HarnessRuntime,
)


class PiContextAdapter(HarnessContextAdapter):
    def normalizeIteration(self, nativeInput):
        raise NotImplementedError

    def prepare(self, contextPlan):
        raise NotImplementedError


class PiRuntime(HarnessRuntime):
    def capabilities(self):
        raise NotImplementedError

    def execute(self, nativeRequest):
        raise NotImplementedError


class PiResultAdapter(HarnessResultAdapter):
    def normalize(self, submittedResult, executionState):
        raise NotImplementedError


class PiHarnessFactory(HarnessFactory):
    def createContextAdapter(self, config) -> PiContextAdapter:
        raise NotImplementedError

    def createRuntime(self, config) -> PiRuntime:
        raise NotImplementedError

    def createResultAdapter(self, config) -> PiResultAdapter:
        raise NotImplementedError
