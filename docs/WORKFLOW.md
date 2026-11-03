# OpenLibr：Workflow 控制面与 Agent 接入

本文独立描述 OpenLibr workflow 模块：它怎样持有业务任务与进度、装配上游 Agent、在运行中消费判断并交付后续工作，以及恢复和收尾。CLI 是业务工具的交互载体，不是本模块的组织中心。系统业务原则及活动／状态转换以 [DESIGN.md](DESIGN.md) 为基线；通用执行 package 的 UML 见 [AGENT.md](AGENT.md)，知识模型与存储见 [DATA.md](DATA.md)。

**实现状态：** `openlibr.agent` 子 package 已承载 Agent、上下文、提交、上游 bootstrap、harness 与 exec；OpenLibr 通过 `openlibr.pipeline` 转换 Config 和资源声明后调用公开入口。`native` 最小 harness 已注册为可选，默认 harness 仍是 `opencode`。本文保留当前可运行接口和应用约束。旧 AGENT 的完整接口、图源和实测原文见 [拆分前原稿](others/originals/AGENT-before-upstream-package.md)，逐章迁移表见 [AGENT 8](AGENT.md#8-原稿保留与逐节迁移)。

阅读顺序：第 1 节看模块职责与 UML，第 2 节看执行装配，第 3 节看上下文和任务分发，第 4 节看运行期间的工具协议，第 5 节看恢复，第 6 节看接入证据。当前实现使用上游真实 `Agent` 与 `AgentInvocation`，应用通过 pipeline 完成 Config 转换和资源声明。

## 1. 业务入口与责任

调用方明确发起业务：提交文字与材料文件／目录、整理指定经验、按问题检索，或通过库 API 执行精确操作。程序不先让模型判断任意输入“是否需要 Agent”。调用方只需业务结果，不负责内部管理员的状态推进。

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

一个业务状态由一个 Agent 调用承担，状态内部可包含多个阶段和工作项；不按每条经验启动会话。chat 是通用调用与联调入口，不参与知识业务状态机。

### 1.1 全局设施的使用边界

Config、RunLog、知识库、业务 controller 与 checkpoint 属于 OpenLibr，不成为上游 package 的前置依赖。当前路径、默认 JSON、环境规则与日志生命周期见 DESIGN 8。

顶层业务入口拥有 `RunLog`；chat 由 `CliApplication` 在 Config.load 后打开并关闭顶层运行作用域，`ChatInvocation` 只在该作用域内发布阶段、调用 executor 和请求结果收尾；Python 调用方显式建立。一次 runId 可以包含多个 invocationId。Agent 与 Runtime 不打开或修改 state.json；运行日志不能作为提交回执。workflow runner 已记录任务消费、状态／阶段／对象计时和推进；Agent／Runtime／exec 内部事件尚未接入日志。

配置 GET 的 sourceRevision 绑定读取的原始字节。PUT 先检查 binding／请求 revision、验证候选 Config，再进入 `RunLog.maintenance` 的真实 state 锁，拒绝保留 checkpoint；`Config.save(expectedRevision)` 自行取得配置锁并在锁内复核，调用方不重复嵌套配置锁。库初始化／重置在外层配置锁内复核 revision，再取 maintenance 与同一 `.openlibr.lock`。maintenance 不创建运行、日志或 state，只允许建立锁及其父目录；活性采样不能代替真实锁。

### 1.2 模块责任与唯一业务基线

| 层面 | 本模块负责 | 本模块不接管 |
| --- | --- | --- |
| 业务控制 | controller 持有活动、阶段、任务、队列、已查、范围、权限、回执和完成记录 | 不让模型或 CLI 自行推进，不将业务状态放入上游 Agent |
| Agent 调用 | runner 按状态选择指导和材料，绑定调用身份、工具入口和运行约束 | 不拼装原生命令，不打开 Runtime 的沙箱，不实现模型循环 |
| 运行中协作 | channel 将任务、查询和提交交 controller 即时处理 | 不把最后一次通用回执当成业务队列，不等 Agent 返回后才消费 |
| 持久化与收尾 | 使用 storage 的公开知识接口和应用 checkpoint 设施；整轮成功后核验 Git | 不维护第二份 JSONL 解析，不扩大为跨文件原子事务 |
| CLI 交互 | 薄客户端和唯一终端出口，由 CliApplication／WorkflowClient／WorkflowInvocation／ChatInvocation 承载 task／seek 等实际业务工具 | 不建立通用 Command 基类／框架、命令注册表、执行框架、QueryChain 执行对象、CLI 任务数据库或平行 schema |

更新／整理活动图与状态转换见 DESIGN 3.3、3.5，检索状态见 DESIGN 5；本文说明这些规则如何由模块协作落实，不另定一套流程。DESIGN 3.7 的字段和答案结构继续作为协议基线，本节类图只表达对象责任。

### 1.3 控制面与上游 Agent 的类关系

图中的 workflow 类型均为已有类型；Agent 是上游公开类型，由应用 pipeline 构造后交给 runner。知识库与运行日志属于应用设施，均不进入上游 package。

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
            +materialDirectories : Tuple~Path~
            +workDirectory : Optional~Path~
            +pythonPath : Optional~Path~
            +run(agent, run) WorkflowResult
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
        +profile : Optional~ContextProfile~
        +assembler : ContextAssembler
        +run(message, controls) AgentResult
    }
    class KnowledgeLibrary {
        <<external>>
    }
    WorkflowRunner --> WorkflowController : 当前业务控制面
    WorkflowRunner ..> Agent : 每个业务状态的独立调用
    WorkflowRunner ..> WorkflowChannel : 创建本次通道作用域
    WorkflowRunner ..> WorkflowResult : 汇总实际业务结果
    WorkflowChannel --> WorkflowController : task／query／submit 路由
    WorkflowController --> WorkflowRequest : 本轮请求
    WorkflowController --> WorkflowTask : 冻结当前任务
    WorkflowController --> SubmissionResult : 缓存已消费回执
    WorkflowController --> KnowledgeLibrary : 公开知识与历史接口
    SubmissionResult --> WorkflowTask : 可选 nextTask 快照
