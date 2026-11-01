# OpenLibr：Agent、Harness 与 CLI 交互

业务顺序、全局配置与运行设施以 [DESIGN.md](DESIGN.md) 为准；字段、存储和 graph／exp 接口见 [DATA.md](DATA.md)。本文说明调用编排、harness 执行边界、上下文装配、CLI 工具、提交和会话恢复。接口草图不代表已经核验各 harness 的 SDK、CLI 或原生协议。

全文只保留三张图：2.0 模块依赖 flowchart、2.1 唯一类图、4.3 完整调用时序。先看三张图理解结构与流程，再按章节查字段和接口表。类图表达同一个模型，每个类只声明一次；后文不再另画局部类图。全局日志、运行状态与 checkpoint 见 DESIGN 第 8 节；更新与整理的活动图、状态图分别见其第 3.3、3.5 节，检索流程见第 5 节。

**实现状态：已迁移为单一抽象基类 HarnessRuntime，不采用抽象工厂。** `harness/entry/` 放原生对接和普通构造入口，`harness/exec/` 放执行环境与进程设施，基类位于 `harness/runtime.py`。Agent 只导入 HarnessRuntime，旧三件套和公共请求／执行实体已移除；迁移对照见 2.6。workflow 的阶段专用提交校验、checkpoint 恢复和整轮 Git 收尾已由控制面与存储层实现。当前工作区已完成提示词正文归位和上下文装配职责：`prompts/` 提供 system／方法／任务／boundary／startup／finish／auxiliary 资源，controller 只提供任务数据、JSON 示例与校验；`ContextAssembler` 按显式 `ContextProfile` 经装配过程内的 `ReferenceResolver` 生成 `ContextPlan` 与 manifest，runner 只选择来源和 `startupData`，不再创建 blocks／manifest；三份 JSONL 快照的 scope／预留解析走 `KnowledgeLibrary.parseContents`／`resourceIds`，controller 不保留私有解析；纯 checkpoint 写点均有失败回滚。下文 3.4—3.6、4.6 和 5 的对应条目是目标模型；真实模型闭环、上下文上限估算与装配记录持久化仍未验收。资源不足直接报错停止，不设预算估算门禁；`ContextPlan` 已不包含 `budgetAssessment`。

## 1. 两条主线与明确入口

- **harness 交互线**：把当前任务上下文送入模型，运行工具交互，取得本次成功提交及执行状态。
- **CLI 工具线**：提供确定性的 graph／exp 操作和结果提交；可供外部直接使用，也可由模型调用。

两条线使用同一核心和数据约定。CLI 不按 OpenCode、Claude Code、pi 分别维护业务规则，harness 适配也不另建一张知识图。

chat 是底层 Harness 调用与联调入口，不是知识管理业务用例，不参与更新／整理状态机。

调用方发起明确业务：精确操作与参数、迭代上下文与文件索引、或问题与参考目录。程序按入口分派，不先收到任意内容再让模型猜“是否需要 Agent”。

| 调用任务 | 调用前已经具备的材料 | 判断与产出 |
| --- | --- | --- |
| 事实整理 | 经验化方法、项目背景、全部迭代上下文与文件索引 | fact.jsonl 候选记录，固定事实与内嵌依据、共有可编辑字段 |
| 事实暂定标签 | 入口事实、现有标签与管理方法 | 暂定关联、六种关系及一句话理由 |
| 质疑当前事实 | 当前事实、不变的旧组织、必要事实与反例 | 问题 tag；入口及出队事实共用此任务，不决定最终重组、不改写经验 |
| 标签重组 | 检查完成后的问题标记与相关事实 | 标签重组结果；仍不可见派生 |
| 派生维护 | 此时首次加载旧派生，附事实和重组结果 | 先修正／补充／增删内容，再贴标签 |
| 事实后置维护 | 事实与更新后的组织、必要后置认识 | 先标签关联，再共有可编辑字段；固定事实及依据不变 |
| 检索 | 问题、参考目录、项目与检索方法、标签入口 | 经经验探索的条目、摘要、依据状态和未覆盖范围 |
| 精确工具调用 | 确定的操作、目标与参数 | 程序执行并返回实际结果，不额外解释意图 |

经验化是更新输入准备，不把后置派生模型提前用于事实划分。上表描述职责与内部活动，Agent 状态的合并及同一会话内的阶段推进以 DESIGN 3.5 和本文 3.6 为准，不按每条经验创建新 Agent。

### 1.1 全局设施的使用边界

