# OpenLibr：配置、Agent 与 CLI 交互

业务顺序以 [DESIGN.md](DESIGN.md) 为准；字段、存储和 graph／exp 接口见 [DATA.md](DATA.md)。本文说明配置、调用编排、harness 执行边界、上下文装配、CLI 工具、提交和会话恢复。接口草图不代表已经核验各 harness 的 SDK、CLI 或原生协议。

全文只保留三张图：2.0 模块依赖 flowchart、2.1 唯一类图、4.3 完整调用时序。先看三张图理解结构与流程，再按章节查字段和接口表。类图表达同一个模型，每个类只声明一次；后文不再另画局部类图。

**实现状态：已迁移为单一抽象基类 HarnessRuntime，不采用抽象工厂。** `harness/entry/` 放原生对接和普通构造入口，`harness/exec/` 放执行环境与进程设施，基类位于 `harness/runtime.py`。Agent 只导入 HarnessRuntime，旧三件套和公共请求／执行实体已移除；迁移对照见 2.6。来源加载、预算估算和阶段专用提交 schema 仍未实现，不能由本次结构迁移推断这些业务能力已经完成。

## 1. 两条主线与明确入口

- **harness 交互线**：把当前任务上下文送入模型，运行工具交互，取得本次成功提交及执行状态。
- **CLI 工具线**：提供确定性的 graph／exp 操作和结果提交；可供外部直接使用，也可由模型调用。

两条线使用同一核心和数据约定。CLI 不按 OpenCode、Claude Code、pi 分别维护业务规则，harness 适配也不另建一张知识图。

调用方发起明确业务：精确操作与参数、迭代上下文与文件索引、或问题与参考目录。程序按入口分派，不先收到任意内容再让模型猜“是否需要 Agent”。

| 调用任务 | 调用前已经具备的材料 | 判断与产出 |
| --- | --- | --- |
| 事实整理 | 经验化方法、项目背景、全部迭代上下文与文件索引 | 候选 base／desc 和材料定位 |
| 第 1 步贴标签 | 入口事实、现有标签与管理方法 | 暂定关联、六种关系及一句话理由 |
| 第 2／4 步质疑 | 当前事实、不变的旧组织、必要事实与反例 | 问题 tag；不决定最终重组，不改写经验 |
| 第 5 步重组 | 检查完成后的问题标记与相关事实 | 标签重组结果；仍不可见派生 |
| 第 6 步解释维护 | 此时首次加载旧派生，附事实和重组结果 | 先修正／补充／增删内容，再贴标签 |
| 第 7 步事实维护 | 事实与更新后的组织、必要后置认识 | 先标签关联，再可编辑描述；base 不变 |
| 检索 | 问题、参考目录、项目与检索方法、标签入口 | 经经验探索的条目、摘要、依据状态和未覆盖范围 |
| 精确工具调用 | 确定的操作、目标与参数 | 程序执行并返回实际结果，不额外解释意图 |

经验化是更新输入准备，不把后置派生模型提前用于事实划分。上表是逻辑职责，不规定每条记录都创建一个常驻 Agent，也不规定进程数量。

### 1.1 统一配置与资源管理

`openlibr/config.py` 的 Config 是项目资源管家。正常启动时读取 `~/.config/openlibr/config.json`；目录或文件不存在时创建，并将完整默认配置写入 JSON。可通过 CLI 全局 `--config FILE` 或 `Config.load(FILE)` 指定另一位置。默认定位规则是启动入口，实际加载的 configFile／configDirectory 由实例保管，不在 JSON 内再保存一份可冲突的自身位置。

Config.load 不启动 harness，也不创建全部资源目录。已有文件先解析校验，错误时报告位置并保留原文。缺少的已知项在内存中补默认值，不自动改写已有文件；save 才持久化当前完整配置。首次创建采用完整文件的原子发布且不覆盖并发创建的文件，save 采用同目录临时文件原子替换；这只是配置写入方式，不是会话沙箱或额外运行记录。配置文件可能包含环境变量凭据，创建和保存后的权限为 0600，不通过日志或错误信息输出配置值。

| Config 成员／接口 | 类型或返回值 |
| --- | --- |
| 私有 `_configFile`、`_values` | Path、dict |
| configFile、configDirectory、defaultHarness | Path、Path、String |
| load(configFile) | Config，类方法 |
| getPath(name)、resolvePath(value)、ensureDirectory(name) | Optional Path、Path、Path |
| getEnvironment(scope)、getHarnessSettings(name)、toDict() | dict |
| update(patch)、save() | void |

load 是类方法；getPath 可返回 None，表示资源交由调用方或原生默认配置决定。路径解析统一展开 `~`，相对资源路径以配置文件所在目录为基准，不随进程 cwd 改变。只有显式 ensureDirectory 才创建相应资源目录。配置值的导出和查询返回独立副本，update 先合并校验再应用，对象键递归合并、列表和标量整体替换；这不改变 DATA 中经验内容补丁的逐键替换契约。

默认配置全文如下：

```json
{
  "defaultHarness": "opencode",
  "paths": {
    "library": "library",
    "workDirectory": null,
    "alwaysOn": null,
    "opencodeAlwaysOn": null,
    "opencodeConfig": null,
    "opencodeDatabase": "sessions/opencode.db",
    "temporary": "tmp",
    "artifacts": "artifacts"
  },
  "environment": {
    "common": {},
    "opencode": {"OPENCODE_DISABLE_PROJECT_CONFIG": "true"}
  },
  "executionEnvironment": {
    "mode": "sandbox",
    "backendExecutable": "bwrap",
    "workspaceAccess": "read-only",
    "inheritEnvironment": ["PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ"],
    "readOnlyPaths": [],
    "writablePaths": [],
    "bindings": [],
    "runtimePaths": ["/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc/ssl/certs", "/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf", "/etc/localtime"],
    "network": true,
    "persistSessions": true,
    "retainOnFailure": false
  },
  "harnesses": {
    "opencode": {
      "executable": "opencode",
      "model": null,
      "timeout": 120,
      "agent": "openlibr",
      "promptMode": "append",
      "permissions": null
    }
  }
}
```