```

Agent 不反向持有 controller 或 WorkflowTask。业务任务经下游已提供的工具入口交付，Agent 仅执行任务并返回通用结果；业务工具的控制面、客户端资源、授权和状态都由 OpenLibr 拥有。`run` 的 controls 是显式调用参数的缩写，不是新协议类。

## 2. 应用配置与执行装配

### 2.1 构造入口与所有权

| 接口 | 用途 | 所有权 |
| --- | --- | --- |
| `openlibr.agent.Agent(...)`／`openlibr.agent.bootstrap.bindRuntime(...)` | 构造已配置 Agent，或只取得返回全新 `HarnessRuntime` 的无参 callable | 上游执行 package |
| `openlibr.pipeline.createExecutor(config, name=None, *, projectDirectory, overrides, registry, assembler, environmentPolicy) -> Agent` | 复制应用 Config，转换产品设置、路径和环境，绑定 descriptor 与 assembler | OpenLibr 应用包装；返回上游 `Agent` |
| `validateWorkflowResources(config, materialDirectories, protectedRoot)` | 在打开 RunLog、读取知识和创建输入临时目录前预检 | OpenLibr 业务装配 |
| `createWorkflowExecutor(config, workDirectory, materialDirectories, taskDirectory, protectedRoot) -> Agent` | 注入业务保护、只读工作区和 `composeStartup` 回调，要求 sandbox | OpenLibr 业务装配；调用上游公开入口 |

CLI 的 workflow 预检由 `WorkflowInvocation.prepare()` 在打开 RunLog 前完成，并缓存已解析材料与请求 key；`createWorkflowExecutor` 仍在实际创建执行器、挂载材料和临时目录时独立复核隔离条件，这是执行边界的防御，不是第二套 CLI 所有权。通用 `Agent` 不读取知识库、不创建 controller；`library` 为 None 或不可读也可运行非知识管理任务。workflow executor 要求已配置知识库，不接受 host；这些业务要求留在应用包装，不写进通用 run。

应用负责从 Config 解析绝对路径、合并 common／产品环境，并将普通设置交给上游。上游不接收整个应用 Config、不反查其目录，也不为提交 CLI 自动挂载下游源码。`bindRuntime` 只返回 Runtime callable，不构造 Agent。

### 2.2 当前优先级与管理面

当前优先级是：本次显式调用覆盖；环境中 opencode 范围覆盖 common；特殊路径环境变量覆盖对应命名路径。`OPENCODE_CONFIG`、`OPENCODE_DB` 和 PWD 路径按 Config 目录解析；数据库 `:memory:` 保留原生含义。显式 projectDirectory 高于配置工作目录。单次消息和常驻文本不写全局 JSON。

descriptor 的 build 签名为 `build(settings, projectDirectory, overrides, environmentPolicy=None) -> HarnessRuntime`，不接收 Config。OpenLibr 的 `_openCodeSettings` 负责把 `harnesses.opencode`、环境、命名路径和工作目录转换为显式设置；registry 提供 register／get／descriptors，descriptor 提供 validateOptions，HarnessOption 包含 name、description、kind、nullable、choices 并执行 validate。拒绝重名、未知产品或不支持选项。

管理面按所有权分为 Agent 执行系统与 OpenLibr 应用；先选择 harness，只展示对应产品设置。日志、知识库及应用资源检查不随 harness 改变。model 是模型覆盖，executable 是程序位置，agent 是 OpenCode replace 的原生槽位，promptMode 是提示词交付方式，permissions 是原生工具权限。后三者不在普通表单编辑，但原值与底层 API／CLI 能力保留。详见 LibView 设计第 11 节。

settings 的根 writable 判断配置能力及运行锁／checkpoint 保护，library.writable／blockedReason 单独判断库操作能力。未配置或损坏的旧库不阻止无关设置保存；新安全路径可以替换旧坏库指向且旧资源原样。显式清空已有库仍拒绝；未编辑原本 null 的库路径允许保存通用设置。库原文变化时必须校验新路径，不能因 symlink 别名 resolve 相同而跳过。

### 2.3 workflow 的实际隔离

业务装配把知识库、配置、state、日志、原生会话数据库和配置文件注入 protectedRoots，工作区只读。保护根由应用装配方确定，exec 只消费路径约束，不知道哪些路径是事实或派生。

预检拒绝素材与可写资源重叠，绑定目标遵循绝对路径及 HOME／WORKSPACE／RUN 占位规则。exec 在实际投影时再次检查源和目标，禁止用户挂载、素材、工作区或任务元数据暴露任何保护根或祖先。原生 requirements 只允许精确声明的必要资源例外，不开放其整个父目录。

SQLite 的 WAL／SHM／journal 需要专用 state 父目录；只允许已声明文件及其旁文件，未知文件、子目录或 symlink 均拒绝。原生配置按文件挂载，不开放父目录。workflow 只投影本次素材和显式声明的客户端资源，不挂载整个仓库。`clientReadOnlyPaths` 声明解释器、库以及 `openlibr.agent`／`openlibr` 包目录，`clientPythonPath` 声明子进程所需的包父目录；exec 不再按源码位置自动推断。

素材按 add 引用目录只读投影；纯文字写到同一素材根下。Agent 不直接挂载知识库，知识内容只经受控查询读取。事实依据应用后内嵌 fact.jsonl，派生自由正文在 deriv.jsonl，不另建经验材料文件树。

### 2.4 当前 Agent 接入

应用装配和本次控制继续显式提供；通用调用不强制所有用户准备业务模板，也不把整份 Config 或 controller 塞进 Agent。

| 当前行为 | 接入方式 | 不变量 |
| --- | --- | --- |
| pipeline 用 Config 构造 Agent | 应用侧转换为明确 harness 设置、环境策略与资源声明，再构造上游 Agent；`createExecutor`／`createWorkflowExecutor` 是应用适配入口 | 上游不认识库目录、日志、checkpoint 或业务配置协议 |
| runner 每次构造 AgentInvocation | 经 Agent 的统一输入规范化提供本次消息／显式启动来源及控制值 | 一套装配与执行逻辑，不维护两套 workflow |
| profile 只声明稳定来源 | 本次 startupSource 与 startupData 单独传入，`composeStartup(template, data)` 回调由应用在构造 assembler 时绑定 | runner 只选择来源和数据，assembler 产生 blocks／manifest；业务正文不写进 runner |
| 建通道前生成 invocationId | 原样交给 Agent 的显式调用身份入口 | channel、Runtime、观测与结果关联同一身份，不在上游再次生成 |
| 每状态一次 Agent 调用，内部多次 task 往返 | 原会话内继续 task 交互；复用配置不默认跨状态续历史 | 一个业务状态由一个职责调用承担，当前对象／阶段切换不重启模型 |
| workflow requireSubmission=false | 继续使用本模块的任务消费通道，而非通用 SubmissionChannel | 业务成功仍要求运行正常、stateComplete 与 stateEndConfirmed，不靠最终文本判断 |
| runner 构造 WorkflowChannel、CLI 入口与业务环境 | 这些由应用拥有；Agent 只接收已声明的入口数据、能力要求与环境 | 上游不认识 action、知识类型或业务授权；客户端与解释器由应用显式投影 |
| AgentInvocation 作为高级入口 | 规范化进入同一 Agent 执行路径，不作为日常业务 API | 不长期维护“简单／高级”两套 workflow 或两套校验 |

上游 Agent 的 API、输入冲突与会话语义见 AGENT 2.4—2.6。接入只改变调用和装配接口，不改变 DESIGN 中的活动顺序、taskId 绑定、授权或 checkpoint 协议。

## 3. OpenLibr 的上下文与任务投放

### 3.1 常驻与启动

AlwaysOnContext 只固定 system、状态内稳定的 auxiliary／工具文本和显式授权背景；StartupMessage 是当前调用的任务消息。启动 action／item／权限只是快照，当前值以 task 返回为准。method 与 boundary 随 `WorkflowTask.instruction` 交付，不重复进常驻区。

来源和修订伴随 ContextPlan／ContextManifest。原生指令载体由具体 harness 实现；“始终有效”不代表所有产品都有同名参数。正文、引用和背景不会因为进入常驻区就变成授权。

### 3.2 阶段性材料范围

| 活动 | 可读范围 |
| --- | --- |
| 事实暂定标签、问题发现、标签重组 | 标签、事实、关联、必要原始材料；禁止派生正文、标题、cue、摘要、转述与含相关内容的历史 |
| 重组完成后的派生维护 | 首次加载相关旧派生，附事实与重组结果；先内容后标签 |
| 事实后置维护 | 事实、新标签与必要后置认识；先标签后描述 |
| 检索 | 可读两类，区分观察与解释并回溯事实 |

controller 决定阶段与授权；过滤覆盖初始上下文、列表、按 id 查询、全文／向量召回、索引、文件工具、shell 和历史恢复。事实可编辑 conclusion 不等于固定观察，不新增认识字段遮盖。不能把旧派生改名为背景或摘要带入早期阶段，也不能让模型自行解除禁读。

### 3.3 装载与上下文上限

通用 full／excerpt／reference 规则见 AGENT 4.2。业务来源先按阶段选定，再交 resolver；路径和目录索引不是已读正文。经验化需要的完整迭代材料不能静默摘要；当前没有已确认的分批经验化协议。必需内容无法容纳时报告失败，不预算门禁、不裁剪、不等待资源补充。

上下文上限涉及原生附加提示、常驻区、任务消息、工具往返及输出预留，不预设 tokenizer 或估算协议。常驻来源冲突、重复或解析失败应定位具体来源；原生自动加载的项目指令也需纳入接入核验。

### 3.4 启动提示词与任务说明

`openlibr/prompts/` 是 **OpenLibr 业务提示词** 正文与组合入口的唯一归属。上游 package 自身的通用系统／工具指导由上游拥有，不反向读取这里。当前资源投放如下：

```text
AlwaysOnContext：
  prompts/system.md
  prompts/auxiliary/<file>.md（稳定的 CLI／工具说明）
  显式授权的背景来源

