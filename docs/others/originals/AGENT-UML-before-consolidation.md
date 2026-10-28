# AGENT 图表合并前的源稿

本文只留存 `AGENT.md` 第一次图表合并涉及的旧图源，不是当前设计入口。图源使用文本围栏，不参与主文档渲染。第一次整理将字段和接口明细转成表格，两个调用时序合为一个。后续对抽象工厂的设计审查又收缩了模型，当前接口与迁移依据以 AGENT 2.6 为准，不能把这里的旧产品族当成必须保留的结构。

下表记录第一次图表合并时的去向；随后被撤销的类仍完整保留在本文源稿中。

| 旧位置 | 迁移位置 |
| --- | --- |
| 1.1 Config 类图 | AGENT 2.1 统一类图中的 Config；1.1 配置接口表 |
| 2.1 配套产品类图 | AGENT 2.1 统一类图；2.2 产品接口与协作表 |
| 2.2 执行器协作者类图 | AGENT 2.1 统一类图；2.2 协作者表 |
| 2.3 注册表类图 | AGENT 2.1 统一类图；2.3 注册接口表 |
| 2.4 调用数据类图 | AGENT 2.1 统一类图；2.4 字段与状态表 |
| 2.5 调用与提交类图 | AGENT 2.1 统一类图；2.5 调用与提交接口表 |
| 2.7 执行环境类图 | AGENT 2.1 统一类图；2.7 环境接口与策略表 |
| 3.5 上下文类图 | AGENT 2.1 统一类图；3.5 上下文字段与装配接口表 |
| 4.3 来源装配时序、4.5 即时提交时序 | AGENT 4.3 唯一调用时序；4.5 保留完成状态表 |

统一关系时修正两处旧图不一致：ProcessRunner 使用 RunEnvironment 提供的 launch 命令与环境，依赖箭头应从 ProcessRunner 指向 RunEnvironment；AlwaysOnContext 的 blocks 可为空，与普通无常驻内容调用一致，基数由旧图的 `1..*` 改为 `0..*`。其余字段与操作迁入相应表格，来源解析等待实现职责继续明确标注。

## 后续模型收缩的迁移记录

本次调整只改主文档的待确认模型，尚未修改代码。理由不是抽象工厂模式本身有问题，而是当前尚未证明有多个需要对外独立创建和组合的配套产品。

| 旧结构 | 收缩后的目标 |
| --- | --- |
| HarnessFactory、OpenCode／ClaudeCode／Pi 各工厂 | 普通 Runtime 构造函数；不保留无实际实现的平行产品族 |
| HarnessContextAdapter 及产品实现 | agent 投影公共请求，原生投递留在 Runtime 内部；输入来源归一化另外确定 |
| 私有 `_OpenCodeInput(system, message)`、HarnessRequest.nativeInput | 公共 HarnessRequest.alwaysOnText、message；不再通过私有类型强制两个产品配套 |
| HarnessResultAdapter、StandardResultAdapter 及各产品结果适配器 | agent 直接核对调用身份并合成结果 |
| HarnessResult | AgentResult；execution、submission、requireSubmission、complete、submitted 的语义保留 |
| 临时提出的顶层 contracts 包 | 撤销；ContextPlan、SubmissionReceipt 留在 agent，harness 不再消费它们 |
| Descriptor.factory、configure、prepareConfig 与 createHarness | 普通 build 构造函数，返回 HarnessRuntime；createExecutor 负责装配 |
| HarnessRequest.runEnvironment | Runtime.execute 的独立运行作用域参数 |
| ExecutionEnvironment.validateRuntime(capabilities) | 编排侧检查能力与策略兼容性，执行设施只检查系统资源 |
| ProcessExecution.status: ExecutionStatus | 进程本地终止状态，由 Runtime 映射到 ExecutionStatus，退出码和诊断不丢弃 |

若未来出现真实多产品配套需求，应先建模产品之间的交互与合法组合，再决定是否恢复抽象工厂，而不是只恢复旧类名。

