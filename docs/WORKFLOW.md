# OpenLibr：Workflow 控制面与 Agent 接入

本文独立描述 OpenLibr workflow 模块如何持有业务任务与进度、装配上游 Agent、在运行期间消费判断并交付后续工作，以及如何恢复和收尾。CLI 提供业务工具的交互入口。系统业务原则及活动／状态转换以 [DESIGN.md](DESIGN.md) 为基线；通用执行包的 UML 见 [AGENT.md](AGENT.md)，知识模型与存储见 [DATA.md](DATA.md)。

**实现状态：** controller、channel 与 checkpoint 业务控制已实现；AgentConfig/AgentContext/Harness 接入已实现。执行实现可选 opencode 和 native，默认 opencode。具体产品的验证范围见第 6 节。

阅读顺序：第 1 节看模块职责与 UML，第 2 节看执行装配，第 3 节看上下文和任务分发，第 4 节看运行期间的工具协议，第 5 节看恢复，第 6 节看接入证据。应用 pipeline 将 Config 转换为 AgentConfig；runner 通过工厂为每个业务状态创建 Agent（同一实例不跨状态复用），并为该状态创建独立 AgentContext 后调用 Agent；业务状态由 controller 持有。

## 1. 业务入口与责任

调用方明确发起业务：提交文字与材料文件／目录、整理指定经验、按问题检索，或通过库 API 执行精确操作。程序根据显式业务入口决定是否调用 Agent，不将这一判断交给模型。调用方只需业务结果，不负责内部管理员的状态推进。

| 调用任务 | 调用前材料 | 判断与产出 |
| --- | --- | --- |
| 事实整理 | 经验化方法、项目背景、完整迭代上下文与文件索引 | 固定事实与内嵌依据、共有可编辑字段 |
| 事实暂定标签 | 入口事实、现有标签、管理方法 | 暂定关联、关系及理由 |
| 质疑当前事实 | 当前事实、不变的组织、必要事实与反例 | 问题标签；不修改组织 |
| 标签重组 | 检查完成的事实范围与问题标记 | 标签重组，仍不可读派生 |
| 派生维护 | 此时首次加载旧派生、事实与重组结果 | 先内容后标签 |
| 事实后置维护 | 事实、新标签与必要后置认识 | 先标签后可编辑描述 |
| 检索 | 问题、条件、已尝试方法、参考文件／目录 | 摘要、依据与未覆盖范围 |
| 精确操作 | 已知操作、目标与参数 | 程序执行实际结果，不追加语义判断 |

一个业务状态由一个 Agent 调用承担，状态内部可包含多个阶段和工作项；不按每条经验启动会话。状态推进后，runner 通过工厂创建新的 Agent，同一实例不跨业务状态复用。chat 是通用调用与集成调试入口，不参与知识业务状态机。

### 1.1 全局设施的使用边界

Config、RunLog、知识库、业务 controller 与 checkpoint 属于 OpenLibr；上游执行包通过显式参数和资源声明工作。当前路径、默认 JSON、环境规则与日志生命周期见 DESIGN 8。

顶层业务入口拥有 `RunLog`；chat 由 `CliApplication` 在 Config.load 后打开并关闭顶层运行作用域，`ChatInvocation` 只在该作用域内发布阶段、调用 Agent 和请求结果收尾；Python 调用方显式建立。一次 runId 可以包含多个 runner invocationId。Agent 与 Harness 不打开或修改 state.json；运行日志不能作为提交回执。workflow runner 已记录任务消费、状态／阶段／对象计时和推进；Agent／Harness／exec 内部事件尚未接入日志。

配置 GET 的 sourceRevision 绑定读取的原始字节。PUT 先检查 binding／请求 revision、验证候选 Config，再进入 `RunLog.maintenance` 的真实 state 锁，拒绝保留 checkpoint；`Config.save(expectedRevision)` 自行取得配置锁并在锁内复核，调用方不重复嵌套配置锁。库初始化／重置在外层配置锁内复核 revision，再取 maintenance 与同一 `.openlibr.lock`。maintenance 不创建运行、日志或 state，只允许建立锁及其父目录；活性采样不能代替真实锁。

### 1.2 模块责任与唯一业务基线

| 层面 | 本模块负责 | 本模块不接管 |
| --- | --- | --- |
| 业务控制 | controller 持有活动、阶段、任务、队列、已查、范围、权限、回执和完成记录 | 不让模型或 CLI 自行推进，不将业务状态放入上游 Agent |
| Agent 调用 | runner 按状态选择指导和材料，绑定 runner 调用身份、工具入口和运行约束 | 不拼装原生命令，不打开 exec 的沙箱，不实现模型循环 |
| 运行中协作 | channel 将任务、查询和提交交 controller 即时处理 | 不将最后一次任务回执视作业务队列，不等 Agent 返回后才消费 |
| 持久化与收尾 | 使用 storage 的公开知识接口和应用 checkpoint 设施；整轮成功后核验 Git | 不维护第二份 JSONL 解析，不扩大为跨文件原子事务 |
| CLI 交互 | 薄客户端和唯一终端出口，由 CliApplication／WorkflowClient／WorkflowInvocation／ChatInvocation 承载 task／seek 等实际业务工具 | 不建立通用 Command 基类／框架、命令注册表、执行框架、QueryChain 执行对象、CLI 任务数据库或平行 schema |

更新／整理活动图与状态转换见 DESIGN 3.3、3.5，检索状态见 DESIGN 5；本文说明这些规则如何由模块协作落实，不另定一套流程。DESIGN 3.7 的字段和答案结构继续作为协议基线，本节类图只表达对象责任。

### 1.3 控制面与上游 Agent 的类关系

应用 pipeline 提供 `createWorkflowAgent` 工厂；runner 以当前 activity 识别业务状态，只在 activity 推进时调用工厂创建 Agent；action 是状态内阶段，变化时继续使用同一实例。同一状态内的任务与 finish-only 复用该实例。cfg 是上游 AgentConfig 实例，runner 持有本业务状态的 AgentContext。知识库与运行日志属于应用设施。图中展示 controller、runner、channel 与上游执行对象的责任关系。

```mermaid
classDiagram
    direction TB
    namespace Workflow {
        class WorkflowController {
            +library : KnowledgeLibrary
            +request : WorkflowRequest
            +task() WorkflowTask
            +submit(payload, taskId) SubmissionResult
            +query(steps)
            +confirmStateEnd()
            +advanceState()
            +checkpoint()
        }
        class WorkflowRunner {
            +controller : WorkflowController
            +taskDirectory : Optional~Path~
            +materialsFile : Optional~Path~
            +materialPaths : Tuple~Path~
            +workDirectory : Optional~Path~
            +pythonPath : Optional~Path~
            +run(agentFactory, run) WorkflowResult
            -_invoke()
        }
        class WorkflowChannel {
            +invocationId : String
            +taskFile : Optional~Path~
            +fatalReason : Optional~String~
            +environment() Mapping
        }
        class WorkflowRequest {
            +operation : String
            +text : Optional~String~
            +materials : Tuple~Path~
            +mergeIds : Tuple~String~
            +question : Optional~String~
        }
        class WorkflowTask {
            +taskId : String
            +activity : String
            +action : String
            +itemId : Optional~String~
            +instruction : String
            +example : Optional~Mapping~
            +details : Tuple~String~
        }
        class SubmissionResult {
            +text : String
            +stateComplete : bool
            +finished : bool
            +nextTask : Optional~WorkflowTask~
            +nextTaskId : Optional~String~
        }
        class WorkflowResult {
            +status : String
            +activity : Optional~String~
            +action : Optional~String~
            +answer : Optional~Mapping~
            +counts : Mapping
            +reason : Optional~String~
        }
    }
    class Agent {
        <<external>>
        +cfg : AgentConfig
        +newContext() AgentContext
        +run(context, message) AgentResult
    }
    class AgentContext {
        <<external>>
        +setAlwaysOn(source, mode)
        +insertFile(path, role)
    }
    class KnowledgeLibrary {
        <<external>>
    }
    WorkflowRunner --> WorkflowController : 当前业务控制面
    WorkflowRunner ..> Agent : 每个业务状态由工厂创建独立实例
    WorkflowRunner ..> AgentContext : 每状态独立实例与授权来源
    WorkflowRunner ..> WorkflowChannel : 创建本次通道作用域
    WorkflowRunner ..> WorkflowResult : 汇总实际业务结果
    WorkflowChannel --> WorkflowController : task／query／submit 路由
    WorkflowController --> WorkflowRequest : 本轮请求
    WorkflowController --> WorkflowTask : 冻结当前任务
    WorkflowController --> SubmissionResult : 缓存已消费回执
    WorkflowController --> KnowledgeLibrary : 公开知识与历史接口
    SubmissionResult --> WorkflowTask : 可选 nextTask 快照
```

controller 与 WorkflowTask 由 OpenLibr 持有。业务任务通过下游提供的工具入口交付，Agent 执行任务并返回通用结果；业务工具的控制面、客户端资源、授权和状态都由 OpenLibr 管理。`run(context, message)` 只接收 context 与 message；单次运行输入由 AgentContext 承载。runner 为通道与日志生成自己的 invocationId；Agent/Harness 执行层不持有运行 id。

## 2. 应用配置与执行装配

### 2.1 构造入口与所有权

