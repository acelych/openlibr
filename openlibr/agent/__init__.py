"""Agent execution package: configured work, context and public contracts.

Importing the root does not load product entry points. Builder initialization
or explicit implementation selection may load product classes, without
constructing a harness, opening execution resources or requesting models.
"""

from .exec import (
    EnvironmentUnavailable,
    ExecutionEnvironment,
    ProcessExecution,
    ProcessRunner,
)
from .agent import Agent, AgentResult
from .harness import ContextSerializer, Harness, HarnessProducts
from .utils.configbuilder import (
    AgentConfigBuilder,
    EnvConfigBuilder,
    EnvValsBuilder,
    HarnessConfigBuilder,
)
from .utils import (
    AgentConfig,
    AgentConfigConflict,
    AgentConfigRequestError,
    AgentContext,
    Entry,
    EnvConfig,
    HarnessConfig,
    JsonValue,
    ModelConfig,
    ModelEntry,
    ModelSpec,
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
    "ContextSerializer",
    "Entry",
    "EnvConfig",
    "EnvConfigBuilder",
    "EnvValsBuilder",
    "EnvironmentUnavailable",
    "ExecutionEnvironment",
    "Harness",
    "HarnessConfig",
    "HarnessProducts",
    "HarnessConfigBuilder",
    "JsonValue",
    "ModelConfig",
    "ModelEntry",
    "ModelSpec",
    "ProcessExecution",
    "ProcessRunner",
    "ProviderConfig",
    "ProviderEntry",
    "ResourceRef",
    "ToolCall",
]