paths 支持额外的命名资源路径，值为非空路径字符串或 null；library 是知识库根位置，alwaysOn 是可选的默认 UTF-8 上下文源文件，opencodeAlwaysOn 是 append 模式可选的 AGENTS.md 输出位置（null 时使用本次运行的 context 目录），temporary 是运行临时根，artifacts 是显式产物导出根。workDirectory 为 null 时，由本次显式项目目录或进程当前目录提供。默认只创建 config.json，不立即创建 library、sessions 或上下文文件。

environment 按使用范围保存字符串变量。getEnvironment(scope) 先取 common，再用对应 scope 覆盖，不修改宿主 os.environ；环境层只从 executionEnvironment.inheritEnvironment 白名单继承宿主变量，再应用配置和本次调用覆盖。特殊环境变量如 `OPENCODE_DISABLE_PROJECT_CONFIG`、`OPENCODE_PURE`、`OPENCODE_CONFIG_CONTENT` 可以直接配置，没有隐藏的固定开关。变量值按原文传递，不做通用字符串模板替换。

executionEnvironment 是构建时绑定的运行边界，不是每次请求的自由参数：它声明后端、工作区访问、只读／可写资源、运行时系统路径、网络和会话持久化。ExecutionEnvironment／RunEnvironment 位于 `harness/exec/`，由 HarnessRuntime 基类管理本次使用；实际文件投影、临时 HOME／TMP 和回收由这些设施落实，详见 2.7。

启动装配位于 `openlibr/bootstrap.py`，通过 `harness/entry/` 中的注册信息选择普通构造入口。createExecutor 保存配置与覆盖项的副本，AgentExecutor 每次调用该入口创建新的 HarnessRuntime 具体子类对象，不接收工厂与不透明配置的组合。OpenCode 路径、环境和原生配置转换由 `entry/opencode.py` 完成。当前只注册已实现的 OpenCode，已移除 Claude Code／Pi 的空产品族；新增实现时增加子类与普通入口，不提前建立平行体系。

优先级为：本次显式调用覆盖；环境中 opencode 范围覆盖 common 范围；配置的特殊路径环境变量覆盖对应命名路径。`OPENCODE_CONFIG`、`OPENCODE_DB` 和 PWD 中的路径也相对 OpenLibr 配置目录解析，`OPENCODE_DB=:memory:` 保留原生内存库含义。显式项目目录高于配置的工作目录。请求中的 always-on 文本和消息属于本次调用，不写入全局 JSON。

CLI 入口：`python -m openlibr config` 初始化配置；`python -m openlibr harnesses` 查看注册产品及其选项；`python -m openlibr chat --message "问题"` 通过通用执行器运行。产品选项统一用 `--harness-option NAME=JSON`，由描述符校验，例如 `--harness-option promptMode=replace`。通用 CLI 不再预设 OpenCode 的 prompt-mode、native-config、database 或 permission 参数。全局 `--config` 始终指 OpenLibr JSON；原生文件可在产品选项中以 `configFile` 指定。底层对话入口不代表七步知识维护流程已经实现。

## 2. 调用编排、Harness 抽象基类与执行设施

### 2.0 职责层次与依赖方向

主体只有 Agent、Harness、Execution 三个分区。HarnessRuntime 是唯一抽象基类，不是接口：它拥有执行状态、共同行为和本次运行作用域。具体 harness 继承它并补充原生执行步骤。Agent 与 Harness 之间只有 HarnessRuntime 这一个通信类型；请求、能力、事件和执行记录不作为跨界实体传递。

```mermaid
flowchart TB
    A[agent 调用编排]
    H[Harness 基类与 entry 原生对接]
    X[exec 执行环境与进程]
    C[Config]
    B[bootstrap 装配函数]
    L[CLI]
    K[core 知识模型]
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
```

图中箭头只表示使用依赖；子类继承关系只在 2.1 的类图中表达。Execution 在职责上独立，代码收在 `harness/exec/`；OpenCode 属于 `harness/entry/`。Config、CLI 和普通装配函数是已有支撑入口，不另造 Composition／Assembly 子系统。

```text
openlibr/harness/
  runtime.py         # 唯一抽象基类及公共执行流程
  registry.py        # 普通构造入口与选项记录
  entry/
    __init__.py      # 已实现产品的注册
    opencode.py      # OpenCodeRuntime、原生配置、普通 buildRuntime
  exec/
    environment.py  # 策略、资源投影、本次运行作用域
    process.py      # 子进程、输出、超时与取消
```

这两个子目录分开的是原生对接与执行机制，不是重新建立两套抽象产品。依赖规则为：

| 模块 | 可以依赖 | 不应该依赖 |
| --- | --- | --- |
| core | 标准库 | harness、agent、config、I/O |
| HarnessRuntime 抽象基类 | Execution、标准库；拥有本次状态和运行作用域 | agent 的 ContextPlan、SubmissionReceipt、AgentResult |
| entry 中的具体子类与普通入口 | HarnessRuntime、exec、自己的原生配置；入口读取 Config | agent、知识内容、提交完成判断 |
| exec 执行设施 | Config、标准库、exec 内部类型 | agent、entry、Runtime 状态类型、提交内容的业务含义 |
| agent | HarnessRuntime、core | harness 其他类型、Execution 运行资源、具体产品类、原生事件字典 |
| bootstrap | agent、产品注册入口、执行设施、Config | 业务规则、会话状态、模型调用 |
| config | 标准库 | agent、harness、bootstrap |
| cli | bootstrap、config、agent 的提交入口 | 具体产品细节、直接构造 Runtime |

约束的含义：