| 接口 | 用途 | 所有权 |
| --- | --- | --- |
| `openlibr.agent.Agent(builder)` | 从 AgentConfigBuilder 构建设置并成为 AgentConfig 唯一所有者，构造所选 Harness 并完成模型发现；配置模型必须是发现结果成员；子类校验 residual options，运行资源由 Harness 内部运行入口在调用时打开 | 上游执行入口 |
| `openlibr.pipeline.createAgent(config, *, agentDirectory=None, implementations=None, ...) -> Agent` | 应用 Config 转 AgentConfig、环境与资源声明；显式目录与实现映射直接交给 `AgentConfig` | OpenLibr 应用适配；返回上游 Agent |
| `validateWorkflowResources(config, materialPaths, libraryRoot, *, agentDirectory=None, implementations=None)` | 在打开 RunLog、读取知识和创建输入临时目录前预检；素材路径可指向普通文件或目录 | OpenLibr 业务装配 |
| `createWorkflowAgent(config, workDirectory, materialPaths, taskDirectory, libraryRoot, *, agentDirectory=None, implementations=None) -> Agent` | 注入业务保护、只读工作区和显式客户端资源，要求 sandbox；业务提示词由下游组合 | OpenLibr 业务装配；调用上游公开入口 |

`openlibr.pipeline` 只保留稳定公开入口并薄委托到 `openlibr.assembly` 的有界模块：composition root 只读取一次 OpenLibr `Config`，把工作区、library、state／logs／artifacts 和默认 model 等明确值传给协作者，不再构造第二份 Config 或公共快照包装；公开入口以显式 `agentDirectory` 与 `implementations` 调用 `AgentConfig.open` 打开 Agent 自有 `~/.agents/adapter/config.json`，`AgentConfig` 是唯一配置与缓存管家，创建／更新候选、`protectedPaths`、`contexts`／`products` 视图数据、模型缓存查询与刷新（`createFrom`／`updateFrom`／`protectedPaths`／`contexts`／`products`／`models`／`refreshModels`）都归它；`ModelConfig` 持有 `models.json` 缓存状态；`HarnessAssembler` 只把显式 override 应用到调用方 builder，并按 adapter 解析 OpenLibr 默认 model 选择，模型发现由 `Harness.listModels()` 负责并由 `AgentConfig.refreshModels` 写回；pipeline 与 `WorkflowAssembly` 直接从 `AgentConfig.open` 结果的 `toBuilder()` 设置 workspace、默认 model 与 workflow policy，不另设 Agent 组合 facade；`client` 的 `ClientResources` 声明解释器、库与包资源。workflow 侧由 `target` 的 `WorkflowTarget` 接收已解析的知识库、素材、工作区和任务目录，`protection` 的 `ProtectedResources`／`WorkflowPolicyAssembler` 汇总保护根并派生只读策略，`isolation` 的 `WorkflowIsolation` 只接收已解析业务路径并执行隔离断言，`workflow` 的 `WorkflowAssembly` 编排预检与 Agent 创建。`ProtectedResources` 把装配得到的完整环境（root common → harness → 本次显式 override）传给 adapter 的 `protectedPaths(cfg, *, environment)`，因此 auth／config 根与 adapter 安装配置使用同一环境；生产装配不调用 `Harness.prepare`，只读取已保存的 Agent 配置。已配置 adapter 的装配或保护根解析失败直接失败关闭，不静默裁剪保护根。binding target 占位符由 exec 的 `BindingTargets` 统一解析；workflow 预检只传入 home／workspace／run 运行上下文。模块级 `createAgent`／`createWorkflowAgent`／`listHarnessModels`／`validateWorkflowResources` 以及既有的 `environmentPolicyFromConfig`／`assembleHarnessConfig`／`clientPythonPath`／`providerValue` 都是薄委托，不持有业务状态。Agent 配置缺失、schema v5 无法解析或 Harness 静态校验失败时直接失败关闭，不回退到 OpenLibr Config 现场拼装；pipeline 不读取 `models.json`，Agent 构造由 Harness 实时发现模型，缓存损坏只影响 LibView 模型展示／选择与 Agent checks，refresh 可修复。LibView 侧以 `libview.admin.OpenLibrAdminService` 和 `AgentSettingsService` 为两个独立公开入口：OpenLibr 设置投影／编辑与库生命周期归前者；后者只做 HTTP 参数、错误映射与 DTO 投影，直接使用 `AgentConfig` 公开方法，模型缓存状态归 `ModelConfig`，模型发现由 `Harness.listModels()` 负责。`AgentSettingsService` 持有注入的实现映射并把它交给 `AgentConfig` 用例；`createFrom`／`updateFrom` 完成创建／更新候选与保存，`products`／`modelLabel`／`refreshModels` 接受同一映射，LibView 不另取全局产品表。`products` DTO 投影 adapter 声明的 `providerRequired`／`providerId`，前端只消费 DTO，不按产品名维护 Provider 规则。应用检查经 `/api/admin/checks` 归 `ChecksService`，Agent 检查经 `/api/admin/agent/checks` 归 `AgentChecksService`；两者复用同一 Harness 契约和公开 Config／RunLog／KnowledgeLibrary 入口，不引入产品分支或平行校验，也不请求模型。两个服务使用不同端点与 patch，不把 Agent 配置写回 OpenLibr。Agent 创建／更新保存前，LibView 应用边界读取 OpenLibr `Config` 的默认 model，用候选 harness 的 `parseModel` 解析并校验 provider 与候选 Provider 一致；不一致返回 422 且不写 Agent 配置。该校验以 `validateCandidate` 回调进入 `AgentConfig.createFrom`／`updateFrom`，AgentConfig 不依赖 OpenLibr Config。前端导航和设置页也拆成 Agent 区与 OpenLibr 区；Agent 区刷新并展示模型缓存失效状态和 Agent 静态检查，OpenLibr 区保存默认 model 选择并显示应用检查，下拉选项来自 Agent 缓存。模型缓存损坏只影响 Agent 模型展示和选择，不阻止无关 OpenLibr 业务配置保存。`AgentConfig.paths.workspace` 只作为 standalone `createAgent` 的 workspace 回退；workflow 始终使用自己的 `workDirectory`，LibView Agent 视图用字段说明标明该边界。

```mermaid
classDiagram
    direction LR
    %% agent/utils/config.py
    class AgentConfig {
        +open(directory, implementations) AgentConfig
        +loadFrom(root, implementations) AgentConfig
        +saveTo(root, expectedRevision) Path
        +revisionOf(root) Optional~int~
        +models : ModelConfig
        +loadModels(root) Optional~ModelConfig~
        +saveModels(specs, root, harness) Path
        +invalidateModels(root, harness)
        +contextDirectory(root) Path
    }
    %% assembly/harness.py
    class HarnessAssembler {
        +model(selector) ModelSpec
        +apply(builder, overrides) AgentConfigBuilder
    }
    %% agent/utils/config.py
    class ModelConfig {
        +specs
        +discoveredAt
        +stale
        +harness
    }
    %% assembly/client.py
    class ClientResources {
        +pythonPath()
        +readOnlyPaths()
    }
    %% assembly/workflow.py
    class WorkflowAssembly {
        +prepare()
        +create() Agent
    }
    %% assembly/target.py
    class WorkflowTarget {
        +libraryRoot
        +materials
        +workDirectory
        +taskDirectory
    }
    %% assembly/protection.py
    class ProtectedResources {
        +roots()
    }
    class WorkflowPolicyAssembler {
        +assemble() EnvironmentPolicy
    }
    %% assembly/isolation.py
    class WorkflowIsolation {
        +verify()
    }
    %% exec/environment.py
    class BindingTargets {
        +resolve(target) Path
    }
    WorkflowAssembly --> AgentConfig
    WorkflowAssembly --> HarnessAssembler
    AgentConfig --> ModelConfig
    HarnessAssembler --> AgentConfig
    WorkflowAssembly --> WorkflowTarget
    WorkflowAssembly --> WorkflowPolicyAssembler
    WorkflowAssembly --> WorkflowIsolation
    WorkflowPolicyAssembler --> ProtectedResources
    WorkflowPolicyAssembler --> AgentConfig
    WorkflowPolicyAssembler --> ClientResources
    WorkflowIsolation --> BindingTargets
```

CLI 的 workflow 预检由 `WorkflowInvocation.prepare()` 在打开 RunLog 前完成，并缓存已解析材料与请求 key；`createWorkflowAgent` 在创建 Agent、挂载材料和临时目录时复核隔离条件。两次检查分别负责入口准备和实际运行资源的验证。通用 Agent 可在 library 为 None 或不可读时运行非知识管理任务；知识库和 controller 由应用装配。workflow Agent 要求已配置知识库并使用 sandbox，这些业务条件由应用装配检查。

