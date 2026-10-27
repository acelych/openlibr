"""Executor holds collaborators from one harness product family."""

from ..harness.interfaces import (
    HarnessContextAdapter,
    HarnessResultAdapter,
    HarnessRuntime,
)
from .context import ContextAssembler


class AgentExecutor:
    def __init__(
        self,
        assembler: ContextAssembler,
        contextAdapter: HarnessContextAdapter,
        runtime: HarnessRuntime,
        resultAdapter: HarnessResultAdapter,
    ) -> None:
        self.assembler = assembler
        self.contextAdapter = contextAdapter
        self.runtime = runtime
        self.resultAdapter = resultAdapter

    def run(self, invocation):
        raise NotImplementedError
