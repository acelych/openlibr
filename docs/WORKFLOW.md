# OpenLibr：Workflow 控制面与 Agent 接入

本文独立描述 OpenLibr workflow 模块如何持有业务任务与进度、装配上游 Agent、在运行期间消费判断并交付后续工作，以及如何恢复和收尾。CLI 提供业务工具的交互入口。系统业务原则及活动／状态转换以 [DESIGN.md](DESIGN.md) 为基线；通用执行包的 UML 见 [AGENT.md](AGENT.md)，知识模型与存储见 [DATA.md](DATA.md)。

**实现状态：** controller、channel 与 checkpoint 业务控制已实现；AgentConfig/AgentContext/Harness 接入已实现。下述 `WorkflowInvocation` 自持整轮生命周期是目标设计，当前公开入口和 CLI 尚待对齐，差距见 [PENDING](PENDING-CODE-ALIGNMENT.md)。执行实现可选 opencode 和 native，默认 opencode。具体产品的验证范围见第 6 节。

阅读顺序：第 1 节看模块职责与 UML，第 2 节看执行装配，第 3 节看上下文和任务分发，第 4 节看运行期间的工具协议，第 5 节看恢复，第 6 节看接入证据。应用 pipeline 装配 Builder，runner 通过工厂为每个业务状态创建 Agent 和独立 AgentContext；业务状态由 controller 持有。静态配置归属及 adapter 声明以 AGENT 的目标设计为准，现有代码尚待对齐。

## 1. 业务入口与责任

调用方选择业务入口：提交文字与材料、整理指定经验、按问题检索，或通过库 API 执行精确操作。程序据此决定是否调用 Agent，控制面负责推进任务并返回结果。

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

同一业务状态内的阶段和工作项共用一个 Agent；状态推进后，runner 通过工厂创建下一个 Agent。`chat` 用于通用调用与集成调试。

### 1.1 全局设施的使用边界

Config、RunLog、知识库、业务 controller 与 checkpoint 属于 OpenLibr；上游执行包通过显式参数和资源声明工作。当前路径、默认 JSON、环境规则与日志生命周期见 DESIGN 8。

`WorkflowInvocation` 为公开 add／ask 调用拥有 `RunLog` 作用域；chat 由 `CliApplication` 在 Config.load 后打开并关闭顶层运行作用域，`ChatInvocation` 只在该作用域内发布阶段、调用 Agent 和请求结果收尾；独立 chat 的 Python 调用方显式建立作用域。一次 runId 可以包含多个 runner invocationId。Agent 与 Harness 不打开或修改 state.json；运行日志不能作为提交回执。workflow runner 已记录任务消费、状态／阶段／对象计时和推进；Agent／Harness／exec 内部事件尚未接入日志。

配置 GET 的 sourceRevision 绑定读取的原始字节。普通 PUT 先检查 binding／请求 revision、验证候选 Config，再进入 `RunLog.maintenance` 的真实 state 锁并拒绝保留 checkpoint。设置 PUT 的恢复修复由 `ConfigurationEditor.update` 执行下述受控操作。`Config.save(expectedRevision)` 自行取得配置锁并在锁内复核，调用方不重复嵌套配置锁。库初始化／重置在外层配置锁内复核 revision，再取 maintenance 与同一 `.openlibr.lock`。配置保存按 state 锁→配置锁，库操作按配置锁→state 锁；两种锁均非阻塞，竞争直接失败，不等待形成死锁。maintenance 不创建运行、日志或 state，只允许建立锁及其父目录；活性采样不能代替真实锁。

恢复修复目标契约：现有 `ConfigurationEditor.update` 接收原始请求及 patch，并负责从校验到保存的完整受控操作，不向调用方交出允许任意写入的上下文。它非阻塞取得与运行完全相同的 state 锁并一直持有至配置保存结束；锁竞争一律拒绝，不能根据 PID、status 或 GET 推断运行已停止。锁内无 checkpoint 时按普通设置保存；有 checkpoint 时原始 patch 顶层键必须非空且全部属于 `model`、`harness`，混入任何其他字段（包括值不变的 paths／logging）均整体拒绝。锁内必须只读严格验证真实 state 封套、版本、digest、add／merge 身份、必要恢复结构及其与绑定配置的库身份一致，无法确认、损坏或不可信均拒绝。此检查不运行恢复、不安装 journal、不修改 state，也不代替重试时对原请求、材料、知识、Git 基线和完整 controller 的校验；待安装的合法 journal 不因存在而自动视为损坏。共用锁原语和必要的状态读取／校验可归 RunLog／workflow 所有者的私有实现，不复制解析，不把低层锁发布为授权公共 API，也不以 digest 单独证明可恢复。候选配置按原始 patch 构造并静态校验，保存由 `Config.save(expectedRevision=revision)` 在 state 锁内取得配置锁并两次复核原始文件 revision；竞争失败不覆盖。保存只改变业务配置的 model／harness，保留库、所有路径、请求、材料及 checkpoint 原文。修复后用原请求和材料、新加载配置创建新的 `WorkflowInvocation` 重试；恢复仍可能因基线或实际 Agent 发现失败而拒绝。`RunLog.maintenance(config)` 始终保持严格合同，不增加可绕过 checkpoint 的开关或等价公开上下文。