OpenLibr 业务 Config 只解析 library、logging、业务路径和默认 model 选择；Agent harness 实现、固定字段、options、exec 与 environment 由 Agent 自有 `~/.agents/adapter/config.json` 持有（schema v5）。`AgentConfig.open(agentDirectory, implementations)` 是下游完整打开用例，内部完成目录解析、`loadFrom` 与实现映射；`HarnessAssembler` 只把本次显式 override 应用到 builder，OpenLibr 默认 model 由 pipeline／`WorkflowAssembly` 选择并经 adapter 的 `parseModel` 解析。AgentConfigBuilder 位于 `openlibr/agent/utils/configbuilder.py` 构造层，通过 `paths`、`environment`、`exec`、`harness` 四个 scope 与根级 `model()` 构造 `openlibr/agent/utils/config.py` 中 AgentConfig 的固定字段、单个 harness 与构造期模型。Agent 配置由 `AgentConfig.saveTo` 创建并保存到 Agent 目录：`saveTo` 负责把 adapter 与相对 `config_file` 重锚定到目标目录，不带 `expectedRevision` 时保留已发布 revision，带 `expectedRevision` 时校验并递增。首次创建使用 `saveTo(expectedRevision=None)`，更新传当前 revision 做冲突检查。`harness.config_file` 的相对路径按 Agent 目录锚定，不按进程 cwd；`AgentConfig.loadFrom` 要求 `paths.adapter` 等于目标 Agent 目录，越界文档失败关闭。pipeline 只读取已准备好的配置，不再从 OpenLibr Config 现场拼 harness 设置，也不读取 `models.json`；模型由 Agent 构造实时发现，缓存损坏只影响 LibView 展示／选择与 checks，refresh 修复。加载旧 OpenLibr `config.json` 时，`defaultHarness`、`harnesses`、`environment`、`executionEnvironment` 以及 adapter 专属 `paths.opencodeConfig`／`opencodeDatabase`／`opencodeAlwaysOn` 会被明确拒绝并指向 `AgentConfig.configPath()` 解析出的 Agent `config.json`；原文件保持原样；调用方按错误提示拆分文件后重新保存。定向测试覆盖该拒绝路径、`AgentConfig.saveTo` 创建 Agent 配置以及 workflow 的 sandbox／素材／保护根边界。`Agent` 构造只调用 `builder.build()`（其中 `validate()` 调用 `Harness.validate(cfg)`），再以 `cfg.harness.impl(cfg)` 完成 Harness 实例化与模型发现，并验证配置模型属于发现结果（未配置模型允许：OpenCode 使用原生默认，Native 运行前仍失败）。`AgentConfig` 只公开 `model()` 读取固定值；不存在 `availableModels()`、`useModel()` 或 `listModels()`；需要不同模型时用另一个已有配置项构造新 Agent。`ModelSpec` 仅作为发现结果与固定值对象，用户入口不提供字符串解析；`ModelConfig` 只承载 `models.json` 缓存。OpenCode 的固定字段包括 config_file／executable／provider；Native 从 ProviderConfig 读取必填 provider id（固定为 `native`）、base_url／api_key_env 并映射到 chat completions 端点。解释器、客户端代码与依赖通过显式资源声明形成运行需求。Harness 与 exec 消费同一 AgentConfig；环境策略约束挂载、网络和原生会话，能力要求约束本次调用的执行条件。持久化采用 schemaVersion 5，保存普通字段、`harness.provider`（provider id、base_url、api_key_env）并把 harness 实现写成 `name` 字符串（如 `"opencode"`），不保存 `impl` 类型；`load`／`fromDocument` 接受可选 `impl` 与 `implementations` 映射，显式 `impl` 优先，否则用文档 name 在应用边界显式映射（如 `HarnessProducts.mapping()`）中解析，缺失或未知名称失败关闭，不反射导入；v1—v4 文档的非空 `gateway` 对象不含 provider id，加载／检查时明确失败并提示改写为 schema v5 `harness.provider`；`gateway: null` 仍可读取其他字段。旧 v1／v2／v3 文档没有 impl name 时仍需显式 `impl`，旧 `name`／`activeHarness` 不用于选择执行类，模型不持久化。目标 API 只暴露单 harness，不再暴露多组。

### 2.2 当前优先级与管理面

当前优先级是：本次显式调用覆盖；cfg.harness.environment 覆盖 root common；特殊路径环境变量覆盖对应命名路径。运行时环境按 root common → cfg.harness.environment → 本次 run environment 合并，后者覆盖前者。Agent 配置创建时，OpenCode 的 `OPENCODE_CONFIG`、`OPENCODE_DB` 和 PWD 相对路径按显式装配提供的 Agent 配置目录解析，结果保存为固定字段或 options；数据库 `:memory:` 保留原生含义。显式 projectDirectory 高于配置工作目录。单次消息和常驻文本不写全局 JSON。

AgentConfig 验证路径、单 harness 结构、固定 exec 字段、executable／provider／config_file／environment 的类型与形状，以及 options 字典形状；`harness.config_file` 的相对路径按 Agent 目录解析，无 Agent 目录上下文时拒绝相对路径，AgentConfig 只保存锚定后的绝对路径。Builder 只赋值并调用这套静态校验。校验分层：`AgentConfigBuilder.validate()` 组合配置并调用 `Harness.validate(cfg)`；`build()` 先调用 `self.validate()`，再返回静态 AgentConfig。`Harness.validate(cfg)` 是唯一静态校验入口，依次包含 validateConfig、Provider 契约（`providerRequired`／`providerId`，第三方 adapter 只声明字段）、受保护 `_validateFixedConfig`（模型／provider 一致性与 transport 等产品专属跨固定字段规则）、config_file／executable／options 的安装语义与存在性；Agent 构造只调用 `builder.build()`，再以 `cfg.harness.impl(cfg)` 实例化；Harness 构造自动复用同一入口；run 校验资源可用性、模型／能力／会话兼容性。模型是构造期固定值：`AgentConfig` 只公开 `model()` 读取；`Agent(builder)` 构造时调用 Harness 模型发现并验证配置模型，静态 document 不保存模型；构造后不存在运行期切换或刷新入口。pipeline 在构造前把配置模型写入 builder，见 2.1。OpenCode 每次执行和 Native 每次请求都读取 `cfg.model()`；Native 缺少模型时在运行前失败，reasoning 映射为请求的 `reasoning_effort`，是否支持由 provider 响应决定。Native 的 executable 选择 Python transport 解释器：未设置时使用当前进程 `sys.executable` 及其 `sysconfig`；固定自定义解释器时在构造期以 10 秒超时探测目标解释器的 `sysconfig`（stdlib、platstdlib、LIBDIR、LDLIBRARY 等），标准库与动态库资源来自目标解释器，探测失败以 RuntimeError 明确失败。config_file 读取只读 Native options JSON 作为 residual options 的底层，options 覆盖同名项；provider 只从固定字段读取。Harness 子类以 configSchema/validateConfig 提供 residual options 声明；基类 validate 按 cfg.harness.impl 分派这些产品规则并统一静态校验。pipeline 按应用配置的来源与优先级提供值，设置面直接从子类读取产品规则。

配置界面按所有权分为 Agent 区与 OpenLibr 区：Agent 区读取 Agent 自有 `config.json`、`models.json` 和 `contexts/`，OpenLibr 区只读取业务 Config 与默认 model 选择。模型选择由 OpenLibr 保存，下拉选项只来自 Agent 的模型发现缓存，页面不能手工添加模型；reasoning 仅是展示／执行参数，不参与该选择，context window 当前不提供。Agent 配置存在 ProviderConfig 时，默认 model 的 provider 必须与 `harness.provider.provider` 一致；Native 的 provider id 由 Agent 配置固定为 `native`，OpenCode 未配置 Provider 时按原生配置语义处理，不一致在保存时以 422 拒绝。pipeline 在构造 `Agent(builder)` 前用该选择覆盖 builder；`Agent` 构造时验证配置模型属于模型发现结果；`AgentConfig` 只公开 `model()` 读取，构造后固定，切换模型需构造新 Agent。executable 指定程序路径（Native 中为 Python transport 解释器），config_file 指定原生配置文件（Native 中为只读 options JSON），provider 指定 provider id、受控 HTTP 端点与可选 api_key_env，agent 指定 replace 模式使用的原生 Agent 配置名称，promptMode 决定提示词交付方式，permissions 定义原生工具权限；产品 residual 选项放在 HarnessConfig.options。应用配置界面见 LibView 设计第 11 节。

settings 的根 writable 判断配置能力及运行锁／checkpoint 保护，library.writable／blockedReason 单独判断库操作能力。未配置或损坏的旧库不阻止无关设置保存；新安全路径可以替换旧坏库指向且旧资源原样。显式清空已有库仍拒绝；未编辑原本 null 的库路径允许保存通用设置。库原文变化时必须校验新路径，不能因 symlink 别名 resolve 相同而跳过。

### 2.3 workflow 的实际隔离

业务装配把知识库、配置、state、日志、adapter 配置/上下文仓库、原生会话数据库和配置文件注入保护根，工作区只读。模型工具仅访问本次明确授权的材料与资源。保护根由应用装配方确定，exec 消费路径约束。

预检拒绝素材与可写资源重叠，绑定目标遵循绝对路径及 HOME／WORKSPACE／RUN 占位规则。exec 在实际投影时再次检查源和目标，禁止用户挂载、素材、工作区或任务元数据暴露任何保护根或祖先。原生 requirements 只允许精确声明的必要资源例外，不开放其整个父目录。

SQLite 的 WAL／SHM／journal 需要专用 state 父目录；只允许已声明文件及其旁文件，未知文件、子目录或 symlink 均拒绝。原生配置按文件挂载，不开放父目录。workflow 只投影本次素材和显式声明的客户端资源，不挂载整个仓库。workflow 策略通过 `ClientResources.readOnlyPaths()` 声明解释器、库以及 `openlibr.agent`／`openlibr` 包目录，`clientPythonPath` 声明子进程所需的包父目录；exec 不再按源码位置自动推断。