Config 的路径规则、默认配置与接口统一见 [DESIGN 第 8.1 节](DESIGN.md#81-统一配置与资源管理已实现)。Agent／Harness 只消费全局配置，不拥有另一套配置生命周期。启动装配与产品配置消费见本文 2.3、2.7、6.1。

运行日志与 state.json 由 `openlibr/logging.py` 的 RunLog 管理。顶层业务入口拥有记录作用域，chat 由 CLI 建立，Python 调用方显式建立。它们属于整次程序运行，不归 Agent 或 harness 所有；路径、格式、生命周期和接口见 [DESIGN 第 8 节](DESIGN.md#8-全局配置资源与运行记录)。state.json 同时保存观测快照和完整 workflow checkpoint；同一请求重试由 controller 恢复，不同请求不能覆盖未完成 checkpoint。Config 只管理其资源设置，不在 load 时启动日志运行；一次运行可以包含多次 Agent 调用，分别以 runId 和 invocationId 关联。

配置保存、知识库初始化和重置属于程序级管理写入，不进入 Agent 或 harness。配置 GET 稳定读取原始字节并把 sourceRevision 绑定到当前配置；配置 PUT 先匹配 binding／请求 revision，构造并验证候选 Config，再进入 `RunLog.maintenance(config)` 取得真实 state 锁、拒绝保留 checkpoint，最后由 `Config.save(expectedRevision=revision)` 自行取得配置锁并在锁内两次复核；调用方不得在 save 外再嵌套 `Config.lockFile`。库的创建与重置仍先在外层 `Config.lockFile` 内重新读取并匹配 revision，再进入 `RunLog.maintenance`，调用 `KnowledgeLibrary.initialize`／`reset` 取得同一 `.openlibr.lock`。`RunLog.maintenance` 不创建运行、日志或 state，只复用与 CLI 相同的状态锁（允许创建锁文件及状态父目录）；只读活性采样不能替代它。管理操作遵守 DESIGN 8 的恢复与失败现场规则，不把初始化／reset 变成普通知识 CRUD。

workflow runner 已在 CLI 请求路径实时记录任务消费、状态/阶段/对象计时和跨状态推进，并通过 `run.setCheckpoint` 保存 controller checkpoint；AgentExecutor／SubmissionChannel 及 HarnessRuntime／entry／exec 内部事件尚未埋点。后续接入仅记录所选元数据，不转储 payload、不把日志当作回执；执行设施不读写 state.json，不决定业务活动转换。运行绑定的 LoggerAdapter 可供组件和线程使用，日志接入不增加 Runtime.run 的通信参数、不改变既有资源所有权。

## 2. 调用编排、Harness 抽象基类与执行设施

### 2.0 职责层次与依赖方向

执行主体只有 Agent、Harness、Execution 三个分区。HarnessRuntime 是唯一抽象基类，不是接口：它拥有执行状态、共同行为和本次运行作用域。具体 harness 继承它并补充原生执行步骤。Agent 与 Harness 之间只有 HarnessRuntime 这一个通信类型；请求、能力、事件和执行记录不作为跨界实体传递。workflow 控制面与 storage 是业务侧支撑，不是第四个执行分区：控制面持有业务状态，可使用 storage 和 core 的公开接口，并通过独立 WorkflowChannel 向 Agent 提供 task／seek 查询和提交入口。

```mermaid
flowchart TB
    A[agent 调用编排]
    H[Harness 基类与 entry 原生对接]
    X[exec 执行环境与进程]
    C[Config]
    B["bootstrap 装配函数<br/>createExecutor／createWorkflowExecutor"]
    L["CLI：命令解析、@ 分段执行与唯一终端出口"]
    R[logging.RunLog 全局运行记录]
    K[core 知识模型]
    W[workflow 控制面]
    S[storage 知识存取]
    A --> H
    A --> K
    H --> X
    X --> C
    B --> A
    B --> H
    B --> X
    B --> C
    L --> B
    L --> A
    L --> C
    L --> R
    L --> W
    L --> S
    W --> A
    W --> S
    W --> K
    W --> R
    S --> K
    R --> C
```

图中箭头只表示使用依赖；子类继承关系只在 2.1 的类图中表达。Execution 在职责上独立，代码收在 `harness/exec/`；OpenCode 属于 `harness/entry/`。Config、CLI 和普通装配函数是已有支撑入口，不另造 Composition／Assembly 子系统。控制面与 storage 的职责和命令契约见 DESIGN 3.7，不在本图展开为新的执行分区。workflow 的 EnvironmentPolicy 构建、资源投影声明和 protectedRoots 注入收在 bootstrap 的普通装配函数内，CLI 不直接使用 exec 策略类型；已删除旧的 `L -> X` 装配边，执行策略装配由 bootstrap 完成，CLI 只调用普通装配入口。

```text
openlibr/harness/
  runtime.py         # 唯一抽象基类及公共执行流程
  registry.py        # 普通构造入口与选项记录
  entry/
    __init__.py      # 已实现产品的注册
    opencode.py      # OpenCodeRuntime、原生配置、普通 buildRuntime
  exec/
    environment.py  # 策略、资源投影、本次运行作用域
    process.py      # 子进程、输出、有界操作超时与取消
```

这两个子目录分开的是原生对接与执行机制，不是重新建立两套抽象产品。依赖规则为：

| 模块 | 可以依赖 | 不应该依赖 |
| --- | --- | --- |
| core | 标准库 | harness、agent、config、I/O |
| HarnessRuntime 抽象基类 | Execution、标准库；拥有本次状态和运行作用域 | agent 的 ContextPlan、SubmissionReceipt、AgentResult |
| entry 中的具体子类与普通入口 | HarnessRuntime、exec、自己的原生配置；入口读取 Config | agent、知识内容、提交完成判断 |
| exec 执行设施 | Config、标准库、exec 内部类型 | agent、entry、Runtime 状态类型、提交内容的业务含义 |
| agent | HarnessRuntime、core、prompts 的组合入口 | harness 其他类型、Execution 运行资源、具体产品类、原生事件字典 |
| bootstrap | agent、产品注册入口、执行设施、Config | 业务规则、会话状态、模型调用 |
| config | 标准库 | agent、harness、bootstrap |
| logging | Config、标准库 | agent、harness、core、业务字段和提交语义 |
| prompts | 标准库和自身目录下的文本资源 | controller、storage、harness、agent 类型；不判定阶段或授予权限 |
| workflow | storage、core 的公开接口、agent 调用入口、prompts 的组合入口、logging；经独立 WorkflowChannel 暴露 task／seek | 具体 harness 产品、直接构造 Runtime、第二份知识存储、在自己的源码中保存提示词正文 |
| storage | core、标准库；由调用方传入路径或 Config | harness、agent、workflow 业务状态 |
| cli | bootstrap、config、logging、agent 的提交入口、workflow；加载 storage，管理调用作用域内的临时输入资源 | 具体产品细节、直接构造 Runtime、直接构造 exec 策略、把装配策略做成新子系统或让业务规则进入 exec |

约束的含义：

- **唯一通信类型是 HarnessRuntime。** Agent 只调用它的公共操作、读取普通值属性；不创建 HarnessRequest，不接收 HarnessExecution／HarnessEvent，不查询 HarnessCapabilities 对象，也不把它们塞进 AgentResult。
- **HarnessRuntime 是有实现的抽象基类。** 公共 run 流程负责能力校验、状态转换、打开环境、调用原生步骤、整理执行情况和回收资源；受保护的 `_executeNative` 是具体子类实现的原生交互步骤。
- **Agent 只拥有任务与提交协议。** ContextAssembler 按显式 profile 解析材料并生成计划；runner 只选择已授权来源与启动数据。AgentExecutor 管理 SubmissionChannel、调用 Runtime、核对本次调用并保存最终值快照。它不打开或关闭 RunEnvironment。
- **Execution 独立，运行使用权由基类统一管理。** 执行设施负责进程和隔离机制，不认识 Agent 或 harness 协议；具体子类借用基类打开的作用域，不重复回收，也不跳过公共 run 流程。
- **产品内部转换不自动成为抽象产品。** OpenCode 写 AGENTS.md、构造命令、解码事件都在具体子类及其内部函数中完成，不再创建 Adapter／ResultAdapter 类族。
- **bootstrap 只是 composition root。** 保留 `createExecutor` 和 `createWorkflowExecutor` 两个普通装配函数即可，不为装配另造类或继承体系。Config 只提供资源设置，不创建运行对象。`createExecutor` 绑定产品构造入口与 ContextAssembler，供 chat、联调和一般开发任务使用；`createWorkflowExecutor` 在其上执行 workflow 资源预检并注入 protectedRoots、只读工作区和 sandbox 限制。前者不读取知识库、不创建 workflow controller；后者不把业务状态放进 exec。
- **workflow 是业务控制面。** 它可依赖 storage 与 core 的公开接口；runner 为每个业务状态启动一个 Agent，并以 Runtime status、controller.stateComplete 和 controller.stateEndConfirmed 共同决定跨状态，不使用通用 SubmissionChannel。
- **提示词只有一个归属。** `openlibr/prompts/` 拥有全部提示词英文正文和组合入口。controller 保存任务、队列、权限、结构化 details、JSON 示例和校验，CLI 负责统一 YAML 呈现；controller／runner 只把状态、阶段、权限和启动数据交给 `prompts`，不在源码中保留正文。task instruction 呈现任务说明、当前 method 与 boundary；AlwaysOnContext 只放 system 与状态内稳定的辅助／工具文本，不重复 method／boundary，也不冻结当前权限。
- **上下文计划由装配器生成。** runner 只选择已授权来源与启动数据；`ContextAssembler` 从显式 `ContextProfile` 经 `ReferenceResolver` 生成 `ContextPlan` 与 manifest，不能用 runner 自建 blocks／manifest 代替。来源解析只接受显式授权的 UTF-8 普通文件，不得隐式扫描知识库、越权加载或把必需正文换成摘要。
- **原生迭代材料归一化与执行端分开考虑。** 输入来源 harness 可以与执行 harness 不同；其入口尚未确定，不强制每个 Runtime 实现一个只会报不支持的归一化方法。

类型归属：

| 类型 | 归属 | 说明 |
| --- | --- | --- |
| ContextPlan、ContextProfile、ContextManifest 及上下文内容类型 | agent | 材料规划与装配记录，harness 不消费它们 |
| SubmissionReceipt、SubmissionChannel | agent | 本次调用的提交协议 |
| AgentInvocation、AgentExecutor、AgentResult | agent | 调用输入、生命周期和最终完成状态 |
| HarnessRuntime | harness | 唯一抽象基类与通信对象；拥有执行状态、环境引用和公共执行流程 |
| OpenCodeRuntime、OpenCodeConfig | harness 的 OpenCode 实现 | 具体子类及其原生配置；不跨越 Agent 边界 |
| ExecutionEnvironment、RunEnvironment、ProcessRunner 及环境声明类型 | harness/exec | 资源投影、进程和回收；不反向依赖 agent、entry 或 Runtime |
| HarnessRegistry、HarnessDescriptor、HarnessOption | 实现选择与配置细节 | 可按实现需要保留，不提升为主类图中的核心分区 |
| createExecutor、具体产品 entry | 普通装配函数 | 绑定构造入口，为每次调用创建一个具体 Runtime；不建立工厂继承体系 |

这里的 `agent` 指一次外部 Agent 调用的编排，不是模型本体，也不是知识流程。它负责装配材料、启动提交通道、调用唯一通信对象并合成业务可用结果；运行资源的管理归 Runtime 基类。业务控制流不因此进入 harness 或 execution 模块。

迁移状态：三件套、`nativeInput: object`、私有 `_OpenCodeInput` 及 `harness -> agent` 反向导入均已移除。架构测试检查 Agent 的唯一 harness 导入为 HarnessRuntime，并检查 exec 不反向导入 entry、runtime 或 agent；不是仅靠目录命名宣称已经解耦。

### 2.1 统一类模型

主类图只有 Agent、Harness、Execution 三个职责分区。Agent 到 Harness 的唯一关系是 AgentExecutor 使用 HarnessRuntime；AgentResult 保存普通值快照，不持有 Runtime 或内部执行实体。HarnessRuntime 标为 abstract，并持有环境和状态；OpenCodeRuntime 使用实线空心三角继承它，不再是接口实现关系。Config 是已有资源配置对象，普通 entry 和注册记录不另成一个板块。workflow 的 WorkflowController、WorkflowChannel 与 storage 不塞入这张三执行分区类图；它们的合法依赖见 2.0 和 DESIGN 3.7。

```mermaid
classDiagram
    direction TB
    namespace Agent {
        class AgentExecutor
        class AgentInvocation {
            +id : String
            +contextPlan : Optional~ContextPlan~
            +profile : Optional~ContextProfile~
            +startupData : Mapping~String, JsonValue~
            +sessionID : Optional~String~
            +requireSubmission : bool
        }
        class AgentResult
        class ContextAssembler {
            +assemble(invocation, profile) ContextPlan
        }
        class ReferenceResolver {
            +resolve(source: ContextSource) ContextBlock
        }
        class ContextProfile {
            +role : String
            +systemPromptReference : Optional~ContextSource~
            +projectBackgroundReferences : Tuple~ContextSource~
            +alwaysOnSources : Tuple~ContextSource~
        }
        class ContextSource {
            +reference : String
            +purpose : String
            +loadMode : String
            +required : bool
            +revisionHint : Optional~String~
        }
        class ContextPlan {
            +id : String
            +assemblyStatus : String
            +alwaysOnContext : AlwaysOnContext
            +startupMessage : StartupMessage
            +manifest : ContextManifest
        }
        class AlwaysOnContext {
            +blocks : Tuple~ContextBlock~
        }
        class ContextBlock {
            +sourceReference : String
            +resolvedRevision : String
            +contentKind : String
            +loadedRange : String
            +content : String
        }
        class StartupMessage {
            +role : String
            +content : String
        }
        class ContextManifest {
            +sourceStates : Tuple
            +loadDecisions : Tuple
            +unresolvedReferences : Tuple
        }
        class SubmissionChannel
        class SubmissionReceipt
    }
    namespace Harness {
        class HarnessRuntime {
            <<abstract>>
            +status : String
            +text : String
            +sessionID : Optional~String~
            +run(...) void
            +cancel() void
            +supports(feature) bool
            #_executeNative()*
        }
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
    class Config {
        +revision(configFile) String
        +lockFile(configFile) context
        +save(expectedRevision) void
    }
    class RunLog {
        +state : dict
        +checkpointKey : String
        +previousCheckpoint : dict
        +checkpoint : dict
        +open(config, operation, checkpointKey) RunLog
        +logger(owner, invocationId) LoggerAdapter
        +publish(status, ...) void
        +setCheckpoint(checkpoint) void
        +finish(outcome, reason) void
        +maintenance(config) context
    }
    RunLog ..> Config : 读取全局资源设置
    OpenCodeRuntime --|> HarnessRuntime
    OpenCodeRuntime --> OpenCodeConfig : 受保护的原生配置

    AgentExecutor --> ContextAssembler : assembler
    AgentExecutor --> HarnessRuntime : 本次调用对象
    AgentExecutor ..> AgentInvocation : run 输入
    AgentExecutor ..> SubmissionChannel : 按需创建
    AgentExecutor ..> AgentResult : run 返回
    AgentInvocation "1" --> "0..1" ContextPlan : contextPlan 可为空
    AgentInvocation "1" --> "0..1" ContextProfile : profile

    ContextAssembler ..> AgentInvocation : 阶段、任务与 startupData
    ContextAssembler ..> ContextProfile : 显式来源声明
    ContextAssembler ..> ReferenceResolver : 解析允许来源
    ContextAssembler ..> ContextPlan : 生成或校验
    ContextProfile "1" *-- "0..*" ContextSource : 来源声明
    ReferenceResolver ..> ContextSource : resolve 输入
    ContextPlan "1" *-- "1" AlwaysOnContext : alwaysOnContext
    AlwaysOnContext "1" *-- "0..*" ContextBlock : 有序 blocks
    ContextPlan "1" *-- "1" StartupMessage : startupMessage
    ContextPlan "1" *-- "1" ContextManifest : manifest
    HarnessRuntime --> ExecutionEnvironment : 受保护的 environment
    HarnessRuntime "1" --> "0..1" RunEnvironment : 受保护的本次作用域
    SubmissionChannel "1" --> "0..1" SubmissionReceipt : 有效回执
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

run 的内容和控制参数、查询属性、取消操作都属于 HarnessRuntime 的同一份公共契约。内部请求、能力表、事件记录和原生执行对象若有实现需要，可以私有保存，但不能重新成为 Agent 的成员、参数或返回类型。ContextAssembler 不认识 Runtime；它的材料选择和装配校验不会随产品内部对象结构而修改。

`AgentInvocation.contextPlan` 允许为空：有 plan 时只校验 id 与可执行性；plan 为空时必须由有效 profile 驱动 ContextAssembler 生成。`startupData` 是 runner 的结构化启动数据，不进入提示词正文，也不替代 ContextProfile 的来源声明。

RunLog 与 Config 是分区外的全局设施。CLI 在 AgentExecutor 外层拥有记录作用域，根据 AgentResult 解释本次执行与提交的完成情况，再发布观测元数据并请求结束及相应结果。RunLog 不导入 AgentResult，不校验事实或提交字段，不进入 Agent／Harness 的通信契约。checkpoint 内容是业务控制面的数据，RunLog 只按 key 继承、校验并持久化，不解释 controller 语义。

新增产品增加一个 HarnessRuntime 具体子类和普通 entry 构造函数即可。公共 run 流程不由产品重写，原生投递、启动与解析放在受保护的 `_executeNative` 实现中；内部无状态辅助步骤使用函数，不拆成平行抽象类。这里明确不采用抽象工厂。

### 2.2 抽象基类的公共流程与扩展点

| 类型／持有关系 | 接口或职责 |
| --- | --- |
| HarnessRuntime.run | 接收已装配的文本与本次控制值，统一执行并更新本对象状态；返回 void，不返回执行实体 |
| HarnessRuntime.cancel | 请求取消本次执行；具体子类通过公共取消机制配合 ProcessRunner／原生调用终止 |
| HarnessRuntime.supports(feature) | 返回 bool；能力描述留在对象内部，不返回能力对象 |
| HarnessRuntime 只读属性 | invocationId、status、succeeded、text、sessionID、error、stderr、returncode、artifacts；均为普通值或其副本，字段见 2.4 |
| HarnessRuntime._environment／_runEnvironment | 受保护的环境管理器与本次作用域引用；普通入口绑定，基类打开并关闭，具体子类借用；不作为公共查询属性 |
| HarnessRuntime._executeNative | 唯一受保护的抽象执行步骤；由具体子类完成原生交互，使用基类的本次作用域并更新受保护的执行状态 |
| AgentExecutor.assembler | ContextAssembler，装配或校验计划 |
| AgentExecutor 的 Runtime 构造入口 | 普通 callable，为本次调用返回新的 HarnessRuntime 具体子类对象；不是另一个抽象工厂类型 |
| AgentExecutor.run(invocation, onEvent) | AgentResult；完整生命周期见 4.3 |
| AgentResult | AgentExecutor 从 Runtime 只读属性取得普通值快照，关联自己的 SubmissionReceipt；不保存 Runtime、HarnessExecution 或 RunEnvironment |

公共 run 流程依次负责：验证本次输入与运行条件 → 打开 RunEnvironment → 调用 `_executeNative` → 整理状态和产物 → 在退出路径回收作用域。正常结束、失败、取消和原生异常都走同一个公共结束流程。具体子类不自行关闭基类作用域，也不能通过重写公共流程跳过隔离或回收。

**每次调用一个 Runtime 实例。** 一个实例只承载本次 invocationId、执行状态和资源引用，不共享给并发任务。结束后保留普通值查询，不保留可用的临时运行句柄；再次调用创建新实例。会话数据库可以跨调用保留，但运行对象不因此复用。AgentExecutor 可以复用构造入口，不复用已运行的对象。

能力不足时返回不支持或未完成，不假设所有 harness 有相同工具协议、系统消息 API、结构化输出或会话恢复。实际使用 SDK、CLI、扩展或宿主调用须按目标版本核验。

### 2.3 普通构造入口与实现选择

具体产品的 entry 是普通构造函数：解析自己的原生配置、声明所需 Execution 资源，返回一个全新的 HarnessRuntime 具体子类对象。不存在抽象工厂接口，也不返回配套产品或不透明配置让 Agent 继续装配。

启动装配位于 `openlibr/bootstrap.py`，通过 `harness/entry/` 中的注册信息选择普通构造入口。createExecutor 保存配置与覆盖项的副本，AgentExecutor 每次调用该入口创建新的 HarnessRuntime 具体子类对象，不接收工厂与不透明配置的组合。OpenCode 路径、环境和原生配置转换由 `entry/opencode.py` 完成。当前只注册已实现的 OpenCode，已移除 Claude Code／Pi 的空产品族；新增实现时增加子类与普通入口，不提前建立平行体系。

workflow 使用同一 bootstrap 中的 validateWorkflowResources，在打开 RunLog、加载知识库和创建临时输入目录前预检资源位置，再通过 createWorkflowExecutor 装配受保护的执行策略和 executor；这些函数接收 Config 与普通路径，不接收业务状态，也不调用模型或读写知识。预检同时拒绝素材与可写资源冲突，绑定目标的绝对路径、占位符和父目录跳转规则与 exec 一致。最终实际挂载仍由 exec 再次检查。CLI 只保管本轮临时工作目录和输入文件的作用域，不持有 Runtime 的 RunEnvironment。

装配入口按是否承担知识管理业务分开；二者都只是普通构造，不新增工厂或运行对象：

| 入口 | 适用 | 边界 |
| --- | --- | --- |
| `createExecutor(config, name=None, *, projectDirectory, overrides, registry, assembler, environmentPolicy)` | 通用 `chat`、联调和非知识管理的开发任务 | 绑定所选产品的普通构造入口和 `ContextAssembler`；调用方提供显式 `ContextPlan` 或 `ContextProfile`。不读取 `paths.library`、不创建或加载 `KnowledgeLibrary`、不构造 `WorkflowController`／`WorkflowRunner`，也没有业务读取或写入权限。`paths.library` 可以为 None 或不可读；显式 profile 只授予其中声明的普通文件，不等于知识库访问 |
| `createWorkflowExecutor(config, workDirectory, materialDirectories, taskDirectory, protectedRoot)` | 更新、整理和检索 workflow | 先经 `validateWorkflowResources` 预检，再注入知识库根、配置、state、日志、原生会话／配置等 protectedRoots，要求 sandbox 和只读 workspace，只投影运行包与本次素材；拒绝 host 模式及与受保护资源重叠的挂载 |

通用入口可以运行非知识管理任务，但不能把 OpenLibr 的业务状态、知识读取或派生权限硬编码进通用 runtime。需要这些限制的调用应使用 workflow 装配；反之，不能因为 OpenLibr 目前只有一种业务 Agent，就把通用执行器固定成知识管理员。这种职责独立仍复用单一 Config 持久化入口和现有安装包，不新增第二套配置 schema／文件、独立 profile 或单独安装组件；`core.experience` 的 `JsonValue` 只是结构类型别名，通用执行器引用它不代表知识库读取，也不宣称业务层物理依赖已完全消除。

产品配置消费的优先级为：本次显式调用覆盖；环境中 opencode 范围覆盖 common 范围；配置的特殊路径环境变量覆盖对应命名路径。`OPENCODE_CONFIG`、`OPENCODE_DB` 和 PWD 中的路径也相对 OpenLibr 配置目录解析，`OPENCODE_DB=:memory:` 保留原生内存库含义。显式项目目录高于配置的工作目录。请求中的 always-on 文本和消息属于本次调用，不写入全局 JSON。Agent 调用不设总运行时长或状态墙钟 deadline；已移除的 `timeout` 不作为产品配置键、注册选项或 chat 参数，旧 `harnesses.opencode.timeout` 键和 `chat --timeout`／`--harness-option timeout=...` 均按未知项具体拒绝，不保留别名或静默忽略。

CLI 入口：`python -m openlibr config` 初始化配置；`python -m openlibr chat --message "问题"` 通过通用执行器运行。产品选项统一用 `--harness-option NAME=JSON`，由描述符校验，例如 `--harness-option promptMode=replace`。通用 CLI 不再预设 OpenCode 的 prompt-mode、native-config、database 或 permission 专用参数；这些底层能力仍经 `--harness-option` 交给产品描述符，不表示配置项被删除。全局 `--config` 始终指 OpenLibr JSON；原生文件可在产品选项中以 `configFile` 指定。底层对话入口不代表知识维护活动图所定义的控制流已经实现。

OpenCode 产品选项按原生接线解释，不与 OpenLibr 业务概念混用：

| 选项 | 含义 | 不是 |
| --- | --- | --- |
| `model` | 原生 provider/model 覆盖 | 执行产品选择 |
| `executable` | OpenCode 程序定位，可指向另一安装路径 | 切换 harness／产品 |
| `agent` | replace 模式写入的原生 agent 提示词槽位 | OpenLibr 业务 Agent、状态或权限 |
| `promptMode` | always-on 文本的交付方式（append／replace） | 业务角色或阶段授权 |
| `permissions` | 传给 OpenCode 的原生工具权限 | workflow 阶段授权或派生可见性 |

这些底层选项继续由 descriptor、HTTP API 和通用 `chat --harness-option` 接受；普通管理表单只选择 harness 并编辑其 model、原生配置和高级程序定位，不编辑 `agent`、`promptMode`、`permissions`。保留底层能力不等于推荐在常规表单中暴露，也不表示 OpenLibr 删除这些配置。

createExecutor 绑定所选产品的普通构造入口和 ContextAssembler；每次 AgentExecutor.run 使用该入口取得本次 Runtime。Agent 只依赖构造函数返回的基类类型，不依赖 OpenCodeRuntime 或 OpenCodeConfig。资源范围在装配时声明，Runtime.run 再负责打开并关闭自己的本次作用域。

现有注册支持可以作为实现细节继续使用，但不进入主类图形成第四个核心分区。若保留注册表，其记录只保存普通 build callable 和选项元数据：

| 注册类型 | 字段 | 接口 |
| --- | --- | --- |
| HarnessRegistry | 私有 `_descriptors: dict<String, HarnessDescriptor>` | register(descriptor) → void；get(name) → HarnessDescriptor；descriptors() → tuple |
| HarnessDescriptor | name: String；build: Callable；`options: tuple<HarnessOption>`；description: String | validateOptions(overrides) → void；build(config, projectDirectory, overrides, environmentPolicy=None) → HarnessRuntime，普通构造函数 |
| HarnessOption | name、description、kind: String；nullable: bool；`choices: tuple<object>` | validate(value) → void |

注册拒绝重名、未知产品和不支持的选项。不把 OpenCode 的 replace／agent 槽位提升成共同抽象产品；新增 harness 是增加一个具体子类与普通 entry，不复制一套继承链。

### 2.4 唯一通信对象的操作与状态

以下都是 HarnessRuntime 这一对象上的操作或值属性，不另定义公共请求类、能力类和执行结果类。状态、文本、标识、退出码及产物定位沿用已有语义，不用 `dict`／`object` 包装一个隐式的执行实体重新传出。

| 操作／属性 | 契约 |
| --- | --- |
| run 的内容参数 | invocationId、alwaysOnText、message 为字符串；只有已装配文本，不接收 ContextPlan、ContextManifest 或来源声明 |
| run 的控制参数 | sessionID、environment、cancellation、requiredFeatures、onEvent；使用普通值和标准库类型，不接收 RunEnvironment 或内部执行记录。run 不接收总运行时长或状态墙钟 deadline |
| run 的返回 | void；调用结束后从本对象读取只读属性，不返回 HarnessExecution，也不返回自身作为另一层结果包装 |
| supports(feature) | 功能名字符串 → bool；已知功能包括 alwaysOn、sessionResume、nativeTools、cancellation、streaming、scopedEnvironment、loopback；loopback 由网络策略计算，sessionResume 同时受 persistSessions 限制。未知名称报错，原生产品配置不混入功能名；不再提供 timeout 能力 |
| cancel() | 请求取消；公共流程确保原生调用停止和作用域回收，取消不等于成功 |
| invocationId | 本次调用标识，字符串；与 AgentInvocation 和提交通道绑定 |
| status、succeeded | 调用前的执行描述为 created，执行期间为 running，结束后为 succeeded／failed／cancelled／unsupported；Agent 端没有 timed_out 状态。succeeded 是 status 为 succeeded 的只读布尔值。已运行实例不能再次 run，也不能并发 run |
| text、sessionID | 输出文本与可空原生会话标识；续会话标识与本次 Runtime 实例不是一回事 |
| error、stderr、returncode | 可空错误文本、标准错误文本、可空整数退出码；保留失败诊断，不转成自然语言成功判断 |
| artifacts | 命名产物路径的独立副本，只含 finish 允许导出的路径；不含仍可使用的运行资源句柄 |

run 依据内容、控制参数和必需功能名称统一校验支持情况，不要求 Agent 先取出能力表再重复解释。状态由基类维护，具体子类只更新受保护的本次执行值，不让调用方任意修改结果字段。

公共 run 不设 Agent 总运行时长或状态墙钟截止时间，也不保留 `timeout=None` 形式的兼容参数；实际原生会话按进程退出、显式取消或执行故障结束，不因总超时被截断。单次版本探测、HTTP 请求、环境探测和进程回收等确定性有界操作仍可使用下层操作超时：版本探测固定 10 秒，失败时把 Runtime 置为 failed 并保留具体错误，不向 Agent 暴露 timed_out。`ProcessRunner` 的可选 timeout 参数只为这些 bounded operations 提供时限，缺省 None 不设 deadline，实际 opencode run 不传 timeout。取消仍通过公共取消信号终止实际执行，回收由基类退出路径保证；不新增后台 job 框架，也不默认自动重试。

事件观察使用 `onEvent(kind: str, content: str) -> None`，不恢复公共 HarnessEvent／ToolCall 类型。kind 是 text、reasoning、tool、step_start、step_finish、error 或 native；文本／推理内容原样传递，error 传递错误文本。tool 的 content 明确为 JSON 文本，字段为 name、status、arguments、output、error；未知原生事件以 native 加 JSON 诊断文本保留。该文本不是调用结果或提交回执，不能据其宣称成功。观察回调异常会停止当前原生进程并使本次运行失败。

AgentResult 属于 agent，保存 invocationId、status、text、sessionID、error、stderr、returncode、artifacts 等所需普通值快照及可选 SubmissionReceipt；不保存 Runtime 引用、HarnessExecution 或运行句柄。submitted 表示存在本次有效回执；complete 要求运行成功，且 requireSubmission=true 时必须有本次回执。字段语义保留，但原 HarnessResult.execution 嵌套结构不再公开。

### 2.5 调用生命周期与提交协作模型

AgentInvocation 是调用输入，不能用全局配置代替；取消、会话、能力要求和本次环境属于它，但不含总运行时长或状态墙钟 deadline。`contextPlan` 与 `profile` 至少有一个：`contextPlan` 有值时其 id 必须等于 invocation.id；`contextPlan` 为 None 时 `profile` 必须是有效来源声明，由 ContextAssembler 生成 plan。profile 存在时 assembler 必须按它生成 plan，若同时传入 contextPlan，只能作为已解析候选复核，不能用它取代或静默忽略 profile。assemble 的显式 profile 参数与 invocation.profile 都存在且不相等时直接拒绝。profile 为 None 时只校验显式已解析 plan。`startupData` 是 runner 提供的结构化启动数据（材料 text／question、目录索引、定位、finishOnly 等），不是提示词正文，也不得与常驻 blocks 混同；其值必须是 JSON 对象映射。validateSubmission 是程序回调：校验通过返回 None，不通过抛异常；校验器读取副本，不能暗中改写被接收的 payload。

| 类型 | 字段 | 接口 |
| --- | --- | --- |
| AgentInvocation | id: String；`contextPlan: Optional<ContextPlan> = None`；`profile: Optional<ContextProfile> = None`；`startupData: Mapping<String, JsonValue> = {}`；`sessionID: Optional<String>`；`requiredCapabilities: frozenset<String>`；requireSubmission: bool；`validateSubmission: Optional<Callable>`；`cancellation: Optional<Event>`；`environment: dict<String, String>` | 作为 AgentExecutor.run 的输入；校验规则见上段；不接收 timeout |
| SubmissionChannel | invocationId: String；`validator: Optional<Callable>`；私有 `_receipt: Optional<SubmissionReceipt>`、`_token: String`、`_lock: Lock`；`receipt: Optional<SubmissionReceipt>`，查询返回副本 | accept(invocationId, payload) → SubmissionReceipt；environment() → dict；`__enter__()` → SubmissionChannel；`__exit__()` → void |
| ProcessRunner | 可复用的 CLI 子进程组件 | run(command, *, cwd, environment, input, timeout: Optional<float> = None, cancellation, onLine, runEnvironment) → ProcessExecution；在 RunEnvironment 中启动。timeout 只用于版本探测、HTTP 请求、环境探测、进程回收等 bounded operations，实际 harness 会话不传总超时 |
| ProcessExecution | status: String，进程本地的 exited／timed_out／cancelled／failed；`returncode: Optional<int>`；stdout、stderr: String；`error: Optional<String>` | 仅由 harness 内部使用；timed_out 只表示该有界命令自身超时，不是 Agent／Runtime 结束状态；结合退出码更新 Runtime 的普通状态值，不返回给 Agent |
| SubmissionReceipt | invocationId、receiptId: String；payload: JsonValue | toDict() → dict；仅在 agent 提交协议内使用 |

SubmissionChannel 的 HTTP server 和服务线程在进入／退出上下文时创建及关闭；它不是长期服务。receipt 查询返回副本，回执可随 AgentResult 在调用结束后保留。AgentExecutor 核对 Runtime.invocationId 和回执的 invocationId，读取普通值快照后直接构造 AgentResult，不额外经过 ResultAdapter。ProcessRunner 是 Execution 内的可复用 CLI 子进程组件，不要求其他 SDK／HTTP 实现也使用子进程。它的 timeout 不是 Agent 总运行时长，也不改变 checkpoint 停止恢复协议。

### 2.6 对外调用边界

调用入口是 `createExecutor(config, name, ...)` 和 `AgentExecutor.run(AgentInvocation, onEvent=...)`。调用方提供配置、ContextPlan 或 ContextProfile、可选 startupData、完成要求和可选校验器，接收 AgentResult；无需选择一组 Adapter、构造原生命令或解析原生事件。执行器绑定普通 Runtime 构造入口；每次调用创建新对象，运行资源由基类封装，Agent 不接收 ExecutionEnvironment 或 RunEnvironment。

这是 Python 库内的独立调用边界，不是单独发布的包或对外执行 RPC 服务。调用参数中的校验器、取消信号和事件回调是本地 Python 对象，不能直接当作 JSON RPC 参数传输。若要远程执行，需要另定义序列化请求、回调／取消映射和服务生命周期。4.4 的回环 HTTP 仅用于本次结果提交，不能远程调用 run。

本次代码迁移的对应关系如下，旧方案原图保留在文末归档：

| 旧结构 | 迁移后 | 理由 |
| --- | --- | --- |
| HarnessFactory 及各产品工厂 | 普通 entry，每次构造一个 HarnessRuntime 具体子类对象 | 不采用抽象工厂，也不保留多个配套抽象产品 |
| 接口型 HarnessRuntime | 有公共状态和公共 run 流程的唯一抽象基类 | OpenCodeRuntime 继承基类，受保护的原生步骤是扩展点 |
| HarnessContextAdapter／OpenCodeContextAdapter.prepare、私有 `_OpenCodeInput` | Agent 整理文本，传给基类 run；原生投递留在子类内部函数 | 不再通过私有输入类型强制两个产品配套 |
| HarnessRequest、HarnessCapabilities、HarnessExecution | Runtime 的内容／控制参数、supports 查询和只读状态 | 不再作为 Agent 构造、持有或接收的类型 |
| HarnessRequest.runEnvironment、AgentExecutor.environment | Runtime 基类持有环境并打开、关闭本次作用域 | 资源生命周期只有一个管理者，不把句柄暴露给 Agent |
| HarnessResultAdapter、StandardResultAdapter、各产品 ResultAdapter | Agent 读取 Runtime 普通值快照，核对身份并构造 AgentResult | 运行状态与提交完成判断分开，均不需要产品适配器 |
| HarnessResult.execution | AgentResult 所需的普通值字段 | 不再嵌套内部执行实体，提交语义保留 |
| HarnessEvent、ToolCall、EventKind | 实现内部诊断；事件观察使用普通值回调 onEvent(kind, content) | 不借回调把内部类型重新泄露给 Agent |
| ContextAssembler 的 capabilities 参数 | assemble(invocation, profile)，只处理材料与业务条件 | 装配器不认识 harness 类型，产品支持情况由基类 run 校验 |
| normalizeIteration、iterationNormalization | 原生材料接入的待定职责 | 来源归一化与目标执行是不同变化点，不强制每个执行端提供 |
| HarnessDescriptor.factory／configure／prepareConfig、createHarness | 一个返回 Runtime 的 build 构造函数；createExecutor 负责装配 | 不再跨层传递工厂与不透明配置 |
| ExecutionEnvironment.validateRuntime(capabilities) | 基类 run 检查功能与策略兼容性；Execution 只检查系统资源与后端条件 | 不向 Agent 暴露能力表，也不令 Execution 反向依赖 harness 类型 |
| ProcessExecution.status: ExecutionStatus | 进程本地终止状态，由 harness 内部更新 Runtime.status | 不以共享枚举建立 Execution 到 harness 的反向依赖 |
| Composition 分区、注册记录与普通装配函数 | 主模型移除额外分区，细节说明保留在 2.3 | 不把构造记录提升为第四个核心子系统 |

上述旧接口已从活动代码移除。三件套原图与被替换的接口型 Runtime 方案仍在归档中，原字段、操作和诊断语义可逐项核对。当前实现是单一抽象基类，不因未来可能支持更多 harness 就恢复抽象工厂。

### 2.7 执行环境策略与资源生命周期

Execution 是 `harness/exec/` 内的独立职责，提供 ExecutionEnvironment、RunEnvironment、ProcessRunner 及资源声明。每次普通构造入口绑定所需策略与原生资源，ExecutionEnvironment 检查系统资源和后端可用性。HarnessRuntime 基类的公共 run 打开独立 RunEnvironment，并在成功、失败、取消及原生异常时负责统一关闭；AgentExecutor 不管理该作用域。

| 环境类型 | 字段 | 接口 |
| --- | --- | --- |
| EnvironmentPolicy | mode、backendExecutable、workspaceAccess: String；tempRoot、artifactDirectory: Path；`inheritEnvironment: tuple<String>`；readOnlyPaths、writablePaths、runtimePaths: `tuple<Path>`；`bindings: tuple<PathBinding>`；`protectedRoots: tuple<Path>`；network、persistSessions、retainOnFailure: bool | fromConfig(config) → EnvironmentPolicy；protectedRoots 由装配方注入，不从配置读取 |
| EnvironmentRequirements | `workDirectory: Optional<Path>`；`executable: Optional<String>`；`readOnlyPaths: tuple<Path>`；statePaths、environment: Mapping | 运行时声明需要的工作区、原生资源和状态路径 |
| PathBinding | source: Path；`target: Optional<String>`；writable: bool | 资源投影声明 |
| ExecutionEnvironment | policy: EnvironmentPolicy；requirements: EnvironmentRequirements | 构建时检查系统资源和后端可用性；open(invocationId) → RunEnvironment |
| RunEnvironment | root、home、tmp、contextDirectory、workDirectory: Path | environment(overrides) → dict；statePath(name) → `Optional<Path>`；contextPath(filename) → Path；launch(command, cwd, environment) → tuple；finish(artifacts, *, success) → Mapping |

| 策略 | 行为 |
| --- | --- |
| mode | sandbox 使用 bubblewrap；host 仅用于显式降级测试，不冒充沙箱 |
| workspaceAccess | none／read-only／read-write；工作目录不等于访问边界 |
| readOnlyPaths | 以只读方式投影到相同绝对路径 |
| writablePaths | 以可写方式投影；不存在时创建 |
| bindings | 声明的外部资源投影；target 可用 HOME／WORKSPACE／RUN 占位，可写绑定必须由调用方明确声明 |
| runtimePaths | 运行所需的系统路径；默认不暴露宿主 HOME、/var 或任意祖先目录 |
| network | false 时 unshare 网络；公共 run 检查本次已声明的回环连通需求，不可满足时在启动前拒绝 |
| persistSessions | true 时命名 state 目录持久绑定；false 时只在本轮私有目录，不能续会话 |
| retainOnFailure | 只保留 context 和运行自有 work，不复制私有 HOME、挂载的认证或原生缓存 |

`EnvironmentPolicy.fromConfig` 从 `executionEnvironment` 读取配置，路径按 Config 目录解析；未知字段、冲突挂载、`/`、`/proc`、`/dev` 目标以及不可用后端均报错。`protectedRoots` 不是用户配置键；workflow 装配时注入知识库根、config 文件、state、日志、原生会话数据库和原生配置路径。RunEnvironment 在实际 `_bind` 时同时检查 source 和 target，任何与 protected root 重叠的用户投影、素材目录、workspace 或 task 元数据目录都被拒绝；checkpoint 含三份 JSONL 全文，不能通过这些挂载泄露早期派生。原生执行明确需要的 session／config 文件可由产品 requirements 在其精确声明路径上授权读取，但这不允许普通用户挂载整个配置、日志或会话目录，也不允许用父目录覆盖其他受保护资源。workflow 只接受 sandbox 模式，只投影运行包和本次素材，不挂载整个仓库。基类 run 在内部校验支持的功能与绑定策略，不支持则设置 unsupported 并在启动前结束；Execution 不依赖 harness 能力类型，也不自动退回宿主。原生 database、configFile、executable 等资源由具体产品的构造入口提供给 EnvironmentRequirements，不经 Agent 中转。

SQLite 持久会话需要创建 WAL／SHM 等旁文件，受保护 workflow 的原生 state 使用专用父目录：其中只允许同父目录下已声明的 state 文件及其 `-wal`、`-shm`、`-journal` 旁文件。未知文件、子目录或 symlink 会使启动失败，不能把包含 auth.json 或其他会话数据的共享目录整体挂进来。原生配置文件仍按文件挂载，不开放其父目录。

业务素材目录按 `add` 提交的引用投影为本次只读绑定：Agent 只能读取这些目录、工作目录和自己的 context／state，不挂载知识库目录；知识读取仍走回环 CLI。纯文本素材写成文件放入同一素材根目录。事实提交保存实际依据内容及素材来源定位，应用后内嵌 fact.jsonl，不复制成经验材料文件树；派生共有字段与自由撰写的 desc 保存在 deriv.jsonl，标签资源保存在 tag.jsonl。

运行期间的规则：

- `HOME`、TMPDIR、XDG 目录和 `PWD` 指向本次 `RunEnvironment`；宿主的其他环境变量只有 `inheritEnvironment` 列出的才进入。
- 私有 HOME 和临时目录由 Execution 的 `TemporaryDirectory` 管理；Runtime 基类确保作用域退出，调用方提供的持久目录不随本次运行删除。
- 持久会话数据库按 `persistSessions` 决定是否跨 run 保留；in-memory/临时状态不会作为 artifacts 导出。
- always-on 的 AGENTS.md 默认写在本次 context 目录；配置了 `opencodeAlwaysOn` 时映射为本次 state，仍由环境生命周期处理。
- `runEnvironment.finish` 只导出运行声明且位于可写绑定资源内的 artifacts，不能借返回值读取任意宿主文件；失败保留诊断也不包含 HOME。
- `ProcessRunner` 负责进程组终止、底层有界命令超时、取消和 stdout/stderr 收集；其 timeout 只用于版本探测、HTTP 请求、环境探测、进程回收等 bounded operations，实际 harness 会话不设总超时。正常进程退出的本地状态为 exited，再由原生实现结合 returncode 判断执行是否成功。sandbox 命令由 `RunEnvironment.launch` 统一包裹，具体子类不自行拼 bwrap。
- 基类 run 收集 finish 允许保留的产物路径并存入自己的只读结果值；具体子类不另设一条关闭路径。RunEnvironment 退出后，Runtime 不向 Agent 返回失效的临时目录或资源句柄。

实测：真实 bubblewrap 中读取工作区允许文件成功，读取范围外文件不存在，只读文件写入失败，可写输出目录写入成功；私有 HOME 在两次 run 中不同且结束后删除，持久会话 state 保留。真实 OpenCode 在该沙箱中完成一次回答、一次 read 工具访问和一次提交；范围外材料不可见。宿主若不支持 namespace，构建直接报 EnvironmentUnavailable，不静默执行。

## 3. 上下文如何装配

### 3.1 常驻部分与启动消息

一次职责调用生成 ContextPlan，逻辑上包含：

| 部分 | 内容 |
| --- | --- |
| AlwaysOnContext | 只固定 system 提示词与状态内稳定的辅助／工具文本；可含显式授权的项目背景。当前 action 的 method、boundary 和易变权限不放在这里，由 CLI task 交付；startup 中的 action／item／权限只是启动快照，以最新 task 为准 |
| StartupMessage | 首条用户消息：当前 activity／action、工作项与范围定位、完成条件、查询与提交入口；finish-only 只说明完成与结束。profile 的 startup 来源指向 `prompts/startup.md` 或 `prompts/finish.md` 模板，由 `prompts` 组合入口用 runner 提供的 `startupData` 渲染 |
| ContextManifest | 逐来源记录 `sourceStates`／`loadDecisions`、引用和 sha256 修订；不是匿名合并文本或空清单 |

目标阅读顺序是 AlwaysOnContext 的状态内稳定辅助文本 → StartupMessage 中的任务与材料；当前 action 的 method 与 boundary 随 `WorkflowTask.instruction` 经 `task --get` 单独呈现，不重复放进常驻区。AlwaysOnContext 只固定 system／tools；StartupMessage 可以保留启动时的 activity，但 current action、item 和权限只是启动时快照，不是永久权限，后续以最新 task 返回为准。内容分区区分指令与材料；经验正文、引用和背景文件不因装进常驻区就能解除程序约束。`AgentInvocation.contextPlan` 可为 None；此时 profile 必须有效并由 assembler 生成 plan。`ContextProfile` 出现时不能被静默忽略；通用 chat 可以校验由内置 `prompts` 组合出的显式已解析 plan，装配器仍须核对 manifest。当前工作区已让 method／boundary 只随 task 呈现，runner 不再自建 blocks。

“始终有效”是调用期间的执行契约，不等于每个 harness 都有 always-on 参数，也不是把全部实验材料重复复制进每轮消息。原生载体不同，由接入实现保持分区、顺序、来源与启动语义。

### 3.2 阶段性材料范围

| 当前活动／条件 | 模型可见材料 |
| --- | --- |
| 事实暂定标签、问题范围发现与标签重组 | 项目与职责方法、标签、事实记录及其关联、必要原始材料；不含派生正文、标题、cue、摘要、转述和相关会话历史 |
| 重组完成后的派生维护 | 首次允许加载相关旧派生，附事实与重组结果；先内容后标签 |
| 事实后置维护 | 事实、新标签与必要后置认识；先标签后描述 |
| 检索 | 可读两类，区分观察与解释，必要时追到事实 |

程序初始化持有全部数据不等于模型可读全部库。阶段范围由程序选择，不给 Tag 添加开关，不让模型自愿决定是否使用“仅事实”参数。

事实、可编辑描述、标签及关联由 Agent 通过 CLI 按需查询，不要求 ContextAssembler 为每次调用预先装入一份裁剪后的知识材料包。业务活动对派生经验的读取权限由程序控制，CLI 查询、索引及按 id 读取均执行该权限；不额外遮盖事实描述、旧关联或关联理由。

过滤必须同时覆盖初始材料、工具查询、按 id 读取、全文／向量召回、索引和恢复。若文件工具或 shell 可直接读派生 JSONL，仅过滤 CLI 列表还不够；具体文件与工具范围在 harness 接入中落实，不能用提示词提醒假装实现。

事实的共有 conclusion 也不是固定观察，不单列扩展思考；desc 是派生子类自由撰写的正文，不是事实描述文件。旧派生不能以项目背景、上轮摘要或事实的外部转述之名进入早期任务。模型拥有世界知识不等于允许库内旧模型支配划分。

### 3.3 文件装载与上下文上限

| 装载方式 | 进入上下文的内容 | 用途 |
| --- | --- | --- |
| 完整内联 | 定位、所用修订提示及完整内容 | 必须持续掌握的系统提示词、方法和必要短材料 |
| 明确摘录 | 来源、实际范围及摘录 | 任务允许局部读取且只需要该部分 |
| 仅引用／索引 | 定位、用途及可读范围 | 候选资料、大目录和后续按需访问 |

路径不等于已读正文；需要正文就实际展开。只给引用还要有可用的读取手段。收到目录也不等于已读全部文件，应先索引再按需读取。

来源先经过阶段选择再解析；被禁止的派生不能改成摘要或索引内容混入。原生自动加载的项目指令也需纳入接入核验，避免未记录的指令改变调用。

经验化要求的全部迭代上下文不能静默改成摘要。超出上下文上限时应明确拆分方案，或报告无法满足并停止；当前未确定分批经验化协议。常驻来源冲突、重复或无法解析需指出具体位置。

上下文上限覆盖宿主附加内容、常驻区、启动消息、工具往返及输出预留。依赖运行时上限和估算误差，不预设 tokenizer。必需指令和必需正文不静默丢弃；来源按声明的 `loadMode` 装载，不因上下文上限把必需正文自动降为摘要。可选来源只在文件不存在时记录 unresolved／skip；存在但解析失败仍拒绝。仍不能满足时直接报错停止并记录失败，不静默裁剪输入、不等待补充资源，具体规则见 DESIGN 6.1。

### 3.4 启动提示词与任务说明

目标模型把提示词分成两条投放通道，正文和组合入口都只在 `openlibr/prompts/`：

```text
AlwaysOnContext（system + 状态内稳定辅助）：
  prompts/system.md
  prompts/auxiliary/<file>.md（CLI／工具使用、材料读取规则等）
  可选：显式授权的项目背景来源

StartupMessage：
  ContextProfile.alwaysOnSources 的 purpose="startup" 来源指向 prompts/startup.md
  finish-only 指向 prompts/finish.md；由 resolver 取模板
  prompts 组合入口用 AgentInvocation.startupData 渲染，不是提示词正文
  startupData 含材料 text／question、目录索引、定位、finishOnly 等

WorkflowTask.instruction（由 CLI task 呈现）：
  prompts/tasks/<action>.md（任务说明）
  prompts/methods/<file>.md（当前 action 方法）
  prompts/boundaries/<action>.md（当前 action 操作边界）
  （均带来源引用与 sha256 修订）

WorkflowTask.details／backend 结构化数据：
  activity／action／item、scope、当前派生读取与修改权限；不是提示词正文
```

所有英文正文都是 `prompts/` 下的资源文件；`prompts` 的 Python 只做文件读取、来源映射和组合，不得用字符串常量硬编码任务说明、boundary 或方法正文。9 个 action 共用 8 个方法文件，任务与边界也可复用 `retag` 映射：`retag.md` 同时服务 `tag_derived` 与 `tag_facts`，由任务和 boundary 的 `Current action` 限定当前阶段。不新增任务类、权限类或另一套提示词对象。调用方原文、问题、证据和标签名保留原语言，可含中文。提交格式、details、JSON 示例和校验仍由 controller／CLI 提供，提示词不复制 schema 或字段约束。

### 3.5 装配职责与实现边界

目标是有限、可实施的来源模型；不新增经验类型，也不把占位接口当成已完成能力。以下类型均为既有类型，只明确字段类型和所有权。

| 上下文类型 | 字段或组成（具体类型） | 装配职责／接口 |
| --- | --- | --- |
| ContextAssembler | 不持有第二份知识库，不依赖 harness 类型；消费 AgentInvocation 的 id、contextPlan、profile、startupData | `assemble(invocation, profile) -> ContextPlan`。显式 `profile` 参数与 `invocation.profile` 都存在时先按来源声明逐项比较，不相等即拒绝，不能择一静默忽略。最终 profile 存在时必须是唯一来源声明并逐项解析生成 blocks／manifest；`alwaysOnSources` 中 `purpose="startup"` 的来源由 resolver 取得 `prompts/startup.md` 或 `finish.md` 模板，再调用 `prompts` 组合入口用 `startupData` 渲染 StartupMessage。`contextPlan` 同时存在时只能作为已解析候选复核，不能取代 profile。profile 为 None 时只接受显式已解析 plan，核对 id、`prompts/` 来源与 manifest，不能静默忽略传入的 profile |
| ReferenceResolver | 不自行扩大可见范围，不扫描目录 | `resolve(source: ContextSource) -> ContextBlock`。只解析来源中显式授权的 UTF-8 普通文件；按 `loadMode` 读取全文或明确摘录，`reference` 模式只产出定位与范围、不产出正文；不隐式生成摘要或裁剪。可选来源仅在“文件不存在”时可记为 unresolved／skip；symlink、非普通文件、非 UTF-8、越权路径、未声明的摘录和 revisionHint 不符一律拒绝，不静默跳过 |
| ContextProfile | role: str；systemPromptReference: `Optional[ContextSource]`；projectBackgroundReferences、alwaysOnSources: `tuple[ContextSource, ...]` | 显式职责与状态来源声明；不再保留尚无消费者的 methodReferences／boundaryReferences 占位。runner 只按 controller 授权选择这些来源，不能借此创建 blocks／manifest；`alwaysOnSources` 中 `purpose="startup"` 的条目的 reference 指向 `prompts/startup.md` 或 `prompts/finish.md` 模板，其余进入常驻区。profile 不得被跳过 |
| ContextSource | reference: str；purpose: str；loadMode: `Literal["full","reference"]` 或 `tuple[Literal["excerpt"], int, int]`；required: bool；revisionHint: `Optional[str]` | reference 是显式授权文件定位；startup 来源指向 prompts 模板；摘录范围由 loadMode 的闭区间显式给出，不靠默认截断或摘要；revisionHint 是期望的 sha256，实际修订仍按读取内容计算。只声明用途，不授予读取权限 |
| ContextPlan | id: str（必须等于 AgentInvocation.id）；assemblyStatus: `Literal["ready","failed"]`；alwaysOnContext、startupMessage、manifest | 常驻部分、启动消息和装配记录各一份。不包含 budgetAssessment 占位，也不实现预算估算或门禁；资源不足仍按 DESIGN 6.1 直接失败 |
| AlwaysOnContext | blocks: `tuple[ContextBlock, ...]` | 只固定 system 与状态内稳定的 auxiliary／工具文本；不重复当前 action 的 method／boundary，不冻结易变权限。startup 中 activity 可保留，current action／item／权限不是永久权限，以最新 task 为准。不需要常驻内容的调用可为空 |
| ContextBlock | sourceReference: str；resolvedRevision: str（sha256）；contentKind: `Literal["text"]`；loadedRange: `Literal["full","none"]` 或 `tuple[int, int]`；content: str | 来源、实际修订和装载范围伴随内容保留；`reference` 模式 content 为空、loadedRange 为 none；摘录记录闭区间 |
| StartupMessage | role="user"；content: str | 本次任务消息：resolver 取得 `prompts/startup.md` 或 `finish.md` 模板后，由 `prompts` 组合入口用 `startupData` 渲染；finishOnly 选择 finish 模板。续会话时是继续任务，不冒称会话的第一条消息 |
| ContextManifest | sourceStates: `tuple[Mapping[str, str], ...]`；loadDecisions: `tuple[Mapping[str, str], ...]`；unresolvedReferences: `tuple[str, ...]` | 逐来源记录实际的 loaded／excerpt／reference／unresolved／skip 状态；只有可选来源不存在才进入 unresolved／skip，解析错误按失败处理；不是匿名合并文本或空清单 |

`ContextSource` 的 `required` 为真时，缺失、不可解码或必须正文无法完整装入都直接报错，不能降为摘要或部分摘录。`required=false` 只在文件确实不存在时允许记 unresolved／skip；文件存在但为 symlink、非普通文件、非 UTF-8、越权路径、摘录越界或 revisionHint 不符时仍按失败拒绝，不能静默跳过。来源解析只针对显式声明，不能隐式遍历知识库、材料目录或项目目录；知识正文仍通过 CLI 按需查询，不进入常驻装配。`AgentInvocation.contextPlan` 可为 None；此时必须提供有效 profile，由 assembler 生成 plan。`startupData` 只承载结构化启动数据，模板与正文仍来自 `prompts`。当前工作区已按上表落实 `ContextProfile`、`ContextAssembler` 与局部 `ReferenceResolver`，runner 不再创建 blocks／manifest；显式 profile 与 invocation.profile 冲突、必需来源未解析及 manifest 类型不一致均在启动前拒绝。

AgentExecutor 从已生成的计划整理出常驻文本和任务消息，作为 HarnessRuntime.run 的值参数传入；Runtime 不接收 ContextPlan 或 manifest，不自行扫描并拼接材料。基类管理执行流程，子类选择原生载体，OpenCode 的已验证方式见 6.1。阶段选择来自业务编排，不新增 Tag 或 Exp 可见性属性。

### 3.6 逐调用的任务与 CLI 契约

每个业务状态由一个 Agent 调用承担，启动时只组合当前 action 的方法、boundary、任务与 CLI 入口；同一状态内换阶段或换经验不启动新调用。Agent 通过 CLI 自行查询事实、描述、标签、关联及理由，控制流不另设知识字段遮盖，也不预先拼完整材料包。

| Agent 状态 | 当前 action 方法（9 actions → 8 files） | 同一调用内的任务与 CLI 推进 | 派生经验读取权限 |
| --- | --- | --- | --- |
| 初始化经验 | `prepare_input` → `ingest.md`；`tag_fact` → `tag.md` | 先整理输入并创建事实，再贴暂定标签；已有事实跳过创建 | 禁止 |
| 经验质疑 | `judge_current` → `question.md` | 提交当前判断，CLI 消费后返回下一待判断经验；原 Agent 继续直到 CLI 返回工作完成 | 禁止 |
| 先验知识重组 | `reorganize_tags` → `reorganize.md`；`edit_derived` → `maintain_derived.md` | 先提交标签重组或 `noChange`；应用后才开放派生并交付维护方法 | 重组阶段禁止；重组应用后由程序开放 |
| 经验再标签化 | `tag_derived`／`tag_facts` → 同一 `retag.md` | 先处理派生关联，再处理事实新关联；boundary 的当前 action 限定阶段 | 允许 |
| 事实描述维护 | `edit_description` → `maintain_factual.md` | 更新已贴新标签事实的共有可编辑字段，固定事实及依据不变 | 允许 |
| 检索 | `compose_answer` → `retrieve.md` | 问题、真实条件、已尝试方法及参考目录；只提交一次最终回答 | 允许 |

方法映射由 `_METHOD_BY_ACTION` 固定到现有 8 个文件，`prompts` 模块只处理 controller 已授权的 action，不自行判定阶段或授予读取权限。同一 Agent 换阶段时，提交响应返回新 WorkflowTask，其 `instruction` 由 `prompts` 组合任务说明、该 action 的完整 method 与 boundary；AlwaysOnContext 只保留 system 与状态内稳定的 auxiliary／工具文本，不再重复 method／boundary。当前 activity／action、scope 和派生读取等权限值随 `WorkflowTask.details` 或 backend 的结构化任务数据返回，CLI 统一呈现；`details` 仍是现有 `tuple[str, ...]`，CLI 以“范围”键列出，目标权限行继续放入同一元组，不另造详情协议。辅助文本不冻结这些值，因此同一状态内换 action 不会因旧权限文本阻碍后段。`nextTask` 与随后 `task --get` 显示同一快照，旧回执作为不可变 checkpoint 保留原文。controller 通过 `expectedDerivedVisible` 与 `validateStagePermissions` 唯一决定合法的 activity／action 组合和派生可见性；缺失必需来源、阶段非法或权限不一致在消费和启动前失败关闭，不裁剪、不回退。finish-only 调用只保留 system、完成说明和状态内稳定 auxiliary，不重发方法、任务或材料。以上复用现有 WorkflowTask／ContextPlan／ContextManifest，不新增 schema 或类。经验化的完整迭代上下文仍按 3.3 提供，不静默改成摘要；当前工作区已把任务说明归入 `prompts/tasks`，method／boundary 只进入 task instruction。

新事实和新派生的 id 可省略；省略时由绑定 graph 的经验工厂按已校验 title 生成 `exp-XXXXXXXX`，显式 id 原样使用且不要求哈希格式。Agent 不计算或维护资源 id；controller 只把可选 id 与内容交给现有工厂并读取返回的 `experience.id`，分配算法和名称／标题交叉唯一性集中在 graph，不复制到 CLI、storage 或各个 handler。

质疑状态的 invocationId、原生 sessionID 与 Runtime 在整个循环中保持不变。当前经验、对象计时、已查和待查数随 CLI 响应更新。实际入队、去重和出队由业务状态处理完成，不能等 AgentExecutor.run 返回后才第一次消费判断，否则无法在当前 CLI 响应中返回下一项。runner 为每个业务状态建立独立 WorkflowChannel，并设置 AgentInvocation.requireSubmission=false；这只关闭通用 submit 回执要求，不表示业务不需要提交。跨状态成功由 Runtime status 为 succeeded、controller.stateComplete 与 controller.stateEndConfirmed 共同判定；只完成状态工作但 Agent 异常结束时，不跨状态。

#### 派生权限与知识查询

派生权限由控制流确定，不能由模型或其查询参数自行解除。禁读时，CLI 列表、查询、按 id 读取和索引都不能返回派生的正文、标题、cue、摘要或转述；原生文件工具、shell、上下文及会话恢复也不能绕过该限制。禁读派生活动不能续用已读过派生的会话，具体恢复规则见第 5 节。事实与标签通过 CLI 正常查询，可编辑认识与固定观察在返回数据中保留各自性质。

权限粒度可以细于 Agent 状态：先验知识重组的同一会话在标签重组阶段禁读派生；只有该阶段提交已被消费、组织变更已应用或确认无需改组后，CLI 才开放派生读取并返回维护任务。不能在会话启动时因后面需要维护派生，就提前开放权限。

CLI 在每次请求时检查后端当前阶段的权限。同一会话内的授权变化不依赖重建 Runtime 或扩大文件挂载；知识库继续通过受控 CLI 读取，原生文件工具不能绕开阶段门禁。阶段按既定顺序前进，开放派生后不接受回到标签重组的提交，也不重启本轮质疑。

#### 提交与推进

提交 CLI 按当前任务提供格式说明并完成确定性校验；提示词说明任务目标和提交入口，不复制字段清单或 schema。格式错误即时返回当前 Agent，允许在当前会话修正。知识活动的格式由控制面在 WorkflowChannel 的请求路径内即时校验，不经过通用 SubmissionChannel。

状态内提交经 CLI 校验后即交业务状态处理消费，响应包含当前处理结果及下一对象、下一阶段或工作完成说明。质疑提交的处理同时负责记已查、求新增标记、去重入队和选择下一经验。失败或格式错误不能弹出下一项；重复提交同一工作项按 taskId 缓存重放，不重复消费或连续弹出多项，绑定规则见 DESIGN 3.7。

跨业务状态则要求本状态的工作完成记录与 Agent 正常结束，不能把任意一份中间回执当作整个状态完成。会话后续失败保留已消费的判断与已应用修改，当前未完成项保留，不自动回滚或重放，也不进入下一状态。会话结束后只核对执行结果和 CLI 已维护的完成记录，不追加 LLM 自检。

## 4. CLI 工具与结果提交

### 4.1 操作范围

CLI 提供 DATA 已定义的知识操作及任务结果提交。下表只规定命令职责；共同输出规则见本节，查询链规则见 4.7。`task` 的语义与回执见 DESIGN 3.7，`ask` 的结果字段见 DESIGN 5.4。

| 子命令 | 面向 | 职责 |
| --- | --- | --- |
| `add "..." [--dir PATH ...]` | 调用方 | 提交文字素材并附引用目录，启动更新控制流 |
| `add --merge EXP-ID...` | 调用方 | 按指定经验整理已有知识 |
| `ask "..."` | 调用方 | 按问题查找并返回摘要和引用 |
| `config` | 初始化 | 初始化配置并显示其位置 |
| `task --get` | Agent | 获取当前任务、对象和提交格式 |
| `task --set JSON` | Agent | 提交当前答案，取得下一任务或完成说明 |
| `seek --tag [TAG]` | Agent | 无参数列出标签 `[{id, name}]`；有参数按名称查询指定标签及其关联经验 |
| `seek --exp ID` | Agent | 查询指定经验 |
| `hist [N]` | Agent | 从当前版本上下文回溯至多 `N` 个相关提交，默认 `1` |
| `trace HASH` | Agent | 选择指定提交的知识视图，供后续查询使用 |
| `chat` | 联调 | 通用 harness 调用 |
| `submit` | 联调 | 提交通用调用结果；workflow 使用 `task --set` |

调用方只使用 `add` 和 `ask`；`add --merge` 是 `add` 的整理模式，不是第三个入口。`add` 的主体是文字，目录用 `--dir` 引用挂在后面，可重复；程序把目录只读挂进本次沙箱，Agent 只能看这些目录和工作目录，知识库仍只通过 CLI 读取。素材目录、其祖先或目录内出现 symlink，或出现设备、套接字等非普通文件时直接报错，不跟随链接、不静默跳过；材料清单和请求 key 因而只覆盖实际可读的普通文件内容。整理已有知识用 `add --merge EXP-ID...`，不再接收素材，两者不混用。精确 CRUD 仍按 DATA 契约由库接口执行，本次不开放 CLI 入口。`config` 只用于初始化；`chat`、`submit` 只用于联调；`task`、`seek`、`hist`、`trace` 只由 Agent 使用。

`seek`、`hist`、`trace` 是只读查询，按请求时的当前 `activity`／`action` 过滤，不恢复历史版本中的 workflow 权限。它们共享 4.7 的实例传递、版本上下文和末端渲染规则。

不提供 `help` 子命令，也不在顶层主动列出命令清单；帮助随命令，例如 `openlibr add --help`。`harnesses` 命令已移除，执行后端及产品选项由配置和产品文档说明，当前代码不再提供该命令。

命令行打印只由一个统一终端出口负责。handler 返回现有的 WorkflowTask、SubmissionResult、WorkflowResult、AgentResult、SubmissionReceipt、Config 等实例，不自行 print、safe_dump 或拼排版；查询链的 `@` 把实例传给下游，没有下游时由终端出口统一 safe_dump 到 stdout。单命令也按长度 1 的执行链处理。中途任一段失败写 stderr 并以非零退出，信息带命令段索引、命令和具体问题，stdout 不保留部分成功结果。channel 只把实际对象编码为 HTTP JSON，runner／controller 不导入 YAML、不拼终端文本；服务端查询链在段间保持同一批实例。

命令行业务结果统一由终端出口转换为 YAML，帮助文本也作为字符串交给该出口。出口先在内存中完成序列化，再一次性写入 stdout；序列化失败不会留下半截结果。JSON 只用于明确标注的提交格式说明；`task --get` 的示例声明为 JSON 字符串，不把示例对象当作命令输出。提交答案仍是 JSON；本机 HTTP 请求／响应、JSONL、日志和 `config.json` 内部仍是 JSON。调用方结果以明确状态和退出码区分成功与失败，不要求模型解析装饰性终端文本。读取返回可用数据和定位，修改报告实际结果；格式错误可定位配置项。外部精确操作不额外经过语义判断；阶段内模型则受其材料与修改范围限制。复用现有类型，不为薄调用新建根目录模块、`Command` 类框架或临时业务属性。

`ask` 的业务返回使用 YAML（不是 JSON）：abstract 为摘要，reference 为引用数组，每项包含经验的 id、title、cue；检索 Agent 的 compose_answer 提交使用相同字段结构的 JSON。适用条件、缺口与未覆盖范围在摘要中说明，不单设返回字段。`task --set` 接受该 JSON 后仍以文本告知提交有效和当前任务完成，YAML 结果由外层 ask 返回给调用方，二者不混淆。完整示例见 DESIGN 5.4。

事实暂定标签活动允许保存入口事实的暂定关联；问题范围发现循环中的质疑只提交问题标记，不修改关联或重组。范围检查完成后才能进入标签重组和后置维护，具体转换以 DESIGN 活动图为准。结果提交成功不等于已经批准全部 graph 写入，不能把初步贴标签扩大为提前完成整轮改组。

### 4.2 两类失败不能混用

| 情况 | 谁处理 | 结果 |
| --- | --- | --- |
| 提交内容格式错误 | 提交 CLI | 当场拒绝并报错给当前 Agent，可在会话内修正；未接收这份结果 |
| 会话失败，或正常结束却未成功提交 | 程序完成检查 | 本次调用未完成，不推进下一阶段 |
| 状态内当前项／当前阶段成功提交 | CLI 与业务状态处理 | 即时消费并返回后续工作；不等 Agent 会话退出，不等同于整个状态完成 |
| 状态工作完成且会话正常结束 | 调用与业务编排 | 核对完成记录后进入下一业务状态；不追加格式或 LLM 自检 |

本次成功必须关联本次调用和当前工作项，历史输出文件或模型最后说“完成了”都不能代替。运行状态与提交状态分别保留；已提交后会话异常时，AgentResult.complete=false，不跨业务状态推进，但此前已消费的项和已应用修改不被抹掉。同一 taskId 的进程内去重已实现；同一请求的重试通过 checkpoint 恢复，不重做已消费判断。不将运行异常统称为格式错。

结构校验复用数据与操作格式，不在每一层维护一套互相矛盾规则。路径、行范围存在也不等于事实已证实；reason 的一句话要求不引出额外语义审查模型。

### 4.3 调用时序

这是本文唯一的调用时序。R 始终是同一个具体 Runtime 对象：公共 run 来自抽象基类，`_executeNative` 动态分派到具体子类，不是两件需要配套创建的产品。V 表示独立 Execution 中的环境与本次作用域，只有 R 打开和关闭它。查询分支展开 `seek`／`hist`／`trace` 的 `@` 对象传递、请求时的阶段权限，以及 `hist`／`trace` 对 Git 历史数据的只读读取；历史查询不改变当前 graph、workflow checkpoint 或提交格式。目标时序中，runner 只把已授权来源和 `AgentInvocation.startupData` 交给 ContextAssembler；装配器经 ReferenceResolver 生成 ContextPlan 与 manifest，并用 startup／finish 模板渲染启动消息。当前工作区已按此实现：runner 传 ContextProfile 与 startupData，装配器在装配过程内使用局部 ReferenceResolver；查询链本身不经过手工渲染。

```mermaid
sequenceDiagram
    participant U as 调用方程序
    participant E as AgentExecutor
    participant C as ContextAssembler
    participant R as HarnessRuntime 本次对象
    participant V as Execution 运行设施
    participant S as CLI 工具与提交
    participant T as SubmissionChannel（chat）
    participant W as WorkflowChannel／控制面
    participant G as KnowledgeLibrary／graph
    Note over U: 顶层业务入口拥有 RunLog，覆盖以下完整调用；不向 Runtime 传递记录对象
    U->>E: run(AgentInvocation, onEvent)
    E->>C: assemble(invocation, profile)
    opt 显式 ContextProfile 来源
        C->>C: 经 ReferenceResolver 解析授权 UTF-8 普通文件；全文／明确摘录／仅引用
        C->>C: resolver 取 startup／finish 模板；prompts 组合入口用 startupData 渲染 StartupMessage
    end
    C-->>E: ContextPlan 与装配记录
    alt 材料缺失或装配不可执行
        E-->>U: 装配错误与具体缺口，不启动会话
    else 计划可执行
        E->>E: 通过普通 entry 创建全新的 Runtime，整理文本与控制值
        opt requireSubmission=true（chat 或通用提交）
            E->>T: 创建并进入通道(id, validator)
            T-->>E: 提交 URL、凭据与 invocationId
        end
        Note over U,W: workflow 在调用前已建立 WorkflowChannel；requireSubmission=false 只关闭通用回执要求，不代表业务不需要提交
        E->>R: run(id, 常驻文本, 任务消息, 本次控制值)
        R->>R: 公共流程校验参数、功能和运行条件
        alt 功能或绑定策略不支持
            R->>R: status=unsupported，记录原因，不打开会话
        else 可以运行
            R->>V: open(invocationId)
            V-->>R: 本次 RunEnvironment
            R->>R: 调用受保护的 _executeNative，具体子类执行
            R->>V: 使用 ProcessRunner 或原生入口启动会话
            loop 原生 Agent 会话期间
                alt 只读查询（hist／trace／@ 管道）
                    R->>S: 一次查询，各段以独立 @ token 分隔
                    S->>S: 按独立 @ 分段，先校验全部段语法与类型衔接
                    S->>W: 一次请求传递整条只读查询链及本次凭据
                    W->>W: 再校验段类型、参数及当前阶段权限
                    loop 服务端从最左段执行到最末段
                        alt trace HASH
                            W->>G: 解析无 # 的提交哈希，读取该版本 tag／fact／deriv 三个 JSONL
                            G-->>W: 历史 KnowledgeGraph 与完整提交来源
                        else hist [N]
                            W->>G: 从所选版本沿第一父主线回溯；按对象与当前可见范围收集至多 N 个相关提交
                            G-->>W: 历史记录，不包含未提交工作区
                        else seek --tag／--exp
                            W->>G: 在当前或所选历史 graph 查询
                            G-->>W: Tag／Experience 实例或不存在错误
                        end
                        W->>W: 当前阶段过滤历史与对象；禁止内容不回显
                        opt 还有下一段
                            W->>W: 传实例并保留版本上下文，不打印、不序列化中间对象
                        end
                    end
                    W-->>S: 只返回末端结果及来源，或带段索引的具体错误
                    S->>S: 唯一终端出口把末端结果渲染为 YAML
                    S-->>R: 成功时 stdout 只有完整末端结果；失败时 stderr 定位并返回非零，无部分输出
                else 读取或操作普通工具
                    R->>S: 当前 Agent 的工具请求
                    S-->>R: 阶段允许的数据、实际结果或错误
                else 要求提交时提交本次成果
                    alt workflow task 路由，已实现
                        S->>W: task --get／--set，携带本次凭据与绑定 taskId
                        W->>U: 校验、消费当前答案并选择下一任务
                        U->>U: 先写前后知识快照 journal，安装 JSONL 并保存 checkpoint
                        U-->>W: 本项结果、下一任务或状态完成
                        W-->>S: 文本回执
                        S-->>R: 原 Agent 按 CLI 响应继续
                    else 通用提交（chat），已实现
                        S->>T: POST invocationId、payload 与凭据
                        T->>T: 检查身份、JSON 与 validator
                        alt 格式、身份或凭据不符
                            T-->>S: 拒绝及具体错误
                            S-->>R: 非零退出，当前会话可修正
                        else 本次提交有效
                            T->>T: 保存绑定本次调用的 SubmissionReceipt
                            T-->>S: 200 与回执
                            S-->>R: 当前提交已接收
                        end
                    end
                else 标准事件
                    R-->>U: onEvent(公共普通值)，不暴露内部事件对象
                end
            end
            R->>R: 公共流程记录正常结束、失败或取消
            R->>V: finish(artifacts, success)
            V-->>R: 允许保留的产物路径
            R->>V: 退出本次作用域
            V-->>R: 回收临时 HOME、TMP 和临时资源
            R->>R: 清除运行句柄，保留普通值执行结果
        end
        R-->>E: run 返回 void
        E->>R: 查询 invocationId、status、text 等只读属性
        R-->>E: 普通值及副本
        opt 通道已创建
            E->>T: 取得本次有效回执或 None
            T-->>E: 回执副本
        end
        E->>E: 核对调用身份，构造 AgentResult(值快照, receipt)
        opt 通道已创建
            E->>T: 退出并关闭本次通道
        end
        E-->>U: 独立的执行状态与提交状态
        U->>U: 按 AgentResult 发布安全元数据，映射整次运行结果
        opt workflow 业务状态
            U->>U: Runtime succeeded 且 stateComplete 时确认 stateEndConfirmed；二者都成立才跨状态
            opt 已 stateComplete 但上次未确认
                U->>U: 只重开该状态收尾路径，不重做已消费任务
            end
        end
    end
```

Runtime 公共流程的异常退出也必须回收已打开的运行作用域；AgentExecutor 的异常退出必须关闭自己的提交通道。二者各自管理唯一所有权，不互相关闭资源。chat 的通用 SubmissionChannel 保存本次有效回执；workflow 的 WorkflowChannel 在请求路径内消费 task 并返回下一任务，不保存通用回执。二者都不在结束后重跑格式检查或追加 LLM 自检。本机临时通道只服务本次调用，跨进程恢复由 state.json 的 checkpoint 提供。查询分支中的 `seek`／`hist`／`trace` 只读当前或指定的 Git 历史，不写 graph、checkpoint 或提交记录；`trace` 版本上下文只随本次查询执行传递，不改变当前运行状态。

workflow 任务消费已在 CLI 请求可响应的服务路径内执行，不等待正在阻塞的 AgentExecutor.run 返回。同一 taskId 的进程内缓存与去重已实现，同一请求可从 checkpoint 恢复；业务处理不进入 harness，也不把队列修改塞入只负责确定性校验的 validator。整轮成功后的 Git finalize 属于程序收尾：有 JSONL 变化才提交一次，无变化不空提交；提交失败只补提交，提交后清理前崩溃先验证已有版本，不重复造提交。它不新增 Agent 状态。

### 4.4 本次调用的提交通道

SubmissionChannel 在 `requireSubmission=true` 的 AgentExecutor.run 期间启动本机回环 HTTP 服务，供 chat 的通用 `submit` 使用。它保存当前 invocationId、随机调用凭据、确定性 validator 和最新有效回执；不自行建立提交专用磁盘日志或旁路结果文件。服务随本次调用结束而关闭。DESIGN 第 8 节的统一运行日志只记录状态及所选元数据，不把日志当作回执存储；submit 不开启独立运行记录作用域。workflow 不创建 SubmissionChannel，而由 runner 在调用前建立独立 WorkflowChannel，见 4.6。

AgentExecutor 把 `OPENLIBR_SUBMISSION_URL`、`OPENLIBR_SUBMISSION_TOKEN`、`OPENLIBR_INVOCATION_ID` 作为本次环境值传给 Runtime.run，不传通道对象。它们不是持久偏好，不写入全局 Config。当前会话调用 `python -m openlibr submit --json '{"result":4}'`，也可用 --file 或 stdin 提交 JSON。

CLI 客户端发送 invocationId 与 payload，通道核对凭据和调用身份、检查 JSON，并执行当前阶段 validator。校验失败返回 422 与具体错误，CLI 立即以非零退出返回当前 Agent，允许修正再交；成功返回 SubmissionReceipt(invocationId, receiptId, payload)。后续错误不抹掉此前的有效回执。HTTP 请求／响应仍是 JSON，但 CLI 把回执或错误以 YAML／平实文本显示，不是 JSON 输出。客户端不通过环境 HTTP 代理转发本机调用凭据。以上是通用 `submit` 的现有信封；workflow 的 `task --set` 只发送答案 JSON，由 CLI 把 taskId 绑定到本次任务，不复用这份信封，见 4.6。

调用编排只消费程序持有的 SubmissionReceipt，不解析最终回复或工具输出中的“成功”。回执与 Runtime.invocationId 不符时报错。chat 默认 `requireSubmission=false`，可区分 submitted=false 的正常对话完成；`chat --require-submission` 会向任务提供通用 CLI 提交要求，没有回执时返回未完成。workflow 显式设置 `requireSubmission=false`，只关闭通用 submit 回执要求，业务提交仍由 task 路由完成；workflow 的成功另由 Runtime status、controller.stateComplete 和 controller.stateEndConfirmed 检查。通用 `submit` 默认只检验 JSON；如通过 AgentInvocation.validateSubmission 提供结构约束，也不把通用 JSON 接收当作知识写入授权。该规则直接在 agent 中实现，不经过结果适配器，也不随产品变化。

通道接收格式和运行状态已实测。真实 OpenCode 调用在会话中执行了 submit，外层返回 submitted=true、complete=true，接收的 payload 为 `{"result":4}`，并非根据回复中的“已提交”推断。三份 JSONL 仍非跨文件原子事务，但 workflow 的 checkpoint journal 和重启恢复已实现；workflow 的阶段校验由控制面实现。接受提交不自动调用 graph，也不追加 LLM 自检。

通用 SubmissionChannel 只保留最新有效回执，不承担“消费当前判断并返回下一经验”的业务协议。workflow 使用独立 WorkflowChannel 完成当前工作项／阶段校验、即时业务消费、续任务响应和 taskId 缓存；两者不互相替代。只读查询路由和逐项消费见 4.6。

### 4.5 完成状态判定

| 执行描述 | 本次有效回执 | requireSubmission | complete |
| --- | --- | --- | --- |
| succeeded | 有 | true | true |
| succeeded | 无 | true | false |
| failed／cancelled／unsupported | 有或无 | true 或 false | false，已有回执保留 |
| succeeded | 通常无 | false（普通对话） | true，但 submitted=false |

事件观察和提交都发生在本次运行期间。格式检查在 POST 时完成；会话结束后只关联 Runtime 普通值快照与已有回执，不重跑格式检查或追加 LLM 审查。ContextPlan、Runtime 和回执的调用身份不匹配属于契约错误，不消费为正常完成。

上表是已实现的通用 AgentResult.complete 契约。workflow 不使用它判定业务完成：runner 只在 Runtime.status 为 succeeded、controller.stateComplete 与 controller.stateEndConfirmed 同时为真时跨状态；收到某个中间项的回执不足以完成状态。已有 stateComplete 但上次 Agent 异常结束时，重试只重开该状态的收尾路径，不重做已消费判断。该业务完成检查与 CLI 续任务已实现，不改变通用 Runtime 的返回或通信类型。

### 4.6 workflow 命令接入

控制面职责、task／seek 契约和 WorkflowController／WorkflowTask／SubmissionResult／WorkflowRunner／WorkflowChannel／WorkflowRequest／WorkflowResult 的字段—操作—关系映射见 DESIGN 3.7。业务状态在运行中由主程序持有：任务内容、队列、已查集合和完成记录都不写入 CLI 文件；CLI 临时文件只保存下文所述的传输 taskId，不保存任务内容或推进记录。`state.json` 同时保存运行观测和完整 workflow checkpoint。Agent 每次通过 CLI 请求主程序，因此 CLI 不需要跨进程保存队列；`add` 用包含材料清单的稳定请求 key 作为 checkpointKey，清单记录每个普通文件的相对 path、size 和 sha256，同路径内容变化也会使重试被拒绝。运行中 checkpoint 的 `knowledge` 是最近确认持久化的三份原始知识，`controller.reservedResourceIds` 保存完整非 live 预留集合（历史已记录 id 及本轮未提交删除）；外部改写 JSONL 不会成为新的 before；submit、确认结束、推进和 finalize 发现当前原文变化即拒绝。安装失败或安装后的 checkpoint 发布失败后本进程 faulted，task、seek、旧回执重放和后续成功提交都不可用，只有新进程按 checkpoint 重试恢复；安装前 journal 写入失败回滚当前提交而不进入 faulted。confirmStateEnd、advanceState、prepareFinalize、recordCommit 等纯 checkpoint 写点不安装知识，持久化失败时恢复到写前内存状态并报错，不进入 faulted。`state.json` 顶层用 checkpointDigest 检测断损或外部编辑；截断、非对象、digest 缺失或不符都严格报错并保留。恢复还校验 activity／action／task、`stateComplete`、`finished`、`derivedVisible` 和完整非 live 预留集合 `reservedResourceIds` 的一致性，权限按 activity／action 推导，不信任独立 bit。

CLI 复用本次调用的本机回环通道与调用凭据，现有 `OPENLIBR_SUBMISSION_URL`、`OPENLIBR_SUBMISSION_TOKEN`、`OPENLIBR_INVOCATION_ID` 保留；workflow 另用 `OPENLIBR_TASK_FILE` 保存本轮 CLI 绑定的 taskId。`seek` 走只读路由，`task --get` 和 `task --set` 走状态路由；`task --set` 只发送答案 JSON，主程序把它绑定到 CLI 携带的 taskId，成功后返回下一任务或完成，失败则原任务不变。查询和提交的可见范围都由主程序按请求时的阶段决定，环境变量或命令参数不能解除派生禁读。

taskId 绑定规则见 DESIGN 3.7：`task --get` 显式选择新任务并更新绑定，同一任务或已完成状态的 GET 保留旧绑定；`task --set` 不更新绑定，因此未重新 GET 的重复 SET 会重放旧任务缓存结果。要继续下一项必须先 GET；之后提交相同 JSON 是针对新任务的答案，不是旧请求的重试。本次或恢复后的控制面生命周期内，带旧 taskId 的 HTTP 请求始终返回该任务的缓存结果，不消费当前任务。

控制器保存 SubmissionResult 实例，通道只把 task 与回执编码为 HTTP JSON；runner 不保存终端文本，也不缓存格式化结果。跨状态重放返回同一 SubmissionResult，CLI 的终端出口再统一投影为 task、回执和下一任务。运行结束缓存释放，不跨控制器或下一次运行共享；不新增展示缓存字段或平行任务类型。

任务和查询命令输出平实文本／Markdown／YAML，只有需要说明提交结构时才附明确标注的 JSON 字符串示例；成功和拒绝用退出码区分。拒绝信息指出当前任务或格式缺口，Agent 在原会话修正。控制面在 HTTP 处理路径内同步消费并返回下一任务，不能只在会话结束后取最新回执。

实现状态（当前工作区）：`workflows/controller.py` 实现状态、任务绑定、材料清单与请求 key、已知持久化知识、外部变化检测、faulted 阻断、跨字段恢复校验、journal 与严格 checkpoint 恢复，`workflows/runner.py` 为每个业务状态启动一个 Agent 并在 `stateComplete` 与 `stateEndConfirmed` 同时成立时跨状态，`storage/library.py` 提供非阻塞知识库锁、锁内 reload、版本核验与整轮 Git finalize，`workflows/channel.py` 提供独立 WorkflowChannel，`cli/knowledge.py` 实现 task／seek 客户端，`cli/workflows.py` 与 `add`／`ask` 入口完成装配。更新流程在锁内重新读取后才建立基线；未变 JSONL 保留原始字节；Git finalize 只跟踪 `tag.jsonl`、`fact.jsonl`、`deriv.jsonl`，并在有限祖先中按 Git clean／filter blob oid 验证已有提交，支持 autocrlf 和 gitattributes。仍在实现之外的是三份 JSONL 的跨文件原子写入。controller 的 scope 与预留解析已改用 `KnowledgeLibrary.parseContents(contents)`／`resourceIds`；任务说明、startup 和辅助正文已归入 `prompts` 资源，runner 只提供 ContextProfile 与 startupData；上下文装配由 ContextAssembler 承担；纯 checkpoint 写点均已做失败回滚。本文的状态推进和回执语义不因这些归位改变。

### 4.7 只读查询的 `@` 对象管道与历史视图

`seek`、`hist`、`trace` 使用同一条只读查询链。`@` 把上游实例传给下游，版本上下文随链保留；中间结果不打印、不序列化，整条链只在最末段由唯一终端出口渲染一次 YAML。这是查询链的共同规则，与链中具体使用哪个命令无关。

#### 解析与执行顺序

1. **只在查询入口分段。** 主入口识别首个子命令；只有 `seek`、`hist`、`trace` 进入查询解析路径，其他命令保持原 argparse 调用。`add "..."` 中的 `@` 是普通文字，不切分。
2. **按独立 `@` argv token 分段。** 仅当一个完整 argv token 等于 `@` 时作为段分隔符；`--tag=@` 是一个 token，表示标签名就是 `@`，不触发切分。`seek --tag @` 的第二段为空，按空段报错；`seek --tag @ hist` 的第一段产生标签列表，按不允许将列表交给下游报类型错误。二者均在执行前拒绝。
3. **全部段先校验。** 每段由 argparse 和 `Namespace` 校验参数；随后检查相邻段的输出类型能否作为下一段输入。任一段语法错误或类型不可接时，不执行任何段。不把段文本拼成新的 shell 命令，不 `eval`、不 `shlex` 二次解释。全局 `--config` 在整条链之前指定，各段不另选配置或知识库。
4. **从左至右执行。** 中间段传递实际 `Tag`、`Experience` 或版本上下文，最后统一按本节的共同规则渲染结果。

命令帮助独立调用，如 `seek --help`；整条命令行中同时出现独立 `@` 与 `-h`／`--help` 时，统一入口直接返回所在段的使用错误，无论首段是什么命令，都不显示帮助、不执行命令或读取配置。语法、类型、读取、执行和最终序列化错误都由统一错误出口定位；单命令的段索引为 1。普通输入错误可修正后重试，致命 I/O 或内部异常仍停止当前 Agent，错误响应保留实际命令段和具体原因。

实现上使用普通函数、`Namespace` 和已有的 `Tag`／`Experience`／`KnowledgeGraph` 实例，不新增 `Command` 类、管道框架或根目录工具模块。提交哈希与历史图放在本次查询执行上下文中，不往领域对象增加临时字段。

Agent 侧的 CLI 是薄客户端。完整查询链作为一次请求交给 `WorkflowChannel`，服务端重新校验命令类型、参数和当前阶段权限，并在同一只读请求内从左至右执行；`@` 传递的实例在服务端内存中，不经过 YAML／JSON 往返。HTTP 边界使用已有调用身份与 JSON 传输，不新建服务，不让 Agent 直接操作知识库 Git。channel 只把末端结果及来源编码为 HTTP JSON，命令 handler 不打印或排版；只有 CLI 的统一终端出口渲染一次 YAML。中途失败按段索引、命令和具体问题写 stderr 并非零退出，stdout 无部分成功。内部请求结构不成为模型需要提交的新业务答案格式。

#### 段语法与类型可接性

| 段 | 上游输入 | 输出 |
| --- | --- | --- |
| `seek --tag` | 无或版本上下文 | 标签列表 `[{id, name}]` |
| `seek --tag TAG` | 无或版本上下文 | 按名称查找的 `Tag` 实例 |
| `seek --exp ID` | 无或版本上下文 | `Experience` 实例 |
| `trace HASH` | 无；位于首段 | 完整提交哈希与该版本的 `KnowledgeGraph` |
| `hist [N]` | 无、`Tag`、`Experience` 或版本上下文 | 相关提交记录列表 |

`Tag` 的终端视图给出 `{id, name}` 及关联经验的 `id`、`title`、`cue`；`Experience` 的视图保留经验内容和依据，关联项显示 `{tag: id, name, relation, reason}`。列表只作为末端结果。版本上下文供后续查询使用，不能单独作为链的末段。

`seek` 后接 `Tag`／`Experience` 不是已定义输入；`hist` 后没有列表接收方，因此 `hist @ seek ...`、`seek --tag @ hist` 等应在执行前报类型错误。`hist` 的列表只作为末端结果，不把列表拆成对象或猜一个接收命令。`trace` 本身只产生版本上下文，必须后接 `seek` 或 `hist`，不能作为最末段。标签关联查询在禁读阶段仍只返回事实，不能因为进入管道就放宽。

```text
seek --tag packing
seek --exp factual-example
trace 1a2b3c4d @ seek --tag packing
trace 1a2b3c4d @ seek --exp factual-example
seek --tag packing @ hist 3
seek --exp factual-example @ hist
trace 1a2b3c4d @ hist
hist 2
seek --tag=@                 # 标签名就是 @；只有独立 @ 才分段
add "mail a@b"               # 不进入查询管道，@ 是普通文字
hist @ seek --exp example    # 类型错误：列表没有定义接收方
```

#### 版本、历史与当前工作区

- `trace HASH` 接受无歧义的提交哈希缩写或完整哈希，不接受带 `#` 的形式。内部先解析为 `fullSHA`，并检查短哈希歧义和目标必须为 commit；输出中的版本来源标前八位，八位只用于显示。
- `trace` 用 Git 的 `ls-tree` 和 `cat-file` 读取指定提交中的 `tag.jsonl`、`fact.jsonl` 和 `deriv.jsonl`，构建只读历史 `KnowledgeGraph`；只接受普通文件条目，拒绝符号链接、子模块或目录。不 `checkout`、不 `reset`，不替换当前 graph，不写 `state.json`、checkpoint 或日志业务字段。
- `seek` 无上游版本时读取运行中的当前图；有 `trace` 提供的版本上下文时读取该历史图。`hist` 接 `Tag` 或 `Experience` 时只筛选其相关变更，接版本上下文时查看该版本的全部变更；没有上游时从 HEAD 开始查看全库最近变更。对象本身不携带 hash，历史版本由执行上下文继承。
- `hist [N]` 的 `N` 是正整数，默认 1，表示最多返回 `N` 个相关提交记录，不是只扫描 `N` 个 Git commit。它从所选提交沿第一父主线向前回溯；当前库版本正常线性，若出现非线历史则按第一父主线处理。一个提交对应一条记录，其中可包含多个可见对象变更；与目标或当前可见范围无关的提交不占条数。
- `hist` 每条记录固定为 `{commit: 提交前八位, parent: 父提交前八位或 null, changes: [{kind: "experience", id, change} | {kind: "tag", id, name, change}]}`，`change` 为 `created`、`updated` 或 `deleted`。提交来源只用 `commit`／`parent`，不另设 `commit8`／`parent8` 双协议。标签按稳定 id 追踪，改名是同一 id 的 `updated`；孤立标签保留，前后都只被隐藏派生关联的标签不产生可见事件。
- 普通 `hist` 从 HEAD 的已提交历史开始，不把 dirty 工作区内容合成提交，也不标成 HEAD。普通 `seek` 读取运行中的当前图；存在未提交改动时显示为“未提交”，不能标成 HEAD。
- 历史门禁仍按请求时的当前 activity／action；`trace`／`hist` 不恢复旧提交中的 workflow 权限，也不能据此取得旧版本的写入权。查询全程只读。
- 当前版本中不存在或已删除的对象，`seek` 直接失败，不返回幽灵对象、占位对象或空经验。先用 `hist` 找到包含该对象的旧提交，再用 `trace HASH @ seek ...` 查询旧版本；不存在的目标不会因历史查询被重新创建。
- 删除记录注明对象身份与删除提交，并给出删除前父版本的定位。当前视图 seek 已删除对象会失败；先用 `hist` 找到删除记录和父提交，再用 `trace <parent> @ seek ...` 查询。删除提交本身已没有该对象，`trace <删除提交> @ seek ...` 仍返回不存在。历史身份与相关变更筛选见 DESIGN 5.5。
- `ask` 的 `reference` 仍只有 id、title、cue，不新增 commit 字段；历史版本只作为查询结果的来源标记，不进入 `reference` 或提交结构。

#### 边界

只有 `seek`、`hist`、`trace` 参与 `@` 管道；`add`、`ask`、`chat`、`task`、`submit`、`config` 不接此管道。管道不改变 workflow、checkpoint、任务绑定或提交格式；查询失败不写知识、不推进状态。

#### 实现状态

本节的命令与实例传递已按上述规则实现；实现进度的唯一说明见 DESIGN 5.5，本节不重复维护逐命令状态。


## 5. 续会话、压缩与恢复

阶段进度及恢复不能仅依赖 4.4 的本次调用临时通道。

先装载常驻上下文，再发送首条用户消息。各职责可以复用同一方法文件，但不默认复用全部历史；事实暂定标签、问题范围发现与标签重组活动不续用已读过派生内容的会话，要求“忽略”或删几条消息不等于不可见。

工具往返仍受当前阶段范围约束。压缩或原生启动指令只读一次时，适配必须维持或恢复必需上下文；不能用一份历史摘要假称恢复完整方法和事实。无法在原会话可靠恢复时，用新调用明确装载任务进度。

系统指导和组合方法在一次调用启动时固定。合并状态内部的组织变更、派生权限和当前任务由业务状态处理推进，通过 CLI 响应体现；这不要求重新装配或重启同一 Agent。不得静默修改常驻指导。跨状态和恢复调用核对 checkpoint 的基线版本；知识或 Git HEAD 被外部修改时拒绝续跑。

同一请求重试时，主程序从 `state.json` 的 checkpoint 恢复活动、当前任务、队列、已查集合、标记及理由、阶段权限、scope、回执和 `reservedResourceIds`，不重做已消费判断。恢复前校验顶层 digest、材料清单和知识原文，并校验 activity／action／task、`stateComplete`、`finished`、`derivedVisible` 的跨字段一致性；不同请求、材料内容变化、断损或外部修改都拒绝覆盖和续跑。checkpoint 中 base、当前和 journal 快照的解析只调用 `KnowledgeLibrary.parseContents(contents)`；scope 校验使用返回图的公开查询方法，资源 id 提取走同一严格解析的 `resourceIds`，controller 不保留第二份 JSONL 解析。不能仅凭原生 session id 恢复未完成队列，也不能把未提交计为检查完成。同一进程内的续会话仍可使用 sessionID，复用原生会话时发送继续任务消息，不冒称第一条用户消息。派生及事实的后置维护不回填早期上下文或自动重新扩标记。

## 6. 接入待核验项

对每个 harness 分别核验：原生接入及目标版本；系统／项目指令载体和自动加载范围；材料路径与实际已读内容；首条消息、工具、权限范围；结构化成果与产物定位；错误、中断、压缩和恢复；上下文上限及估算；标签组织完成前的派生过滤，以及进入派生维护时的首次加载。

目标模型要求 system、8 个方法文件、boundary／startup／finish、任务说明与 auxiliary 全部由 `prompts` 提供，并按两条通道分别投放到 task instruction 与 AlwaysOnContext；当前工作区已完成正文归位、ContextProfile／ContextAssembler／ReferenceResolver 的来源装配与两类投放。workflow 的提交字段与校验已在控制面实现；原生会话复用策略、上下文上限估算、装配记录持久化，以及无法满足阶段范围的 harness 应如何接入仍未确定。同一请求的 checkpoint 恢复已实现；资源不足直接报错停止，不自动等待。本次调用与回执的基础绑定已实现。这里不假设三种 harness 同一原生协议，也不新增后台通用审查或无限自动修复链。

### 6.1 OpenCode CLI 接入

`openlibr/harness/entry/opencode.py` 已实现 OpenCodeRuntime 与普通 buildRuntime，原生协议在 **1.19.4** 上核验。OpenCodeRuntime 继承 HarnessRuntime；受保护的 `_executeNative` 负责投递、命令和事件解析，公共 run 与资源回收继承基类。配置、工作目录和会话存储分别指定，不预设某个 provider，也不另造配置文件格式。

#### 原生配置文件与路径

```python
from pathlib import Path
from openlibr import Config
from openlibr.agent.executor import AgentInvocation
from openlibr.bootstrap import createExecutor

config = Config.load()
executor = createExecutor(config, projectDirectory=Path("project"))
result = executor.run(AgentInvocation("invocation-id", contextPlan))
```

OpenCode 产品配置由 OpenCodeConfig 表示，不再包含 `timeout`；harness settings 也不接受该键。普通 entry 为每次调用构造 OpenCodeRuntime，并绑定 `harness/exec/` 中的 ExecutionEnvironment。createExecutor 把构造入口交给 AgentExecutor。即使直接使用具体 Runtime，也应调用继承的公共 run；子类不能重写 run，运行作用域的公共执行方法也不作为扩展点。

- `configFile`：原生 OpenCode JSON／JSONC 文件，经 `OPENCODE_CONFIG` 传入。相对资源解析、schema 校验以及全局／项目／显式配置合并均由 OpenCode 执行；接入层不提取 provider、不读取认证文件、不改写原文件。
- `model`：可选的 `provider/model` 覆盖；未提供则使用原生配置选出的模型。
- `workDirectory`：本运行工作区；由 RunEnvironment 投影并作为子进程 cwd、PWD 和 `--dir`，不是任意可读范围的替代。
- `database`：原生 SQLite 路径，作为本次运行 state；是否跨 run 保留由 executionEnvironment.persistSessions 决定，默认保留。
- `promptMode`：OpenCode 专属，`append` 或 `replace`，默认 append。append 将 always-on 写成 AGENTS.md 并加入 `instructions`；replace 只设置所选 agent 的 system prompt 槽位。
- `agent`：OpenCode replace 模式使用的原生 agent 名，默认 openlibr；append 模式不创建或选择这个自定义 agent，避免覆盖原生基础提示词。
- `alwaysOnFile`：append 模式写入的 AGENTS.md state 路径；未配置时使用本次运行的 context 目录。
- `environment`：产品级环境覆盖，只进入 RunEnvironment 构造的环境；宿主变量仍受 inheritEnvironment 白名单限制。
- `permissions`：OpenCode V1 的原生 permission 字符串或对象，例如 `"allow"` 或 `{"*":"deny","read":{"**/allowed.txt":"allow"}}`。未提供则保留原生配置。1.19.4 CLI 的 V1 引擎会拒绝 V2 action/resource/effect 数组，接入使用实际引擎接受的格式，不因 schema 接受就宣称运行支持。

provider 自身的网络超时保持 OpenCode／provider 原生行为，OpenLibr 不覆盖它，也不因此新增自动重试。自定义 provider、认证插件、MCP、工具与原生认证刷新机制都交给所选 OpenCode 配置加载，不在 Python 中实现某个 provider 的认证特例。认证文件、插件依赖等必须由 executionEnvironment.bindings／readOnlyPaths 显式声明，不能靠暴露整个 HOME 解决。本机 cannbot 只用于集成测试，不是正式代码的默认值。CLI 为非交互执行；原生 ask 权限请求会由 CLI 拒绝，自动化任务需要明确的 allow／deny 策略。

执行环境的文件边界由 ExecutionEnvironment 落实：只读／可写挂载同时约束 read、shell 和脚本，工具级 permission 只是额外一层。工作目录和会话目录的所有权、临时 HOME、清理和保留见 2.7。阶段范围仍由上游选择材料；环境隔离不能替代“哪些事实／派生允许进入上下文”的业务过滤。

#### Always-on 与消息

`ContextPlan` 组合 `alwaysOnContext`、`startupMessage` 和 `manifest`，常驻部分持有有序 blocks。调用方通过新的 `AlwaysOnContext` 增删、修改或重排文本块。Agent 按确定顺序生成常驻文本与任务消息，作为 Runtime.run 的普通值参数传入；OpenCodeRuntime 不接收 manifest，也不负责阶段材料选择。prepare／nativeInput 路径已移除。内置来源已按当前 action 组装并核对，ContextProfile／ContextAssembler／ReferenceResolver 的引用加载已实现；上下文上限估算仍待确定。

`promptMode` 是 **OpenCode 产品配置**，不属于 HarnessRuntime 的公共 run 参数或 ContextPlan。哪个原生字段承载 always-on、是否存在可替换的 agent prompt，都由具体子类决定。其他 harness 若没有对应槽位，应报告不支持，不能为了满足统一签名伪造一个 replace。

两种 OpenCode 投递方式的边界：

| 模式 | 写入位置 | 被替换或追加的内容 | 保留原生基础提示词 |
| --- | --- | --- | --- |
| append（默认） | 本次 RunEnvironment 的 context/AGENTS.md，或配置的 `alwaysOnFile` state | 作为 `config.instructions` **追加**在 system 后部 | 是 |
| replace | `OPENCODE_CONFIG_CONTENT` 的 `agents.<agent>.system` | **替换该 agent 的 system prompt 槽位** | 否 |

replace 不是“替换全部 system”：OpenCode 仍会追加环境、instructions、skills 和用户消息，历史也不被改写。它的目标只是 `agent.prompt` 对应的基础提示词槽位，所以没有该 agent 的 prompt 时就是模型自带的 provider prompt。不同原生 agent 有自己的 prompt；replace 由 `agent` 选择目标，不假设所有 agent 共享同一段文本。

append 模式把内容整理为 AGENTS.md，并保留原生配置文件里已有的 `instructions`，只追加本次文件路径；它不创建自定义 agent，也不改原生基础提示词。append 写入是本次 RunEnvironment 的产物，默认放在 context 目录；配置 `paths.opencodeAlwaysOn` 时映射为本次 state。写入采用同目录临时文件替换；运行结束后由环境生命周期回收或保留，不由调用方另建临时文件。

replace 模式通过 `OPENCODE_CONFIG_CONTENT` 设置当前 agent 的 `system`，保留其他原生设置；用户消息经 stdin 单独发送。调用方原有的内联配置也保留，只更新该 agent 的 mode/system 及显式传入的权限。append 模式不写用户的原生配置文件；replace 也不修改文件，只覆盖进程内配置。

每次构造新的 Runtime，向 run 传入已有 sessionID 并使用同一数据库，可以继续原生会话；每轮重新提供完整的 always-on 文本，不复用已结束的 Runtime 对象。append 模式会重写 AGENTS.md，但 OpenCode 对 instructions 的会话快照/增补行为可能使旧内容仍作为历史存在；replace 每轮重新解析 agent prompt。两种模式都不能删除历史消息里的同文。需要彻底清理旧 always-on 时应新开会话，而不是依赖同会话改写。

实际验证：append 模式真实调用的回复以 `CONFIG_APPEND_ALPHA` 开头，并确认工作目录生成了 `.openlibr/AGENTS.md`，内容正好是本次输入；replace 模式真实调用回复以 `CONFIG_REPLACE` 开头。该结果证明两种通道都能进入模型，不代表同会话删除历史已经实现。

#### 执行与状态查询

CLI 为 `opencode run --format json --dir <workDirectory>`；replace 模式额外加 `--agent <agent>`，显式模型和续会话分别加 `--model`、`--session`。不向 `opencode run` 传任何总运行时长或 timeout 参数，进程按退出、显式取消或故障结束。append 模式不选自定义 agent，因此使用原生默认 agent 与基础提示词。

继承的 run 返回 void，调用方从 HarnessRuntime 的只读属性取得状态、sessionID、text、error、退出码与 artifacts 的普通值。显式且允许保留的数据库路径可由 artifacts["database"] 查询。不返回 HarnessExecution，不向 Agent 暴露内部执行记录，也不强制生成 request.json、events.jsonl、stderr.log 或 execution.json。

非零退出、error 事件、非法 JSON 或无事件不能算正常执行。OpenCode 原生步骤识别这些情况，基类公共流程统一维护失败状态和资源回收，ProcessRunner 执行进程终止。Agent 读取状态值并关联自己的回执，不要求产品 ResultAdapter。原生迭代历史归一化仍未实现。

#### 验证与示例

通用入口为 `python -m openlibr --config FILE chat --help`；examples.opencode_chat 复用同一入口。`--work-dir` 和 `--session` 是共同调用输入；OpenCode 的 configFile、model、database、promptMode、permissions 等由 Config 或 `--harness-option NAME=JSON` 提供。例如 `--harness-option promptMode=replace`、`--harness-option permissions=allow`。chat 不提供 `--timeout`，`--harness-option` 也不接受 `timeout`；旧参数和旧配置键明确拒绝，不保留无意义别名。产品选项由配置和产品文档说明，不单独提供枚举命令。CLI 从 AgentResult 的值快照输出状态，不再访问 result.execution。

本机 JSONC 配置文件接入已实际调用成功，模型从文件选择，认证由原生插件完成，没有 Python 侧认证头拼装。工作目录为 `.agents/opencode-config-check/workspace`，数据库独立存于 `.agents/opencode-config-check/sessions/conversations.db`。原生权限实测：read 规则默认 deny、`**/allowed.txt` 为 allow 时，allowed.txt 读取成功，denied.txt 的 read 事件为 error。此版本按原生路径匹配规则执行，不能假定简单文件名或绝对路径规则一定匹配到项目相对路径。

沙箱实测使用 `.agents/environment-live`：OpenCode 在 bubblewrap 中的私有 HOME 启动成功；read 工具能读取工作区内文件，读取 `.agents/environment-live/outside.txt` 返回不存在；在允许的 writable 目录写入成功；通过沙箱内提交 CLI 提交 `{"result":4}` 得到回执，`submitted=true`。认证和插件依赖以逐项只读资源投影，没有挂载整个 HOME。该配置只为本机集成测试存在，不是产品默认值。

迁移后再次用该沙箱配置真实运行 OpenCode，已通过新 entry → Runtime 公共流程 → exec 的调用链完成 `{"result":4}` 提交，外层返回 succeeded、submitted=true、complete=true。自动化测试还在实际 sandbox 内执行提交 CLI 的错误重试与有效提交，校验运行目录回收；另检查取消、底层有界操作超时、原生异常、观察回调异常和无效产物均不能绕过基类退出流程；这些超时只属于有界命令，不是 Agent 总运行时长。

依据：[官方配置 schema](https://opencode.ai/config.json)、本机 `opencode --version`／`run --help`／`debug agent`，以及 [v1.19.4 run 源码](https://github.com/anomalyco/opencode/blob/v1.19.4/packages/opencode/src/cli/cmd/run.ts)。HTTP／SDK 传输尚未实现，不假定其端点与 CLI 等价。

图表整理前的三件套源稿保存在 [旧图源归档](others/originals/AGENT-UML-before-consolidation.md)；本次替换的 [接口型 Runtime 方案](others/originals/AGENT-runtime-interface-proposal.md) 也保留原图和迁移依据。两者均不是当前设计入口。