- **唯一通信类型是 HarnessRuntime。** Agent 只调用它的公共操作、读取普通值属性；不创建 HarnessRequest，不接收 HarnessExecution／HarnessEvent，不查询 HarnessCapabilities 对象，也不把它们塞进 AgentResult。
- **HarnessRuntime 是有实现的抽象基类。** 公共 run 流程负责能力校验、状态转换、打开环境、调用原生步骤、整理执行情况和回收资源；受保护的 `_executeNative` 是具体子类实现的原生交互步骤。
- **Agent 只拥有任务与提交协议。** ContextAssembler 选择材料；AgentExecutor 管理 SubmissionChannel、调用 Runtime、核对本次调用并保存最终值快照。它不打开或关闭 RunEnvironment。
- **Execution 独立，运行使用权由基类统一管理。** 执行设施负责进程和隔离机制，不认识 Agent 或 harness 协议；具体子类借用基类打开的作用域，不重复回收，也不跳过公共 run 流程。
- **产品内部转换不自动成为抽象产品。** OpenCode 写 AGENTS.md、构造命令、解码事件都在具体子类及其内部函数中完成，不再创建 Adapter／ResultAdapter 类族。
- **bootstrap 只是 composition root。** 保留 createExecutor 这样的装配函数即可，不为装配另造类或继承体系。Config 只提供资源设置，不创建运行对象。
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

这里的 `agent` 指一次外部 Agent 调用的编排，不是模型本体，也不是知识流程。它负责装配材料、启动提交通道、调用唯一通信对象并合成业务可用结果；运行资源的管理归 Runtime 基类。七步业务规则不因此进入 harness 或 execution 模块。

迁移状态：三件套、`nativeInput: object`、私有 `_OpenCodeInput` 及 `harness -> agent` 反向导入均已移除。架构测试检查 Agent 的唯一 harness 导入为 HarnessRuntime，并检查 exec 不反向导入 entry、runtime 或 agent；不是仅靠目录命名宣称已经解耦。

### 2.1 统一类模型

主类图只有 Agent、Harness、Execution 三个职责分区。Agent 到 Harness 的唯一关系是 AgentExecutor 使用 HarnessRuntime；AgentResult 保存普通值快照，不持有 Runtime 或内部执行实体。HarnessRuntime 标为 abstract，并持有环境和状态；OpenCodeRuntime 使用实线空心三角继承它，不再是接口实现关系。Config 是已有资源配置对象，普通 entry 和注册记录不另成一个板块。