素材按 add 引用目录只读投影；纯文字写到同一素材根下。Agent 不直接挂载知识库，知识内容只经受控查询读取。事实依据应用后内嵌 fact.jsonl，派生自由正文在 deriv.jsonl，不另建经验材料文件树。

### 2.4 Agent 接入

应用装配提供 AgentConfig 与本次上下文，单次执行控制由 context 承载；业务模板由应用按任务需要组合，controller 留在应用侧。

| 责任 | 接入方式 | 不变量 |
| --- | --- | --- |
| pipeline 用 Config 构造 Agent | 转换为单 harness AgentConfig、环境策略与资源声明，再构造 Agent(builder) | 上游处理通用配置、上下文与执行控制；应用管理知识库、日志和业务恢复记录 |
| runner 准备本状态调用 | 每状态通过 agentFactory 创建 Agent，再 newContext，设置授权稳定来源；通过 context setter 设置 environment／cancellation／requiredCapabilities；prompts 组合 startup/finish 消息，调用 run(context, message) | 一次业务状态调用内持续处理阶段和工作项；同一状态复用该 Agent，状态推进后创建新 Agent |
| 来源与消息组合 | runner 选择来源；prompts 组合正文；AgentContext 资源记录保存来源与修订 | 业务语义由下游解释，正文来自 prompts 资源 |
| 建通道前生成 runner invocationId | 用于 channel 与日志；runner 持有该调用的作用域，并将返回结果关联到同一身份 | channel、执行事件与观测使用同一 runner 业务提交身份；上游 Agent/Harness 不持有运行 id |
| 每状态一次 Agent 调用，内部多次 task 往返 | 在同一会话内继续 task 交互；状态推进后由工厂创建新 Agent，不复用上一状态的实例 | 一个业务状态由一次 Agent 调用承担；当前对象或阶段切换时不重启模型 |
| workflow 使用本模块的任务消费通道 | 继续使用 `task --get` / `task --set` 与 WorkflowChannel | 业务成功仍要求运行正常、stateComplete 与 stateEndConfirmed，不靠最终文本判断 |
| runner 构造 WorkflowChannel、CLI 入口与业务环境 | 这些由应用拥有；Agent 接收已声明的入口数据、能力要求与环境 | 上游处理通用配置、上下文与执行控制；action、知识类型与业务授权由应用解释；客户端与解释器由应用显式投影 |
| 会话与上下文保存 | 业务状态间新建实例；loadContext 只读取已保存实例；调用方通过 saveContext 显式保存对话，业务进度从 checkpoint 恢复 | 不自动保存、不默认跨状态恢复含旧派生的历史；saveContext 与 tokenUsage 在 Agent 运行中拒绝；共享 adapter 的并发保存仍有竞争，调用方须自行串行化 |

上游 API 见 AGENT 2—5。新增 adapter 继承 Harness；应用边界用显式导入的具体类映射把 Agent `config.json` 中的 `harness.impl` 名称绑定到 Builder，Harness 不提供产品目录或注册表，也不使用已删除的 `resolve`／`assembleWith`／`implementations()`。Harness 切换需重新构造 Agent，运行中不切换；业务 action 决定任务和权限。业务活动顺序、taskId 绑定、授权与 checkpoint 以 DESIGN 为准。

## 3. OpenLibr 的上下文与任务投放

### 3.1 常驻与启动

通过 AgentContext.setAlwaysOn 固定 system、状态内稳定的 auxiliary／工具文本和显式授权背景；run 的 message 承载下游已组合的本次启动说明。启动时的 action／item／权限记录为快照，当前值以 task 返回为准。method 与 boundary 随 WorkflowTask.instruction 交付，不进入常驻区。

来源、修订与读取范围通过上下文资源记录和下游提示词引用表达。原生指令载体由具体 Harness 的 serializer 实现，支持范围由子类声明。正文、引用和背景的可用范围由 controller 授权。

### 3.2 阶段性材料范围

| 活动 | 可读范围 |
| --- | --- |
| 事实暂定标签、问题发现、标签重组 | 标签、事实、关联、必要原始材料；禁止派生正文、标题、cue、摘要、转述与含相关内容的历史 |
| 重组完成后的派生维护 | 首次加载相关旧派生，附事实与重组结果；先内容后标签 |
| 事实后置维护 | 事实、新标签与必要后置认识；先标签后描述 |
| 检索 | 可读两类，区分观察与解释并回溯事实 |

controller 决定阶段与授权；过滤覆盖初始上下文、列表、按 id 查询、全文／向量召回、索引、文件工具、shell 和历史恢复。事实可编辑 conclusion 不等于固定观察，不新增认识字段遮盖。不能把旧派生改名为背景或摘要带入早期阶段，也不能让模型自行解除禁读。

### 3.3 装载与上下文上限

通用 full／excerpt／reference 规则见 AGENT 4.2。业务来源先按阶段选定，再经严格资源解析。路径和目录索引用于定位，full/excerpt 交付相应正文。经验化处理需要完整的迭代材料；必需内容无法容纳时报告失败并保留已消费工作。

上下文上限涉及原生附加提示、常驻区、任务消息、工具往返及输出预留。tokenUsage 委托 Harness serializer，可靠计数覆盖托管输入，未知返回 None；tokenUsage 在 Agent 运行中拒绝（使用空闲锁）；原生隐式内容的占用由产品决定。常驻来源冲突、重复或解析失败时，错误须定位到具体来源；原生自动加载的项目指令也需纳入接入核验。

### 3.4 启动提示词与任务说明

`openlibr/prompts/` 是 **OpenLibr 业务提示词** 正文与组合入口的唯一归属。上游执行包的通用系统／工具指导由上游提供，上游不读取该目录。各类资源的使用位置如下：

```text
AgentContext 的常驻段（section=alwaysOn）：
  prompts/system.md
  prompts/auxiliary/<file>.md（稳定的 CLI／工具说明）
  显式授权的背景来源

本次 run message（下游 prompts 组合）：
  prompts/startup.md 或 prompts/finish.md
  由下游 prompts 使用 runner 提供的结构化启动数据组合

WorkflowTask.instruction：
  prompts/tasks/<action>.md
  prompts/methods/<file>.md
  prompts/boundaries/<action>.md

WorkflowTask.details／backend 数据：
  activity、action、item、scope、当前派生读取与修改权限
```

正文都来自资源文件；prompts Python 只读取、映射、组合，不硬编码任务、方法、边界或工具说明。9 个 action 映射到 8 个方法文件；retag.md 由 tag_derived 与 tag_facts 共用，由当前 action 的任务和 boundary 限定阶段。不新增任务类、权限类或平行 schema。调用方原文、证据和标签保留原语言。

格式示例、details、字段约束与校验由 controller／CLI 持有。details 保持字符串元组，终端以“范围”呈现并包含权限行；当前权限以 task 返回值为准。

### 3.5 装配职责

runner 选择已授权来源、当前阶段与启动数据；prompts 读取 startup/finish 资源并组合正文，runner 通过 AgentContext 的公开接口设置稳定来源，再将已组合消息传给 run。Agent 每次 run 直接传入 context，不维护可切换的当前 context，也不提供 Agent 级 eject；loadContext 只读取保存快照，Harness 只在内部运行入口持有引用，不存在公共 load／eject。saveContext 在 Agent 运行中拒绝（使用空闲锁）；同一 adapter 被共享时仍有并发保存竞争，调用方须自行串行化。业务组合由下游 prompts 提供，正文与资源的内部存取由 AgentContext 管理。详见 AGENT 4。

必需来源、UTF-8 普通文件、修订与明确摘录范围在请求前校验，symlink 和非法来源报错。每条显式输入都须有明确的装载结果。finish-only 根据 checkpoint 的状态完成记录创建精简 context，包含 system、完成说明与稳定辅助；业务材料可见范围按当前阶段重新授权。

每个业务状态由工厂创建一个 Agent。runner 以 activity 为状态边界调用工厂，action 变化只更新状态内阶段，不重建 Agent；同一状态内的多个 task 往返和 finish-only 使用该实例。activity 推进后旧实例不再承担后续状态，下一状态由工厂创建新的 Agent。Agent 本身不保存业务进度，也不决定状态推进。

### 3.6 逐调用的任务与 CLI 契约

| Agent 状态 | action → 方法 | 同一调用内推进 | 派生读取 |
| --- | --- | --- | --- |
| 初始化经验 | prepare_input → ingest；tag_fact → tag | 先整理事实再贴暂定标签；已有事实跳过创建 | 禁止 |
| 经验质疑 | judge_current → question | 每次提交返回下一待查事实，只有标记标签的 Primary 关联扩展队列；队列清空后确认完成 | 禁止 |
| 先验知识重组 | reorganize_tags → reorganize；edit_derived → maintain_derived | 先应用重组或 noChange，再交付派生维护任务 | 重组前禁止，应用后开放 |
| 经验再标签化 | tag_derived／tag_facts → retag | 派生关联先于事实新标签 | 允许 |
| 事实描述维护 | edit_description → maintain_factual | 更新事实共有可编辑字段，固定事实不变 | 允许 |
| 检索 | compose_answer → retrieve | 最终回答提交一次 | 允许 |

`_METHOD_BY_ACTION` 只提供 action 到方法文件的映射，不授予阶段权限。controller 通过 `WorkflowController.expectedDerivedVisible`／`validateStagePermissions` 唯一确定合法阶段与派生可见性；缺失来源、非法阶段或权限不一致时在消费和启动前失败关闭。