## 1.1 Config

```text
classDiagram
    class Config {
        -_configFile : Path
        -_values : dict
        +configFile : Path
        +configDirectory : Path
        +defaultHarness : String
        +load(configFile) Config
        +getPath(name) Path
        +resolvePath(value) Path
        +ensureDirectory(name) Path
        +getEnvironment(scope) dict
        +getHarnessSettings(name) dict
        +toDict() dict
        +update(patch) void
        +save() void
    }
```

## 2.1 配套产品

```text
classDiagram
    direction TB
    class HarnessFactory {
        <<interface>>
        +createContextAdapter(config) HarnessContextAdapter
        +createRuntime(config) HarnessRuntime
        +createResultAdapter(config) HarnessResultAdapter
    }
    class OpenCodeHarnessFactory
    class ClaudeCodeHarnessFactory
    class PiHarnessFactory
    class ContextPlan {
        +id : String
    }
    class HarnessContextAdapter {
        <<interface>>
        +normalizeIteration(nativeInput)
        +prepare(contextPlan) HarnessRequest
    }
    class HarnessRuntime {
        <<interface>>
        +capabilities() HarnessCapabilities
        +execute(nativeRequest, onEvent) HarnessExecution
    }
    class HarnessResultAdapter {
        <<interface>>
        +normalize(submittedResult, executionState) HarnessResult
    }
    OpenCodeHarnessFactory ..|> HarnessFactory
    ClaudeCodeHarnessFactory ..|> HarnessFactory
    PiHarnessFactory ..|> HarnessFactory
    HarnessFactory ..> HarnessContextAdapter : 创建
    HarnessFactory ..> HarnessRuntime : 创建
    HarnessFactory ..> HarnessResultAdapter : 创建
    HarnessContextAdapter ..> ContextPlan : prepare 参数
```

## 2.2 执行器协作者

```text
classDiagram
    direction LR
    class AgentExecutor {
        +run(invocation, onEvent) HarnessResult
    }
    class ContextAssembler {
        +assemble(invocation, profile, capabilities) ContextPlan
    }
    class HarnessContextAdapter {
        <<interface>>
        +prepare(contextPlan) HarnessRequest
    }
    class HarnessRuntime {
        <<interface>>
        +capabilities() HarnessCapabilities
        +execute(nativeRequest, onEvent) HarnessExecution
    }
    class HarnessResultAdapter {
        <<interface>>
        +normalize(submittedResult, executionState) HarnessResult
    }
    AgentExecutor --> ContextAssembler : assembler
    AgentExecutor --> HarnessContextAdapter : contextAdapter
    AgentExecutor --> HarnessRuntime : runtime
    AgentExecutor --> HarnessResultAdapter : resultAdapter
    AgentExecutor --> ExecutionEnvironment : executionEnvironment
```

## 2.3 注册表

```text
classDiagram
    class HarnessRegistry {
        -_descriptors : dict&lt;String, HarnessDescriptor&gt;
        +register(descriptor) void
        +get(name) HarnessDescriptor
        +descriptors() tuple
    }
    class HarnessDescriptor {
        +name : String
        +factory : HarnessFactory
        +configure : Callable
        +options : tuple~HarnessOption~
        +description : String
        +prepareConfig(config, projectDirectory, overrides)
    }
    class HarnessOption {
        +name : String
        +description : String
        +kind : String
        +nullable : bool
        +choices : tuple~object~
        +validate(value) void
    }
    HarnessRegistry "1" --> "0..*" HarnessDescriptor : _descriptors
    HarnessDescriptor "1" --> "1" HarnessFactory : factory
    HarnessDescriptor "1" --> "0..*" HarnessOption : options
    HarnessDescriptor ..> Config : configure 的输入
```

## 2.4 调用数据

