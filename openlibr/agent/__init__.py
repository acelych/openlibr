"""Agent execution package: configured work, context and public contracts.

Importing the root does not load product entry points. Builder initialization
or explicit implementation selection may load product classes, without
constructing a harness, opening execution resources or requesting models.
"""

from .exec import (
    EnvironmentPolicy,
    EnvironmentRequirements,
    EnvironmentUnavailable,
    ExecutionEnvironment,
    PathBinding,
    ProcessExecution,
    ProcessRunner,
    RunEnvironment,
)
from .agent import Agent, AgentResult
from .harness import ContextSerializer, Harness, HarnessProducts
from .utils.configbuilder import (
    AgentConfigBuilder,
    EnvironmentConfigBuilder,
    ExecConfigBuilder,
    HarnessConfigBuilder,
    PathConfigBuilder,
)
from .utils import (
    AgentConfig,
    AgentConfigConflict,
    AgentConfigRequestError,
    AgentContext,
    AgentRuntime,
    Entry,
    HarnessConfig,
    JsonValue,
    ModelConfig,
    ModelEntry,
    ModelSpec,
    PathConfig,
    ProviderConfig,
    ProviderEntry,
    ResourceRef,
    ToolCall,
)


__all__ = [
    "Agent",
    "AgentConfig",
    "AgentConfigBuilder",
    "AgentConfigConflict",
    "AgentConfigRequestError",
    "AgentContext",
    "AgentResult",
    "AgentRuntime",
    "ContextSerializer",
    "Entry",
    "EnvironmentConfigBuilder",
    "EnvironmentPolicy",
    "EnvironmentRequirements",
    "EnvironmentUnavailable",
    "ExecutionEnvironment",
    "ExecConfigBuilder",
    "Harness",
    "HarnessConfig",
    "HarnessProducts",
    "HarnessConfigBuilder",
    "JsonValue",
    "ModelConfig",
    "ModelEntry",
    "ModelSpec",
    "PathBinding",
    "PathConfig",
    "PathConfigBuilder",
    "ProcessExecution",
    "ProcessRunner",
    "ProviderConfig",
    "ProviderEntry",
    "ResourceRef",
    "RunEnvironment",
    "ToolCall",
]