StartupMessage：
  prompts/startup.md 或 prompts/finish.md
  使用 runner 提供的结构化 startupData 组合

WorkflowTask.instruction：
  prompts/tasks/<action>.md
  prompts/methods/<file>.md
  prompts/boundaries/<action>.md

WorkflowTask.details／backend 数据：
  activity、action、item、scope、当前派生读取与修改权限
```

正文都来自资源文件；prompts Python 只读取、映射、组合，不硬编码任务、方法、边界或工具说明。9 个 action 映射到 8 个方法文件；retag.md 共用于 tag_derived 与 tag_facts，由当前 action 的任务和 boundary 限定阶段。不新增任务类、权限类或平行 schema。调用方原文、证据和标签保留原语言。

格式示例、details、字段约束与校验仍由 controller／CLI 持有。details 保持字符串元组，终端以“范围”呈现并包含权限行；辅助文本不冻结旧权限。

### 3.5 装配职责及当前实现

runner 只选择授权的 `ContextProfile` 与本次 `startupSource`，并提供 `startupData`，不创建 blocks、manifest 或计划。`createWorkflowExecutor` 构造 `ContextAssembler(composeStartup=composeWorkflowStartup)`；assembler 经 resolver 取得 startup／finish 模板，再调用该业务适配回调。上游默认直接消息路径不调用业务组合器。详见 AGENT 2.6、4.3。

profile 存在时必须装配，显式 profile 与 invocation.profile 不一致即拒绝；plan 不能替代或覆盖 profile，只作候选校验。只有无 profile 时才直接采用并校验现成 plan。必需来源、UTF-8 普通文件、symlink 拒绝、修订、摘录及 manifest 规则继续保留。ContextPlan 不包含 budgetAssessment。

### 3.6 逐调用的任务与 CLI 契约

| Agent 状态 | action → 方法 | 同一调用内推进 | 派生读取 |
| --- | --- | --- | --- |
| 初始化经验 | prepare_input → ingest；tag_fact → tag | 先整理事实再贴暂定标签；已有事实跳过创建 | 禁止 |
| 经验质疑 | judge_current → question | 每次提交返回下一待查事实，队列清空后确认完成 | 禁止 |
| 先验知识重组 | reorganize_tags → reorganize；edit_derived → maintain_derived | 先应用重组或 noChange，再交付派生维护任务 | 重组前禁止，应用后开放 |
| 经验再标签化 | tag_derived／tag_facts → retag | 派生关联先于事实新标签 | 允许 |
| 事实描述维护 | edit_description → maintain_factual | 更新事实共有可编辑字段，固定事实不变 | 允许 |
| 检索 | compose_answer → retrieve | 最终回答提交一次 | 允许 |

`_METHOD_BY_ACTION` 只提供 action 到方法文件的映射，不授予阶段权限。controller 通过 expectedDerivedVisible／validateStagePermissions 唯一确定合法阶段与派生可见性；缺失来源、非法阶段或权限不一致时在消费和启动前失败关闭。

同一 Agent 换阶段时，提交响应携带新 WorkflowTask，其 instruction 包含该 action 完整方法与边界。nextTask 与随后 task --get 是同一快照；旧回执不可变。finish-only 只保留 system、完成说明与稳定辅助，不重发材料或方法。

经验 id 可省略，工厂按 title 请求 graph 分配；显式 id 原样使用。Agent 不计算 id，controller 不维护分配器，引用 DATA 的 graph／工厂接口。

质疑循环的 invocationId、sessionID 与 Runtime 不变。当前经验、计时和已查／待查数随 CLI 响应更新；入队、去重、出队在请求路径即时消费，不能等 executor 返回才处理。每个状态建立 WorkflowChannel，`requireSubmission=false` 只关闭通用回执要求。跨状态要求运行 succeeded、stateComplete 与 stateEndConfirmed，任意中间提交不足以推进。

权限粒度可细于状态。标签重组已消费并应用或确认 noChange 后才开放派生读取；同一会话不重建 Runtime、不扩大库文件挂载。开放派生后不回到本轮标签重组或质疑。禁读阶段不能恢复含派生的旧会话。

提交按当前任务即时校验，失败返回具体问题供原会话修正；有效提交消费后返回下一项／阶段／完成。失败不出队，旧 taskId 重复请求重放缓存，不重复消费。会话后续失败保留此前判断与修改，不把当前未完成项记为已查，不追加 LLM 自检。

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
| `chat`／`submit` | 联调 | 通用 harness 调用及可选成果提交；不是知识 workflow |

调用方业务入口为 add／ask；精确 CRUD 使用 DATA 的库接口，不另开 CLI。两者共用材料通道：首个位置参数为文字／问题，第二及后续位置参数为已存在的绝对路径，parser 自动区分普通文件和目录，不使用 `--file`／`--dir` 材料参数。相对路径、不存在的路径、素材及祖先或目录内 symlink、设备与套接字等非普通文件直接报错，不跟随或静默跳过。单文件按其精确路径只读挂载，不开放父目录；目录按目录只读挂载，启动材料列出路径及目录索引，不自动读取正文。挂载共用 pipeline 的隔离校验并由 exec 落实，不能重叠受保护资源或可写区域；知识库仍只通过 CLI 读取。目录请求清单含实际普通文件的相对 path、size、sha256；单文件记录自身 path、size、sha256，均参与请求身份核对。`ask` 的附件只服务本次只读检索，不写入知识库；`add --merge` 不接收素材路径。seek／hist／trace 按当前阶段过滤，历史不恢复旧权限。

不提供 help 子命令。`openlibr --help` 显示带说明的顶层命令清单及常用示例；具体命令帮助如 `openlibr add --help`。直接运行 `openlibr` 时初始化或读取配置，显示顶层帮助及实际配置文件位置。显式帮助不读取或创建配置，帮助经统一终端出口按无颜色的普通文本原样显示，不进行 YAML 字符串序列化。harnesses 命令已移除。

`add --help` 与 `ask --help` 在参数帮助之后，分别原样附上 `openlibr/prompts/caller-add.md`、`caller-ask.md` 的英文调用方指导，与 CLI 帮助语言一致；调用方原文、证据和名称仍保留原语言。指导说明事实与解释的区别、带条件的提问／经验提交、精确材料授权及结果的适用性，不要求调用方预先归类、得出通用结论或承担内部管理员任务。正文只保存在 prompts 资源中，通过现有资源读取机制交付，不进入内部 Agent 的常驻上下文，也不授予业务权限；其他命令帮助不附加这两份指导。指导由 add／ask 子 parser 实例持有，只在该命令格式化帮助时读取；顶层、查询或无关命令的帮助不读取这两份资源。必需指导资源缺失时，帮助报错且 stdout 不留下部分输出。

仅无任何参数的 `openlibr` 在帮助前显示由 pyfiglet 生成的 ASCII 标题，随后同一行显示版本和简介“Facts first. Knowledge that evolves.”。源码目录从自身仓库的 `v` 前缀版本标签读取版本，可附距标签提交数、提交短哈希和 dirty 标记；无标签时显示 unreleased。发行包由 setuptools-scm 从 Git 标签生成版本，脱离源码仓库时从包元数据读取，不依赖调用方工作目录。显式帮助、带参数入口和各子命令不显示标题，不污染业务结果。

所有 handler 返回已有实例，包括 WorkflowTask、SubmissionResult、WorkflowResult、AgentResult、SubmissionReceipt、Config；不 print、不拼排版、不 safe_dump。单命令也是长度 1 的执行链，唯一终端出口先完整序列化再写一次 stdout。任何段失败统一写 stderr、非零退出，标明段索引、命令、具体问题，stdout 不留部分成功结果。

业务输出用 YAML／平实文本，不用 JSON。YAML 不强制为所有键和值加双引号，必要引用仍由序列化器保留以避免改变内容类型。JSON 仅用于明确标注的提交格式示例；task 示例须声明为 JSON 字符串。答案提交仍为 JSON，本机 HTTP、JSONL、日志和 config.json 仍使用内部 JSON。channel 只编码实际对象，runner／controller 不导入 YAML、不缓存终端文本，不新增通用 Command 基类／框架、命令注册表、执行框架或展示属性。

ask 的输出为 abstract 和 reference 数组，每项引用含 id、title、cue；适用条件和缺口在 abstract 中说明。compose_answer 提交同结构 JSON，task 接收与 ask 最终 YAML 是不同输出。字段见 DESIGN 5.4。初步贴标签的提交不意味着批准全部 graph 写入。

CLI 只拥有一次调用的输入、分派和生命周期，不新增通用 Command 基类／框架、命令注册表、执行框架或 QueryChain 执行对象，也不新增平行协议。`CliApplication`、`CliParser`、`TerminalOutlet`、`WorkflowClient`、`WorkflowInvocation`、`ChatInvocation` 六个协作对象构成有界协作面；`_Parser` 是 `CliParser` 使用的私有 argparse 子类型，不是另一个命令层。

- `CliApplication`：持有本次 argv／环境快照，执行显式 if/elif 分派、退出／错误翻译和命令编排，并负责版本／banner 呈现；chat 在 Config.load 后由它打开并关闭顶层 RunLog。模块级 `main(argv)` 只是薄包装。
- `CliParser`：持有 argparse 树、材料路径校验回调、全局选项拆分、查询链语法与校验、链式帮助拒绝、查询错误段定位和命令推断；查询链解析结果保持 `list[dict]` 段描述，不包装为任何执行对象。
- `_Parser`：只实现 argparse 帮助／错误行为，并按命令懒加载 epilog 来源；add／ask 的调用方指导由对应子 parser 实例持有，仅在该命令格式化帮助时读取。它不写 stdout／stderr。
- `TerminalOutlet`：唯一 stdout／stderr 出口，只把已有 WorkflowTask、SubmissionResult、WorkflowResult、AgentResult、SubmissionReceipt、Config 等实例投影为 YAML／文本，并把 YAML 序列化失败转换为 CLI 自有异常；不做业务判断、不推进队列、不改写回执。
- `WorkflowClient`：持有 task／query 的环境快照、HTTP 访问和 taskId 绑定行为；`taskGet()` 返回 WorkflowTask 或已完成 SubmissionResult，`taskSet(payload)` 返回 SubmissionResult，`runQuery(chain)` 的 chain 是 `list[dict]` 段描述、返回查询结果 dict，不返回 QueryChain 对象。
- `WorkflowInvocation`：持有 add／ask 的 config／request／run 与 prepare／bind 生命周期；`prepare()` 在打开 RunLog 前完成资源校验并缓存已解析材料和请求 key，`bind(run)` 接收顶层运行，之后由 `runAdd()`／`runAsk()` 与 controller／runner／finalize 协作并返回 WorkflowResult。
- `ChatInvocation`：持有 chat 的配置、上下文装配、executor 调用和结果收尾，并在 `CliApplication` 已打开的 RunLog 作用域内发布阶段，返回 AgentResult。

`openlibr/cli` 不保留模块级私有 `def _xxx()`；稳定的公开模块级名字仅限 `main`（main.py）、`runAdd`／`runAsk`（workflows.py）、`taskGet`／`taskSet`／`runQuery`（knowledge.py）、`clientEnvironment`／`submit`（submit.py），它们只做薄委托或适配。`clientEnvironment`／`submit` 保持函数形态，不包装为命令对象。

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
        +executor : object
        +run() AgentResult|_CliError
        -_prepare() AgentInvocation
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
    class AgentInvocation {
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
    ChatInvocation ..> AgentInvocation : 装配
    CliApplication ..> Config : config／workflow 入口按需加载
```

