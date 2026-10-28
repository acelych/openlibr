# 已撤销的接口型 Runtime 方案

这是单一抽象基类方案确认前的建模留底，不是当前设计。代码当时尚未按此方案修改。更早的三件套类图和字段留存在 `AGENT-UML-before-consolidation.md`。

## 当时的唯一类图源

使用文本围栏保留原图，不作为另一张活动类图渲染。

```text
classDiagram
    direction TB
    namespace Agent {
        class AgentExecutor
        class AgentInvocation
        class AgentResult
        class ContextAssembler
        class ReferenceResolver
        class ContextProfile
        class ContextSource
        class ContextPlan
        class AlwaysOnContext
        class ContextBlock
        class StartupMessage
        class ContextManifest
        class SubmissionChannel
        class SubmissionReceipt
    }
    namespace HarnessAPI {
        class HarnessRuntime {
            <<interface>>
        }
        class HarnessRequest
        class HarnessCapabilities
        class HarnessExecution
        class HarnessEvent
        class ToolCall
        class ExecutionStatus {
            <<enumeration>>
        }
        class EventKind {
            <<enumeration>>
        }
    }
    namespace OpenCode {
        class OpenCodeRuntime
        class OpenCodeConfig
    }
    namespace Execution {
        class ExecutionEnvironment
        class EnvironmentPolicy
        class EnvironmentRequirements
        class PathBinding
        class RunEnvironment
        class ProcessRunner
        class ProcessExecution
    }
    namespace Composition {
        class HarnessRegistry
        class HarnessDescriptor
        class HarnessOption
    }
    namespace Configuration {
        class Config
    }
    HarnessRegistry "1" --> "0..*" HarnessDescriptor : descriptors
    HarnessDescriptor "1" --> "0..*" HarnessOption : options
    HarnessDescriptor ..> Config : build 输入
    HarnessDescriptor ..> HarnessRuntime : build 返回
    OpenCodeRuntime ..|> HarnessRuntime
    OpenCodeRuntime --> OpenCodeConfig : 原生配置

    AgentExecutor --> ContextAssembler : assembler
    AgentExecutor --> HarnessRuntime : runtime
    AgentExecutor --> ExecutionEnvironment : executionEnvironment
    AgentExecutor ..> AgentInvocation : run 输入
    AgentExecutor ..> SubmissionChannel : 按需创建
    AgentExecutor ..> HarnessRequest : 生成执行请求
    AgentExecutor ..> AgentResult : run 返回
    AgentInvocation "1" --> "1" ContextPlan : contextPlan
    AgentInvocation "1" --> "0..1" ContextProfile : profile

    ContextAssembler ..> AgentInvocation : 阶段与任务
    ContextAssembler ..> ContextProfile : 职责配置
    ContextAssembler ..> ReferenceResolver : 解析允许来源
    ContextAssembler ..> HarnessCapabilities : 装配限制
    ContextAssembler ..> ContextPlan : 生成或校验
    ContextProfile "1" *-- "0..*" ContextSource : 来源声明
    ReferenceResolver ..> ContextSource : resolve 输入
    ContextPlan "1" *-- "1" AlwaysOnContext : alwaysOnContext
    AlwaysOnContext "1" *-- "0..*" ContextBlock : 有序 blocks
    ContextPlan "1" *-- "1" StartupMessage : startupMessage
    ContextPlan "1" *-- "1" ContextManifest : manifest
    HarnessRuntime ..> HarnessRequest : execute 输入
    HarnessRuntime ..> RunEnvironment : execute 运行作用域
    HarnessRuntime ..> HarnessCapabilities : capabilities 返回
    HarnessRuntime ..> HarnessExecution : execute 返回
    HarnessRuntime ..> EnvironmentRequirements : 声明需求

    HarnessExecution "1" --> "0..*" HarnessEvent : events
    HarnessEvent "1" --> "0..1" ToolCall : tool
    HarnessEvent --> EventKind : kind
    HarnessExecution --> ExecutionStatus : status
    SubmissionChannel "1" --> "0..1" SubmissionReceipt : 有效回执
    AgentResult "1" --> "1" HarnessExecution : execution
    AgentResult "1" --> "0..1" SubmissionReceipt : submission

    ExecutionEnvironment "1" *-- "1" EnvironmentPolicy : policy
    ExecutionEnvironment "1" --> "1" EnvironmentRequirements : requirements
    EnvironmentPolicy "1" --> "0..*" PathBinding : bindings
    EnvironmentPolicy ..> Config : fromConfig 输入
    ExecutionEnvironment ..> RunEnvironment : open 创建
    OpenCodeRuntime --> ProcessRunner : runner
    ProcessRunner ..> RunEnvironment : launch 命令与环境
    ProcessRunner ..> ProcessExecution : run 返回
```

## 当时的边界契约

- HarnessRuntime：capabilities() → HarnessCapabilities；environmentRequirements() → EnvironmentRequirements；execute(request, runEnvironment, onEvent) → HarnessExecution。
- AgentExecutor 同时持有 ContextAssembler、HarnessRuntime 和 ExecutionEnvironment，直接打开并结束 RunEnvironment。
- ContextAssembler.assemble(invocation, profile, capabilities) → ContextPlan，直接认识执行端能力对象。
- HarnessDescriptor.build(config, projectDirectory, overrides) → HarnessRuntime；注册表支持类型另分在 Composition 分区。
- AgentResult 内嵌 HarnessExecution 和可选 SubmissionReceipt。

| 边界类型 | 当时的字段 |
| --- | --- |
| HarnessRequest | invocationId；alwaysOnText；message；sessionID；environment；timeout；cancellation |
| HarnessCapabilities | alwaysOn；sessionResume；nativeTools；timeout；cancellation；streaming；scopedEnvironment；extensions |
| HarnessExecution | invocationId；status；returncode；sessionID；text；events；stderr；error；artifacts |
| HarnessEvent | invocationId；kind；sessionID；text；tool；error；native |
| ToolCall | name；status；arguments；output；error |
| ExecutionStatus | SUCCEEDED；FAILED；TIMED_OUT；CANCELLED；UNSUPPORTED |
| EventKind | TEXT；REASONING；TOOL；STEP_START；STEP_FINISH；ERROR；NATIVE |

## 撤销原因与迁移去向

| 原方案的问题 | 单一抽象基类方案 |
| --- | --- |
| Runtime 标成接口，但公共流程和运行状态散落在多个对象中 | HarnessRuntime 改为唯一抽象基类，拥有公共状态与运行生命周期 |
| Agent 直接构造请求、检查能力、持有执行记录 | Agent 只使用 HarnessRuntime 的操作和普通值属性，不传递这些内部类型 |
| AgentResult 内嵌 HarnessExecution | AgentResult 保存所需普通值的快照与自己的回执 |
| ContextAssembler 接收 HarnessCapabilities | 来源装配只使用业务职责和装配条件，不依赖 harness 类型 |
| AgentExecutor 打开和关闭 RunEnvironment | Runtime 基类负责运行作用域；Execution 提供设施，Agent 只管理提交通道 |
| Composition 被提升为核心分区 | 从主类图移除；注册和普通装配函数作为实现说明保留 |
| 每个产品被视为一个 Runtime 接口实现 | OpenCodeRuntime 继承唯一抽象基类，只实现受保护的原生执行步骤 |

本稿字段记录用于核对迁移，不要求在新模型中恢复相同数量的类。公共字段、状态和诊断的迁移依据见当前 AGENT 2.4、2.6；本稿不再作为当前规则。