```mermaid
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
    class Config
    OpenCodeRuntime --|> HarnessRuntime
    OpenCodeRuntime --> OpenCodeConfig : 受保护的原生配置

    AgentExecutor --> ContextAssembler : assembler
    AgentExecutor --> HarnessRuntime : 本次调用对象
    AgentExecutor ..> AgentInvocation : run 输入
    AgentExecutor ..> SubmissionChannel : 按需创建
    AgentExecutor ..> AgentResult : run 返回
    AgentInvocation "1" --> "1" ContextPlan : contextPlan
    AgentInvocation "1" --> "0..1" ContextProfile : profile

    ContextAssembler ..> AgentInvocation : 阶段与任务
    ContextAssembler ..> ContextProfile : 职责配置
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

公共 run 流程依次负责：验证本次输入与运行条件 → 打开 RunEnvironment → 调用 `_executeNative` → 整理状态和产物 → 在退出路径回收作用域。正常结束、失败、超时、取消和原生异常都走同一个公共结束流程。具体子类不自行关闭基类作用域，也不能通过重写公共流程跳过隔离或回收。

**每次调用一个 Runtime 实例。** 一个实例只承载本次 invocationId、执行状态和资源引用，不共享给并发任务。结束后保留普通值查询，不保留可用的临时运行句柄；再次调用创建新实例。会话数据库可以跨调用保留，但运行对象不因此复用。AgentExecutor 可以复用构造入口，不复用已运行的对象。

能力不足时返回不支持或未完成，不假设所有 harness 有相同工具协议、系统消息 API、结构化输出或会话恢复。实际使用 SDK、CLI、扩展或宿主调用须按目标版本核验。

### 2.3 普通构造入口与实现选择

具体产品的 entry 是普通构造函数：解析自己的原生配置、声明所需 Execution 资源，返回一个全新的 HarnessRuntime 具体子类对象。不存在抽象工厂接口，也不返回配套产品或不透明配置让 Agent 继续装配。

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
| run 的控制参数 | sessionID、timeout、environment、cancellation、requiredFeatures、onEvent；使用普通值和标准库类型，不接收 RunEnvironment 或内部执行记录 |
| run 的返回 | void；调用结束后从本对象读取只读属性，不返回 HarnessExecution，也不返回自身作为另一层结果包装 |
| supports(feature) | 功能名字符串 → bool；已知功能包括 alwaysOn、sessionResume、nativeTools、timeout、cancellation、streaming、scopedEnvironment、loopback；loopback 由网络策略计算，sessionResume 同时受 persistSessions 限制。未知名称报错，原生产品配置不混入功能名 |
| cancel() | 请求取消；公共流程确保原生调用停止和作用域回收，取消不等于成功 |
| invocationId | 本次调用标识，字符串；与 AgentInvocation 和提交通道绑定 |
| status、succeeded | 初态 created，执行期间 running，终态 succeeded／failed／timed_out／cancelled／unsupported；succeeded 是 status 为 succeeded 的只读布尔值。已运行实例不能再次 run，也不能并发 run |
| text、sessionID | 输出文本与可空原生会话标识；续会话标识与本次 Runtime 实例不是一回事 |
| error、stderr、returncode | 可空错误文本、标准错误文本、可空整数退出码；保留失败诊断，不转成自然语言成功判断 |
| artifacts | 命名产物路径的独立副本，只含 finish 允许导出的路径；不含仍可使用的运行资源句柄 |

run 依据内容、控制参数和必需功能名称统一校验支持情况，不要求 Agent 先取出能力表再重复解释。状态由基类维护，具体子类只更新受保护的本次执行值，不让调用方任意修改结果字段。

公共 run 使用同一个执行截止时间，版本探测与原生步骤使用剩余预算，不各自重新计时；原生步骤在截止时间后才返回时也不能报告成功。ProcessRunner 和原生步骤需要配合公共取消信号终止实际执行，回收仍由基类退出路径保证。

事件观察使用 `onEvent(kind: str, content: str) -> None`，不恢复公共 HarnessEvent／ToolCall 类型。kind 是 text、reasoning、tool、step_start、step_finish、error 或 native；文本／推理内容原样传递，error 传递错误文本。tool 的 content 明确为 JSON 文本，字段为 name、status、arguments、output、error；未知原生事件以 native 加 JSON 诊断文本保留。该文本不是调用结果或提交回执，不能据其宣称成功。观察回调异常会停止当前原生进程并使本次运行失败。

AgentResult 属于 agent，保存 invocationId、status、text、sessionID、error、stderr、returncode、artifacts 等所需普通值快照及可选 SubmissionReceipt；不保存 Runtime 引用、HarnessExecution 或运行句柄。submitted 表示存在本次有效回执；complete 要求运行成功，且 requireSubmission=true 时必须有本次回执。字段语义保留，但原 HarnessResult.execution 嵌套结构不再公开。

### 2.5 调用生命周期与提交协作模型

AgentInvocation 是调用输入，不能用全局配置代替；超时、取消、会话、能力要求和本次环境属于它。ContextPlan.id 与调用 id 必须一致。validateSubmission 是程序回调：校验通过返回 None，不通过抛异常；校验器读取副本，不能暗中改写被接收的 payload。

| 类型 | 字段 | 接口 |
| --- | --- | --- |
| AgentInvocation | id: String；contextPlan: ContextPlan；`profile: Optional<ContextProfile>`；`sessionID: Optional<String>`；`requiredCapabilities: frozenset<String>`；requireSubmission: bool；`validateSubmission: Optional<Callable>`；`timeout: Optional<float>`；`cancellation: Optional<Event>`；`environment: dict<String, String>` | 作为 AgentExecutor.run 的输入 |
| SubmissionChannel | invocationId: String；`validator: Optional<Callable>`；私有 `_receipt: Optional<SubmissionReceipt>`、`_token: String`、`_lock: Lock`；`receipt: Optional<SubmissionReceipt>`，查询返回副本 | accept(invocationId, payload) → SubmissionReceipt；environment() → dict；`__enter__()` → SubmissionChannel；`__exit__()` → void |
| ProcessRunner | 可复用的 CLI 子进程组件 | run(command, cwd, environment, input, timeout, cancellation, onLine, runEnvironment) → ProcessExecution；在 RunEnvironment 中启动 |
| ProcessExecution | status: String，进程本地的 exited／timed_out／cancelled／failed；`returncode: Optional<int>`；stdout、stderr: String；`error: Optional<String>` | 仅由 harness 内部使用；结合退出码更新 Runtime 的普通状态值，不返回给 Agent |
| SubmissionReceipt | invocationId、receiptId: String；payload: JsonValue | toDict() → dict；仅在 agent 提交协议内使用 |

SubmissionChannel 的 HTTP server 和服务线程在进入／退出上下文时创建及关闭；它不是长期服务。receipt 查询返回副本，回执可随 AgentResult 在调用结束后保留。AgentExecutor 核对 Runtime.invocationId 和回执的 invocationId，读取普通值快照后直接构造 AgentResult，不额外经过 ResultAdapter。ProcessRunner 是 Execution 内的可复用 CLI 子进程组件，不要求其他 SDK／HTTP 实现也使用子进程。

### 2.6 对外调用边界

调用入口是 `createExecutor(config, name, ...)` 和 `AgentExecutor.run(AgentInvocation, onEvent=...)`。调用方提供配置、ContextPlan、完成要求和可选校验器，接收 AgentResult；无需选择一组 Adapter、构造原生命令或解析原生事件。执行器绑定普通 Runtime 构造入口；每次调用创建新对象，运行资源由基类封装，Agent 不接收 ExecutionEnvironment 或 RunEnvironment。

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

Execution 是 `harness/exec/` 内的独立职责，提供 ExecutionEnvironment、RunEnvironment、ProcessRunner 及资源声明。每次普通构造入口绑定所需策略与原生资源，ExecutionEnvironment 检查系统资源和后端可用性。HarnessRuntime 基类的公共 run 打开独立 RunEnvironment，并在成功、失败、超时、取消及原生异常时负责统一关闭；AgentExecutor 不管理该作用域。

| 环境类型 | 字段 | 接口 |
| --- | --- | --- |
| EnvironmentPolicy | mode、backendExecutable、workspaceAccess: String；tempRoot、artifactDirectory: Path；`inheritEnvironment: tuple<String>`；readOnlyPaths、writablePaths、runtimePaths: `tuple<Path>`；`bindings: tuple<PathBinding>`；network、persistSessions、retainOnFailure: bool | fromConfig(config) → EnvironmentPolicy |
| EnvironmentRequirements | `workDirectory: Optional<Path>`；`executable: Optional<String>`；`readOnlyPaths: tuple<Path>`；statePaths、environment: Mapping | 运行时声明需要的工作区、原生资源和状态路径 |
| PathBinding | source: Path；`target: Optional<String>`；writable: bool | 资源投影声明 |
| ExecutionEnvironment | policy: EnvironmentPolicy；requirements: EnvironmentRequirements | 构建时检查系统资源和后端可用性；open(invocationId) → RunEnvironment |
| RunEnvironment | root、home、tmp、contextDirectory、workDirectory: Path | environment(overrides) → dict；statePath(name) → `Optional<Path>`；contextPath(filename) → Path；launch(command, cwd, environment) → tuple；finish(artifacts, success) → Mapping |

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

`EnvironmentPolicy.fromConfig` 从 `executionEnvironment` 读取配置，路径按 Config 目录解析；未知字段、冲突挂载、`/`、`/proc`、`/dev` 目标以及不可用后端均报错。基类 run 在内部校验支持的功能与绑定策略，不支持则设置 unsupported 并在启动前结束；Execution 不依赖 harness 能力类型，也不自动退回宿主。原生 database、configFile、executable 等资源由具体产品的构造入口提供给 EnvironmentRequirements，不经 Agent 中转。

运行期间的规则：

- `HOME`、TMPDIR、XDG 目录和 `PWD` 指向本次 `RunEnvironment`；宿主的其他环境变量只有 `inheritEnvironment` 列出的才进入。
- 私有 HOME 和临时目录由 Execution 的 `TemporaryDirectory` 管理；Runtime 基类确保作用域退出，调用方提供的持久目录不随本次运行删除。
- 持久会话数据库按 `persistSessions` 决定是否跨 run 保留；in-memory/临时状态不会作为 artifacts 导出。
- always-on 的 AGENTS.md 默认写在本次 context 目录；配置了 `opencodeAlwaysOn` 时映射为本次 state，仍由环境生命周期处理。
- `runEnvironment.finish` 只导出运行声明且位于可写绑定资源内的 artifacts，不能借返回值读取任意宿主文件；失败保留诊断也不包含 HOME。
- `ProcessRunner` 负责进程组终止、超时、取消和 stdout/stderr 收集；正常进程退出的本地状态为 exited，再由原生实现结合 returncode 判断执行是否成功。sandbox 命令由 `RunEnvironment.launch` 统一包裹，具体子类不自行拼 bwrap。
- 基类 run 收集 finish 允许保留的产物路径并存入自己的只读结果值；具体子类不另设一条关闭路径。RunEnvironment 退出后，Runtime 不向 Agent 返回失效的临时目录或资源句柄。

实测：真实 bubblewrap 中读取工作区允许文件成功，读取范围外文件不存在，只读文件写入失败，可写输出目录写入成功；私有 HOME 在两次 run 中不同且结束后删除，持久会话 state 保留。真实 OpenCode 在该沙箱中完成一次回答、一次 read 工具访问和一次提交；范围外材料不可见。宿主若不支持 namespace，构建直接报 EnvironmentUnavailable，不静默执行。

## 3. 上下文如何装配

### 3.1 常驻部分与启动消息

一次职责调用生成 ContextPlan，逻辑上包含：

| 部分 | 内容 |
| --- | --- |
| AlwaysOnContext | OpenLibr 系统提示词、当前职责方法、项目背景、适用硬边界、当前阶段允许的资料和工具说明 |
| StartupMessage | 首条用户消息：本次任务、输入与定位、范围和完成条件、通过 CLI 提交的输出要求 |
| ContextManifest | 实际使用的来源、修订提示、装载范围、方式与缺口；不默认把整份内部记录塞给模型 |

稳定阅读顺序是系统提示词 → 当前职责方法 → 项目背景 → 硬边界 → 允许资料。内容分区区分指令与材料；经验正文、引用和背景文件不因装进常驻区就能解除程序约束。

“始终有效”是调用期间的执行契约，不等于每个 harness 都有 always-on 参数，也不是把全部实验材料重复复制进每轮消息。原生载体不同，由接入实现保持分区、顺序、来源与启动语义。

### 3.2 阶段性材料范围

| 阶段 | 模型可见材料 |
| --- | --- |
| 1—5 | 项目与职责方法、标签、事实记录及其关联、必要原始材料；不含派生正文、标题、cue、摘要、转述和相关会话历史 |
| 6 | 首次允许加载相关旧派生，附事实与重组结果；先内容后标签 |
| 7 | 事实、新标签与必要后置认识；先标签后描述 |
| 检索 | 可读两类，区分观察与解释，必要时追到事实 |

程序初始化持有全部数据不等于模型可读全部库。阶段范围由程序选择，不给 Tag 添加开关，不让模型自愿决定是否使用“仅事实”参数。

过滤必须同时覆盖初始材料、工具查询、按 id 读取、全文／向量召回、索引和恢复。若文件工具或 shell 可直接读派生 JSONL，仅过滤 CLI 列表还不够；具体文件与工具范围在 harness 接入中落实，不能用提示词提醒假装实现。

事实 desc 的结论和扩展思考也不是实验观察。旧派生不能以项目背景、上轮摘要或事实的外部转述之名进入早期任务。模型拥有世界知识不等于允许库内旧模型支配划分。

### 3.3 文件装载与预算

| 装载方式 | 进入上下文的内容 | 用途 |
| --- | --- | --- |
| 完整内联 | 定位、所用修订提示及完整内容 | 必须持续掌握的系统提示词、方法和必要短材料 |
| 明确摘录 | 来源、实际范围及摘录 | 任务允许局部读取且只需要该部分 |
| 仅引用／索引 | 定位、用途及可读范围 | 候选资料、大目录和后续按需访问 |

路径不等于已读正文；需要正文就实际展开。只给引用还要有可用的读取手段。收到目录也不等于已读全部文件，应先索引再按需读取。

来源先经过阶段选择再解析；被禁止的派生不能改成摘要或索引内容混入。原生自动加载的项目指令也需纳入接入核验，避免未记录的指令改变调用。

经验化要求的全部迭代上下文不能静默改成摘要。超预算应明确拆分方案或报告无法满足，当前未确定分批经验化协议。常驻来源冲突、重复或无法解析需指出具体位置。

预算覆盖宿主附加内容、常驻区、启动消息、工具往返及输出预留。依赖运行时上限和估算误差，不预设 tokenizer。必需指令和必需正文不静默丢弃；可选资料降为索引时记录实际装载情况，降级仍不能满足则未完成。

### 3.4 启动提示词示意

```text
任务：为事实经验 E-123 提出暂定标签关联。
输入：当前事实与可编辑描述；本轮标签索引；可读取的相关事实材料。
执行要求：按常驻管理方法工作，只选择给定标签；提交标签、关系和理由；
          不读取派生，不重组标签，不把旧模型当作分类标准。