同一 Agent 换阶段时，提交响应携带新 WorkflowTask，其 instruction 包含该 action 完整方法与边界。nextTask 与随后 task --get 是同一快照；旧回执不可变。finish-only 只保留 system、完成说明与稳定辅助，不重发材料或方法。

经验 id 可省略，工厂按 title 请求 graph 分配；显式 id 原样使用。Agent 不计算 id，controller 不维护分配器，引用 DATA 的 graph／工厂接口。

质疑循环期间，runner invocationId、AgentContext 与当前 Harness 保持不变；原生会话定位标识保存在 context 中，不用于推进任务。当前经验、计时和已查／待查数随 CLI 响应更新；入队、去重、出队在请求路径即时消费，不能等 Agent 返回才处理。每个状态建立 WorkflowChannel。跨状态要求执行状态为 succeeded，并满足 stateComplete 与 stateEndConfirmed；任意中间提交都不足以推进。

权限可以细化到状态内的阶段。标签重组已消费并应用或确认 noChange 后才开放派生读取；同次运行不重建 Harness 或上下文、不扩大库文件挂载。开放派生后不回到本轮标签重组或质疑。禁读阶段不能恢复含派生的旧会话。

提交按当前任务即时校验，失败返回具体问题供原会话修正；有效提交消费后返回下一项／阶段／完成。校验失败不消费、不出队；旧 taskId 的重复请求重放缓存，不重复消费。会话后续失败保留此前判断与修改，不把当前未完成项记为已查，不追加 LLM 自检。

## 4. 运行期间的任务协议与 CLI 交互

### 4.1 操作范围

| 子命令 | 面向 | 职责 |
| --- | --- | --- |
| `add "..." [PATH ...]` | 调用方 | 文字素材与只读引用文件／目录，启动更新 |
| `add --merge EXP-ID...` | 调用方 | 整理已有经验，不混用文字素材 |
| `ask "..." [PATH ...]` | 调用方 | 结合只读参考文件／目录检索并返回摘要和引用 |
| `config` | 初始化 | 初始化配置并显示位置 |
| `task --get`／`task --set JSON` | Agent | 获取当前任务／提交答案，获得后续任务 |
| `seek --tag [TAG]`／`seek --exp ID` | Agent | 列出标签、按名称查询标签或按 id 查询经验 |
| `hist [N]`／`trace HASH` | Agent | 历史查询与选择只读历史视图 |
| `chat` | 集成调试 | 通用 harness 调用；不属于知识 workflow |

调用方业务入口为 add／ask；精确 CRUD 使用 DATA 的库接口，不另开 CLI。两者共用材料通道：首个位置参数为文字／问题，第二及后续位置参数为已存在的绝对路径，parser 自动区分普通文件和目录，不使用 `--file`／`--dir` 材料参数。相对路径、不存在的路径、素材及祖先或目录内 symlink、设备与套接字等非普通文件直接报错，不跟随或静默跳过。单文件按其精确路径只读挂载，不开放父目录；目录按目录只读挂载，启动材料列出路径及目录索引，不自动读取正文。挂载共用 pipeline 的隔离校验并由 exec 落实，不能重叠受保护资源或可写区域；知识库仍只通过 CLI 读取。目录请求清单含实际普通文件的相对 path、size、sha256；单文件记录自身 path、size、sha256，均参与请求身份核对。`ask` 的附件只服务本次只读检索，不写入知识库；`add --merge` 不接收素材路径。seek／hist／trace 按当前阶段过滤，历史不恢复旧权限。

不提供 help 子命令。`openlibr --help` 显示带说明的顶层命令清单及常用示例；具体命令帮助如 `openlibr add --help`。直接运行 `openlibr` 时初始化或读取配置，显示顶层帮助及实际配置文件位置。显式帮助不读取或创建配置，帮助经统一终端出口按无颜色的普通文本原样显示，不进行 YAML 字符串序列化。旧的多组选择命令已移除。

`add --help` 与 `ask --help` 在参数帮助之后，分别原样附上 `openlibr/prompts/caller-add.md`、`caller-ask.md` 的英文调用方指导，与 CLI 帮助语言一致；调用方原文、证据和名称仍保留原语言。指导说明事实与解释的区别、带条件的提问／经验提交、精确材料授权及结果的适用性，不要求调用方预先归类、得出通用结论或承担内部管理员任务。正文只保存在 prompts 资源中，通过现有资源读取机制交付，不进入内部 Agent 的常驻上下文，也不授予业务权限；其他命令帮助不附加这两份指导。指导由 add／ask 子 parser 实例持有，只在该命令格式化帮助时读取；顶层、查询或无关命令的帮助不读取这两份资源。必需指导资源缺失时，帮助报错且 stdout 不留下部分输出。

仅无任何参数的 `openlibr` 在帮助前显示由 pyfiglet 生成的 ASCII 标题，随后同一行显示版本和简介“Facts first. Knowledge that evolves.”。源码目录从自身仓库的 `v` 前缀版本标签读取版本，可附距标签提交数、提交短哈希和 dirty 标记；无标签时显示 unreleased。发行包由 setuptools-scm 从 Git 标签生成版本，脱离源码仓库时从包元数据读取，不依赖调用方工作目录。显式帮助、带参数入口和各子命令不显示标题，不污染业务结果。

所有 handler 返回已有实例，包括 WorkflowTask、SubmissionResult、WorkflowResult、AgentResult、Config；不 print、不拼排版、不 safe_dump。单命令也是长度 1 的执行链，唯一终端出口先完整序列化再写一次 stdout。任何段失败统一写 stderr、非零退出，标明段索引、命令、具体问题，stdout 不留部分成功结果。

业务输出用 YAML／平实文本，不用 JSON。YAML 不强制为所有键和值加双引号，必要引用仍由序列化器保留以避免改变内容类型。JSON 仅用于明确标注的提交格式示例；task 示例须声明为 JSON 字符串。答案提交仍为 JSON，本机 HTTP、JSONL、日志和 config.json 仍使用内部 JSON。channel 只编码实际对象，runner／controller 不导入 YAML、不缓存终端文本，不新增通用 Command 基类／框架、命令注册表、执行框架或展示属性。

ask 的输出为 abstract 和 reference 数组，每项引用含 id、title、cue；适用条件和缺口在 abstract 中说明。compose_answer 提交同结构 JSON，task 接收与 ask 最终 YAML 是不同输出。字段见 DESIGN 5.4。初步贴标签的提交不意味着批准全部 graph 写入。

CLI 的输入解析、分派和调用生命周期由 CliApplication、CliParser、TerminalOutlet、WorkflowClient、WorkflowInvocation、ChatInvocation 六个对象协作完成；_Parser 是 CliParser 使用的私有 argparse 子类型。各对象的职责如下。

- `CliApplication`：持有本次 argv／环境快照，执行显式 if/elif 分派、退出／错误翻译和命令编排，并负责版本／banner 呈现；chat 在 Config.load 后由它打开并关闭顶层 RunLog。模块级 `main(argv)` 为薄包装函数。
- `CliParser`：持有 argparse 树、材料路径校验回调、全局选项拆分、查询链语法与校验、链式帮助拒绝、查询错误段定位和命令推断；查询链解析结果保持 `list[dict]` 段描述，不包装为任何执行对象。
- `_Parser`：只实现 argparse 帮助／错误行为，并按命令懒加载 epilog 来源；add／ask 的调用方指导由对应子 parser 实例持有，仅在该命令格式化帮助时读取。它不写 stdout／stderr。
- `TerminalOutlet`：唯一 stdout／stderr 出口，只把已有 WorkflowTask、SubmissionResult、WorkflowResult、AgentResult、Config 等实例投影为 YAML／文本，并把 YAML 序列化失败转换为 CLI 自有异常；不做业务判断、不推进队列、不改写回执。
- `WorkflowClient`：持有 task／query 的环境快照、HTTP 访问和 taskId 绑定行为；`taskGet()` 返回 WorkflowTask 或已完成 SubmissionResult，`taskSet(payload)` 返回 SubmissionResult，`runQuery(chain)` 的 chain 是 `list[dict]` 段描述、返回查询结果 dict，不返回 QueryChain 对象。
- `WorkflowInvocation`：持有 add／ask 的 config／request／run 与 prepare／bind 生命周期；`prepare()` 在打开 RunLog 前完成资源校验并缓存已解析材料和请求 key，`bind(run)` 接收顶层运行，之后由 `runAdd()`／`runAsk()` 与 controller／runner／finalize 协作并返回 WorkflowResult。
- `ChatInvocation`：持有 chat 的配置、上下文装配、Agent 调用和结果收尾，并在 `CliApplication` 已打开的 RunLog 作用域内发布阶段，返回 AgentResult。

`openlibr/cli` 不保留模块级私有 `def _xxx()`；稳定的公开模块级名字仅限 `main`（main.py）、`runAdd`／`runAsk`（workflows.py）、`taskGet`／`taskSet`／`runQuery`（knowledge.py），它们只做薄委托或适配。