### 4.2 两类失败不能混用

格式错误在当前提交时拒绝，Agent 可当场修正；会话失败或缺少有效成果属于本次调用未完成，不进入下一状态。当前项提交成功可以立即消费，但只有状态工作完成并正常结束才推进。已接受的判断不会因后续会话失败抹掉。

历史文件或最终回复中的“成功”不是本次成果；必须关联 invocationId、taskId 和程序持有的回执。结构校验复用 DATA／controller 约束，不追加另一模型做语义审查。来源存在也不等于事实已经证实。

### 4.3 应用接入时序

下面按当前上游 Agent 表达接入；controller／runner／channel 的业务责任与已实现协议保持不变。它与 AGENT 中的通用执行时序分别说明下游和上游，不在上游引入业务回调类型。WorkflowChannel 由 runner 在调用 Agent 前建立，是下游业务通道；它不同于 Agent 内部的通用 SubmissionChannel。Agent 内部顺序为装配、构造 Runtime、按需建立通用通道、公共 run；Runtime 构造不打开运行资源，见 AGENT 2.5.3、5.1、5.4。

```mermaid
sequenceDiagram
    participant U as OpenLibr 业务入口
    participant R as WorkflowRunner
    participant C as WorkflowController
    participant W as WorkflowChannel
    participant A as 上游 Agent
    participant N as 本次 Runtime 内模型与工具
    participant T as Agent 侧 OpenLibr CLI
    participant K as KnowledgeLibrary
    U->>U: 配置与资源预检，取得锁，加载知识并建立基线
    U->>R: controller 与已装配 Agent，开始业务编排
    loop controller 尚未 finished
        R->>C: 取得任务、阶段授权及状态完成记录
        alt 状态已完成且结束已确认
            R->>C: advanceState；持久化失败则立即退出
        else 需要执行状态工作或未确认的收尾
        R->>R: 选择常规或 finish-only 来源；生成 invocationId
        R->>W: 建立本次通道，绑定同一 invocationId 和 controller
        R->>A: 显式身份、稳定 profile、startupSource／data、环境和取消；关闭通用提交
        A->>N: 装配、buildRuntime 并进入公共 run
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
        A-->>R: 同一 invocationId 的 AgentResult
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

失败分支立即结束本轮编排，不进入下一次循环；图中的循环只表达成功推进。模型正常退出不自动使状态完成，通道致命错误也不能被通用成功掩盖。恢复到 stateComplete 但未 stateEndConfirmed 时，本次选择 finish-only，不重做已消费工作。纯确认／推进的持久化失败恢复写前内存，不进入知识安装的 faulted 状态。Runtime 的模型与工具循环、作用域回收见 AGENT 5.1、5.4；查询对象管道规则见 4.7。

### 4.4 本次调用的提交通道

当前通用 `SubmissionChannel` 在 `requireSubmission=true` 时启动临时回环 HTTP，保存调用身份、随机凭据、确定性 validator 和最新有效回执，调用结束关闭。无独立成果日志；RunLog 不是回执存储。上游使用以下中性环境值：

```text
AGENT_SUBMISSION_URL
AGENT_SUBMISSION_TOKEN
AGENT_INVOCATION_ID
```

OpenLibr 的 `openlibr.cli.submit` 是下游适配器：优先使用 `AGENT_*`，缺失时从旧 `OPENLIBR_*` 业务变量补齐，再调用 `openlibr.agent.submit`。workflow 的 WorkflowChannel 仍使用 `OPENLIBR_*`，但通用 `submit` 命令可兼容两类调用。当前调用示例：

```sh
python -m openlibr submit --json '{"result":4}'
```

也可使用 --file 或 stdin。客户端提交 invocationId／payload 与凭据，不经过环境 HTTP 代理；通道核对身份和 JSON，validator 读取副本，成功返回 None。失败 422 与具体错误即时返回原 Agent；成功为 SubmissionReceipt。HTTP 是 JSON，终端仍为 YAML／平实文本。接收 JSON 不自动授予知识写入权。

chat 默认 requireSubmission=false；`--require-submission` 提供业务无关的提交指导，无回执则 incomplete。workflow 使用独立 WorkflowChannel，不能把通用“保留最新成果”扩展为队列消费协议。

### 4.5 完成状态判定

| 执行状态 | 有效回执 | requireSubmission | complete |
| --- | --- | --- | --- |
| succeeded | 有 | true | true |
| succeeded | 无 | true | false |
| failed／cancelled／unsupported | 有或无 | 任意 | false；已有回执保留 |
| succeeded | 通常无 | false | true，但可 submitted=false |

格式检查在接收时完成，会话后只关联已有结果，不重跑校验或 LLM 审查。身份不一致是契约错误。workflow 业务完成还要求 controller.stateComplete 与 stateEndConfirmed；已工作完成但上次异常结束时，仅恢复收尾，不重做已消费判断。

### 4.6 workflow 命令接入

controller 持有状态、任务、队列、已查、范围、回执、授权和进度；CLI 不保存这些内容。每个 invocation 建立独立 WorkflowChannel，凭据沿用当前回环命名；`OPENLIBR_TASK_FILE` 只保存 CLI 传输 taskId，不保存业务任务或队列。

task --get 选择新任务并更新绑定；同一任务或完成状态 GET 保留旧绑定。task --set 只发送答案 JSON，不更新绑定：未再次 GET 的重复 SET 重放旧 taskId 缓存，不消费下一项。GET 新任务后，即使答案 JSON 相同，也是新任务提交。旧 taskId 在本控制器及恢复后始终返回对应缓存结果。

task 路由即时校验、消费并返回后续工作；seek／hist／trace 的整条只读链只发一次请求。服务端重新校验类型、参数与请求时当前权限，实际领域实例在服务端段间传递，channel 只编码末端结果。缓存为 SubmissionResult 实例，不是 YAML 或 JSON 展示缓存；终端统一渲染。

runner 在首次成功消费后以 `workflow_work_completed` 记录既有 SubmissionResult.text 的实际业务结果，归属消费前任务而非下一任务；仅保留短标题、资源定位、实际改动与质疑计数，不复制完整提交、正文或证据。状态完成事件 `workflow_state_completed` 在 confirmStateEnd 成功发布后写入，持久化失败不记完成，重复回执不重复记工作。必要业务记录不受普通日志等级过滤，也不成为新的提交回执或控制流依据。

checkpoint 在 state.json，同时包含观测和恢复数据。请求 key 含普通材料文件的相对 path、size、sha256，同路径内容变化也拒绝恢复。knowledge 是最近确认持久化的三份 JSONL 原文；reservedResourceIds 保存历史及本轮未提交删除的完整非 live 集合。运行时外部改写不能成为新基线。

安装前 journal 失败回滚当前提交；知识安装失败或安装后的 checkpoint 发布失败使本进程 faulted，task、查询及旧回执重放均阻断，只有新进程恢复才能继续。confirmStateEnd／advanceState／prepareFinalize／recordCommit 等纯 checkpoint 写点失败恢复写前内存，不安装知识、不进入 faulted。

恢复验证 checkpointDigest、请求和材料、知识基线，以及 activity／action／task、stateComplete、finished、derivedVisible、reservedResourceIds 的跨字段一致性。断损、外部编辑或不同请求不覆盖、不抹掉现场。knowledge 的解析和 id 提取只调用 KnowledgeLibrary.parseContents／resourceIds 及图公开方法。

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
seek --tag=@                 # 标签名 @，不是分隔符
add "mail a@b"               # 普通文字
hist @ seek --exp example    # 类型错误，列表没有接收方
```