### 1.2 模块责任与唯一业务基线

| 职责 | 行为 |
| --- | --- |
| 业务控制 | controller 持有活动、阶段、任务、队列、已查记录、范围、权限和回执，并据此确认完成。 |
| Agent 调用 | runner 按状态选择指导和材料，绑定调用身份、工具入口与运行条件。 |
| 运行中协作 | channel 将任务、查询和提交交给 controller，当场返回处理结果。 |
| 持久化与收尾 | controller 通过 storage 的公开接口写入知识并发布 checkpoint；整轮成功后核验 Git。 |
| CLI 交互 | CLI 客户端通过 `task`、`seek` 访问控制面，结果由统一终端出口呈现。 |

更新与整理的状态转换见 DESIGN 3.3、3.5，检索见 DESIGN 5，任务和答案字段见 DESIGN 3.7。下图说明执行这些规则的对象如何协作。

### 1.3 控制面与上游 Agent 的类关系

`WorkflowInvocation` 把创建 Agent 的工厂传给 runner。runner 按 activity 创建独立的 Agent 和上下文；同一状态内的 action、任务与 finish-only 收尾复用该实例。controller 持有知识库和业务进度。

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
        +validateCheckpointStructure(checkpoint, libraryRoot) void
        }
        class _RestoredState {
            -_base_graph : KnowledgeGraph
            -_current_graph : KnowledgeGraph
            -解析后的任务、队列、权限与回执
            +applyTo(controller) void
        }
        class WorkflowRunner {
            +controller : WorkflowController
            +task_directory : Optional~Path~
            +materials_file : Optional~Path~
            +material_paths : Tuple~Path~
            +workspace : Optional~Path~
            +python_path : Optional~Path~
            +run(agentFactory, run) WorkflowResult
            -_invoke()
        }
        class WorkflowChannel {
            +invocation_id : String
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
        +verifyCommittedIteration(finalize, marker) bool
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
    WorkflowController ..> _RestoredState : 预检、恢复与回滚时构造
    _RestoredState ..> KnowledgeLibrary : 纯解析知识快照
    SubmissionResult --> WorkflowTask : 可选 nextTask 快照
```

controller 与 WorkflowTask 由 OpenLibr 持有。业务任务通过下游提供的工具入口交付，Agent 执行任务并返回通用结果；业务工具的控制面、客户端资源、授权和状态都由 OpenLibr 管理。`run(context, message)` 只接收 context 与 message；单次运行输入由 AgentContext 承载。AgentContext 由 runner 持有，与 Agent 是依赖关系而非组合或从属；Agent.close 不删除、不失效该实例，也不删除 contexts 文件。runner 为通道与日志生成自己的 invocationId；Agent/Harness 执行层不持有运行 id。

私有 `_RestoredState` 在内存中解析并校验一组 controller 状态与 base／current 知识快照；管理预检只构造该模型，不创建库或控制器，也不执行 IO。恢复和回滚将已验证字段显式交给实际 controller，模型不持有运行中的服务。

## 2. 应用配置与执行装配

### 2.1 构造入口与所有权

| 接口 | 用途 | 所有权 |
| --- | --- | --- |
| `openlibr.agent.Agent(builder)` | 从 AgentConfigBuilder 构建设置并成为 AgentConfig 唯一所有者，构造所选 Harness 并完成模型发现；配置模型必须是发现结果成员；子类校验 residual options，运行资源由 Harness 内部运行入口在调用时打开 | 上游执行入口 |
| `openlibr.pipeline.createAgent(config, *, implementations=None, ...) -> Agent` | 从已保存的设置派生 Builder，应用工作区、模型和本次覆盖项，构造独立 Agent | OpenLibr 应用入口 |
| `validateWorkflowResources(config, materialPaths, libraryRoot, *, workspace=None, implementations=None, environment=None)` | 按本次请求的工作区、材料和客户端资源校验 Builder | Agent 资源检查；不能作为 RunLog 前的纯安全预检 |
| `createWorkflowAgent(config, workspace, materialPaths, taskDirectory, libraryRoot, *, implementations=None, environment=None) -> Agent` | 为一个业务状态创建 sandbox Agent。工作区可读写，额外路径按文件或目录授权 | 工作流创建入口 |

`environment` 是本次 workflow 的完整装配环境；两个入口省略时都在应用边界取进程环境，作为 `EnvConfig.env_vals` 的覆盖来源，不参与运行可见范围。

CLI 和 Python 调用方均以 `WorkflowInvocation(config, request).runAdd()` 或 `.runAsk()` 发起整轮，接收 `WorkflowResult`。调用方不计算 requestKey、不打开或绑定 RunLog，也不负责 finish；公开构造不接受可选 run 或其他绕过持久化的入口。方法与请求操作须一致，错误请求失败关闭。每实例只允许一次入口调用：第一次调用进入方法即原子消费实例，包括参数／操作不符、预检失败、异常、取消及成功；并发或此后任一 `runAdd()`／`runAsk()` 均立即明确报错，不能复用缓存的 requestKey、材料校验或 Agent 种子。重试须以当前配置和原请求新建实例并重新预检。

调用的顺序和失败边界由同一个 `WorkflowInvocation` 负责：

1. 尚无 RunLog 时只做纯业务安全预检：校验请求、材料及其清单并计算 requestKey，检查材料、临时位置和受保护路径的安全关系。不得加载或创建知识库、写知识、创建库内文件或探测 Agent 安装、配置、必需工具及模型；失败直接报错，不承诺运行记录或 checkpoint。
2. 打开 RunLog，非阻塞取得运行锁并核验已有 checkpoint 的身份和完整性。add 在其作用域内非阻塞取得库写锁，锁内 reload，核验知识原文和版本基线；新运行检查起始基线，恢复使用已保存基线。冲突、锁竞争或基线错误停止，不覆盖现场。
3. 新 add 建立 controller 的初始业务状态并持久发布初始 checkpoint；恢复则恢复并验证 controller 与 checkpoint。任何可能需要重试的 add 在 Agent 准备或知识写入前已有可恢复 checkpoint；初始 checkpoint 发布失败时停止，不执行 Agent 或知识写入。只有此后按剩余工作检查 Agent 安装、配置、资源和必需工具并构造 Agent；已知失败形成含当前 activity／action 和安全原因的 failed 业务结果，保留 checkpoint 与已消费工作。持久化或记录本身失败仍按既有错误协议报告，不假称已保存。
4. runner 执行业务状态，controller 负责提交事务、checkpoint 和进度；成功后完成必要 Git 收尾、版本确认，再根据实际业务结果请求 RunLog.finish 并退出作用域，释放资源和锁后返回结果。异常、取消及收尾失败按既有记录与保留现场规则处理，不提前报告成功。

纯 Git 收尾先核验请求、材料、checkpoint、库身份和知识基线，直接提交或确认版本，不加载 Agent 配置、不探测产品、工具或模型；状态工作已完成但会话结束未确认的 finish-only 仍构造 Agent。只读 ask 同样由入口建立运行作用域、校验冲突并建立 `answer_question / compose_answer` 业务状态，再检查 Agent 资源，失败记录当前阶段；ask 的日志和状态遵循既有只读检索约定，不写知识，也不承诺写知识 checkpoint。已有未完成 add checkpoint 不得被 ask 覆盖。

受控内部测试或控制面可以使用内存 controller／runner 验证领域行为；这不是公开生产入口，不通过可选 RunLog 或手动 bind 混入 `WorkflowInvocation`，也不宣称具备持久恢复保证。

需要 Agent 时应用按业务配置映射出 `impl`，以 `AgentConfigBuilder.loadFrom(root=None, *, impl=None)` 直接读取静态 Builder；一次请求固定该种子及来源，补入 sandbox、环境、模型和业务授权。每次进入新的业务状态，`WorkflowRunner` 调用工厂复制种子，设置实际工作区，为材料授予只读权限，为任务目录授予读写权限，并通过 `ClientResources` 声明客户端所需文件。工作流核对路径范围后以该 Builder 调用 `Agent(builder)`，由其构建该状态实际使用的 cfg；不得先构造运行 cfg 再 `toBuilder()`。静态配置后来改变不追改本次种子或已创建 Agent。不同 root 可在同一进程独立使用。

应用决定 task／seek 所需工具与路径授权；调用 `impl.commandOptions()` 取得命令工具选项，`None` 表示不支持，空映射表示无需额外选项；选项冲突须拒绝或显式解决。调用 `impl.runtimePaths(environment)` 取得产品运行路径及可写标记，应用核对保护范围后决定授权。应用将选项和允许的路径写入 Builder，生产装配不按具体类身份分支；无法满足必需工具或资源时在执行前失败。具体契约见 AGENT 3.2。

Agent 构造时通过 Harness 实时发现模型；LibView 用 `models.json` 展示候选，缓存损坏时可显式刷新。管理端的配置所有权、静态检查和保存规则见 [LibView 设计第 11 节](../libview/DESIGN.md#11-配置与知识库管理)。

```mermaid
classDiagram
    direction LR
    class WorkflowInvocation {
        +WorkflowInvocation(config, request)
        -_consumed : bool
        +runAdd() WorkflowResult
        +runAsk() WorkflowResult
    }
    class WorkflowRunner {
        +run(agentFactory, run) WorkflowResult
    }
    class ClientResources {
        +pythonPath()
        +runtimePaths(impl, environment)
    }
    WorkflowInvocation --> Config : 业务设置
    WorkflowInvocation --> RunLog : 拥有运行作用域与结果收尾
    WorkflowInvocation --> WorkflowController : 建立或恢复业务状态
    WorkflowInvocation --> AgentConfigBuilder : 本次请求的构建输入
    WorkflowInvocation ..> ClientResources : 客户端资源
    WorkflowInvocation ..> Harness : 能力／options／实际路径声明
    WorkflowInvocation ..> WorkflowRunner : 传入创建 Agent 的工厂
    WorkflowRunner ..> Agent : 每个状态运行一个实例
    Agent ..> AgentConfigBuilder : 构造时 build
    Agent *-- AgentConfig : cfg
```

workflow 要求已配置知识库，并在工作目录和任务目录就绪后复核实际文件权限。通用 `createAgent` 可独立执行非知识管理任务。

`Config` 用同一份实现映射校验和选择 `harness`，默认模型由所选实现的 `parseModel` 解析。业务配置写入 `harness`、`model`、`paths`、`logging`。旧的 `defaultHarness`、`harnesses`、`environment`、`executionEnvironment` 和 adapter 专属命名路径在加载时报告迁移错误，保留原文件。Agent 目录、持久化字段与 revision 保存规则见 [DESIGN 8.1](DESIGN.md#81-统一配置与资源管理已实现)。

### 2.2 当前优先级与管理面

当前优先级是：本次显式调用覆盖应用运行输入；特殊路径环境变量覆盖对应命名路径。运行时环境按应用 environment → 本次 run environment 合并，后者覆盖前者。workspace、paths、env_vals 与 mode 由应用运行输入提供；Agent 配置不保存运行输入。显式 projectDirectory 高于配置工作目录。单次消息和常驻文本不写全局 JSON。

Builder 一侧严格校验静态文档与 revision：provider 名、gateway、api_key 和 model 名必填，重复 provider／model 失败关闭。设置读取和候选编辑不构造运行 cfg；发布时校验候选、比较 revision 并原子写入。构造 Agent 时由 Builder 校验并构建该 Agent 的 cfg，Harness 负责产品规则；具体执行接口以 AGENT 为来源。`Agent(builder)` 每次构造调用 Harness 模型发现并验证配置模型，发现失败即构造失败，模型之后固定；静态文档不保存模型。Native 缺少模型时在运行前失败，reasoning 作为执行参数。pipeline 按应用配置的来源与优先级提供值。

配置界面按所有权分为 Agent 区与 OpenLibr 区：OpenLibr 区读取业务 Config（含 `harness`）与默认 model 选择；Agent 区读取 Agent 自有 `config.json`、`models.json` 和 `contexts/`，不选择 harness。模型可手工输入，或从同时匹配已发布 Agent revision 和 harness 的管理环境历史发现中选择；两者均未验证实际运行环境，reasoning 仅是展示／执行参数。保存时对另一文件的已读取快照做 provider／model 静态校验，不依赖缓存或网关，无法承诺两文件联合一致。切换 harness 时可清空 model 或提交静态兼容的 model；页面说明缓存状态与手工输入、刷新路径。pipeline 在构造 `Agent(builder)` 前重新读取实际组合并检查 provider 与所选模型，Agent 在实际环境实时发现并验证模型，不一致失败关闭；已构造 Agent 的模型固定。应用配置界面见 LibView 设计第 11 节。

settings 的根 writable 判断配置能力及运行锁／checkpoint 保护，library.writable／blockedReason 单独判断库操作能力。未配置或损坏的旧库不阻止无关设置保存；新安全路径可以替换旧坏库指向且旧资源原样。显式清空已有库仍拒绝；未编辑原本 null 的库路径允许保存通用设置。库原文变化时必须校验新路径，不能因 symlink 别名指向同一对象而跳过。

### 2.3 workflow 的实际隔离

业务装配把本次素材、任务目录和显式客户端资源放入 EnvConfig.paths 白名单；OpenLibr 知识库、业务 config、应用 state 与 logs 不加入白名单。原生执行确需的会话或配置只能以精确文件路径加入白名单，目录不得整体挂载。模型工具仅访问本次明确授权的材料与资源。

workflow 预检要求本次装配的白名单条目为绝对路径，并拒绝素材与可写资源重叠；这是 workflow 的输入条件，通用 Builder 不替调用方展开或改写路径。workspace 天然可读写，无须重复列入白名单。`paths` 中每个 `(Path, bool)` 精确授权一个文件或目录，不做 source→target 映射，也不隐式开放文件的父目录。

SQLite 的 WAL／SHM／journal 需要专用 state 父目录；sandbox 只能看到 `EnvConfig.workspace` 与 `EnvConfig.paths` 白名单内的资源，state 路径必须由应用显式加入白名单，只允许已声明文件及其旁文件，未知文件、子目录或 symlink 均拒绝。原生配置按文件挂载，不开放父目录。workflow 只把本次素材、任务目录和显式声明的客户端资源放入白名单，不挂载整个仓库。workflow 策略通过 `ClientResources.readOnlyPaths()` 声明解释器、库以及 `openlibr.agent`／`openlibr` 包目录，`clientPythonPath` 声明子进程所需的包父目录；这些路径加入 `EnvConfig.paths` 后，exec 只按白名单投影，不按源码位置推断。`library`、`config`、`state`、`logs` 不加入 `paths`，因此运行时不可见。

素材按 add 引用目录只读投影；纯文字写到同一素材根下。Agent 不直接挂载知识库，知识内容只经受控查询读取。事实依据应用后内嵌 fact.jsonl，派生自由正文在 deriv.jsonl，不另建经验材料文件树。

### 2.4 Agent 接入

应用装配提供 Builder 与本次上下文，Agent 构造自己的运行配置；单次执行控制由 context 承载，业务模板由应用按任务需要组合，controller 留在应用侧。

| 责任 | 接入方式 | 不变量 |
| --- | --- | --- |
| pipeline 用 Config 构造 Agent | 读取 Builder，装配环境策略与资源声明，再构造 Agent(builder) | 上游处理通用配置、上下文与执行控制；应用管理知识库、日志和业务恢复记录 |
| runner 准备本状态调用 | 每状态通过 agentFactory 创建 Agent，再 newContext，设置授权稳定来源；通过 context setter 设置 environment／cancellation／requiredCapabilities；prompts 组合 startup/finish 消息，调用 run(context, message) | 一次业务状态调用内持续处理阶段和工作项；同一状态复用该 Agent，状态推进后创建新 Agent |
| 来源与消息组合 | runner 选择来源；prompts 组合正文；AgentContext 资源记录保存来源与修订 | 业务语义由下游解释，正文来自 prompts 资源 |
| 建通道前生成 runner invocationId | 用于 channel 与日志；runner 持有该调用的作用域，并将返回结果关联到同一身份 | channel、执行事件与观测使用同一 runner 业务提交身份；上游 Agent/Harness 不持有运行 id |
| 每状态一次 Agent 调用，内部多次 task 往返 | 在同一会话内继续 task 交互；状态推进后由工厂创建新 Agent，不复用上一状态的实例 | 一个业务状态由一次 Agent 调用承担；当前对象或阶段切换时不重启模型 |
| workflow 使用本模块的任务消费通道 | 继续使用 `task --get` / `task --set` 与 WorkflowChannel | 业务成功仍要求运行正常、stateComplete 与 stateEndConfirmed，不靠最终文本判断 |
| runner 构造 WorkflowChannel、CLI 入口与业务环境 | 这些由应用拥有；Agent 接收已声明的入口数据、能力要求与环境 | 上游处理通用配置、上下文与执行控制；action、知识类型与业务授权由应用解释；客户端与解释器由应用显式投影 |
| 会话与上下文保存 | 业务状态间新建实例；loadContext 只读取已保存实例；调用方通过 saveContext 显式保存对话，业务进度从 checkpoint 恢复 | 不自动保存、不默认跨状态恢复含旧派生的历史；saveContext 与 tokenUsage 在 Agent 运行中拒绝；共享 adapter 的并发保存仍有竞争，调用方须自行串行化 |
| 状态结束时释放 Agent | runner 在状态工作正常结束后显式 `close` 该 Agent，exception／finally 路径兜底 | `close` 幂等，运行中拒绝；释放该 Agent 自有的临时工作区和执行句柄，保留调用方提供的 workspace、AgentContext、contexts 文件、config.json、知识库、日志和模型缓存 |

已知配置、安装、资源或模型发现等构造失败转为带当前 activity、action 和安全原因的 failed 结果，保留已消费提交和 checkpoint；不得因异常类型不同丢失阶段结果或泄露凭据。取消须先停止运行并回收，回收或 close 失败报告 failed 而非成功或已取消。自有临时工作区关闭前可显式导出；调用方工作区和 checkpoint 现场保留，关闭不回滚业务结果。

上游 API 见 AGENT 2—5。新增 adapter 继承 Harness；应用边界按 OpenLibr 业务配置的 `harness` 经显式导入的具体类映射选出实现并绑定到 Builder。Harness 切换需重新构造 Agent，运行中不切换；业务 action 决定任务和权限。业务活动顺序、taskId 绑定、授权与 checkpoint 以 DESIGN 为准。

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

runner 选择已授权来源、当前阶段与启动数据；prompts 读取 startup/finish 资源并组合正文，runner 通过 AgentContext 的公开接口设置稳定来源，再将已组合消息传给 run。Agent 每次 run 直接传入 context；loadContext 读取保存快照，Harness 在本次运行期间使用该实例。saveContext 在 Agent 运行中拒绝（使用空闲锁）；同一 adapter 被共享时仍有并发保存竞争，调用方须自行串行化。业务组合由下游 prompts 提供，正文与资源的内部存取由 AgentContext 管理。详见 AGENT 4。

必需来源、UTF-8 普通文件、修订与明确摘录范围在请求前校验，symlink 和非法来源报错。每条显式输入都须有明确的装载结果。finish-only 根据 checkpoint 的状态完成记录创建精简 context，包含 system、完成说明与稳定辅助；业务材料可见范围按当前阶段重新授权。

每个业务状态由工厂创建一个 Agent。runner 以 activity 为状态边界调用工厂，action 变化只更新状态内阶段，不重建 Agent；同一状态内的多个 task 往返和 finish-only 使用该实例。activity 推进后旧实例只承担已创建状态的工作，下一状态由工厂创建新的 Agent。Agent 本身不保存业务进度，也不决定状态推进。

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

`add` 与 `ask` 的首个位置参数为文字或问题，后续参数为已存在的绝对文件或目录路径。相对路径、缺失路径、素材及祖先或目录内的 symlink、非普通文件都会报错。材料按原路径只读授权，与工作区等可写区域分开；单文件授权限于该文件。启动材料列出路径和目录索引，知识库通过业务 CLI 读取。请求清单记录 path、size、sha256，用于重试时核对材料。`ask` 的附件只服务本次检索；`add --merge` 仅接受经验 id。seek／hist／trace 均按当前阶段过滤。

`openlibr --help` 显示带说明的顶层命令清单及常用示例；具体命令帮助如 `openlibr add --help`。直接运行 `openlibr` 时初始化或读取配置，显示顶层帮助及实际配置文件位置。显式帮助不读取或创建配置，帮助经统一终端出口按无颜色的普通文本原样显示，不进行 YAML 字符串序列化。旧的多组选择命令已移除。

`add --help` 与 `ask --help` 在参数帮助之后，分别原样附上 `openlibr/prompts/caller-add.md`、`caller-ask.md` 的英文调用方指导，与 CLI 帮助语言一致；调用方原文、证据和名称仍保留原语言。指导说明事实与解释的区别、带条件的提问／经验提交、精确材料授权及结果的适用性，不要求调用方预先归类、得出通用结论或承担内部管理员任务。正文只保存在 prompts 资源中，通过现有资源读取机制交付，不进入内部 Agent 的常驻上下文，也不授予业务权限；其他命令帮助不附加这两份指导。指导由 add／ask 子 parser 实例持有，只在该命令格式化帮助时读取；顶层、查询或无关命令的帮助不读取这两份资源。必需指导资源缺失时，帮助报错且 stdout 不留下部分输出。

仅无任何参数的 `openlibr` 在帮助前显示由 pyfiglet 生成的 ASCII 标题，随后显示版本号。源码目录从自身仓库的 `v` 前缀版本标签读取版本，可附距标签提交数、提交短哈希和 dirty 标记；无标签时显示 unreleased。发行包由 setuptools-scm 从 Git 标签生成版本，脱离源码仓库时从包元数据读取，不依赖调用方工作目录。显式帮助、带参数入口和各子命令不显示标题，不污染业务结果。

所有 handler 返回已有实例，包括 WorkflowTask、SubmissionResult、WorkflowResult、AgentResult、Config；不 print、不拼排版、不 safe_dump。单命令也是长度 1 的执行链，唯一终端出口先完整序列化再写一次 stdout。任何段失败统一写 stderr、非零退出，标明段索引、命令、具体问题，stdout 不留部分成功结果。

业务输出用 YAML／平实文本，不用 JSON。YAML 不强制为所有键和值加双引号，必要引用仍由序列化器保留以避免改变内容类型。JSON 仅用于明确标注的提交格式示例；task 示例须声明为 JSON 字符串。答案提交仍为 JSON，本机 HTTP、JSONL、日志和 config.json 仍使用内部 JSON。channel 只编码实际对象，runner／controller 不导入 YAML、不缓存终端文本，不新增通用 Command 基类／框架、命令注册表、执行框架或展示属性。

ask 的输出为 abstract 和 reference 数组，每项引用含 id、title、cue；适用条件和缺口在 abstract 中说明。compose_answer 提交同结构 JSON，task 接收与 ask 最终 YAML 是不同输出。字段见 DESIGN 5.4。初步贴标签的提交不意味着批准全部 graph 写入。

CLI 的输入解析、分派和调用生命周期由 CliApplication、CliParser、TerminalOutlet、WorkflowClient、WorkflowInvocation、ChatInvocation 六个对象协作完成；_Parser 是 CliParser 使用的私有 argparse 子类型。各对象的职责如下。

- `CliApplication`：持有本次 argv／环境快照，执行显式 if/elif 分派、退出／错误翻译和命令编排，并负责版本／banner 呈现；chat 在 Config.load 后由它打开并关闭顶层 RunLog。模块级 `main(argv)` 为薄包装函数。
- `CliParser`：持有 argparse 树、材料路径校验回调、全局选项拆分、查询链语法与校验、链式帮助拒绝、查询错误段定位和命令推断；查询链解析结果保持 `list[dict]` 段描述，不包装为任何执行对象。
- `_Parser`：只实现 argparse 帮助／错误行为，并按命令懒加载 epilog 来源；add／ask 的调用方指导由对应子 parser 实例持有，仅在该命令格式化帮助时读取。它不写 stdout／stderr。
- `TerminalOutlet`：唯一 stdout／stderr 出口，只把已有 WorkflowTask、SubmissionResult、WorkflowResult、AgentResult、Config 等实例投影为 YAML／文本，并把 YAML 序列化失败转换为 CLI 自有异常；不做业务判断、不推进队列、不改写回执。
- `WorkflowClient`：持有 task／query 的环境快照、HTTP 访问和 taskId 绑定行为；`taskGet()` 返回 WorkflowTask 或已完成 SubmissionResult，`taskSet(payload)` 返回 SubmissionResult，`runQuery(chain)` 的 chain 是 `list[dict]` 段描述、返回查询结果 dict，不返回 QueryChain 对象。
- `WorkflowInvocation`：持有 add／ask 的 config／request 和整轮运行作用域；`runAdd()`／`runAsk()` 自行完成纯安全预检、身份、RunLog、业务状态、按需 Agent、收尾与结果返回。CLI 只提供输入并消费结果。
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
        -run : RunLog
        -materials : Tuple~Path~
        -requestKey : str
        +runAdd() WorkflowResult
        +runAsk() WorkflowResult
        -_runUpdate() WorkflowResult
        -_run() WorkflowResult
        -_runController(controller) WorkflowResult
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
    CliApplication --> WorkflowInvocation : 输入请求／消费结果
    CliApplication --> ChatInvocation : chat
    CliApplication ..> RunLog : 打开／关闭 chat 作用域
    CliParser o-- _Parser : 构造子 parser
    CliParser ..> _Parser : 构建／复用
    WorkflowClient ..> WorkflowTask : task --get
    WorkflowClient ..> SubmissionResult : task --set／完成回执
    WorkflowInvocation --> RunLog : 打开／checkpoint／finish／关闭
    WorkflowInvocation ..> WorkflowResult : 返回实际业务结果
    ChatInvocation --> RunLog : 作用域内阶段／收尾
    ChatInvocation ..> AgentResult : 通用调用结果
    ChatInvocation ..> AgentContext : 上下文装配
    CliApplication ..> Config : config／workflow 入口按需加载
```

### 4.2 两类失败不能混用

格式错误在当前提交时拒绝，Agent 可当场修正；会话失败或缺少有效成果属于本次调用未完成，不进入下一状态。当前项提交成功可以立即消费，但只有状态工作完成并正常结束才推进。已接受的判断不会因后续会话失败而丢失。

Agent 初始化或执行失败时，CLI 在 stderr 指出命令、当前活动与阶段。对于可识别的原因，提示包含 HTTP 状态码、超时、子进程退出码、缺少的能力或模型响应格式问题；其余情况报告已知阶段，不回显产品的原始响应。

本次成果须关联 runner invocationId、taskId 和程序持有的回执。结构校验复用 DATA／controller 约束，不追加另一模型做语义审查。来源检查确认可读性，结论的事实依据由经验记录中的观察与引用呈现。

### 4.3 应用接入时序

WorkflowChannel 由 runner 在 run 前建立。Agent 构造时持有 Harness 并完成模型发现；runner 在下游完成业务消息组合，Agent 在 run 时把调用方传入的 context 交给 Harness 内部运行入口，由它校验并管理引用，随后打开和回收本次 exec 作用域，见 AGENT 5。

```mermaid
sequenceDiagram
    actor Caller as 调用方／CLI
    participant U as WorkflowInvocation
    participant R as WorkflowRunner
    participant C as WorkflowController
    participant W as WorkflowChannel
    participant A as 上游 Agent
    participant N as Harness 本次运行内模型与工具
    participant T as Agent 侧 OpenLibr CLI
    participant K as KnowledgeLibrary
    Caller->>U: config、request；runAdd 或 runAsk
    U->>U: 纯安全预检请求、材料及受保护路径，计算请求身份
    U->>U: 打开 RunLog、取得运行锁并校验 checkpoint
    U->>U: add 锁内核验知识基线，建立或恢复 controller 并发布初始 checkpoint
    Note over U,C: ask 建立只读业务状态与日志，不承诺写知识 checkpoint
    U->>U: 按剩余工作检查 Agent 资源；已知失败返回当前阶段
    U->>R: 需要业务工作时加载 Builder 种子，传入 controller 与 Agent 工厂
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
    U->>U: 按实际结果 finish，退出运行作用域并释放资源
    U-->>Caller: WorkflowResult 或既有错误协议
```

失败分支立即结束本轮编排，不进入下一次循环；图中的循环只表达成功推进。模型正常退出不自动使状态完成，通道致命错误不得因通用运行成功而被忽略。恢复到 stateComplete 但未 stateEndConfirmed 时，本次重新构造该状态 Agent 并选择 finish-only，不重做已消费工作；它仍依赖产品和实时模型发现。恢复到业务结束、只剩 Git 收尾则无需 Agent，二者的业务意图和前置条件不同。纯确认／推进的持久化失败恢复写前内存，不进入知识安装的 faulted 状态。Harness 的模型与工具循环、逐次作用域回收见 AGENT 5—6；查询对象管道规则见 4.7。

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

CLI 的正常及恢复收尾使用同一状态发布入口：实际动作前发布 `finalizing` 与 `current.processingStage`，正常路径为 preparing_commit／committing_knowledge／confirming_commit，已有 finalize checkpoint 的恢复路径为 committing_knowledge／confirming_commit。后者从已校验请求的 finalize.result 取得最后业务位置和计数，不虚构初始化任务，也不要求 Agent 配置、安装、模型发现或执行资源；仍须核对请求身份、材料清单、checkpoint 完整性、库身份、知识原文和 Git 版本。发布失败不执行随后动作；提交或确认失败保留实际 phase 与 checkpoint。该元数据不传入已结束 Agent，不更改业务 activity／action 或知识读取权限。

已有 commit marker 时，恢复只调用 KnowledgeLibrary.verifyCommittedIteration 读取并核验已登记的 Git 事实，不能先暂存或提交；无 marker 才能调用 finalizeIteration。提交 marker 须在 HEAD 的有限祖先内匹配父版本、消息、树、文件和 clean 后快照；HEAD 回到基线或目标不存在均拒绝。无变化 marker 要求 HEAD 仍为基线且快照经 Git clean 后与基线一致；无基线时原始快照须等于初始知识。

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

CLI 示例为 `python -m openlibr --config FILE chat --help`，examples.opencode_chat 复用该入口。--work-dir／--session 是共同调用输入；harness 由 OpenLibr 业务配置的 `harness` 选择，产品设置经本次 `--harness-option NAME=JSON`，如 promptMode=replace、permissions=allow。config 初始化 OpenLibr 业务配置，--config 指定该文件；Agent 配置独立位于 `~/.agents/adapter/config.json`，只保存 provider_config 与 revision。输出从 AgentResult 值快照获取。

OpenCode 从 Agent `provider_config` 读取当前模型 provider 对应的 `gateway` 与 `api_key`，写入本次 `OPENCODE_CONFIG_CONTENT` 的 provider.<provider>.options.baseURL／apiKey，保留已有选项。模型在构造时由 `listModels()` 核实，运行时读取 `cfg.model()`；`ModelSpec.reasoning` 映射为 `--variant`。未设置模型时 OpenCode 使用原生配置。workspace、paths 与 env_vals 由应用提供，`OPENCODE_CONFIG`、`OPENCODE_DB` 遵循产品原生约定，sandbox 所需文件由应用显式授权。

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