```mermaid
classDiagram
    direction TB
    class CliApplication {
        +argv : Sequence~str~
        +environment : Mapping~str,str~
        +parser : CliParser
        +outlet : TerminalOutlet
        +run() int
        +dispatch() object
        -_translateError(error) _CliError
        -_versionBanner() str
        -_taskCommand(args) WorkflowTask|SubmissionResult
        -_add(args, config) WorkflowResult
        -_ask(args, config) WorkflowResult
        -_workflowOutcome(status) str
        -_chat(args, config, run) AgentResult|_CliError
    }
    class CliParser {
        -parser : _Parser
        +parse(argv) Namespace
        +formatHelp() str
        +splitGlobals(argv) tuple
        +inferCommand(argv) str
        +validateChainedHelp(argv) None
        +queryErrorLocation(argv) tuple
        +parseQueryChain(argv) list~dict~
        -_buildParser() _Parser
        -_validateMaterial(value) Path
    }
    class _Parser {
        -_command : str
        -_epilogSource : Callable
        +format_help() str
        +print_help() None
        +exit(status, message) None
        +error(message) None
    }
    note for _Parser "add／ask 子 parser 懒加载 callerGuidance epilog；不写 stdout／stderr"
    class TerminalOutlet {
        +write(value) None
        +writeError(error) None
        -_project(value) object
        -_render(value) str
    }
    class TerminalSerializationError {
        <<exception>>
        +problem : str
    }
    class WorkflowClient {
        +environment : Mapping~str,str~
        +taskGet() WorkflowTask|SubmissionResult
        +taskSet(payload) SubmissionResult
        +runQuery(chain) dict
        -_request(path, body) dict
    }
    class WorkflowInvocation {
        +config : Config
        +request : WorkflowRequest
        +run : Optional~RunLog~
        +materials : List~Path~
        +requestKey : str
        +prepare() WorkflowInvocation
        +bind(run) WorkflowInvocation
        +runAdd() WorkflowResult
        +runAsk() WorkflowResult
        -_runUpdate(materials) WorkflowResult
        -_run(materials) WorkflowResult
        -_runController(controller, materials) WorkflowResult
        -_publishFinalizing(phase) None
    }
    class ChatInvocation {
        +args : Namespace
        +config : Config
        +log : RunLog
        +agent : object
        +run() AgentResult|_CliError
        -_prepare()
        -_settle(result) AgentResult|_CliError
    }
    class RunLog {
        <<external>>
    }
    class Config {
        <<external>>
    }
    class WorkflowResult {
        <<external>>
    }
    class AgentResult {
        <<external>>
    }
    class WorkflowTask {
        <<external>>
    }
    class SubmissionResult {
        <<external>>
    }
    class AgentContext {
        <<external>>
    }
    CliApplication --> CliParser : 解析 argv／查询链
    CliApplication --> TerminalOutlet : 所有输出
    TerminalOutlet ..> TerminalSerializationError : 序列化失败
    CliApplication --> WorkflowClient : task／seek／hist／trace
    CliApplication --> WorkflowInvocation : prepare／bind／add／ask
    CliApplication --> ChatInvocation : chat
    CliApplication ..> RunLog : 打开／关闭 chat 作用域
    CliParser o-- _Parser : 构造子 parser
    CliParser ..> _Parser : 构建／复用
    WorkflowClient ..> WorkflowTask : task --get
    WorkflowClient ..> SubmissionResult : task --set／完成回执
    WorkflowInvocation --> RunLog : checkpoint／阶段发布
    WorkflowInvocation ..> WorkflowResult : 返回实际业务结果
    ChatInvocation --> RunLog : 作用域内阶段／收尾
    ChatInvocation ..> AgentResult : 通用调用结果
    ChatInvocation ..> AgentContext : 上下文装配
    CliApplication ..> Config : config／workflow 入口按需加载
```

### 4.2 两类失败不能混用

格式错误在当前提交时拒绝，Agent 可当场修正；会话失败或缺少有效成果属于本次调用未完成，不进入下一状态。当前项提交成功可以立即消费，但只有状态工作完成并正常结束才推进。已接受的判断不会因后续会话失败而丢失。

本次成果须关联 runner invocationId、taskId 和程序持有的回执。结构校验复用 DATA／controller 约束，不追加另一模型做语义审查。来源检查确认可读性，结论的事实依据由经验记录中的观察与引用呈现。

### 4.3 应用接入时序

WorkflowChannel 由 runner 在 run 前建立。Agent 构造时持有 Harness 并完成模型发现；runner 在下游完成业务消息组合，Agent 在 run 时把调用方传入的 context 交给 Harness 内部运行入口，由它校验并管理引用，随后打开和回收本次 exec 作用域，见 AGENT 5。

```mermaid
sequenceDiagram
    participant U as OpenLibr 业务入口
    participant R as WorkflowRunner
    participant C as WorkflowController
    participant W as WorkflowChannel
    participant A as 上游 Agent
    participant N as Harness 本次运行内模型与工具
    participant T as Agent 侧 OpenLibr CLI
    participant K as KnowledgeLibrary
    U->>U: 配置与资源预检，取得锁，加载知识并建立基线
    U->>R: controller 与已装配 Agent，开始业务编排
    loop controller 尚未 finished
        R->>C: 取得任务、阶段授权及状态完成记录
        alt 状态已完成且结束已确认
            R->>C: advanceState；持久化失败则立即退出
        else 需要执行状态工作或未确认的收尾
        R->>R: 新建独立 context，选择常规或 finish-only 来源，由 prompts 组合消息；生成 runner invocationId（通道／日志）
        R->>R: 在 context 上设置 environment、cancellation、requiredCapabilities
        R->>W: 建立本次通道，绑定同一 runner invocationId 和 controller
        R->>A: run(context, 已组合消息)
        A->>N: 原子装载与兼容校验，内部运行入口打开逐次 exec 环境
        loop 同一业务状态的工具往返
            N->>T: task 请求或只读查询链
            T->>W: 本次身份、凭据、答案及 taskId／查询参数
            W->>C: task／submit／query
            C->>C: 检查当前阶段、范围、taskId 与缓存
            alt 查询
                C->>K: 当前或历史只读查询
                K-->>C: 领域实例与来源
            else 有效新提交
                C->>C: 即时校验与消费，形成候选状态和前后快照
                opt 本次有知识安装变更
                    C->>C: 经已绑定应用设施先发布提交 journal
                    C->>K: 安装受影响的知识文件
                end
                C->>C: 发布 checkpoint 后确认本项结果与下一任务
            else 已处理 taskId
                C->>C: 重放缓存，不重复消费
            end
            C-->>W: 实际结果、下一任务或具体拒绝
            W-->>T: HTTP 传输结果
            T-->>N: 唯一终端出口输出，原会话继续
        end
        N-->>A: 执行结束，运行资源已回收
        A-->>R: 最小 AgentResult（含本次新增 turns），runner 按已有调用作用域关联身份
        R->>W: 关闭本次通道，核对 fatalReason
        alt 运行成功且状态工作完成且无通道致命错误
            R->>C: confirmStateEnd，持久化完成确认
            C-->>R: 确认发布成功或具体持久化错误
            alt 确认发布成功
                R->>C: advanceState；持久化失败则立即退出
            else 确认发布失败
                break 恢复该写点的写前内存并结束本轮
                    R-->>U: 返回失败，保留已消费工作和 checkpoint
                end
            end
        else 运行失败、未完成或通道致命错误
            break 保留现场并结束本轮
                R-->>U: 返回实际失败／未完成，保留已消费判断和 checkpoint
            end
        end
        end
    end
    R-->>U: WorkflowResult
    opt WorkflowResult 表示整轮成功
        U->>U: 发布 finalizing / preparing_commit，再固定收尾 checkpoint
        U->>U: 发布 committing_knowledge，再核验或创建 Git 版本
        U->>U: 发布 confirming_commit，再登记版本凭据
        U->>U: 版本确认后发布成功，再清理 checkpoint
    end
```

失败分支立即结束本轮编排，不进入下一次循环；图中的循环只表达成功推进。模型正常退出不自动使状态完成，通道致命错误不得因通用运行成功而被忽略。恢复到 stateComplete 但未 stateEndConfirmed 时，本次选择 finish-only，不重做已消费工作。纯确认／推进的持久化失败恢复写前内存，不进入知识安装的 faulted 状态。Harness 的模型与工具循环、逐次作用域回收见 AGENT 5—6；查询对象管道规则见 4.7。

### 4.4 本次调用的任务通道

workflow 的 WorkflowChannel 由 runner 在调用 Agent 前建立，绑定本次 runner invocationId 和 controller，提供 `task --get`、`task --set` 和 `seek` / `hist` / `trace` 查询。它复用以下环境变量：

```text
OPENLIBR_SUBMISSION_URL
OPENLIBR_SUBMISSION_TOKEN
OPENLIBR_INVOCATION_ID
```

CLI 通过 `python -m openlibr task --get` 读取当前任务，通过 `python -m openlibr task --set '<JSON>'` 提交答案。通道核对身份、taskId 与 JSON，失败即时返回原 Agent；成功后返回下一任务或完成。HTTP 传输使用 JSON，终端输出 YAML／平实文本，提交答案使用 JSON。接收 JSON 不自动授予知识写入权。

可运行示例 `examples/workflow_states.py` 用 `WorkflowRunner` 为每个业务状态建立真实 `WorkflowChannel`，最小 controller 只实现任务的 taskId 绑定与消费；Agent 替身从 `context.environment()` 取得通道信息，使用与 CLI 相同的 `taskGet`／`taskSet` 客户端提交，展示同状态任务复用、推进后新建 Agent，以及提交被拒绝后在同一 taskId 上重试。它使用 dummy harness，不启动真实模型。


### 4.5 完成状态判定