`seek --tag @` 是空段错误；`seek --tag @ hist` 是标签列表不能传给下游的类型错误，二者都在执行前拒绝。

#### 版本、历史与当前工作区

- trace 接受无歧义短 hash 或完整 commit hash，不接受 # 前缀，内部检查歧义与 commit 类型；显示前八位只是展示。
- 历史用 Git ls-tree／cat-file 读取三份 JSONL，只允许普通文件，拒绝 symlink、子模块或目录。不 checkout／reset，不替换当前 graph，不写 checkpoint、state 或业务字段。
- seek 默认读取运行中当前图，有上游版本则读历史图。hist 可按 Tag／Experience 筛选相关变更；版本上下文查询该提交及之前的全库变更，无输入从 HEAD 开始。
- N 为正整数，默认 1，含义是最多 N 个相关提交，而不是只扫描 N 个 commit。沿第一父主线回溯，一个提交一条记录，多个可见变更放在同条；不相关提交不占条数。
- 每条固定为 `{commit: 前8, parent: 前8或null, changes: [...]}`。changes 项为 `{kind: "experience", id, change}` 或 `{kind: "tag", id, name, change}`，change 为 created／updated／deleted；不新增 commit8／parent8。
- 标签按稳定 id 追踪，改名为 updated；孤立标签保留，前后只被隐藏派生关联的标签不产生可见事件。
- hist 只读已提交历史，不把 dirty 内容合成提交。当前 seek 有未提交修改时标“未提交”，不能标成 HEAD。
- 历史仍按请求时当前阶段过滤，不恢复旧授权，也不授予旧版本写入权。
- 当前不存在的对象 seek 报不存在，不造占位或幽灵对象；先 hist 查旧提交，再 trace 查询。
- 删除记录给出身份、删除提交与删除前父版本。删除提交里对象已不存在，应 `trace <parent> @ seek ...`，不能以删除提交查询旧对象。
- ask.reference 仍只有 id、title、cue，不增加 commit；历史只作查询来源，不改变提交结构。

