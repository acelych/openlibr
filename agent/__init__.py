"""Agent execution package: configured work, context and optional submission.

The root exposes ordinary public contracts. Importing it does not load native
product entry points; the ordinary binding path loads them only when invoked.
"""

from .context import (
    AlwaysOnContext,
    ContextAssembler,
    ContextBlock,
    ContextManifest,
    ContextPlan,
    ContextProfile,
    ContextSource,
    ReferenceResolver,
    StartupMessage,
)
from .exec import (
    EnvironmentPolicy,
    EnvironmentRequirements,
    EnvironmentUnavailable,
    ExecutionEnvironment,
    PathBinding,
    ProcessExecution,
    ProcessRunner,
)
from .executor import Agent, AgentInvocation, AgentResult
from .harness import HarnessRuntime
from .harness.registry import HarnessDescriptor, HarnessOption, HarnessRegistry
from .submission import JsonValue, SubmissionChannel, SubmissionReceipt, submit


__all__ = [
    "Agent",
    "AgentInvocation",
    "AgentResult",
    "AlwaysOnContext",
    "ContextAssembler",
    "ContextBlock",
    "ContextManifest",
    "ContextPlan",
    "ContextProfile",
    "ContextSource",
    "EnvironmentPolicy",
    "EnvironmentRequirements",
    "EnvironmentUnavailable",
    "ExecutionEnvironment",
    "HarnessDescriptor",
    "HarnessOption",
    "HarnessRegistry",
    "HarnessRuntime",
    "JsonValue",
    "PathBinding",
    "ProcessExecution",
    "ProcessRunner",
    "ReferenceResolver",
    "StartupMessage",
    "SubmissionChannel",
    "SubmissionReceipt",
    "submit",
]