```text
classDiagram
    class HarnessCapabilities {
        +alwaysOn : bool
        +sessionResume : bool
        +iterationNormalization : bool
        +nativeTools : bool
        +timeout : bool
        +cancellation : bool
        +streaming : bool
        +extensions : Mapping&lt;String, object&gt;
        +supports(name) bool
    }
    class HarnessRequest {
        +invocationId : String
        +nativeInput : object
        +sessionID : Optional~String~
        +environment : Mapping&lt;String, String&gt;
        +timeout : Optional~float~
        +cancellation : Optional~Event~
    }
    class HarnessEvent {
        +invocationId : String
        +kind : EventKind
        +sessionID : Optional~String~
        +text : String
        +tool : Optional~ToolCall~
        +error : Optional~String~
        +native : Mapping&lt;String, object&gt;
    }
    class ToolCall {
        +name : String
        +status : String
        +arguments : Mapping&lt;String, object&gt;
        +output : Optional~String~
        +error : Optional~String~
    }
    class HarnessExecution {
        +invocationId : String
        +status : ExecutionStatus
        +returncode : Optional~int~
        +sessionID : Optional~String~
        +text : String
        +events : tuple~HarnessEvent~
        +stderr : String
        +error : Optional~String~
        +artifacts : Mapping&lt;String, Path&gt;
    }
    class HarnessResult {
        +execution : HarnessExecution
        +submission : Optional~SubmissionReceipt~
        +requireSubmission : bool
        +complete : bool
        +submitted : bool
    }
    class SubmissionReceipt {
        +invocationId : String
        +receiptId : String
        +payload : JsonValue
        +toDict() dict
    }
    class ExecutionStatus {
        <<enumeration>>
        SUCCEEDED
        FAILED
        TIMED_OUT
        CANCELLED
        UNSUPPORTED
    }
    class EventKind {
        <<enumeration>>
        TEXT
        REASONING
        TOOL
        STEP_START
        STEP_FINISH
        ERROR
        NATIVE
    }
    HarnessContextAdapter ..> HarnessRequest : prepare 返回
    HarnessRuntime ..> HarnessCapabilities : capabilities 返回
    HarnessRuntime ..> HarnessExecution : execute 返回
    HarnessEvent "1" --> "0..1" ToolCall : tool
    HarnessEvent --> EventKind : kind
    HarnessExecution "1" --> "0..*" HarnessEvent : events
    HarnessExecution --> ExecutionStatus : status
    HarnessResult "1" --> "1" HarnessExecution : execution
    HarnessResult "1" --> "0..1" SubmissionReceipt : submission
```

## 2.5 调用与提交

```text
classDiagram
    class AgentInvocation {
        +id : String
        +contextPlan : ContextPlan
        +profile : Optional~ContextProfile~
        +sessionID : Optional~String~
        +requiredCapabilities : frozenset~String~
        +requireSubmission : bool
        +validateSubmission : Optional~Callable~
        +timeout : Optional~float~
        +cancellation : Optional~Event~
        +environment : dict&lt;String, String&gt;
    }
    class AgentExecutor {
        +assembler : ContextAssembler
        +contextAdapter : HarnessContextAdapter
        +runtime : HarnessRuntime
        +resultAdapter : HarnessResultAdapter
        +run(invocation, onEvent) HarnessResult
    }
    class SubmissionChannel {
        +invocationId : String
        +validator : Optional~Callable~
        -_receipt : Optional~SubmissionReceipt~
        -_token : String
        -_lock : Lock
        +receipt : Optional~SubmissionReceipt~
        +accept(invocationId, payload) SubmissionReceipt
        +environment() dict
        +__enter__() SubmissionChannel
        +__exit__() void
    }
    class StandardResultAdapter {
        +normalize(submittedResult, executionState) HarnessResult
    }
    class ProcessRunner {
        +run(command, cwd, environment, input, timeout, cancellation, onLine) ProcessExecution
    }
    class ProcessExecution {
        +status : ExecutionStatus
        +returncode : Optional~int~
        +stdout : String
        +stderr : String
        +error : Optional~String~
    }
    AgentInvocation "1" --> "1" ContextPlan : contextPlan
    AgentInvocation "1" --> "0..1" ContextProfile : profile
    AgentExecutor ..> AgentInvocation : run 输入
    AgentExecutor ..> SubmissionChannel : requireSubmission 时创建
    AgentExecutor --> HarnessResultAdapter : resultAdapter
    SubmissionChannel "1" --> "0..1" SubmissionReceipt : 当前有效回执
    StandardResultAdapter ..|> HarnessResultAdapter
    OpenCodeResultAdapter --|> StandardResultAdapter
    StandardResultAdapter ..> HarnessExecution : 读取状态与 id
    StandardResultAdapter ..> SubmissionReceipt : 核对本次回执
    StandardResultAdapter ..> HarnessResult : 生成
    OpenCodeRuntime --> ProcessRunner : _runner
    ProcessRunner ..> ProcessExecution : 返回
```