只有 seek／hist／trace 参与查询管道；add／ask／chat／task／submit／config 不接此管道。查询不改变任务绑定、checkpoint、业务状态或提交格式。实现进度统一见 DESIGN 5.5。

## 5. 业务会话与恢复

禁读派生的早期活动不能复用含派生正文、标题、摘要等的原生会话，提示“忽略”或删除部分消息不能证明隔离。模型工具访问也须满足当前阶段。常驻指导启动时固定；同一状态内的新 action、权限和组织变化由 task 返回，不静默重写常驻区，也不重启 Agent。

同一请求重试从 checkpoint 恢复活动、队列、已查、标记和理由、scope、权限、回执与预留 id；校验材料、digest、原文和 Git 基线后才继续。不能仅凭 sessionID 恢复队列，不把未提交项计为已查。解析快照只用 storage 公开严格接口。已完成工作而未确认状态结束时只进入收尾路径；后置维护不回填早期上下文或自动重新扩标记。

通用会话历史和压缩边界见 AGENT 6.3，业务 checkpoint 仍完全归本应用。

## 6. 接入核验与历史证据

每个 harness 分别核验版本、系统／项目指令和自动加载、实际材料范围、首条／继续消息、工具权限、成果提交、产物、取消／错误、压缩与恢复。业务核验还包括早期派生禁读与重组后首次开放；不能因公共 Runtime 存在就宣称某实现满足这些要求。