`AgentResult.complete` 只表示运行成功。workflow 的业务完成还要求 `controller.stateComplete` 与 `stateEndConfirmed`；状态工作已完成但上次异常结束时，仅恢复收尾，不重做已消费判断。

| 执行状态 | complete |
| --- | --- |
| succeeded | true |
| failed／cancelled／unsupported | false |

格式检查在接收时完成，会话后只关联已有结果，不重跑校验或 LLM 审查。身份不一致是契约错误。

### 4.6 workflow 命令接入

controller 持有状态、任务、队列、已查、范围、回执、授权和进度；CLI 不保存这些内容。每个 invocation 建立独立 WorkflowChannel，凭据沿用当前回环命名；`OPENLIBR_TASK_FILE` 只保存 CLI 传输 taskId，不保存业务任务或队列。

task --get 选择新任务并更新绑定；同一任务或完成状态 GET 保留旧绑定。task --set 只发送答案 JSON，不更新绑定：未再次 GET 的重复 SET 重放旧 taskId 缓存，不消费下一项。GET 新任务后，即使答案 JSON 相同，也是新任务提交。旧 taskId 在本控制器及恢复后始终返回对应缓存结果。

task 路由即时校验、消费并返回后续工作；seek／hist／trace 的整条只读链只发一次请求。服务端重新校验类型、参数与请求时当前权限，实际领域实例在服务端段间传递，channel 只编码末端结果。缓存保存 SubmissionResult 实例，不保存 YAML 或 JSON 展示文本；终端统一渲染。

runner 在首次成功消费后以 `workflow_work_completed` 记录既有 SubmissionResult.text 的实际业务结果，归属消费前任务；仅保留短标题、资源定位、实际改动与质疑计数，不复制完整提交、正文或证据。状态完成事件 `workflow_state_completed` 在 confirmStateEnd 成功发布后写入，持久化失败不记完成，重复回执不重复记工作。必要业务记录不受普通日志等级过滤，也不成为新的提交回执或控制流依据。

checkpoint 在 state.json，同时包含观测和恢复数据。请求 key 含普通材料文件的相对 path、size、sha256，同路径内容变化也拒绝恢复。knowledge 是最近确认持久化的三份 JSONL 原文；reservedResourceIds 保存历史及本轮未提交删除的完整非 live 集合。运行时外部改写不能成为新基线。

安装前 journal 失败回滚当前提交；知识安装失败或安装后的 checkpoint 发布失败使本进程 faulted，task、查询及旧回执重放均阻断，只有新进程恢复才能继续。confirmStateEnd／advanceState／prepareFinalize／recordCommit 等纯 checkpoint 写点失败恢复写前内存，不安装知识、不进入 faulted。

恢复验证 checkpointDigest、请求和材料、知识基线，以及 activity／action／task、stateComplete、finished、derivedVisible、reservedResourceIds 的跨字段一致性。断损、外部编辑或不同请求均不覆盖、不清除现场。knowledge 的解析和 id 提取只调用 KnowledgeLibrary.parseContents／resourceIds 及图公开方法。

当前 controller、runner、channel、storage 和 CLI 已实现这些业务职责；三 JSONL 跨文件原子事务仍未实现。成功后 Git 只跟踪 tag.jsonl、fact.jsonl、deriv.jsonl，有变化提交一次，无变化不空提交；恢复按 Git clean／filter 后 blob oid 核验已有版本，支持 autocrlf 和 gitattributes。提交失败只补提交，已提交未清理的现场不重复造提交。完整字段和转换见 DESIGN 3.7、8。

CLI 的正常及恢复收尾使用同一状态发布入口：实际动作前发布 `finalizing` 与 `current.processingStage`，正常路径为 preparing_commit／committing_knowledge／confirming_commit，已有 finalize checkpoint 的恢复路径为 committing_knowledge／confirming_commit。后者从已校验请求的 finalize.result 取得最后业务位置和计数，不虚构初始化任务。发布失败不执行随后动作；提交或确认失败保留实际 phase 与 checkpoint。该元数据不传入已结束 Agent，不更改业务 activity／action 或知识读取权限。

### 4.7 只读查询的 `@` 对象管道与历史视图

`@` 是查询链内的实例传递，版本上下文随链保留；中间不打印或序列化，只在末端输出一次 YAML。规则同时适用于长度 1 的命令。

#### 解析与执行顺序

1. 只有 seek／hist／trace 进入查询分段；add 文字中的 @ 不切分。
2. 只有独立 argv token `@` 是分隔符；`--tag=@` 表示标签名 @。空段直接报错。
3. 全部段先用 argparse／Namespace 校验语法和相邻输入输出类型，任一段不合法则不执行任何段。不拼 shell 命令，不 eval 或二次 shlex。全局 --config 只在整条链前指定。
4. 从左至右传递实际 Tag、Experience 或版本上下文；末端统一渲染。提交 hash 不写进领域对象临时字段。

独立 @ 与 -h／--help 同时出现时，入口统一报所在段使用错误，不执行、不读配置；帮助单独调用。语法、类型、读取、执行与序列化失败均带段索引、命令和原因，stdout 不留部分结果。普通输入可修正，致命 I/O／内部异常停止当前 Agent。实现沿用函数、Namespace 与领域对象，不新增通用 Command 基类／框架、命令注册表、执行框架或 QueryChain 执行对象。

Agent 侧是薄客户端，整链一次提交 WorkflowChannel；服务端按当前阶段过滤，实例传递不经历 JSON／YAML 往返。HTTP 只编码最终结果与来源，Agent 不直接操作库 Git。

#### 段语法与类型可接性

| 段 | 上游输入 | 输出 |
| --- | --- | --- |
| `seek --tag` | 无或版本上下文 | `[{id, name}]` 标签列表 |
| `seek --tag TAG` | 无或版本上下文 | 按名称查找的 Tag |
| `seek --exp ID` | 无或版本上下文 | Experience |
| `trace HASH` | 无，只能首段 | 完整 hash 与历史 KnowledgeGraph 的版本上下文 |
| `hist [N]` | 无、Tag、Experience 或版本上下文 | 最多 N 条相关提交记录 |

Tag 终端视图含 id、name 和关联经验 id／title／cue；Experience 保留内容、依据，关联项为 tag id、name、relation、reason。列表只能作末端结果；trace 不能作末端，必须接 seek／hist。seek 不接受 Tag／Experience 输入；hist 后无列表接收方。禁读阶段关联查询仍只返回事实。

```text
seek --tag packing
seek --exp factual-example
trace 1a2b3c4d @ seek --tag packing
trace 1a2b3c4d @ seek --exp factual-example
seek --tag packing @ hist 3
seek --exp factual-example @ hist
trace 1a2b3c4d @ hist
hist 2
seek --tag=@                 # 标签名 @（@ 属于名称）
add "mail a@b"               # 普通文字
hist @ seek --exp example    # 类型错误，列表没有接收方
```

`seek --tag @` 是空段错误；`seek --tag @ hist` 是标签列表不能传给下游的类型错误，二者都在执行前拒绝。

#### 版本、历史与当前工作区

- trace 接受无歧义短 hash 或完整 commit hash，不接受 # 前缀，内部检查歧义与 commit 类型；显示前八位只是展示。
- 历史用 Git ls-tree／cat-file 读取三份 JSONL，只允许普通文件，拒绝 symlink、子模块或目录。不 checkout／reset，不替换当前 graph，不写 checkpoint、state 或业务字段。
- seek 默认读取运行中当前图，有上游版本则读历史图。hist 可按 Tag／Experience 筛选相关变更；版本上下文查询该提交及之前的全库变更，无输入从 HEAD 开始。
- N 为正整数，默认 1，含义是最多 N 个相关提交。沿第一父主线回溯，一个提交一条记录，多个可见变更放在同条；不相关提交不占条数。
- 每条固定为 `{commit: 前8, parent: 前8或null, changes: [...]}`。changes 项为 `{kind: "experience", id, change}` 或 `{kind: "tag", id, name, change}`，change 为 created／updated／deleted；不新增 commit8／parent8。
- 标签按稳定 id 追踪，改名为 updated；孤立标签保留，前后只被隐藏派生关联的标签不产生可见事件。
- hist 只读已提交历史，不把 dirty 内容合成提交。当前 seek 有未提交修改时标“未提交”，不能标成 HEAD。
- 历史仍按请求时当前阶段过滤，不恢复旧授权，也不授予旧版本写入权。
- 当前不存在的对象 seek 报不存在，不创建占位对象；先 hist 查旧提交，再 trace 查询。
- 删除记录给出身份、删除提交与删除前父版本。删除提交里对象已不存在，应 `trace <parent> @ seek ...`，不能以删除提交查询旧对象。
- ask.reference 仍只有 id、title、cue，不增加 commit；历史只作查询来源，不改变提交结构。

只有 seek／hist／trace 参与查询管道；add／ask／chat／task／config 不接此管道。查询不改变任务绑定、checkpoint、业务状态或提交格式。实现进度统一见 DESIGN 5.5。

## 5. 业务会话与恢复

禁读派生的早期活动不能复用含派生正文、标题、摘要等的原生会话，提示“忽略”或删除部分消息不能证明隔离。模型工具访问也须满足当前阶段。常驻指导启动时固定；同一状态内的新 action、权限和组织变化由 task 返回，不静默重写常驻区，也不重启 Agent。