## 2.7 执行环境

```text
classDiagram
    class EnvironmentPolicy {
        +mode : String
        +backendExecutable : String
        +tempRoot : Path
        +artifactDirectory : Path
        +workspaceAccess : String
        +inheritEnvironment : tuple~String~
        +readOnlyPaths : tuple~Path~
        +writablePaths : tuple~Path~
        +bindings : tuple~PathBinding~
        +runtimePaths : tuple~Path~
        +network : bool
        +persistSessions : bool
        +retainOnFailure : bool
        +fromConfig(config) EnvironmentPolicy
    }
    class EnvironmentRequirements {
        +workDirectory : Optional~Path~
        +executable : Optional~String~
        +readOnlyPaths : tuple~Path~
        +statePaths : Mapping
        +environment : Mapping
    }
    class PathBinding {
        +source : Path
        +target : Optional~String~
        +writable : bool
    }
    class ExecutionEnvironment {
        +policy : EnvironmentPolicy
        +requirements : EnvironmentRequirements
        +validateRuntime(capabilities) void
        +open(invocationId) RunEnvironment
    }
    class RunEnvironment {
        +root : Path
        +home : Path
        +tmp : Path
        +contextDirectory : Path
        +workDirectory : Path
        +environment(overrides) dict
        +statePath(name) Optional~Path~
        +contextPath(filename) Path
        +launch(command, cwd, environment) tuple
        +finish(artifacts, success) Mapping
    }
    class ProcessRunner
    ExecutionEnvironment "1" *-- "1" EnvironmentPolicy : policy
    ExecutionEnvironment "1" --> "1" EnvironmentRequirements : requirements
    EnvironmentPolicy "1" --> "0..*" PathBinding : bindings
    ExecutionEnvironment ..> RunEnvironment : open
    RunEnvironment ..> ProcessRunner : launch 后的命令与环境
```

## 3.5 上下文装配

```text
classDiagram
    direction TB
    class ContextAssembler {
        +assemble(invocation, profile, capabilities)
    }
    class ReferenceResolver {
        +resolve(source)
    }
    class ContextProfile {
        +role
        +systemPromptReference
        +methodReferences
        +projectBackgroundReferences
        +boundaryReferences
        +alwaysOnSources
    }
    class ContextSource {
        +reference
        +purpose
        +loadMode
        +required
        +revisionHint
    }
    class ContextPlan {
        +id
        +assemblyStatus
        +budgetAssessment
    }
    class AlwaysOnContext
    class ContextBlock {
        +sourceReference
        +resolvedRevision
        +contentKind
        +loadedRange
        +content
    }
    class StartupMessage {
        +role = user
        +content
    }
    class ContextManifest {
        +sourceStates
        +loadDecisions
        +unresolvedReferences
    }
    ContextAssembler ..> AgentInvocation : 阶段与任务要求
    ContextAssembler ..> ContextProfile : 职责配置
    ContextAssembler ..> ReferenceResolver : 解析来源
    ContextProfile "1" *-- "0..*" ContextSource : 来源声明
    ReferenceResolver ..> ContextSource : 只解析允许来源
    ContextAssembler ..> ContextPlan : 生成
    ContextPlan "1" *-- "1" AlwaysOnContext : 常驻部分
    AlwaysOnContext "1" *-- "1..*" ContextBlock : 有序内容
    ContextPlan "1" *-- "1" StartupMessage : 初始消息
    ContextPlan "1" *-- "1" ContextManifest : 装配记录
    AgentExecutor ..> ContextAssembler : 先装配
    HarnessContextAdapter ..> ContextPlan : 转为原生请求
```