当前基础来源装配、业务提示词投放、task 即时消费和 checkpoint 恢复已实现；原生会话复用策略、上下文上限估算与 manifest 持久化仍未全部验收。Native 最小实现已注册但未以真实模型验收；既有历史实测不构成新的验收。

### 6.1 OpenCode 接入与既有验证

原生通用语义见 AGENT 6.1。当前实现为 `openlibr/agent/harness/entry/opencode.py`，验证版本 1.19.4。当前 Python 接入保持如下：

```python
from pathlib import Path
from openlibr.agent import AgentInvocation
from openlibr import Config
from openlibr.pipeline import createExecutor

config = Config.load()
agent = createExecutor(config, projectDirectory=Path("project"))
# contextPlan 由调用方显式准备；workflow 另行提供 profile、startupSource 与 startupData。
result = agent.run(AgentInvocation(id="invocation-id", contextPlan=contextPlan))
```

CLI 示例为 `python -m openlibr --config FILE chat --help`，examples.opencode_chat 复用该入口。--work-dir／--session 是共同调用输入；产品设置经 Config 或 `--harness-option NAME=JSON`，如 promptMode=replace、permissions=allow。config 初始化应用配置，--config 不指原生 OpenCode 文件；原生文件用 configFile。输出从 AgentResult 值快照获取，不存在 `result.execution`。