同一请求重试从 checkpoint 恢复活动、队列、已查、标记和理由、scope、权限、回执与预留 id；校验材料、digest、原文和 Git 基线后才继续。不能仅凭 sessionID 恢复队列，不把未提交项计为已查。解析快照只用 storage 公开严格接口。已完成工作而未确认状态结束时只进入收尾路径；后置维护不向早期上下文补写，也不自动重新扩展标记。

通用上下文、产品会话兼容与保存边界见 AGENT 4、6—7。context id／productSessionID 仅定位对话；业务队列与权限由本应用的业务恢复记录（checkpoint）恢复。

## 6. 接入核验与历史证据

每个 harness 分别核验版本、系统／项目指令和自动加载、实际材料范围、首条／继续消息、工具权限、成果提交、产物、取消／错误、压缩与恢复。业务核验还包括早期派生禁读与重组后首次开放；各项支持情况以该实现的实际行为为依据。

实现覆盖包括业务提示词投放、task 即时消费与 checkpoint 恢复。AgentConfig/AgentContext 接入、显式仓库、Harness 生命周期及 serializer/tokenUsage 需要按 AGENT 第 2—7 节的接口与约束验收。Native 最小实现的真实模型验证待完成。

### 6.1 OpenCode 接入与既有验证

原生通用语义见 AGENT 6.1。OpenCode 执行位于 `openlibr/agent/harness/entry/opencode.py`，验证版本为 1.19.4。应用侧 Python 接口如下：

```python
from pathlib import Path
from openlibr import Config
from openlibr.pipeline import createAgent

config = Config.load()
agent = createAgent(config, projectDirectory=Path("project"))
context = agent.newContext().setEnvironment({"CI": "1"})
result = agent.run(context, "检查项目并报告结果")
```

CLI 示例为 `python -m openlibr --config FILE chat --help`，examples.opencode_chat 复用该入口。--work-dir／--session 是共同调用输入；产品设置经 Agent `~/.agents/adapter/config.json` 或本次 `--harness-option NAME=JSON`，如 promptMode=replace、permissions=allow。config 初始化 OpenLibr 业务配置，--config 指定该文件；Agent 配置独立位于 `~/.agents/adapter/config.json`。输出从 AgentResult 值快照获取。

OpenCode 的固定字段为 executable、config_file、provider；database、permissions、agent、promptMode、alwaysOnFile 来自 HarnessConfig.options 的 residual。模型是构造期固定值：`AgentConfig` 只公开 `model()` 读取；`Agent(builder)` 构造时由 `listModels()` 发现并验证配置模型，构造后不存在运行期切换或刷新入口，每次执行读取 `cfg.model()`；`ModelSpec.reasoning` 映射为 OpenCode `--variant`。未设置模型时 OpenCode 从原生配置选择模型。工作目录来自 cfg.paths.workspace，进程环境按 root common → cfg.harness.environment → 本次 run environment 合并；OpenCode adapter 的 `_configure` 仅在 host + inherit_home 时读取宿主 os.environ 并探测 XDG config／data，root／harness 显式 environment 覆盖宿主；`OPENCODE_CONFIG` 显式出现（含空值）不回退 XDG。首次 Agent 配置由应用显式使用 `AgentConfigBuilder` 和 `AgentConfig.saveTo(expectedRevision=None)` 创建（只在文件缺失时创建），把 config_file／database／alwaysOnFile 等显式设置写入 `~/.agents/adapter/config.json`；后续更新传当前 revision，冲突不覆盖。config_file 的相对路径按 Agent 目录锚定，不按进程 cwd。生产装配不调用 `Harness.prepare`，之后 pipeline 只读取该快照，Harness 不再次从 OpenLibr paths 现场推导。`protectedPaths` 接收同一份装配环境（不含本次 run environment，保护根属于安装配置）并据此给出 XDG config／auth 根；LibView 保存校验与 workflow 预检都走该契约。config_file 把 JSON／JSONC 交原生加载，不提取 provider 或读 auth.json。固定 executable／config_file 只从 HarnessConfig 固定字段读取，不接受旧 options 同名键。options.agent 默认 build；OpenLibr 的默认配置可选择 openlibr，这是下游产品设置。Agent 配置中的 `options.alwaysOnFile` 映射为运行 state，否则 AGENTS.md 写在 context。写入用同目录临时替换，不修改用户原生文件。

provider 固定字段把 provider.<provider>.options.base_url／apiKey 注入本次 OPENCODE_CONFIG_CONTENT，保留已有 provider 和其他选项；provider id 必填，`_validateFixedConfig` 在保存／构造阶段从 `cfg.model()` 取得构造期固定的模型名并要求 model.provider 与配置 provider 相等，不一致时失败关闭。`AgentConfig` 只公开 `model()` 读取；不存在运行期切换或刷新入口。模型缺失或 provider id 缺失时明确失败，api_key_env 从合并环境读取后移除该变量。provider 不改写原生 config file，也不读取 auth/session；未设置时完全交给 OpenCode 原生配置。pipeline 把显式 override 中的 provider 对象映射为 ProviderConfig，裸 URL 字符串不能确定 provider id 因而被拒绝。provider 是 provider 级配置：`listModels()` 在已有配置模型时应用同一配置，未配置模型时只能按原生配置发现模型，不读取 provider 凭据；因此配置模型必须出现在构造期发现结果中且与配置 provider 匹配，否则构造失败。该限制是构造期发现语义，不静默跳过，运行时仍要求模型并应用配置。

append 保留已有 instructions 并追加本次文件，不创建自定义 agent；replace 经 `OPENCODE_CONFIG_CONTENT` 更新选中 agents.<agent>.mode/system，保留其他内联配置及显式权限。两者不能清除原会话历史；每轮需重投完整常驻指导，若需彻底移除历史指导，应新建会话。

timeout 配置、chat --timeout 和 `--harness-option timeout=...` 均在输入校验时拒绝；版本探测固定为 10 秒，超时将本次运行标记为 failed。实际 opencode run 不传总超时；底层 ProcessRunner 支持有界操作的 timeout。模型服务请求超时和认证由原生配置处理，接入代码不修改全局 Git 配置，也不自动重试。

认证、插件和自定义 provider 由原生配置加载，其文件与依赖必须逐项显式投影，不能挂载整个 HOME。非交互 CLI 的 ask 请求被拒绝，需要明确原生 allow／deny。工具权限只提供额外限制，不能替代 exec 挂载边界。

历史实测记录保留：

- JSONC 配置接入成功，模型来自文件、认证由原生插件完成，无 Python 自定义认证头；工作区 `.agents/opencode-config-check/workspace`，数据库 `.agents/opencode-config-check/sessions/conversations.db`。
- append 回复以 CONFIG_APPEND_ALPHA 开头，并验证 `.openlibr/AGENTS.md` 是本次文本；replace 回复以 CONFIG_REPLACE 开头。该项测试验证文本交付，历史删除未在此项中验证。
- read 默认 deny、`**/allowed.txt` allow 时，allowed.txt 成功、denied.txt 的 read 事件为 error；该项使用项目相对路径规则，简单文件名或绝对路径规则的行为需分别验证。
- 在 `.agents/environment-live` 的 bubblewrap 隔离环境中，私有 HOME 启动成功，工作区文件可读、范围外 outside.txt 不存在，只读写入失败，允许目录写入成功；本机实测使用 cannbot 测试配置。
- 自动化覆盖取消、有界命令超时、原生异常、回调异常及无效产物的清理；私有 HOME 随运行变化并删除，持久 state 保留。namespace 不可用时明确 EnvironmentUnavailable，不静默 host。

上述记录对应所列版本和实测环境。原生历史归一化及 HTTP／SDK 传输属于待实现功能。

依据：[官方配置 schema](https://opencode.ai/config.json)、本机 version／run --help／debug agent，以及 [v1.19.4 run 源码](https://github.com/anomalyco/opencode/blob/v1.19.4/packages/opencode/src/cli/cmd/run.ts)。历史设计与接口分析见 [图源归档](others/originals/AGENT-UML-before-consolidation.md)、[接口方案](others/originals/AGENT-runtime-interface-proposal.md) 和完整原稿。

## 7. 文档归属与章节迁移

拆分前的完整 AGENT 原稿已原样保留于 `others/originals/AGENT-before-upstream-package.md`，其内容与 `4a44756` 的 AGENT 一致，包含独有接口、示例与实测。CLI 工具协议、示例和实测并入本文第 4、6 节，不另设平行 CLI 文档。

| 原 CLI 接入内容 | 本文去向 |
| --- | --- |
| 1 业务入口与全局设施 | 1—1.1 保留；1.2—1.3 增加模块责任与类关系 |
| 2 配置、构造与隔离 | 2.1—2.3 当前接口与资源声明；2.4 记录上游 Agent 接入 |
| 3 上下文与任务投放 | 第 3 节保留业务约束；3.5 记录来源选择与消息组合的分工 |
| 4 CLI／提交／查询 | 第 4 节作为运行期间的交互协议保留；4.3 明确 runner／controller／channel 与上游 Agent 的时序 |
| 5 恢复 | 第 5 节，继续区分业务 checkpoint 与原生会话 |
| 6 验证与示例 | 第 6 节，既有实测不作为新验收 |

DESIGN 保留活动和状态转换基线；WORKFLOW 负责下游模块协作与接口；AGENT 负责纯上游共同核心和扩展点；DATA 负责知识对象与存储。本文不新增业务状态、任务类型、权限协议或提交 schema。