提交：通过当前指定 CLI 提交本阶段结果；格式错误按工具返回修正。
```

通用启动消息包含任务、输入、范围／完成条件和提交要求；不把长期身份或系统方法挤进用户任务。具体命令名、结果封装和提示词正文仍待细化。

### 3.5 装配职责草图

以下保留原上下文设计的逻辑职责：它们是待实现的装配接口，不是给经验正文新增类型，不意味着来源版本机制或所有字段已经定稿。

| 上下文类型 | 字段或组成 | 装配职责／接口 |
| --- | --- | --- |
| ContextAssembler | 不持有第二份知识库，不依赖任何 harness 类型 | assemble(invocation, profile) → ContextPlan；按任务与阶段选择来源，再交给 ReferenceResolver；装配若需预算等限制，使用明确的业务条件，不接收能力对象 |
| ReferenceResolver | 不自行扩大可见范围 | resolve(source)；只解析已允许来源，实际加载仍待实现 |
| ContextProfile | role、systemPromptReference、methodReferences、projectBackgroundReferences、boundaryReferences、alwaysOnSources | 引用当前职责配置；组合零到多个 ContextSource |
| ContextSource | reference、purpose、loadMode、required、revisionHint | 来源声明，不是原文件的副本 |
| ContextPlan | id、assemblyStatus、budgetAssessment；alwaysOnContext、startupMessage、manifest | 常驻部分、启动消息和装配记录各一份；装配失败不可执行 |
| AlwaysOnContext | 有序 blocks | 组合 ContextBlock；不需要常驻内容的调用可为空 |
| ContextBlock | sourceReference、resolvedRevision、contentKind、loadedRange、content | 来源、修订和实际装载范围伴随内容保留 |
| StartupMessage | role=user、content | 本次任务消息；续会话时是继续任务，不冒称会话的第一条消息 |
| ContextManifest | sourceStates、loadDecisions、unresolvedReferences | 记录实际来源、装载决定及未解析引用 |

ContextProfile 引用已有职责方法，不复制第二套方法真相；ContextSource 组合的是配置声明，不是原文件。ContextManifest 记录实际装入、摘录、仅引用及未装入内容；ContextPlan 装配失败时不可执行，不能以存在一个计划对象冒充上下文完整。

通用 ContextAssembler 决定装入什么；AgentExecutor 从计划整理出常驻文本和任务消息，作为 HarnessRuntime.run 的值参数传入。Runtime 不接收 ContextPlan 或 manifest，不自行扫描并拼接全部项目材料。基类管理执行流程，子类选择原生载体，OpenCode 的已验证方式见 6.1。阶段选择来自业务编排，不新增 Tag 或 Exp 可见性属性。

## 4. CLI 工具与结果提交

### 4.1 操作范围

CLI 的目标包括 DATA 已定义的知识操作及任务结果提交。目前 config、harnesses、chat、submit 已实现，知识查询／修改命令尚未实现。submit 通过当前调用的提交通道即时校验，具体业务阶段的格式由调用方注册的校验器决定。

读取返回可用数据和定位，修改报告实际结果；格式错误可定位配置项。输出应适合程序消费，以明确状态和退出码区分成功与失败，不要求模型解析装饰性终端文本。外部精确操作不额外经过语义判断；阶段内模型则受其材料与修改范围限制。

第 1 步允许保存入口事实的暂定标签关联；第 2—4 步质疑只提交标记，不再修改关联或重组。之后由流程调度第 5—7 步的实际修改。结果提交成功不等于已经批准全部 graph 写入，不能把初步贴标签扩大为提前完成整轮改组。

### 4.2 两类失败不能混用

| 情况 | 谁处理 | 结果 |
| --- | --- | --- |
| 提交内容格式错误 | 提交 CLI | 当场拒绝并报错给当前 Agent，可在会话内修正；未接收这份结果 |
| 会话失败，或正常结束却未成功提交 | 程序完成检查 | 本次调用未完成，不推进下一阶段 |
| 本次成功提交 | 调用与业务编排 | 消费 CLI 接收的结果，按既定顺序继续；不再追加格式或 LLM 自检 |

本次成功必须关联本次调用，历史输出文件或模型最后说“完成了”都不能代替。运行状态与提交状态分别保留；已提交后又发生运行异常时保留回执但 complete=false，不自动推进业务阶段。更细的重试／消费策略仍待确定，不将运行异常统称为格式错。

结构校验复用数据与操作格式，不在每一层维护一套互相矛盾规则。路径、行范围存在也不等于事实已证实；reason 的一句话要求不引出额外语义审查模型。

### 4.3 调用时序

这是本文唯一的调用时序。R 始终是同一个具体 Runtime 对象：公共 run 来自抽象基类，`_executeNative` 动态分派到具体子类，不是两件需要配套创建的产品。V 表示独立 Execution 中的环境与本次作用域，只有 R 打开和关闭它。来源解析的完整加载仍待实现。

```mermaid
sequenceDiagram
    participant U as 调用方程序
    participant E as AgentExecutor
    participant C as ContextAssembler
    participant R as HarnessRuntime 本次对象
    participant V as Execution 运行设施
    participant S as CLI 工具与提交
    participant T as SubmissionChannel
    U->>E: run(AgentInvocation, onEvent)
    E->>C: assemble(invocation, profile)
    opt 需要来源解析，完整加载待实现
        C->>C: 通过 ReferenceResolver 只解析阶段允许来源
    end
    C-->>E: ContextPlan 与装配记录
    alt 材料缺失或装配不可执行
        E-->>U: 装配错误与具体缺口，不启动会话
    else 计划可执行
        E->>E: 通过普通 entry 创建全新的 Runtime，整理文本与控制值
        opt requireSubmission=true
            E->>T: 创建并进入通道(id, validator)
            T-->>E: 提交 URL、凭据与 invocationId
        end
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
                alt 读取或操作工具
                    R->>S: 当前 Agent 的工具请求
                    S-->>R: 阶段允许的数据、实际结果或错误
                else 要求提交时提交本次成果
                    R->>S: submit JSON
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
                else 标准事件
                    R-->>U: onEvent(公共普通值)，不暴露内部事件对象
                end
            end
            R->>R: 公共流程记录正常结束、失败、超时或取消
            R->>V: finish(artifacts, success)
            V-->>R: 允许保留的产物路径
            R->>V: 退出本次作用域
            V-->>R: 回收临时 HOME、TMP 和临时资源
            R->>R: 清除运行句柄，保留普通值终态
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
    end
