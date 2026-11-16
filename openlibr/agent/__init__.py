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
)
from .agent import Agent, AgentResult
from .harness import ContextSerializer, Harness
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
    HarnessConfig,
    JsonValue,
    ModelConfig,
    ModelSpec,
    PathConfig,
    ProviderConfig,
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
    "EnvironmentConfigBuilder",
    "EnvironmentPolicy",
    "EnvironmentRequirements",
    "EnvironmentUnavailable",
    "ExecutionEnvironment",
    "ExecConfigBuilder",
    "Harness",
    "HarnessConfig",
    "HarnessConfigBuilder",
    "JsonValue",
    "ModelConfig",
    "ModelSpec",
    "PathBinding",
    "PathConfig",
    "PathConfigBuilder",
    "ProcessExecution",
    "ProcessRunner",
    "ProviderConfig",
]