OpenCodeConfig 保留 model、executable、configFile、workDirectory、database、permissions、agent、promptMode、alwaysOnFile、environment；fromFile 把 JSON／JSONC 交原生加载，不提取 provider 或读 auth.json。`OpenCodeConfig.agent` 默认 `build`；OpenLibr 的默认配置仍可选择 `openlibr`，这是下游产品设置，不是上游默认。当前 paths.opencodeAlwaysOn 映射为运行 state，否则 AGENTS.md 写在 context。写入用同目录临时替换，不修改用户原生文件。

append 保留已有 instructions 并追加本次文件，不创建自定义 agent；replace 经 OPENCODE_CONFIG_CONTENT 更新选中 agents.<agent>.mode/system，保留其他内联配置及显式权限。两者不能清除原会话历史；每轮需重投完整常驻指导，彻底去掉历史指导应新会话。

不支持 timeout 配置、chat --timeout 或 `--harness-option timeout=...`，旧项明确拒绝；版本探测固定 10 秒，超时为具体 Runtime failed，不成为 Agent timed_out。实际 opencode run 不传总超时；底层 ProcessRunner 的有界 timeout 仍可用。provider 请求超时由原生处理，不新增认证特例、全局 Git 配置修改或自动重试。

认证、插件和自定义 provider 由原生配置加载，其文件与依赖必须逐项显式投影，不能挂载整个 HOME。非交互 CLI 的 ask 请求被拒绝，需要明确原生 allow／deny。工具权限只是额外限制，不能替代 exec 挂载边界。

历史实测记录保留：

- JSONC 配置接入成功，模型来自文件、认证由原生插件完成，无 Python 自定义认证头；工作区 `.agents/opencode-config-check/workspace`，数据库 `.agents/opencode-config-check/sessions/conversations.db`。
- append 回复以 CONFIG_APPEND_ALPHA 开头，并验证 `.openlibr/AGENTS.md` 是本次文本；replace 回复以 CONFIG_REPLACE 开头。这只证明文本进入模型，不证明历史删除。
- read 默认 deny、`**/allowed.txt` allow 时，allowed.txt 成功、denied.txt 的 read 事件为 error；不可假定简单文件名或绝对规则一定匹配原生项目相对路径。
- `.agents/environment-live` 的真实 bubblewrap 中，私有 HOME 启动成功，工作区文件可读、范围外 outside.txt 不存在，只读写入失败，允许目录写入成功；本机 cannbot 仅为测试配置，不是默认产品值。
- 沙箱内执行 submit 接收 `{"result":4}`，外层 succeeded、submitted=true、complete=true；按公共 Runtime → exec 调用链再次验证，不能从回复中的“已提交”推断。
- 自动化覆盖 sandbox 内提交错误修正、取消、有界命令超时、原生异常、回调异常及无效产物的清理；私有 HOME 随运行变化并删除，持久 state 保留。namespace 不可用时明确 EnvironmentUnavailable，不静默 host。

上述为既有证据，不构成当前实现的新验收。原生历史归一化及 HTTP／SDK 传输未实现，不假设协议等价。

依据：[官方配置 schema](https://opencode.ai/config.json)、本机 version／run --help／debug agent，以及 [v1.19.4 run 源码](https://github.com/anomalyco/opencode/blob/v1.19.4/packages/opencode/src/cli/cmd/run.ts)。三件套与接口型 Runtime 的历史替换依据继续保存在 [旧图源](others/originals/AGENT-UML-before-consolidation.md)、[接口方案](others/originals/AGENT-runtime-interface-proposal.md) 和本次完整原稿，不恢复那些已撤销接口。

## 7. 文档归属与章节迁移

拆分前的完整 AGENT 原稿已原样保留于 `others/originals/AGENT-before-upstream-package.md`，其内容与 `4a44756` 的 AGENT 一致，包含独有接口、示例与实测。CLI 工具协议、示例和实测并入本文第 4、6 节，不另设平行 CLI 文档。

| 原 CLI 接入内容 | 本文去向 |
| --- | --- |
| 1 业务入口与全局设施 | 1—1.1 保留；1.2—1.3 增加模块责任与类关系 |
| 2 配置、构造与隔离 | 2.1—2.3 当前接口与资源声明；2.4 记录上游 Agent 接入 |
| 3 上下文与任务投放 | 第 3 节保留业务约束；3.5 记录 profile、startupSource 与 startupData 的分工 |
| 4 CLI／提交／查询 | 第 4 节作为运行期间的交互协议保留；4.3 明确 runner／controller／channel 与上游 Agent 的时序 |
| 5 恢复 | 第 5 节，继续区分业务 checkpoint 与原生会话 |
| 6 验证与示例 | 第 6 节，既有实测不作为新验收 |

DESIGN 保留活动和状态转换基线；WORKFLOW 负责下游模块协作与接口；AGENT 负责纯上游共同核心和扩展点；DATA 负责知识对象与存储。本文不新增业务状态、任务类型、权限协议或提交 schema。