## 4.3 原来源装配时序

```text
sequenceDiagram
    participant B as 业务编排
    participant E as AgentExecutor
    participant A as ContextAssembler
    participant F as ReferenceResolver
    participant C as HarnessContextAdapter
    participant R as HarnessRuntime
    participant S as CLI 工具与提交
    participant O as HarnessResultAdapter
    B->>E: 当前阶段、任务及职责配置
    E->>R: 查询执行能力与上下文限制
    R-->>E: 实际能力
    E->>A: 按阶段装配上下文
    A->>F: 只解析允许来源
    F-->>A: 内容、范围及缺口
    A-->>E: ContextPlan 与装配记录
    alt 装配可执行且能力满足
        E->>C: prepare(ContextPlan)
        C-->>E: 原生常驻上下文与初始消息
        E->>R: 执行
        loop 会话内按需使用工具或提交
            R->>S: Agent 工具请求或结果提交
            alt 读取或操作工具
                S-->>R: 阶段允许的数据、实际结果或错误
            else 提交格式错误
                S-->>R: 字段错误，当前会话可修正
            else 提交格式合法
                S-->>E: 本次提交通道接受，生成绑定 invocationId 的回执
            end
        end
        R-->>E: 会话结束或运行异常
        E->>O: normalize(本次回执, HarnessExecution)
        O-->>E: 已提交成果或未成功提交
        E-->>B: 可用结果或未完成原因
    else 能力或材料不足
        E-->>B: 未执行状态和具体缺口
    end
```

## 4.5 原即时提交时序

```text
sequenceDiagram
    participant U as 调用方程序
    participant E as AgentExecutor
    participant C as ContextAssembler／ContextAdapter
    participant R as HarnessRuntime
    participant A as 原生 Agent 会话
    participant S as submit CLI
    participant T as SubmissionChannel
    participant O as ResultAdapter
    U->>E: run(AgentInvocation, onEvent)
    E->>R: capabilities()
    R-->>E: HarnessCapabilities
    alt 缺少必需能力
        E->>O: normalize(None, UNSUPPORTED 执行结果)
        O-->>E: HarnessResult，complete=false
        E-->>U: 未执行结果
    else 能力满足
        E->>C: 校验计划，prepare(ContextPlan)
        C-->>E: HarnessRequest
        opt requireSubmission=true
            E->>T: 创建并进入本次通道(id, validator)
            T-->>E: 提交 URL、凭据和 invocationId
        end
        E->>R: execute(request, onEvent)
        R->>A: 原生配置、上下文、用户消息与本次环境
        loop 执行期间的标准事件
            R-->>U: onEvent(HarnessEvent)
        end
        opt 本次要求提交
            loop 当前会话可修正再提交
                A->>S: submit JSON
                S->>T: POST invocationId＋payload＋凭据
                T->>T: JSON 校验与 validator
                alt 格式、身份或凭据不符
                    T-->>S: 拒绝及错误
                    S-->>A: 非零退出与当前错误
                else 本次提交有效
                    T->>T: 保存有效 SubmissionReceipt
                    T-->>S: 200＋回执
                    S-->>A: 当前提交已接收
                end
            end
        end
        A-->>R: 会话结束、失败或取消
        R-->>E: HarnessExecution
        opt 通道已创建
            E->>T: 取得本次有效回执或 None
            T-->>E: 回执副本
        end
        E->>O: normalize(receipt, execution)
        O-->>E: 核对调用身份后的 HarnessResult
        opt 通道已创建
            E->>T: 退出并关闭本次通道
        end
        E-->>U: 带独立执行／提交状态的结果
    end
```
