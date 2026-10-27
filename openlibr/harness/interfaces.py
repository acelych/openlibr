"""Confirmed UML contracts; native request and result formats are not fixed."""

from abc import ABC, abstractmethod


class HarnessContextAdapter(ABC):
    @abstractmethod
    def normalizeIteration(self, nativeInput):
        raise NotImplementedError

    @abstractmethod
    def prepare(self, contextPlan):
        raise NotImplementedError


class HarnessRuntime(ABC):
    @abstractmethod
    def capabilities(self):
        raise NotImplementedError

    @abstractmethod
    def execute(self, nativeRequest):
        raise NotImplementedError


class HarnessResultAdapter(ABC):
    @abstractmethod
    def normalize(self, submittedResult, executionState):
        raise NotImplementedError


class HarnessFactory(ABC):
    @abstractmethod
    def createContextAdapter(self, config) -> HarnessContextAdapter:
        raise NotImplementedError

    @abstractmethod
    def createRuntime(self, config) -> HarnessRuntime:
        raise NotImplementedError

    @abstractmethod
    def createResultAdapter(self, config) -> HarnessResultAdapter:
        raise NotImplementedError