```

Runtime 公共流程的异常退出也必须回收已打开的运行作用域；AgentExecutor 的异常退出必须关闭自己的提交通道。二者各自管理唯一所有权，不互相关闭资源。提交成功只保存本次有效回执，不在结束后重跑格式检查或追加 LLM 自检。本机临时通道不能代替跨进程恢复协议。

### 4.4 本次调用的提交通道

SubmissionChannel 在要求提交的 AgentExecutor.run 期间启动本机回环 HTTP 服务。它保存当前 invocationId、随机调用凭据、确定性 validator 和最新有效回执；不新增磁盘日志或旁路结果文件。服务随本次调用结束而关闭。

AgentExecutor 把 `OPENLIBR_SUBMISSION_URL`、`OPENLIBR_SUBMISSION_TOKEN`、`OPENLIBR_INVOCATION_ID` 作为本次环境值传给 Runtime.run，不传通道对象。它们不是持久偏好，不写入全局 Config。当前会话调用 `python -m openlibr submit --json '{"result":4}'`，也可用 --file 或 stdin 提交 JSON。

CLI 客户端发送 invocationId 与 payload，通道核对凭据和调用身份、检查 JSON，并执行当前阶段 validator。校验失败返回 422 与具体错误，CLI 立即以非零退出返回当前 Agent，允许修正再交；成功返回 SubmissionReceipt(invocationId, receiptId, payload)。后续错误不抹掉此前的有效回执。客户端不通过环境 HTTP 代理转发本机调用凭据。

调用编排只消费程序持有的 SubmissionReceipt，不解析最终回复或工具输出中的“成功”。回执与 Runtime.invocationId 不符时报错。默认业务调用 requireSubmission=true；普通 chat 明确设为 false，可区分 submitted=false 的正常对话完成。`chat --require-submission` 会向任务提供 CLI 提交要求，没有回执时返回未完成。它默认只检验 JSON；知识阶段必须通过 AgentInvocation.validateSubmission 提供结构约束，不把通用 JSON 接收当作知识写入授权。该规则直接在 agent 中实现，不经过结果适配器，也不随产品变化。

通道接收格式和运行状态已实测。真实 OpenCode 调用在会话中执行了 submit，外层返回 submitted=true、complete=true，接收的 payload 为 `{"result":4}`，并非根据回复中的“已提交”推断。尚未实现知识存储事务、重启后的回执恢复或阶段专用 schema。接受提交不自动调用 graph，也不追加 LLM 自检。

### 4.5 完成状态判定

| 执行状态 | 本次有效回执 | requireSubmission | complete |
| --- | --- | --- | --- |
| succeeded | 有 | true | true |
| succeeded | 无 | true | false |
| failed／timed_out／cancelled／unsupported | 有或无 | true 或 false | false，已有回执保留 |
| succeeded | 通常无 | false（普通对话） | true，但 submitted=false |

事件观察和提交都发生在本次运行期间。格式检查在 POST 时完成；会话结束后只关联 Runtime 普通值快照与已有回执，不重跑格式检查或追加 LLM 审查。ContextPlan、Runtime 和回执的调用身份不匹配属于契约错误，不消费为正常完成。

## 5. 续会话、压缩与恢复

阶段进度及恢复不能仅依赖 4.4 的本次调用临时通道。

先装载常驻上下文，再发送首条用户消息。各职责可以复用同一方法文件，但不默认复用全部历史；阶段 1—5 不续用已读过派生内容的会话，要求“忽略”或删几条消息不等于不可见。

工具往返仍受当前阶段范围约束。压缩或原生启动指令只读一次时，适配必须维持或恢复必需上下文；不能用一份历史摘要假称恢复完整方法和事实。无法在原会话可靠恢复时，用新调用明确装载任务进度。

输入装配状态固定到一次调用；组织或方法变化由后续调用重新装配，不静默替换正在执行的指导。是否中止旧调用及版本校验的实现仍待定。

恢复业务先读程序保存的阶段、标记、待查和已查记录，再组装调用。不能仅凭原生 session id 恢复，也不能把未提交计为检查完成。复用原生会话时发送继续任务消息，不冒称第一条用户消息。阶段 6、7 不回填早期上下文或自动重新扩标记。

## 6. 接入待核验项

对每个 harness 分别核验：原生接入及目标版本；系统／项目指令载体和自动加载范围；材料路径与实际已读内容；首条消息、工具、权限范围；结构化成果与产物定位；错误、中断、压缩和恢复；上下文上限及估算；阶段 1—5 派生过滤和第 6 步首次加载。

尚未确定阶段专用提示词和提交 schema、原生会话复用策略、预算估算、装配记录持久化、重启恢复，以及无法满足阶段范围的 harness 应如何接入。本次调用与回执的基础绑定已实现。这里不假设三种 harness 同一原生协议，也不新增后台通用审查或无限自动修复链。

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

OpenCode 产品配置由 OpenCodeConfig 表示；普通 entry 为每次调用构造 OpenCodeRuntime，并绑定 `harness/exec/` 中的 ExecutionEnvironment。createExecutor 把构造入口交给 AgentExecutor。即使直接使用具体 Runtime，也应调用继承的公共 run；子类不能重写 run，运行作用域的公共执行方法也不作为扩展点。

- `configFile`：原生 OpenCode JSON／JSONC 文件，经 `OPENCODE_CONFIG` 传入。相对资源解析、schema 校验以及全局／项目／显式配置合并均由 OpenCode 执行；接入层不提取 provider、不读取认证文件、不改写原文件。
- `model`：可选的 `provider/model` 覆盖；未提供则使用原生配置选出的模型。
- `workDirectory`：本运行工作区；由 RunEnvironment 投影并作为子进程 cwd、PWD 和 `--dir`，不是任意可读范围的替代。
- `database`：原生 SQLite 路径，作为本次运行 state；是否跨 run 保留由 executionEnvironment.persistSessions 决定，默认保留。
- `promptMode`：OpenCode 专属，`append` 或 `replace`，默认 append。append 将 always-on 写成 AGENTS.md 并加入 `instructions`；replace 只设置所选 agent 的 system prompt 槽位。
- `agent`：OpenCode replace 模式使用的原生 agent 名，默认 openlibr；append 模式不创建或选择这个自定义 agent，避免覆盖原生基础提示词。
- `alwaysOnFile`：append 模式写入的 AGENTS.md state 路径；未配置时使用本次运行的 context 目录。
- `environment`：产品级环境覆盖，只进入 RunEnvironment 构造的环境；宿主变量仍受 inheritEnvironment 白名单限制。
- `permissions`：OpenCode V1 的原生 permission 字符串或对象，例如 `"allow"` 或 `{"*":"deny","read":{"**/allowed.txt":"allow"}}`。未提供则保留原生配置。1.19.4 CLI 的 V1 引擎会拒绝 V2 action/resource/effect 数组，接入使用实际引擎接受的格式，不因 schema 接受就宣称运行支持。

自定义 provider、认证插件、MCP、工具与原生认证刷新机制都交给所选 OpenCode 配置加载，不在 Python 中实现某个 provider 的认证特例。认证文件、插件依赖等必须由 executionEnvironment.bindings／readOnlyPaths 显式声明，不能靠暴露整个 HOME 解决。本机 cannbot 只用于集成测试，不是正式代码的默认值。CLI 为非交互执行；原生 ask 权限请求会由 CLI 拒绝，自动化任务需要明确的 allow／deny 策略。

执行环境的文件边界由 ExecutionEnvironment 落实：只读／可写挂载同时约束 read、shell 和脚本，工具级 permission 只是额外一层。工作目录和会话目录的所有权、临时 HOME、清理和保留见 2.7。阶段范围仍由上游选择材料；环境隔离不能替代“哪些事实／派生允许进入上下文”的业务过滤。

#### Always-on 与消息

`ContextPlan` 组合 `alwaysOnContext`、`startupMessage` 和 `manifest`，常驻部分持有有序 blocks。调用方可增删、修改、重排文本块。Agent 按确定顺序生成常驻文本与任务消息，作为 Runtime.run 的普通值参数传入；OpenCodeRuntime 不接收 manifest，也不负责阶段材料选择。prepare／nativeInput 路径已移除。ContextAssembler 核对已解析计划与文本，引用加载和预算估算仍待实现。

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

CLI 为 `opencode run --format json --dir <workDirectory>`；replace 模式额外加 `--agent <agent>`，显式模型和续会话分别加 `--model`、`--session`。append 模式不选自定义 agent，因此使用原生默认 agent 与基础提示词。

继承的 run 返回 void，调用方从 HarnessRuntime 的只读属性取得状态、sessionID、text、error、退出码与 artifacts 的普通值。显式且允许保留的数据库路径可由 artifacts["database"] 查询。不返回 HarnessExecution，不向 Agent 暴露内部执行记录，也不强制生成 request.json、events.jsonl、stderr.log 或 execution.json。

非零退出、error 事件、非法 JSON 或无事件不能算正常执行。OpenCode 原生步骤识别这些情况，基类公共流程统一维护失败状态和资源回收，ProcessRunner 执行进程终止。Agent 读取状态值并关联自己的回执，不要求产品 ResultAdapter。原生迭代历史归一化仍未实现。

#### 验证与示例

通用入口为 `python -m openlibr --config FILE chat --help`；examples.opencode_chat 复用同一入口。`--work-dir`、`--session` 和 `--timeout` 是共同调用输入；OpenCode 的 configFile、model、database、promptMode、permissions 等由 Config 或 `--harness-option NAME=JSON` 提供。例如 `--harness-option promptMode=replace`、`--harness-option permissions=allow`。可用产品选项由 `python -m openlibr harnesses` 查询。CLI 从 AgentResult 的值快照输出状态，不再访问 result.execution。

本机 JSONC 配置文件接入已实际调用成功，模型从文件选择，认证由原生插件完成，没有 Python 侧认证头拼装。工作目录为 `.agents/opencode-config-check/workspace`，数据库独立存于 `.agents/opencode-config-check/sessions/conversations.db`。原生权限实测：read 规则默认 deny、`**/allowed.txt` 为 allow 时，allowed.txt 读取成功，denied.txt 的 read 事件为 error。此版本按原生路径匹配规则执行，不能假定简单文件名或绝对路径规则一定匹配到项目相对路径。

沙箱实测使用 `.agents/environment-live`：OpenCode 在 bubblewrap 中的私有 HOME 启动成功；read 工具能读取工作区内文件，读取 `.agents/environment-live/outside.txt` 返回不存在；在允许的 writable 目录写入成功；通过沙箱内提交 CLI 提交 `{"result":4}` 得到回执，`submitted=true`。认证和插件依赖以逐项只读资源投影，没有挂载整个 HOME。该配置只为本机集成测试存在，不是产品默认值。

迁移后再次用该沙箱配置真实运行 OpenCode，已通过新 entry → Runtime 公共流程 → exec 的调用链完成 `{"result":4}` 提交，外层返回 succeeded、submitted=true、complete=true。自动化测试还在实际 sandbox 内执行提交 CLI 的错误重试与有效提交，校验运行目录回收；另检查取消、超时、原生异常、观察回调异常和无效产物均不能绕过基类退出流程。

依据：[官方配置 schema](https://opencode.ai/config.json)、本机 `opencode --version`／`run --help`／`debug agent`，以及 [v1.19.4 run 源码](https://github.com/anomalyco/opencode/blob/v1.19.4/packages/opencode/src/cli/cmd/run.ts)。HTTP／SDK 传输尚未实现，不假定其端点与 CLI 等价。

图表整理前的三件套源稿保存在 [旧图源归档](others/originals/AGENT-UML-before-consolidation.md)；本次替换的 [接口型 Runtime 方案](others/originals/AGENT-runtime-interface-proposal.md) 也保留原图和迁移依据。两者均不是当前设计入口。
