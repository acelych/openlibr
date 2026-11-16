# Agent 执行包：Agent、Harness 与 Execution

本文讨论通用 Agent 执行包的参与者、用例、功能边界与结构模型。它协调调用方任务、上下文、模型执行和系统工具，业务流程由调用方管理。`openlibr.agent` 下的 agent、harness、exec 集中在同一 Python 包，执行依赖方向为 **agent → harness → exec**；具体 Harness 实现继承公共基类。

**范围与状态：本文定义 `openlibr.agent` 子包的设计，AgentConfig、AgentContext 与 Harness 公共接口以本文为设计基线。** Agent 是工作对象，持有配置和所选 Harness；调用方持有上下文实例。包入口为 `openlibr.agent`；OpenLibr 通过应用装配模块 pipeline 转换 Config 和资源声明后调用该入口。独立 Builder 默认选择 Native，另一实现为 OpenCode；OpenLibr 从 Agent 自有 `~/.agents/adapter/config.json` 读取已选产品，并由应用边界映射为具体类。OpenLibr 业务配置只保存默认 model 选择。

**建模目标：明确执行包的共同能力、接口职责和产品扩展方式。** [调研](research/harness-products-and-modeling-evidence.md) 记录产品机制与差异。产品目标与扩展接口见 1.0、1.3，结构模型见第 3 节。

业务编排与下游 Agent 接入见 [WORKFLOW.md](WORKFLOW.md)。CLI 在运行期间提供工具交互；通用执行包通过显式参数、来源和资源声明接入下游。原稿完整保存在 [归档](others/originals/AGENT-before-upstream-package.md)，逐章节去向见第 8 节。

## 1. 问题、需求与已有基础

### 1.0 产品用例：工作、配置与扩展

建模主体是执行包提供的 Agent／harness 软件能力。角色按交互目标区分，同一人或下游应用可以承担多个角色：使用者借助它完成工作；配置维护者使它适用于工作；扩展开发者接入新的执行实现或工作能力。CLI、GUI 与 Python 是同一能力的交互入口。

```mermaid
flowchart LR
    User["«actor»<br/>使用者"]
    Maintainer["«actor»<br/>配置维护者"]
    Developer["«actor»<br/>扩展开发者"]
    subgraph Product[Agent／harness 软件能力]
        Work([UC-01 委托任务并取得成果])
        Session([UC-02 延续已有工作会话])
        Configure([UC-03 配置 Agent 的工作方式])
        IntegrateCapability([UC-04 接入新的执行实现或工作能力])
        Context([组织本次工作的模型上下文])
        Interaction([与模型开展任务交互])
        Restore([恢复已有会话的工作基础])
        Action([执行工具操作并反馈结果])
        Work -.->|«include»| Context
        Work -.->|«include»| Interaction
        Session -.->|«include»| Restore
        Session -.->|«include»| Work
        Action -.->|"«extend»<br/>模型请求工具操作且允许执行"| Interaction
    end
    User --- Work
    User --- Session
    Maintainer --- Configure
    Developer --- IntegrateCapability
```

采用普通 Mermaid 图元表达 UML 用例语义：角色框、椭圆用例、系统边界和关系分别表示 Actor、Use Case、Subject 与 Association／Include／Extend。

- `«include»` 从基础用例指向必须纳入的共同行为。处理任务需要组织本次模型上下文、开展模型交互；延续会话还需要恢复已有工作基础，并复用处理任务的行为。原生会话历史的存储方式由具体产品决定。
- `«extend»` 从可选行为指向被扩展的用例。工具执行扩展“与模型开展任务交互”，扩展点是处理模型的行动请求，条件是请求了工具操作且该操作被允许；纯对话不触发该扩展行为，拒绝或执行失败属于相应异常场景。
- 配置工作方式和接入新能力分别对应独立用例。任务执行以已绑定的工作配置为前提；配置与运行对象的关系由结构图表达。

图中的共同行为说明用例间的关系；指导、材料、工具和环境的具体要求见用例说明。

| 用例 | 最小目标 | 各产品可自行决定的细节 |
| --- | --- | --- |
| UC-01 委托任务并取得成果 | 提供要求和材料，Agent 在配置的能力与环境中工作，返回任务成果及执行情况 | 工作模式、工具名称、界面和原生事件格式由产品决定；业务完成由下游核验 |
| UC-02 延续已有工作会话 | 在已保留工作基础上补充要求、继续处理 | 产品内部历史、分支、记忆与压缩由产品实现；调用时检查原生恢复支持及兼容条件 |
| UC-03 配置 Agent 的工作方式 | 选择执行实现／模型，提供指导、材料来源、可用能力和环境约束 | 供应商配置、技能目录、原生提示词（prompt）输入位置与审批界面由各产品决定 |
| UC-04 接入新的执行实现或工作能力 | 增加 harness，或通过扩展接口提供指导／工具／运行资源 | 新增 harness 遵循公共契约；工具等扩展按实现能力接入，Python 工具回调的支持范围因实现而异 |

观察、取消、错误处理与资源回收属于交互过程和异常路径。用例描述工作目标，共同能力与扩展接口见第 1.3 节。

### 1.1 上下文组成与产品差异

AgentContext 以常驻内容、多轮正文和资源引用组织托管上下文。系统提示词、技能发现提示、项目约定（如 AGENTS.md）、对话、运行环境说明和工具定义的输入位置与组织方式由具体产品决定。

下表列出产品机制及相应的设计关注点，依据见 [研究第 4—5 节](research/harness-products-and-modeling-evidence.md#4-需要纠正的组成认识)：

| 主题 | 产品机制 | 设计关注点 |
| --- | --- | --- |
| 上下文与历史 | pi 区分会话树、活动分支、消息转换和模型服务请求；Hermes 区分持久历史、缓存提示词和仅用于本次请求的上下文选择 | 分别说明来源记录、持久历史、运行状态与模型输入的关系 |
| 常驻指导与技能发现 | OpenCode 在 skill 工具描述中列技能；pi 的系统提示组织受所选工具影响；Hermes 有固定技能与可变索引、缓存及临时附加的不同机制 | 明确技能发现提示的输入位置、内容更新方式及生效时点 |
| 工具与反馈 | pi 区分模型 content、界面 details 和不发送给模型的 structuredContent；Hermes 使用不同处理协议，部分工具由执行循环处理 | 分别说明工具定义、发现、授权、执行和结果展示的职责 |
| 运行环境与执行位置 | Claude Code 的 Bash sandbox 只覆盖部分工具；pi 默认工具和扩展沿用宿主权限；Hermes 提供多种终端执行后端 | 逐项说明工具的执行环境和隔离覆盖范围 |
| 指导、记忆与扩展 | 产品具有项目规则、跨会话记忆、hooks、子 agent、资源发现和嵌入接口等机制 | 根据使用需求确定接入方式和对应的扩展接口 |

AgentContext 承载调用方托管的正文、资源与规则；具体产品还可有原生指令与历史。来源归属、转换与交付规则见第 4 节。

下游提供任务目标、业务系统提示词、授权的材料来源、业务工具入口、完成要求及资源约束。执行包通过公开参数、显式配置和回调接入下游，负责通用执行；业务状态、队列、标签、领域权限、下游配置和下游 CLI 由应用管理。依赖方向为下游依赖执行包。

| 需求 | 已有基础 | 需要保持的边界或当前范围 |
| --- | --- | --- |
| 对话式工作与任务交付 | Agent、AgentContext、AgentResult、Harness 内部运行入口 | 调用方显式提供对话实例；每次运行创建并回收运行环境 |
| 常驻内容与完整上下文 | AgentContext、Entry、ResourceRef、ContextSerializer | 严格解析授权来源；托管上下文与产品实际模型请求分别表达 |
| 适配不同 harness | Harness 基类、具体实现类、单 harness 配置 | 公共生命周期统一，产品配置由子类声明和校验 |
| 执行系统工具 | ProcessRunner、原生工具事件 | Native 只提供显式授权的 `run_command`；工具执行进入 exec 约束范围，OpenCode 使用其原生工具 |
| 沙箱及资源回收 | AgentConfig.exec、EnvironmentRequirements、ExecutionEnvironment、RunEnvironment | 上游只使用显式策略；应用默认路径、Config 读取和客户端自动投影不属于上游职责 |
| 会话恢复 | AgentContext、productSessionID、persist_sessions、原生数据库 | 托管历史由调用方持有或显式加载，原生恢复须校验模型与策略兼容性 |
| 验证任务成果 | 下游任务通道（如 `task --set`） | 业务成果由下游控制面验证和推进 |

### 1.2 设计约束

- 执行职责分为 Agent 编排、Harness 模型与工具迭代、exec 系统操作；配置值、`AgentConfig` 目录持久化与上下文定义在 utils，AgentConfigBuilder 位于 `openlibr/agent/utils/configbuilder.py` 构造层。
- Agent 通过 Harness 协调执行，双方通过通用的 AgentContext 交换上下文；Entry 中的 ToolCall 记录模型消息中的工具调用。
- Harness 的执行入口是内部 `_runInContext`，由 Agent 在运行前调用；它统一参数及能力检查、状态转换、打开环境、执行原生步骤和回收。Harness 是内部执行基类，不提供公共 `run`、`cancel`、`load`、`eject`、`supports`、`stderr` 或 `returncode` 入口；`_runInContext`／`_runLocked`／`_startRun`／`_validateContext`／`_validateRunArguments`／`_executeWithScope`／`tokenUsage`／`validate` 不重写；子类必须实现抽象方法 `_executeNative` 与 `listModels`，声明 `providerRequired`／`providerId` 后由基类 `validate` 统一落实 Provider 契约，并按需覆盖内部 `_configure` hook 解释产品安装来源、受保护的 `_validateFixedConfig(cfg)` hook 核实 provider／模型一致性与 transport 等产品专属跨固定字段规则：`Harness.prepare(builder, *, paths=None, configDirectory=None, settings=None) -> AgentConfig` 是下游产品配置准备入口，只做产品配置准备，合并完整 root／harness environment，不执行安装静态校验，也不承诺 exec 或模型就绪；`listModels` 是构造期模型发现的必需抽象契约，无法发现模型时必须显式抛 `NotImplementedError` 或返回合法列表，不能依赖基类默认；`validate(cfg)` 是基类不可覆写的生命周期入口，内部按 `cfg.harness.impl` 依次调用 `validateConfig`、Provider 契约（`providerRequired`／`providerId`）、`_validateFixedConfig`、`validateConfigFile`、`validateExecutable`、`validateExecutionPolicy`；`AgentConfigBuilder.build()` 与 Harness 构造自动调用同一入口，LibView 静态管理也消费该入口，不能请求模型。产品只覆写这些产品规则，不覆写 `validate`；`configSchema`、`parseModel`、`providerRequired`／`providerId`、`requiredSettings`、`pathSettings`、`configPathSettings`、`protectedPaths`、`prerequisitePaths`、`_validateFixedConfig`、`formatModel`、`supportedVersion`、`requirements`、序列化器与内部 `_supports` 按需覆盖，基类提供无额外要求的默认实现。产品专用安装检查在实现内复用，不新增第二套流程。子类不能绕过公共流程。
- Harness 由 Agent 持有并串行运行；每次调用创建全新 RunEnvironment，结束后回收进程与运行句柄。
- Agent 会话和状态均不设总运行时限，也不按预算设置启动条件或默认自动重试。资源不足时明确失败，必需输入保持完整。
- 下游根据任务成果和自身完成条件判定业务成功；模型的完成声明、进程退出和工具事件用于运行观测。

### 1.3 共同能力与扩展接口

公共接口描述任务与会话、上下文交付、模型执行、工具行动和运行环境的共同职责；产品特定机制由具体 Harness 实现：

| 共同核心 | 公共契约需要表达 | 留给具体实现的部分 |
| --- | --- | --- |
| 任务与会话 | 当前要求、调用身份、已有会话定位及执行结果 | 历史存储、分支、记忆、压缩与原生会话操作 |
| 上下文交付 | 通过 AgentContext 提供指导与材料，区分来源、正文与实际交付 | 原生指导载体、技能发现、额外注入和最终模型请求 |
| 模型执行 | 选择与绑定可用实现／模型，让模型参与工作 | 模型服务（provider）协议、认证、请求格式与模型专有参数；公共基类不依赖特定模型服务 |
| 工具行动 | 明确可用能力及工具行动的实际结果，能力不能扩大授权 | 原生工具集、MCP、插件、参数／结果协议、调度方式与工具实现 |
| 运行环境 | 显式声明所需资源与实际执行约束，落实所声明的覆盖范围 | 具体后端、工具执行位置和适用的隔离策略 |

Agent 通过 Harness 执行模型与工具交互，会话恢复条件由所选 Harness 及配置策略确定。

扩展优先复用已经存在的边界：

| 扩展位置 | 接入方式 | 职责范围 |
| --- | --- | --- |
| 新 harness | Harness 子类的配置准备与显式类型绑定；应用边界用显式导入的具体类映射 | 产品规则由子类提供 |
| 指导与材料的装配 | AgentContext 公开接口、严格资源解析、产品序列化器；业务正文由下游组合 | 技能发现、记忆与产品内部历史由具体产品管理 |
| 模型与工具的接入 | 具体 harness 的构造与原生扩展机制；NativeHarness 内部提供最小模型循环与工具执行 | 模型服务客户端、工具接口与回调支持范围由具体产品决定 |
| 执行资源与隔离 | AgentConfig.exec／EnvironmentRequirements／RunEnvironment 的声明与执行 | 访问约束由 exec 执行，原生工具审批由产品处理 |
| 运行期间协作 | 事件回调；下游业务入口显式提供 | 执行事件由上游提供，业务状态由下游管理 |

记忆、子 agent、hooks、会话分支、调度与消息网关的接入方案按具体需求确定，并复用上述扩展接口。

核心责任由 Agent、AgentConfig、AgentContext、Harness 和 exec 协作承担；NativeHarness 作为第二实现检验扩展边界。

## 2. 包依赖与职责 UML

### 2.1 依赖图

依赖图仅覆盖包内部；外部模型服务与消息数据流不在图中。实线标运行协作，虚线标构造装配依赖；具体实现对基类的继承关系由第 3 节类图表达。

```mermaid
flowchart TB
    subgraph P[openlibr.agent]
        U[utils：配置值、AgentConfig 持久化、上下文与通用类型]
        C[utils.configbuilder：AgentConfigBuilder]
        A[agent：调用、上下文与结果]
        subgraph H[harness]
            R[公共 Harness 基类]
            O[OpenCode 具体实现]
            M[NativeHarness]
        end
        X[exec：运行环境、隔离、进程与回收]
        A -->|配置与上下文| U
        A -->|构造配置| C
        C -->|读取纯值| U
        R -->|使用通用契约| U
        R -->|prepare／default 操作 Builder| C
        X -->|读取 AgentConfig.exec| U
        A -->|运行协作| R
        A -.->|构造 cfg.harness.impl| R
        O -->|依赖基类| R
        M -->|依赖基类| R
        R -->|公共作用域管理| X
    end
```

Harness 基类定义产品元数据 name、`supportedVersion`、configSchema、features/contextStages、requirements 与序列化器，并提供 default、prepare、parseModel／formatModel、requiredSettings、pathSettings／configPathSettings、protectedPaths、prerequisitePaths 扩展契约；`validate(cfg)` 是基类不可覆写的生命周期入口，内部按 `cfg.harness.impl` 分派产品规则；`protectedPaths(cfg, environment=...)` 接收装配时的完整环境（root common、harness 环境和本次显式 override），adapter 无需重新推断环境；`supportedVersion` 默认 `None`，有已验证版本的产品在子类声明。`providerRequired`／`providerId` 是产品声明的 Provider 元数据：前者表示是否必须配置 Provider，后者表示固定 Provider ID（`None` 表示不固定）；基类不可覆写的 `validate(cfg)` 统一读取这两项并落实契约：`providerRequired=True` 时缺少 `HarnessConfig.provider` 失败关闭，`providerId` 固定时 Provider 必须存在且 `provider.provider` 等于它，否则失败；`providerId` 元数据复用 `ProviderConfig` 的 provider id 规则校验。第三方 adapter 只需声明字段，不需要复制 provider 校验。LibView 的 products DTO 投影这两项，前端只消费 DTO，不按产品名分支。`.name` 只是产品元数据，不进入 HarnessConfig；持久化文档以该 `name` 字符串记录实现引用。公共 `resolve`／`assembleWith`／`implementations()` 已删除；应用 Config 边界的 `HarnessProducts` 用显式导入的 `OpenCodeHarness`／`NativeHarness` 映射产品名，不新增通用 registry／factory。`prepare` 只做下游产品配置准备，不是 Agent 构造路径；`AgentConfigBuilder.validate()` 与 `build()` 使用 `Harness.validate(cfg)` 完成唯一静态校验，Agent 构造只调用 `builder.build()`，再以 `cfg.harness.impl(cfg)` 实例化。配置值与 AgentConfig 目录持久化位于 `openlibr/agent/utils/config.py`，Builder 位于 `openlibr/agent/utils/configbuilder.py`，只保存、复制和冻结值；native residual options 的解释与校验属于 Harness 实现。

执行职责集中在 `openlibr.agent` 子包，Agent 编排代码位于该子包根模块。通用配置与上下文契约归 utils，Builder 也归 utils 的构造层，布局如下：

```text
openlibr/agent/
  __init__.py         # Agent 与明确的公共出口
  agent.py            # Agent 与 AgentResult
  utils/config.py     # AgentConfig、HarnessConfig 等配置值与 Agent 目录持久化
  utils/configbuilder.py  # AgentConfigBuilder 及嵌套 Builder
  utils/              # AgentConfig、AgentContext 等配置值、持久化与上下文契约
  harness/            # 公共基类、产品序列化器（serializer）与具体实现
  exec/               # environment、process 及系统执行机制
  prompts/            # 通用系统／工具资源
```

普通装配函数属于包的构造入口。包初始化、默认资源解析、环境变量处理、提示词组合与路径挂载遵守第 2.2 节的依赖规则。

### 2.2 依赖规则

| 所在位置 | 可以依赖 | 不可以依赖 |
| --- | --- | --- |
| `openlibr.agent` | utils 配置/上下文、`utils.configbuilder` Builder、Harness、标准库；构造阶段使用显式实现类 | 在运行逻辑中直接使用 exec 或具体产品类；下游 Config、业务提示词、领域类型和业务 CLI |
| `openlibr.agent.harness` 基类 | utils 配置/上下文契约、`utils.configbuilder` 的 prepare／default 参数契约、exec、标准库；上游 prompts 的引用定位文本，serializer 生成 reference 来源定位时使用同包 prompts 资源 | 具体 harness 实现、模型供应商协议、Agent 执行主体、下游业务对象 |
| `openlibr.agent.utils.config` | 自身值对象、标准库、显式资源解析 | Agent/Harness/exec 执行实现、产品协议、下游业务对象 |
| `openlibr.agent.utils.configbuilder` | utils 配置值与 AgentConfig 持久化契约、Harness 静态校验入口、标准库；保存 impl 类型；无参 Builder 初始化默认 Native 时仅惰性导入 `NativeHarness` 类；显式调用 default 时转发给 impl | 实例化 Harness、运行或访问网络、查产品注册表、创建 exec／Agent、依赖下游业务对象 |
| `openlibr.agent.harness` 具体实现 | Harness、exec、utils 契约、`utils.configbuilder` Builder、HarnessConfig 的固定字段、native residual options 及原生协议 | Agent 执行主体、下游应用及其配置文件协议 |
| `openlibr.agent.exec` | utils.AgentConfig、通用绑定值、标准库及系统设施；运行资源声明 | Agent 执行主体、harness 状态和原生事件、下游 Config、业务命令或源码位置 |
| `openlibr.agent.utils` | 自身值对象、标准库、显式资源解析 | Agent/Harness/exec 执行实现、产品协议、下游业务对象 |
| 下游应用 | 包的公开入口与值类型 | 包私有运行句柄；不得要求包回读下游全局设施 |

AgentConfig 统一持有公共字段、exec 配置与单个 HarnessConfig；HarnessConfig 的固定字段为 impl、executable、provider、config_file、environment 和 options。Harness 和 exec 使用同一配置；显式运行资源由调用方声明，应用 Config 的转换留在下游。固定字段由 AgentConfig 静态校验，options 只承载所选实现的 native residual，其产品语义由 `validate(cfg)` 校验。AgentConfig 保存、冻结和复制静态字段，并管理 Agent 目录、config.json、revision 与模型缓存持久化；HarnessConfig 只保存、冻结和复制值。两者都不导入或认知 Harness 执行类。

调用方注入提示词组合回调时，上游不导入下游调用方；接口只约束通用参数与返回值，业务含义由回调闭包及其拥有者解释。

### 2.3 协调责任

**Agent 负责协调任务与执行契约，具体 Harness 负责模型响应解析和工具迭代，exec 负责系统操作与隔离。**

| 参与者 | 提供或决定 | 不承担 |
| --- | --- | --- |
| 外部下游任务 | 目标、业务提示词、材料、可用业务入口、确定性验证与业务完成条件 | 拼装原生命令、解析原生事件 |
| Agent | 持有 cfg 和所选 Harness，接收 context 与消息，提供上下文仓库 | 模型供应商协议、系统工具的宿主执行、下游状态推进与业务提交 |
| AgentContext | 托管正文、资源引用与编辑规则；实例由调用方持有 | 业务阶段判定、模型执行、选择 harness |
| Harness | 产品校验、上下文序列化、内部同步运行、取消信号消费、结束状态和作用域所有权 | 公共运行入口、业务成功判定、解释领域答案 |
| 具体 harness | 原生提示词交付、模型响应、工具请求／反馈、会话标识和产品内部历史 | 改变调用方授权、扩大挂载范围或将内部对象传给 Agent |
| exec | 运行环境投影、系统进程、隔离、输出采集、产物导出与清理 | 工具描述的语义、模型消息和下游数据模型 |

下游业务工具通过调用方提供的命令或服务访问；上游不内置 OpenLibr 业务动作集合。NativeHarness 的 `run_command` 属上游通用执行设施，与下游业务工具分属不同所有权。

### 2.4 外部视角与单一包入口

**外部看到的是一个可配置、可复用的 Agent 执行器。** 调用方为它选择执行实现、提供指导与执行条件，再提交任务，取得结果或继续已有会话。agent／harness／exec 是内部责任划分，调用方通过单一入口使用。

子包名为 **`openlibr.agent`**，日常入口导出 Agent、AgentConfig、AgentConfigBuilder、AgentContext、AgentResult；AgentConfig、PathConfig、EnvironmentPolicy、HarnessConfig、ProviderConfig 与 AgentContext 等配置值、持久化契约与上下文定义在 utils，AgentConfigBuilder、PathConfigBuilder、EnvironmentConfigBuilder、ExecConfigBuilder、HarnessConfigBuilder 定义在 `openlibr/agent/utils/configbuilder.py` 构造层，根入口再导出，Harness 是扩展点。EnvironmentPolicy、PathBinding 是 utils 中的配置值；EnvironmentRequirements、ExecutionEnvironment、ProcessRunner、ProcessExecution、EnvironmentUnavailable 提供运行资源与执行设施。BodyManager、ResourceManager、原生事件与 RunEnvironment 句柄留在内部；应用边界用显式导入的具体 Harness 类映射产品名并绑定到 Builder，不使用产品目录或注册表。

普通调用使用 Agent、AgentConfigBuilder、AgentContext 与 AgentResult；`Agent` 直接承担任务，持有已绑定的配置与执行实现，接受任务文本并返回可读取结果。高级接入与具体实现扩展复用已有设施：

| 使用场景 | 根入口的公共名称 | 对外含义 |
| --- | --- | --- |
| 普通任务调用 | Agent、AgentConfigBuilder | 组合 Builder 后构造 Agent(builder)，调用 run(context, message)，读取结果 |
| 声明指导与材料 | AgentContext | 通过公开接口组织常驻来源、用户／模型／工具正文与资源 |
| 保存或延续对话 | Agent 的上下文仓库方法 | newContext 新建调用方持有的实例，loadContext 只读取已保存实例，saveContext 显式保存 |
| 设置执行约束 | AgentConfig.exec、PathBinding | 调用方设置统一配置中的执行约束；沙箱由 Harness 内部运行入口打开和回收 |
| 接入新 harness（扩展点） | Harness | 子类实现配置准备、序列化器与执行步骤；应用边界枚举并显式绑定具体类 |
| 声明具体实现所需设施（扩展点） | EnvironmentRequirements、ExecutionEnvironment、ProcessRunner | 供具体实现构造和执行使用，不进入 Agent 调用结果 |

RunEnvironment 句柄、原生事件解析、产品内部历史与工具执行状态不进入普通调用接口。根入口仅导出公共名称，私有运行对象留在包内。

调用形式如下：

```python
from pathlib import Path
from openlibr.agent import Agent, AgentConfigBuilder
from openlibr.agent.harness.entry.opencode import OpenCodeHarness

builder = AgentConfigBuilder().paths.workspace(Path("/project"))
builder.harness(OpenCodeHarness)
coder = Agent(builder)
context = coder.newContext()
result = coder.run(context, "检查项目，修复失败的测试")
print(result.text)
```

`Harness.prepare(builder, *, paths=None, configDirectory=None, settings=None) -> AgentConfig` 只做下游产品配置准备（如 OpenCode 补装 config_file、database），合并完整 root／harness environment，产品安装来源由具体子类的内部 `_configure` hook 解释；它不读取 auth/session，不改动 exec，也不承诺 exec 或模型就绪。prepare 在 Builder 副本上工作，不修改原 builder，返回冻结快照；它不执行安装静态校验，也不是 Agent 构造路径。丢弃返回值后以不同参数再次调用不承诺相同结果；独立调用方需要静态校验时使用 `AgentConfigBuilder.build()` 或 `Harness.validate()`。OpenLibr 的 pipeline 与 LibView 生产路径不调用 prepare，只读取已保存的 Agent 配置；应用也不在下游复制产品路径或安装判断。独立 Builder 默认 host + inherit_home；选择 OpenCode 时宿主原生 auth/session 由产品自行读取，且仅在 host + inherit_home 时探测宿主环境／XDG（显式 root／harness environment 覆盖宿主），sandbox 下凭据仍须显式提供（至少显式模型或原生配置文件，以及需要持久会话时的数据库与授权绑定），否则构造会在启动前失败。产品 `default(builder)` 只在显式调用 `harness.default()` 时执行，Agent 不自动调用。应用侧 Config 到这些设置和资源声明的转换由下游完成，见 WORKFLOW 2。

### 2.5 Agent 对象与输入契约

#### 2.5.0 API 设计哲学

构造 API 以对象链为入口，用户沿对象链操作真实对象，方法名由所属对象与字段直接表达。以下原则是 2.5 及后续配置示例的约定。

1. **链式构造、一切皆对象。** 用户直接与所属对象交互。root `AgentConfigBuilder` 只展开 `paths`、`environment`、`exec`、`harness`、`model()`，以及 `validate()`／`build()`；每个字段只出现在其所属对象上。`workspace` 归属于 `paths`，通过 `paths.workspace` 访问；`harness(impl)` 选择执行实现类，无参 `harness()` 选择 Native。
2. **builder 字段就是 cfg 字段 setter。** 链式末梢方法名与最终值对象字段同名：`cfg.exec.network(False)` 写 `EnvironmentPolicy.network`，`cfg.harness.provider(ProviderConfig("https://provider.example/v1", provider="vendor"))` 写 `HarnessConfig.provider`。对象、字段和方法在调用点直接对应。
3. **命名规则固定。** 单个词的字段 setter 用原词：`workspace`、`provider`、`network`、`executable`。超过一个词的字段用 snake_case：`read_only_paths`、`config_file`、`backend_executable`、`base_url`、`api_key_env`。偏正／动宾短语和双字词动作是小驼峰方法：`injectEachTurn`、`dropUserMessages`、`setAlwaysOn`。字段与方法在调用点可直接区分。
4. **模块化自由装配。** `AgentConfigBuilder(source)` 接受 Builder 或 AgentConfig 并复制整套配置；显式 impl 原样复制，不因复制触发默认 Native 惰性加载；未绑定的纯值配置复制后仍未绑定；只有新建 Builder 或无参 `harness()` 选择 Native。派生 builder 可以覆盖任意对象／字段；高级对象的显式值覆盖低级默认值和来源值。
5. **builder 返回 builder，builder 复用 builder。** 每个 builder 对应一套固定语境下的具体设计。换 harness、workspace 或 provider 时派生新 builder 并重新 `build()`，每个 builder 只保存一套 harness setup。`AgentConfig` 是不可变快照，builder 是可变构造器；`build()` 是静态配置组合步骤，不是可直接使用的最终产物，公共就绪边界是 `Agent(builder)` 构造完成。
6. **静态字段自由输入，按层校验。** builder 只承载 build 前的静态配置，静态字段的值是自由输入。`AgentConfigBuilder.validate()` 组合配置并调用 `Harness.validate(cfg)`；`build()` 先调用 `self.validate()`，再返回 `AgentConfig`。`Harness.validate(cfg)` 是唯一静态校验入口，负责安装、配置、executable、config_file 和执行策略；`Agent` 构造只调用 `builder.build()`，再以 `cfg.harness.impl(cfg)` 实例化并调用 Harness 的模型发现验证配置模型；Harness 构造自动复用同一校验入口；run 时再校验资源可用性、模型／能力／会话兼容性。各层失败即关闭，未通过核实的值不进入下一层。`Agent(builder)` 构造成功即 Harness 已打开且模型发现已完成，可直接使用；`build()` 本身只产出静态快照。
7. **模型在构造时固定，会话状态由调用方持有。** 模型在 `Agent` 构造时从已有配置项选定并固定；构造后不能修改当前 Agent，切换模型必须用另一个已有配置项构造新 Agent。不存在运行期模型切换、目录刷新或 catalog 维护入口。`AgentContext` 不是 Agent 可切换的当前状态：它由调用方持有，每次 run 显式传入；`loadContext` 只读取已保存实例。
8. **模型由构造参数固定并接受发现结果校验。** `Agent(builder)` 构造时由所选 Harness 发现产品模型；builder 根级 `model(value)` 接受 `ModelSpec | None`，只做类型／形状校验。若配置了模型，其 provider/name 必须出现在发现结果中，否则构造失败；reasoning 不参与该成员校验；未配置模型允许（OpenCode 使用原生默认，Native 运行前仍失败）。`AgentConfig` 只公开 `model()` 读取该固定值，不保存运行期 catalog；不存在 `availableModels()`、`useModel()` 或 `listModels()`。`ModelSpec` 是发现结果与固定值对象，不进入 `HarnessConfig` 或 `HarnessConfigBuilder`；模型发现的缓存状态归同级 `ModelConfig`。
9. **新增、读取与切换分离。** 上下文由调用方持有：`newContext` 新建，`loadContext(id)` 只从 adapter 仓库读取已保存实例，`listContexts` 列出可读取项；Agent 不维护可切换的当前 context，每次 run 直接传入实例，也不提供 Agent 级 `eject`；Harness 只在内部运行入口持有引用，没有公共 load／eject。模型没有运行期新增或切换入口；需要不同模型时构造新的 Agent。
10. **三类输入分离。** 静态字段在 build／构造时校验；模型在构造时固定；单次 run 输入由 `AgentContext` 的运行时字段（environment、cancellation、observer、requiredCapabilities）承载，只作用于本次调用，不改变静态配置，也不写入 `saveContext` 文档。`Agent.run(context, message)` 只接收 context 与 message；失败、取消或 unsupported 都不删除、不回滚本次追加的轮次，`AgentResult.turns` 表示本次运行新增且运行结束后仍保留的轮数。运行结束后清空这些运行时输入。
11. **目的。** 用户每一步操作的语境都清晰可辨；scope、字段名和方法形态直接表达对象和语义。禁止 `active`、`harnesses` 多组、`useHarness`、`withActiveHarness`、`group` 这类把“选择配置组”与“设置字段”混在一起的入口。

Agent(builder) 在初始化时只调用给定 builder 的 `build()`，成为 AgentConfig 的唯一所有者，随后以 `cfg.harness.impl(cfg)` 构造所选 Harness 并调用其模型发现；构造成功即 Harness 已打开且模型发现已完成，失败在构造阶段暴露。若 builder 配置了模型，构造会验证其 provider/name 属于发现结果；未配置模型允许（OpenCode 由原生配置选择模型，Native 运行前仍失败）。无网络或 provider 服务不可用时构造失败，不提供离线占位或延迟初始化。AgentConfig 的静态字段为 paths、environment、exec、harness 和 revision：paths 为 `PathConfig(workspace, adapter)`，exec 为第 5.3 节的 `EnvironmentPolicy`，harness 为单个 `HarnessConfig`。`AgentConfig.model()` 只读返回构造期固定值，不保存 catalog；`Agent.model()` 返回同一值。`ModelSpec(provider, name, reasoning=None)` 是模型选择的不可变值对象，provider 与 name 标识产品模型，reasoning 为可选推理档位；`ModelConfig` 是同级配置项，持有 `specs`、`discoveredAt`、`stale` 和 `harness`，并管理 `models.json` 缓存。HarnessConfig 含 impl、executable、provider、config_file、environment 和 options；impl 是未解释的类值，provider 为不可变 `ProviderConfig(base_url, api_key_env=None, *, provider)`，其中 provider id 必填，options 只承载所选实现的 native residual。AgentConfig 只持有单个 harness，不保留任何多组选择状态。

`AgentConfigBuilder` 是可变 fluent 构建器，位于 `openlibr/agent/utils/configbuilder.py` 构造层；配置值与 AgentConfig 持久化留在 `openlibr/agent/utils/config.py`，根入口继续导出 Builder。root 提供四个 scope、根级 `model()` 与 validate／build：`paths` 返回 `PathConfigBuilder`，`environment` 返回 `EnvironmentConfigBuilder`，`exec` 返回 `ExecConfigBuilder`，`harness` 返回 `HarnessConfigBuilder`；`model(value)` 只接受 `ModelSpec | None`，构造期固定模型随 source／toBuilder 复制；workspace、adapter 与 environment 映射分别通过这些 scope 的入口访问。`AgentConfigBuilder(source)` 接受来源 Builder 或 AgentConfig，复制整套设置形成独立副本，之后两者互不影响；显式 impl 原样复制，不因复制触发默认 Native 惰性加载，未绑定的纯值配置复制后仍未绑定；只有全新 Builder 或无参 `harness()` 选择 Native。`build()` 先调用 `self.validate()`（组合配置并调用 `Harness.validate(cfg)`），再返回 `AgentConfig`；静态部分为不可变快照，之后修改 builder 不影响已 build 的配置。公共就绪产物仍是 `Agent(builder)`。`AgentConfig` 的静态部分是快照，`toBuilder()` 委托 `AgentConfigBuilder(self)` 从快照复制 paths、environment、exec、单个 harness 与模型，返回独立的 `AgentConfigBuilder`，revision 从 0 开始；它保留快照中的显式 impl，不先加载 Native。它是由静态快照回到动态构造的唯一入口。未显式选择实现的全新 root Builder 才默认 Native。

各 scope 遵循同一约定：单字段使用同名 getter/setter，无参调用读取当前值，有参调用写入；映射或整体对象使用动作方法（如 `policy`、`environment.set`、`__call__`）。这些 Builder 方法返回 root，便于继续链式选择 root 或另一个 scope；`options` 是真实字典，赋值／update／del 遵循 Python 语义，不返回 root，也不参与链式写入。

`PathConfigBuilder` 暴露 `workspace(value)` 与 `adapter(value)`。`EnvironmentConfigBuilder` 是开放键 map scope：`set(name, value)` 写单键，`update(mapping)` 合并整份映射，`__call__()` 读取当前映射。pipeline 中根 AgentConfig.environment 只承载 common 值，单个 HarnessConfig.environment 承载 harness 作用域；运行时环境按 root AgentConfig.environment → HarnessConfig.environment → 单次 run environment 的顺序合并，后者覆盖前者。

`ExecConfigBuilder` 为每个 `EnvironmentPolicy` 字段提供同名 getter/setter：mode、backend_executable、temp_root、artifact_directory、workspace_access、inherit_environment、read_only_paths、writable_paths、bindings、protected_roots、runtime_paths、network、persist_sessions、retain_on_failure、inherit_home；`policy()` 读取整份策略，`policy(value)` 整体替换。`exec.mode("sandbox")` 会清除 inherit_home。

`HarnessConfigBuilder` 操作唯一的 HarnessConfig。`harness(impl)` 把显式实现类写入 `impl` 并返回 root，只保存类型，不调用默认方法、不安装产品；无参 `harness()` 等价于选择 NativeHarness 并返回 root，不再兼任读取。`harness.impl()` 读取当前类型；`harness.default()` 直接调用 `impl.default(rootBuilder)` 并返回 root，不保护此前显式值、不限定只能写 options，也不增加模板回调协议。需要读取冻结配置时使用 `builder.build().harness`。

固定字段各有同名 getter/setter：executable、provider、config_file、environment；provider 只接受 `ProviderConfig`、None 或来源 builder，裸 URL 字符串无法确定 provider id 因而被拒绝；environment.set(name, value) 写单项，environment.update(mapping) 合并整份映射。`harness.options` 是 Builder 拥有的真实可变字典，直接使用 Python 字典操作：`builder.harness.options["requestTimeout"] = 30`、`builder.harness.options.update({...})`、`del builder.harness.options["key"]`；不再提供 `native(...)` 或 `default(name, value)` 字典助手。`build()` 深拷贝冻结 options，复制 builder 与 `toBuilder()` 的嵌套字典／列表相互独立。上述 Builder 方法返回 root；`options` 的赋值、update、del 返回 Python 字典语义的结果，不返回 root。

切换 harness 通过派生 builder 完成，每个 builder 保存一套 setup：

```python
base = AgentConfigBuilder().paths.workspace(repo)
base.harness(OpenCodeHarness).harness.provider(
    ProviderConfig(
        "https://provider.example/v1", "PROVIDER_KEY", provider="vendor",
    )
)

native = (
    AgentConfigBuilder(base)
    .harness(NativeHarness)
    .harness.provider(
        ProviderConfig(
            "https://provider.example/v1", "PROVIDER_KEY", provider="native",
        )
    )
)
default_native = AgentConfigBuilder(base).harness()  # 无参选择 NativeHarness
```

既有 `Agent` 的配置快照可通过 `AgentConfig.toBuilder()` 转回动态 builder，用于切换静态设置或派生新的 setup；派生后重新 `build()`，原 `AgentConfig` 保持不变。`toBuilder()` 复制静态字段与构造期模型：

```python
next_agent = Agent(agent.cfg.toBuilder().paths.workspace(other_repo))
```

模型是构造期固定值：`Agent(builder)` 构造时由所选 Harness 发现模型，并验证 builder 配置的模型属于发现结果。`AgentConfig.model()` 与 `Agent.model()` 只读返回同一固定值；不存在 `availableModels()`、`useModel()` 或 `listModels()`。需要不同模型时，用另一个已有配置项派生 builder 并构造新的 Agent；不能修改当前 Agent。

```python
agent = Agent(AgentConfigBuilder().model(ModelSpec("vendor", "model")))
agent.model()  # 构造期固定值
```

`AgentConfig` 保存静态生效值；来源合并（包默认、config.json、显式环境覆盖、显式设置）由 Builder 或 pipeline 在构造前完成，写入后即为当前值。explain(key) 返回当前值、键有效性（无效键报错）与来源标记 `current`，不追溯包默认、config.json、环境或显式层。单 harness 下键路径为 `paths.workspace`、`exec.read_only_paths`、`harness.impl`、`harness.provider.base_url`、`harness.config_file` 等，不包含多组选择状态。固定字段的默认值、静态校验与保存入口统一归 AgentConfig；Builder 的 options 是真实可变字典，直接赋值、update 或 del，`build()` 时深拷贝冻结。options 只接受 JSON 值（None、str、bool、int、有限 float、str 键 dict、list）；不接受 Path 等非 JSON 对象，路径配置须在进入 options 前转成字符串。`AgentConfigBuilder.validate()` 组合配置并调用基类 `Harness.validate(cfg)`；`build()` 先调用 `self.validate()`，再冻结静态配置。options 只承载 native residual，由 `Harness.validate(cfg)` 按 `cfg.harness.impl` 分派产品规则，校验安装语义与存在性。Agent 构造只调用 `builder.build()`，再以 `cfg.harness.impl(cfg)` 实例化、自动复用 `Harness.validate(cfg)` 并调用模型发现验证配置模型；资源可用性、模型／能力／会话兼容性在 run 时校验。`build()` 本身不实例化 Harness；`Agent(builder)` 构造阶段完成静态校验和模型发现，失败即关闭。配置界面读取固定字段与子类 configSchema。切换 harness 或模型需要以新 builder 重新构造 Agent，既有 Agent 不提供运行期切换入口；cfg.save 显式保存静态配置，传入 `expectedRevision` 时按已发布 revision 做乐观冲突检查，不带该参数才是显式覆盖。`harness.config_file` 的相对路径在 Builder 与 `fromDocument` 边界按 Agent 目录解析，不按进程 cwd；`AgentConfig` 只保存锚定后的绝对路径，无法确定 Agent 目录的裸 `HarnessConfig` 拒绝相对路径。

持久化与加载兼容采用最小无反射方案：AgentConfig 保存为 schemaVersion 5 文档，只含单个 `harness` 字段，保存普通字段、`harness.provider`（provider id、base_url、api_key_env）并把 harness 实现写成 `name` 字符串（如 `"opencode"`），不保存 `impl` 类型；模型是构造期固定值，不进入静态文档，`toDocument`／`save` 均不持久化模型。`load`／`fromDocument` 接受可选 `impl` 与 `implementations` 映射：文档有 impl name 时优先使用显式 `impl`，否则用 `implementations[name]` 解析具体 Harness 类；缺少映射或名称未知时失败关闭，不默认查找类、不反射导入，也不恢复 `Harness.implementations()`。应用边界用显式映射（如 `HarnessProducts.mapping()`）传入 `implementations`，上游 utils 不导入具体产品。`fromDocument` 同时接受 schemaVersion 1—5 文档，但旧 v1—v4 的 `gateway` 对象不含 provider id，无法恢复为有效 `ProviderConfig`；非空 gateway 在加载／检查时明确失败并提示改写为 schema v5 `harness.provider`，`gateway: null` 仍可读取其他字段。旧 v1／v2／v3 文档没有 impl name，仍需显式 `impl` 绑定，读取旧 `harnesses` map 或 `name` 时只用于折叠静态字段，旧 `name`／`activeHarness` 不用于选择执行类。旧文档中的 model 字段在加载时忽略并丢弃。现行 API 只提供单 harness 结构，构造入口不包含 useHarness／withActiveHarness。旧键只出现在加载迁移说明中，不作为构造契约。

ProviderConfig 的 provider 是必填 provider id，base_url 必须是绝对 HTTP／HTTPS URL，且不含 userinfo、query、fragment、空白或控制字符；api_key_env 为可选环境变量名（None 表示不使用）。裸 URL 字符串不能生成 `ProviderConfig`。provider 是固定字段，具体子类负责把它映射到产品协议：OpenCode 在静态校验阶段要求 provider id 与模型 provider 一致，Native 要求 provider id 为 `native` 并把 base_url 映射为 chat completions 端点；provider 只由固定字段承载，产品选项不重复设置 provider。

独立 Builder 也支持零配置本地运行：

```python
from openlibr.agent import Agent, AgentConfigBuilder
from openlibr.agent.harness.entry.opencode import OpenCodeHarness

builder = AgentConfigBuilder().paths.workspace(repo)
builder.harness(OpenCodeHarness)
agent = Agent(builder)
context = agent.newContext().setAlwaysOnText("...")
result = agent.run(context, "...")
```

独立 `AgentConfigBuilder` 默认选择 Native，`mode="host", inherit_home=True`；显式选择 OpenCode 时使用宿主 HOME／XDG 与 OpenCode 原生 config/model/auth/session，无需显式 config_file、database 或认证绑定。Agent 构造不调用 `Harness.prepare`；独立下游产品装配可按需显式调用它，只在缺失时补装安装配置，不读取 auth/session，也不改 exec；产品 `default()` 只有显式调用 `harness.default()` 才执行。OpenLibr 应用 pipeline 不再从 Config 生成 exec 策略，而是原样读取 Agent 自有 `AgentConfig.exec`；workflow 装配只接受 sandbox，host 模式在装配前直接拒绝。直接 `AgentConfig(...)` 构造仍默认 sandbox。

#### 2.5.1 对象语义和生命周期

| 对象／概念 | 语义 | 生命周期与使用范围 |
| --- | --- | --- |
| Agent | 持有 cfg（含构造期固定模型）和所选 Harness，可承担多次任务 | 构造后供调用方重复使用；对话实例由调用方持有；模型不可修改 |
| AgentConfig | Agent 目录与配置持久化所有者：目录布局、schema v5 config.json、revision、impl 映射、config_file 锚定与模型缓存快照 | 由 builder 在构造期冻结；调用方显式 `saveTo` 发布；模型缓存作为派生快照按目录读取／失效，Agent 构造不读取 |
| ModelSpec | provider、name、reasoning 的不可变模型标识 | 由 builder 在构造期选定并由 `AgentConfig` 只读保存；构造后固定，不进入静态配置与持久化文档 |
| ModelConfig | `specs`、`discoveredAt`、`stale`、`harness` 的发现缓存值，并负责 `models.json` 读写／失效／新鲜度 | 由 `AgentConfig.models` 暴露；刷新由 `AgentConfig.refreshModels` 经 `Harness.listModels()` 写回；只服务 LibView 与 checks，不参与 Agent 构造 |
| AgentContext | 调用方持有的正文、资源、规则与产品会话定位，并承载本次 run 的 environment／cancellation／observer／requiredCapabilities | 按需创建、读取和显式保存；每次 run 传入并由 Harness 内部运行入口持有引用，引用保留到下一次 run 或 Agent 释放；run 结束只清空本次运行输入；Agent 不持有可切换的当前 context |
| 一次调用 | 当前消息、context 及 context 承载的单次运行输入 | 一次 run 的执行过程；结束时清空 context 的运行时输入，已追加轮次保留 |
| 原生会话 | 由具体 harness 保存和解释的历史工作基础，用标识定位并检查恢复条件 | 仅在兼容的产品、模型与执行策略下恢复 |
| Harness／RunEnvironment | Harness 随 Agent 存续；RunEnvironment 每次调用打开、结束后回收 | 进程和临时资源随本次运行管理，业务恢复记录由下游持有 |

独立工作通过 newContext 创建实例；延续同一实例直接再次 run，跨调用恢复使用 loadContext(id) 读取的实例。loadContext 只读取保存内容，不改变 Agent 的当前 context。原生 productSessionID 在 context 上定位，并受产品与策略兼容性约束。同一 Agent/context/原生会话的重叠运行在请求前拒绝。

```python
first = coder.run(context, "检查登录流程")
second = coder.run(context, "按刚才的结论继续修改")
coder.saveContext(context)
```

#### 2.5.2 构造与输入默认值

- 普通消息追加为本次用户 Entry，稳定文件来源通过 context.setAlwaysOn 提供，字面文本通过 context.setAlwaysOnText 提供。
- 业务模板由调用方组合为消息；上游使用正文与资源引用。
- context.base 是创建/加载时确定的 Path，相对资源按它解析，默认取显式传入的 workspace。
- adapter 默认位置：`~/.agents/adapter`，由 `AgentConfig` 统一解析（`adapterDirectory`／`configPath`／`modelsPath`／`contextDirectory`）；新建 `AgentConfigBuilder()` 委托它取得默认 adapter，显式 root 与 `OPENLIBR_AGENT_DIR` 同样生效，Builder 不复制目录规则。
- `Agent.run(context, message)` 只接收 context 与 message。单次运行输入由 context 的运行时字段承载：environment、cancellation、observer、requiredCapabilities 只作用于本次调用；运行结束后 Agent 清空这些运行时输入。失败、取消或 unsupported 不删除、不回滚已追加轮次；`AgentResult.turns` 是本次运行新增且运行结束后仍保留的轮数。能力要求仅叠加需求，绑定策略不变；环境映射不改变挂载或网络策略。
- 配置按层校验：`AgentConfigBuilder.validate()` 组合配置并调用 `Harness.validate(cfg)`；`build()` 先调用 `self.validate()`。Agent 构造只调用 `builder.build()`，再以 `cfg.harness.impl(cfg)` 实例化；Harness 构造自动复用 `Harness.validate(cfg)`，并保持模型发现；run 再校验资源可用性、模型／能力／会话兼容性。context 的来源、结构与阶段规则在 run 前校验。执行失败、取消或不受支持时，保留对应状态、错误与已有成果。

#### 2.5.3 装配与运行如何连接

Agent 构造时只调用 `builder.build()`，构建 AgentConfig 后直接执行 `cfg.harness.impl(cfg)`；公共初始化持有 cfg、提供 ProcessRunner、自动复用 `Harness.validate(cfg)` 统一静态校验，并调用 Harness 的模型发现验证配置模型。子类使用基类提供的受保护执行设施。运行时装载调用方 context，校验后追加消息，进入 Harness 内部运行入口。

Agent 的执行逻辑通过 Harness 协调，产品协议由具体实现和序列化器处理。Agent 每次 run 直接传入调用方持有的 context，不维护可切换的当前 context，也不提供 Agent 级 eject。Harness 的 `_runInContext` 属于内部执行路径，公共入口只经 Agent：Agent 在同一临界区内校验上下文并运行，不存在公共 load 后再 run 的时间窗；内部引用在本次 Agent 生命周期内可续用，下一次运行替换或 Agent 释放时结束。更换 harness 需重新构造 Agent。

Harness 内部运行入口打开并回收本次 RunEnvironment，模型/工具正文写回传入实例。Agent 从 context 读取单次运行的 environment、cancellation、observer 与 requiredCapabilities；运行结束后清空这些运行时输入，已追加轮次保留。保存对话由调用方另行请求。

调用方显式提供 AgentConfigBuilder 和业务指导；来源合并由 Builder 或 pipeline 完成并形成当前生效值，资源默认值由执行包提供，调用方可显式覆盖。沙箱不可用时直接失败，不回退到 host 模式。工具选择和扩展由选中实现检查支持。

#### 2.5.4 下游接入约束

OpenLibr 的 Config 转换、业务保护根、素材和客户端资源声明、WorkflowChannel、任务绑定与提交推进由下游负责；应用将明确设置、已授权来源、入口数据以及 context 上的单次运行输入交给 Agent。目标流程是：应用边界从 Agent 自有 `~/.agents/adapter/config.json` 读取 schema v5 `AgentConfig`（含 harness 实现、固定字段、options、exec 与 environment），OpenLibr 只把默认 model 选择写入 builder；该选择只承载 provider/name，选项来自 Harness 发现缓存，页面不能手工添加模型，reasoning 仅是展示／执行参数、不参与默认 model 选择，context window 当前不提供。pipeline 不再从 OpenLibr Config 现场拼 harness 设置。`Agent` 构造只调用 `builder.build()`，再以 `cfg.harness.impl(cfg)` 完成实例化与模型发现，并验证配置模型属于发现结果；首次 Agent 配置由应用显式使用 `AgentConfigBuilder` 和 `AgentConfig.saveTo(expectedRevision=None)` 创建并保存，不进入 Agent 构造。`Harness.prepare` 只是可选的产品配置 helper，pipeline 与 LibView 不调用它，之后只读取已保存的 `config.json`；未配置模型允许（OpenCode 使用原生默认，Native 运行前仍失败）。Agent 配置缺失时失败关闭；pipeline 构造 Agent 时由 `Harness.listModels()` 实时发现并验证配置模型，不读取 `models.json`，因此模型缓存损坏只影响 LibView 模型展示／选择与 Agent checks，显式 refresh 可修复。`AgentConfig` 只公开 `model()` 读取构造期固定值，不存在 `availableModels()`、`useModel()` 或 `listModels()`；需要不同模型时用另一个已有配置项构造新 Agent。`ModelSpec` 仅作为发现结果与固定值对象，用户入口不提供字符串解析；`ModelConfig` 只承载 `models.json` 缓存。静态 HarnessConfig 不包含模型。业务状态由下游独立调度；复用已绑定的 Agent 配置时，各状态保持独立，会话不默认跨状态续用。下游接入映射见 WORKFLOW 2.4；上游负责显式输入、统一执行路径和通用结果，业务状态由下游解释。OpenLibr 的 `openlibr.pipeline` 只保留薄公开入口，内部委托给 `openlibr.assembly` 的有界模块：composition root 只读取一次业务 `Config` 并传明确值；公开入口以显式 `agentDirectory` 与 `implementations` 调用 `AgentConfig.open` 读取 `AgentConfig`，`HarnessAssembler` 只把显式 adapter override 应用到下游 builder，workspace、默认 model 与 workflow policy 分别由 pipeline 与 `WorkflowAssembly` 直接设置，`ClientResources` 声明客户端资源；workflow 保护另由 `WorkflowTarget`、`ProtectedResources`、`WorkflowPolicyAssembler`、`WorkflowIsolation` 与 `WorkflowAssembly` 承担。`AgentConfig` 直接拥有配置与缓存持久化（目录与文件持久化、revision、impl 映射解析、文档↔值归 `AgentConfigCodec`、缓存状态与 `models.json` 编解码归 `ModelConfig`），不存在 `AgentSettings`／`AgentProfile` 平行 facade。公开入口只组合这些对象，不保留无归属的模块级 helper。

#### 2.5.5 可运行示例

`examples/` 提供两个不依赖真实模型的应用级示例，只使用公开入口，不复制 pipeline 内部装配：

- `examples/config_to_agent.py`：`Config → createAgent`，展示 context 复用、多轮、失败重试与 `AgentResult.turns`；运行 `python -m examples.config_to_agent`。
- `examples/workflow_states.py`：`createWorkflowAgent` 工厂、`WorkflowRunner` 与真实 `WorkflowChannel`。最小 controller 提供任务队列和 taskId 绑定；Agent 经 `context.environment()` 使用与 `task --get`／`task --set` 相同的 `taskGet`／`taskSet` 客户端提交，展示每个业务状态创建一个 Agent、同状态任务复用同一实例、状态推进后新建，以及拒绝后同一 taskId 重试；运行 `python -m examples.workflow_states`（要求 sandbox 与 `bwrap`）。

`examples/dummy_harness.py` 是只实现 Harness 契约的最短 adapter，两者都经应用 pipeline 的公开入口接入。说明与命令见 [examples/README](../examples/README.md)。

### 2.6 接口契约与输入模式

普通调用使用 Agent(builder).run(context, message)，只传 context 与 message；单次运行输入由 context 承载。

| 位置 | 输入 | 语义 |
| --- | --- | --- |
| Agent 构造 | AgentConfigBuilder | 只调用 builder.build() 得到静态快照、以 impl 实例化 Harness、自动复用 Harness.validate 与模型发现；配置模型必须是发现结果成员，否则构造失败；不调用 Harness.prepare |
| 模型 | builder.model(value)；AgentConfig.model()、Agent.model() | builder 根级 `model(value)` 接受 `ModelSpec | None` 并随复制／toBuilder 携带；Agent 构造时验证配置模型属于 Harness 发现结果；构造后只读，不存在运行期切换或刷新入口 |
| 上下文入口 | newContext、loadContext、saveContext、listContexts | 调用方持有实例；loadContext 只从 cfg.paths.adapter/contexts 读取已保存实例，不是切换当前 context；saveContext 显式保存，且在 Agent 运行中拒绝（使用空闲锁）；Agent 不提供 eject 入口 |
| run | context、message | 装载上下文，追加本次用户消息并执行；只接收两个参数 |
| run 的单次输入 | context 的 environment、cancellation、observer、requiredCapabilities | 由上下文承载，只作用于本次调用，随 context 传入；运行结束后清空这些运行时输入。失败、取消或 unsupported 保留已追加轮次；`AgentResult.turns` 是本次运行新增且最终保留的 turn 数。能力要求仅叠加需求，绑定策略不变；environment 不改变挂载／网络策略；取消与事件遵循公共契约 |

消息与来源通过显式的 Entry／资源引用进入上下文。validate 检查必需内容、工具配对、规则冲突与产品阶段支持；资源解析遵守第 4.2 节的文件与修订约束。

任务成果由下游控制面通过自己的 CLI／通道验证和推进。exec 默认资源目录为 `~/.cache/agent`；Python 解释器、包资源和业务客户端路径由下游显式声明，不由 exec 按源码位置推断。

根入口导出公共契约时不触发下游加载，也不导入具体产品模块；`AgentConfigBuilder()` 初始化默认选择 Native 时会惰性导入 `NativeHarness` 类（仅类加载，不实例化、不启动进程、不访问网络），显式选择其他实现时使用调用方提供的类。Harness 运行实例仍在 `Agent` 构造后创建；Harness 不提供产品目录，应用边界用显式导入的具体类按选择装配。下游只依赖根入口的公共接口；包内按第 2.2 节的直接依赖规则导入，避免经根入口循环导入整个包。

## 3. 类模型与职责

Agent 持有 AgentConfig 和当前 Harness，调用方通过 AgentContext 组织对话。Harness 组合面向产品的序列化器，并在每次运行时创建 exec 运行作用域。三个分区的所有权、接口及依赖如下。

```mermaid
classDiagram
    direction TB
    namespace Orchestration {
        class Agent {
            +Agent(builder)
            +cfg : AgentConfig
            +model() ModelSpec
            +run(context, message) AgentResult
            +newContext() AgentContext
            +loadContext(id) AgentContext
            +saveContext(context)
            +listContexts()
            +tokenUsage(context, unit)
        }
        class AgentResult {
            +status : String
            +text : String
            +error : Optional~String~
            +artifacts : Mapping
            +complete : bool
            +turns : int
        }
    }
    namespace Utils {
        class AgentConfig {
            +ENVIRONMENT : String
            +DEFAULT_ADAPTER : Path
            +paths : PathConfig
            +environment : Mapping
            +exec : EnvironmentPolicy
            +harness : HarnessConfig
            +models : ModelConfig
            +revision
            +model() ModelSpec
            +adapterDirectory(root) Path
            +configPath(root) Path
            +modelsPath(root) Path
            +contextDirectory(root) Path
            +ensureDirectory(root) Path
            +contexts(root) List~String~
            +products(implementations) List~Dict~
            +modelLabel(harness, model, implementations) String
            +createFrom(root, sections, implementations, validateCandidate) AgentConfig
            +updateFrom(root, patch, expectedRevision, implementations, validateCandidate) AgentConfig
            +withSections(sections, implementations, requireHarness) AgentConfig
            +protectedPaths() Tuple~Path~
            +refreshModels() ModelConfig
            +open(directory, implementations) AgentConfig
            +loadFrom(root, implementations) AgentConfig
            +revisionOf(root) Optional~int~
            +reanchoredTo(root) AgentConfig
            +saveTo(root, expectedRevision) Path
            +loadModels(root) Optional~ModelConfig~
            +saveModels(specs, root, harness) Path
            +invalidateModels(root, harness) Optional~ModelConfig~
            +requireFreshModels(root) ModelConfig
            +toBuilder() AgentConfigBuilder
            +validateStatic()
            +explain(key)
            +save()
            +toDocument() dict
            +fromDocument(document, impl, implementations) AgentConfig
        }
        class AgentConfigCodec {
            +encode(config, revision) dict
            +decode(document, impl, implementations) AgentConfig
        }
        class ModelConfig {
            +SCHEMA_VERSION : int
            +specs : tuple
            +discoveredAt : Optional~String~
            +stale : bool
            +harness : Optional~String~
            +discovered : bool
            +load(path) Optional~ModelConfig~
            +save(path) Path
            +invalidate(path, harness) Optional~ModelConfig~
            +requireFresh(path) ModelConfig
            +toDocument() dict
            +fromDocument(document) ModelConfig
        }
        class ModelSpec {
            +provider : String
            +name : String
            +reasoning : Optional~String~
        }
        class PathConfig {
            +workspace : Path
            +adapter : Path
        }
        class EnvironmentPolicy
        class PathBinding
        class ProviderConfig {
            +provider : String
            +base_url : String
            +api_key_env : Optional~String~
        }
        class HarnessConfig {
            +impl : type
            +executable : Optional~String~
            +provider : Optional~ProviderConfig~
            +config_file : Optional~Path~
            +environment : Mapping
            +options : dict
        }
        class AgentContext {
            +id
            +base : Path
            +revision
            +productSessionID
            +environment() dict
            +setEnvironment(value) AgentContext
            +cancellation() Event
            +setCancellation(value) AgentContext
            +observer() Callable
            +setObserver(value) AgentContext
            +requiredCapabilities() tuple
            +setRequiredCapabilities(value) AgentContext
            +setAlwaysOn(source, mode) AgentContext
            +setAlwaysOnText(text, mode) AgentContext
            +injectEachTurn(source) AgentContext
            +injectEachTurnText(text) AgentContext
            +turns() TurnView
            +onEachTurn() TurnRuleBuilder
            +insertFile(path, role)
            +appendUser(content) Entry
            +appendAssistant(content, toolCalls) Entry
            +appendToolResult(callId, content) Entry
            +get(id) Entry
            +insert(index, entry)
            +remove(id)
            +replace(id, entry)
            +move(id, index)
            +validate()
        }
        class TurnView {
            +last(n)
            +first(n)
            +exceptLast()
            +range(start, end)
        }
        class TurnSelection {
            +keep() AgentContext
            +dropUserMessages() AgentContext
        }
        class TurnRuleBuilder {
            +turns() TurnView
        }
        class BodyManager {
            +append(entry)
            +insert(index, entry)
            +get(id)
            +replace(id, entry)
            +move(id, index)
            +remove(id)
            +turns()
            +setAlwaysOn(entries, mode)
            +keepTurns(turnIds)
            +dropUserMessagesIn(turnIds)
            +setRetainRule(selector)
            +setDropUserRule(selector)
            +injectEachTurn(entry)
            +validate()
        }
        class ResourceManager {
            +addFile(path, mediaType)
            +addText(text, mediaType)
            +addBytes(data, mediaType)
            +get(id)
            +references(id)
            +remove(id)
            +materialize(id)
            +refresh(id)
            +close()
        }
        class Entry {
            +id
            +turnId
            +section
            +role
            +content
            +toolCalls
            +toolCallId
        }
        class ResourceRef {
            +id
            +kind
            +mediaType
            +digest
            +origin
            +size
        }
        class ToolCall
    }
    namespace Construction {
        class AgentConfigBuilder {
            +AgentConfigBuilder(source)
            +paths : PathConfigBuilder
            +environment : EnvironmentConfigBuilder
            +exec : ExecConfigBuilder
            +harness : HarnessConfigBuilder
            +validate()
            +build() AgentConfig
        }
        class PathConfigBuilder {
            +workspace(value)
            +adapter(value)
        }
        class EnvironmentConfigBuilder {
            +set(name, value)
            +update(mapping)
            +__call__()
        }
        class ExecConfigBuilder {
            +mode(value)
            +backend_executable(value)
            +temp_root(value)
            +artifact_directory(value)
            +workspace_access(value)
            +inherit_environment(value)
            +read_only_paths(value)
            +writable_paths(value)
            +bindings(value)
            +protected_roots(value)
            +runtime_paths(value)
            +network(value)
            +persist_sessions(value)
            +retain_on_failure(value)
            +inherit_home(value)
            +policy(value) AgentConfigBuilder
        }
        class HarnessConfigBuilder {
            +impl()
            +__call__(impl=None) AgentConfigBuilder
            +executable(value)
            +provider(value)
            +config_file(value)
            +environment : EnvironmentConfigBuilder
            +options : dict
            +default() AgentConfigBuilder
        }
    }
    namespace HarnessLayer {
        class Harness {
            <<abstract>>
            #cfg : AgentConfig
            #context : Optional~AgentContext~
            #runner : ProcessRunner
            +name
            +default(builder)
            +prepare(builder, paths, configDirectory, settings) AgentConfig
            +validate(cfg)
            +configSchema()
            +parseModel(value) ModelSpec
            +requiredSettings() tuple
            +pathSettings() tuple
            +configPathSettings() tuple
            +protectedPaths(cfg, environment) tuple
            +prerequisitePaths(cfg) tuple
            +formatModel(model) String
            +supportedVersion : Optional~String~
            +providerRequired : bool
            +providerId : Optional~String~
            +features
            +contextStages
            +Harness(config)
            #_configure(builder, environment, paths, configDirectory, settings)
            #_validateFixedConfig(cfg)
            #_requirements()
            -_runInContext(context, *, cancellation, environment, requiredFeatures, onEvent) void
            +listModels()
            +tokenUsage(context, unit)
            -_supports(feature) bool
            +status : String
            +succeeded : bool
            +text : String
            +error : Optional~String~
            +artifacts : Mapping
            #_executeNative()*
        }
        class ContextSerializer {
            +supportsEntry(entry)
            +supportsMedia(mediaType)
            +serialize(context)
            +fallback(item)
            +countTokens(context, unit)
        }
        class OpenCodeHarness
        class NativeHarness
    }
    namespace Execution {
        class ExecutionEnvironment {
            +cfg : AgentConfig
            +requirements : EnvironmentRequirements
            +ExecutionEnvironment(config, requirements)
            +open() RunEnvironment
        }
        class EnvironmentRequirements
        class RunEnvironment {
            +owner : ExecutionEnvironment
            +cfg : AgentConfig
            +requirements : EnvironmentRequirements
            +root : Path
            +home : Path
            +tmp : Path
            +contextDirectory : Path
            +workDirectory : Path
            +environment(overrides) Mapping
            +statePath(name) Optional~Path~
            +contextPath(filename) Path
            +launch(command, cwd, environment) tuple
            +finish(artifacts, success) Mapping
        }
        class BindingTargets {
            +BindingTargets(home, workspace, run)
            +resolve(target) Optional~Path~
        }
        class ProcessRunner {
            +run(command, options) ProcessExecution
        }
        class ProcessExecution {
            +status : String
            +returncode : Optional~int~
            +stdout : String
            +stderr : String
            +error : Optional~String~
        }
    }
    Agent *-- AgentConfig : cfg
    Agent *-- Harness : harness
    Agent ..> AgentContext : 创建、存取与运行
    Agent ..> AgentResult
    AgentConfig *-- PathConfig : paths
    AgentConfig *-- EnvironmentPolicy : exec
    AgentConfig *-- HarnessConfig : harness
    AgentConfig ..> AgentConfigCodec : 文档↔值
    AgentConfig ..> ModelConfig : models 缓存／刷新
    ModelConfig ..> ModelSpec : specs 列表
    AgentConfig ..> ModelSpec : 保存构造期固定模型
    Agent ..> ModelSpec : 构造时验证发现结果
    HarnessConfig *-- ProviderConfig : provider
    Harness ..> ProviderConfig : validate 校验 providerRequired／providerId
    Agent ..> AgentConfigBuilder : 构造参数
    AgentConfigBuilder ..> AgentConfig : 构建时静态校验
    AgentConfigBuilder *-- PathConfigBuilder : paths
    AgentConfigBuilder *-- EnvironmentConfigBuilder : environment
    AgentConfigBuilder *-- ExecConfigBuilder : exec
    AgentConfigBuilder *-- HarnessConfigBuilder : harness
    AgentContext *-- BodyManager : body
    AgentContext *-- ResourceManager : resources
    AgentContext ..> TurnView : turns() 只读视图
    AgentContext ..> TurnRuleBuilder : onEachTurn() 每轮规则
    TurnRuleBuilder ..> TurnView : turns()
    TurnView ..> TurnSelection : 切片／选择
    TurnSelection ..> AgentContext : keep()／dropUserMessages()
    BodyManager "1" o-- "0..*" Entry : entries
    Entry *-- "0..*" ToolCall : toolCalls
    Entry --> ResourceRef : content
    ResourceManager "1" o-- "0..*" ResourceRef : resources
    Harness *-- ContextSerializer : serializer
    ContextSerializer ..> AgentContext : 读取
    Harness --> AgentConfig : cfg
    Harness --> AgentContext : context 装载期间
    OpenCodeHarness --|> Harness
    NativeHarness --|> Harness
    Harness --> ExecutionEnvironment : 构造时绑定
    Harness --> RunEnvironment : 仅本次运行有效
    ExecutionEnvironment --> AgentConfig : cfg
    RunEnvironment --> AgentConfig : cfg
    ExecutionEnvironment *-- EnvironmentRequirements
    EnvironmentPolicy --> PathBinding
    BindingTargets ..> PathBinding : 解析 target
    RunEnvironment ..> BindingTargets : 使用
    ExecutionEnvironment ..> RunEnvironment
    Harness --> ProcessRunner : runner
    ProcessRunner ..> RunEnvironment
    ProcessRunner ..> ProcessExecution
```

类图保留 `prepare`、`requiredSettings`、`pathSettings`／`configPathSettings` 作为可选扩展方法，不表示 OpenLibr 生产路径调用 prepare，也不表示 LibView 消费这些声明。Utils 对应 openlibr.agent.utils，定义配置值、AgentConfig 目录持久化、上下文与通用类型；Construction 对应 `openlibr/agent/utils/configbuilder.py` 构造层；Orchestration、HarnessLayer、Execution 分别对应 agent、harness、exec 三个执行职责。HarnessConfig.impl 只保存类型值，AgentConfig 与 HarnessConfig 不导入或认知 Harness 执行类。`validate` 属于 Harness 基类的不可覆写生命周期入口，内部按 `cfg.harness.impl` 分派产品规则；具体实现只覆写 `validateConfig`／`_validateFixedConfig`／`validateConfigFile`／`validateExecutable`／`validateExecutionPolicy`，并通过 `providerRequired`／`providerId` 声明 Provider 契约（由基类 `validate` 统一落实）。Agent.run 只接收 context 与 message；单次运行输入由 context 的运行时字段承载。Agent 不持有可切换的当前 context，loadContext 只从 adapter 读取已保存实例；Harness 只经内部运行入口持有 context 引用，不存在公共 load／eject。实线单向关联表示字段持有引用，虚线依赖表示作为参数使用，或表示创建／返回结果，组合与聚合表示所有权。Agent 组合配置与所选 Harness，调用方持有 AgentContext；Harness 在运行期间持有 context 引用。Harness、ExecutionEnvironment 和 RunEnvironment 均关联同一 AgentConfig。ProcessRunner 由 Harness 基类持有并提供给子类；RunEnvironment 的作用域由 Harness 内部运行入口管理。

`AgentConfig` 是 Agent 目录与配置持久化的唯一所有者，也是唯一 Agent 配置管家：`adapterDirectory` 解析默认 `~/.agents/adapter`、显式 root 与 `OPENLIBR_AGENT_DIR`，`configPath`／`modelsPath`／`contextDirectory` 给出固定子路径，`ensureDirectory` 创建或收紧目录为 0700。`loadFrom` 只接受 `paths.adapter` 等于该目录的文档，不匹配即失败关闭，避免把相对 `harness.config_file` 锚定到 Agent 目录外；`saveTo` 通过 `reanchoredTo` 把 adapter 与相对 `config_file` 重锚定到目标目录，以 0600 文件和同目录临时替换原子发布，并在不带 `expectedRevision` 时保留已发布 revision、带 `expectedRevision` 时校验并递增；配置发布成功后仅 best-effort 失效 `models.json`，缓存失效失败不回滚已发布配置。`AgentConfig` 负责配置值不变量、目录布局、`config.json` 的 revision 与原子发布；schema v1—v5 的文档↔值转换归 `AgentConfigCodec`（`configcodec.py`），它不持有目录、revision 或文件 I/O。`models.json` 的缓存状态（`specs`、发现时间、`stale`、来源 harness）、文档↔值转换与原子替换归同级 `ModelConfig`；`AgentConfig` 以 `models` 属性及公开的 `loadModels`／`saveModels`／`invalidateModels`／`requireFreshModels`、`refreshModels` 作为唯一入口，不另设独立 store 或 codec。`ModelSpec` 只是发现结果与固定值对象，不保存凭据。创建／更新用例同样收拢在 `AgentConfig`：`createFrom`／`updateFrom` 负责候选构造、统一静态校验、`protectedPaths` 校验、可选 `validateCandidate` 跨配置校验与带 revision 的保存，`withSections` 提供候选值；`validateCandidate` 只是下游应用注入的通用候选回调，不引入 AgentConfig 对下游 Config 的依赖；`contexts`／`products`／`modelLabel` 提供 LibView 视图所需的 Agent 自有数据。模型发现由 `Harness.listModels()` 负责，`AgentConfig.refreshModels` 写回缓存，应用装配层直接调用该入口；Agent 构造只读取配置并实时发现模型，不读取 `models.json`。不存在 `AgentSettings`／`AgentProfile` 等平行 facade，LibView 和 pipeline 直接消费 `AgentConfig`。

### 3.1 调用与完成接口

| 类型／入口 | 接口 | 契约 |
| --- | --- | --- |
| AgentContext | 正文、资源、规则、base、revision、productSessionID | 调用方持有的实例；文件与工具结构在运行前校验 |
| Agent | 构造参数见 2.6；`model()`、`run(context, message) -> AgentResult` | 持有 cfg 和当前 Harness；构造只调用 builder.build()，再以 cfg.harness.impl 实例化并自动复用 Harness.validate 与模型发现，配置模型必须是发现结果成员；不调用 Harness.prepare；模型构造后固定，不存在运行期切换或刷新入口；串行调用，每次调用回收运行资源；单次运行输入由 context 承载，运行结束后清空 |
| AgentResult | status、text、error、artifacts、turns | 值快照；complete 为 status == succeeded；turns 是本次运行新增且运行结束后仍保留的轮数；诊断信息由事件或日志给出，会话定位由 context 承载 |
| 普通构造入口 | `Agent(builder)`；应用 createAgent／createWorkflowAgent 返回 Agent | 应用负责 Config 转换和资源声明 |

`JsonValue` 定义于 utils，不依赖下游经验领域。构造与组合规则见第 2.6 节。业务成果由下游控制面验证和推进。

这些入口是 Python 包内的本地调用。context 承载的事件回调与取消信号是本地 Python 对象；远程执行需要另行设计序列化、取消与服务生命周期，不在当前范围。

### 3.2 Harness 通信契约

| 操作／属性 | 契约 |
| --- | --- |
| `prepare(builder, *, paths=None, configDirectory=None, settings=None) -> AgentConfig` | 可选的产品配置准备 helper；在 Builder 副本上工作，不修改原 builder，返回冻结快照；合并完整 root／harness environment，具体安装来源由内部 `_configure` 解释；只补缺失配置，不执行安装静态校验，也不是 Agent 构造路径；OpenLibr pipeline／LibView 生产路径不调用，只读取已保存 Agent 配置；不承诺 exec 或模型就绪；丢弃返回值后以不同参数再次调用不承诺相同结果 |
| `validate(cfg)` | 基类不可覆写的生命周期入口；内部按 `cfg.harness.impl` 依次调用 `validateConfig`、Provider 契约（`providerRequired`／`providerId`）、`_validateFixedConfig`、`validateConfigFile`、`validateExecutable`、`validateExecutionPolicy`。Provider 契约统一要求 `providerRequired=True` 时存在 `HarnessConfig.provider`，`providerId` 固定时 `provider.provider` 相等；第三方 adapter 只声明字段。`AgentConfigBuilder.build()` 与 Harness 构造自动调用同一入口，LibView 静态管理也消费该入口，不能请求模型；显式 config_file 非普通文件或显式 executable 不存在时失败。显式 executable 统一按 cfg root+harness environment 的 PATH 解析，裸命令在未配置 PATH 时失败关闭，绝不回退宿主 PATH；含路径分隔符的 executable 直接检查该文件。LibView VersionProbe 使用同一环境。OpenCode 与 Native 使用同一规则 |
| `_configure(...)`、`_validateFixedConfig(cfg)`、`_requirements()` | 受保护的子类扩展 hook：`_configure` 解释产品安装来源，`_validateFixedConfig` 核实模型／provider 一致性、transport 等产品专属跨固定字段规则；`providerRequired`／`providerId` 由基类 `validate` 统一落实，第三 adapter 只需声明元数据。`_requirements` 生成本次运行资源。`validate` 在 `validateConfig` 之后先执行 Provider 契约再调用 `_validateFixedConfig`；第三 adapter 按这些 hook 接入，不需要读源码 |
| `parseModel(value) -> ModelSpec` | 把下游模型选择解析为该产品的 provider／name；未覆盖时使用 `provider/name` 或 `name` 按实现名归属 |
| `formatModel(model) -> str` | 把发现结果渲染为下游展示字符串；默认 `provider/name`，产品按自身身份覆盖 |
| `requiredSettings()`、`protectedPaths(cfg, *, environment)` | adapter 声明可选设置名和受保护安装资源；`environment` 是完整装配环境（root common → harness → 本次显式 override），默认无额外要求，由具体实现覆盖。`protectedPaths` 被生产装配、LibView 保存和检查消费；`requiredSettings` 目前没有生产消费者，只是可选声明 |
| `pathSettings()`、`configPathSettings()` | adapter 声明其使用的下游 `paths` 映射键，以及其中哪些指向配置文件；当前没有生产消费者，LibView 不使用它们授予编辑权限或检查配置路径，也不按产品名分支 |
| `prerequisitePaths(cfg)` | adapter 声明安装后必需的命名资源（如 HTTP worker）；下游检查以通用方式报告缺失或不可用 |
| LibView 管理消费 | `libview.admin.OpenLibrAdminService` 与 `AgentSettingsService` 是两个独立公开入口：前者只处理 OpenLibr 业务配置、应用检查和库生命周期；后者只做 HTTP 参数、错误映射和 DTO 投影，直接使用 `AgentConfig` 公开方法，模型缓存状态归 `ModelConfig`，模型发现由 `Harness.listModels()` 负责。`AgentConfig` 聚合 Agent 目录、`config.json`、`models.json` 入口、`contexts/` location、revision、impl 映射与相对 `config_file` 锚定，消费 `Harness.validate`、`protectedPaths`、`prerequisitePaths`、`supportedVersion`、`parseModel`／`formatModel` 等契约；两个管理面不共享混合 patch，也不互相写回配置文件。LibView 不消费 `requiredSettings`／`pathSettings`／`configPathSettings`；`products` DTO 投影 adapter 声明的 `providerRequired`／`providerId`，前端只消费该 DTO，不按产品名维护 Provider 规则。首次 Agent 配置由公开 `AgentConfigBuilder` + `AgentConfig.saveTo(expectedRevision=None)` 或 LibView `POST /api/admin/agent`（内部使用 `AgentConfig.createFrom`）显式创建，读取端点从不创建文件。`AgentSettingsService` 持有注入的实现映射并把它交给 `AgentConfig` 用例：`createFrom`／`updateFrom` 完成创建／更新候选与保存，`products`／`modelLabel`／`refreshModels` 接受同一映射，不从全局产品表另取一份；LibView 只保留 HTTP 参数、错误映射与 DTO，测试或下游可注入自定义 adapter，不需要注册表。Agent 保存先由 `AgentConfig.createFrom`／`updateFrom` 校验候选配置并写 `config.json`，成功后再 best-effort 失效缓存；更新以已发布整数 revision 校验，HTTP revision 是该整数的十进制文本，冲突时保留原文并返回 409／422。LibView 在 Agent 创建／更新保存前以应用边界读取 OpenLibr `Config`：若已有默认 model，则用候选 harness 的 `parseModel` 解析该选择，并与候选 Provider 比对；不一致返回 422 且不写 Agent 配置。该跨配置校验通过通用 `validateCandidate` 回调注入 `AgentConfig` 用例，AgentConfig 不依赖 OpenLibr Config，也不写回 OpenLibr 配置。配置写失败不改变缓存，缓存失效失败不回滚已发布配置。应用检查与 Agent 检查分属 `ChecksService`（`/api/admin/checks`）和 `AgentChecksService`（`/api/admin/agent/checks`）；Agent 检查返回已验证的静态 AgentConfig 供版本／环境检查，不创建 Agent，也不新增协议；模型缓存缺失、损坏或过期时读取失败关闭，`refresh` 直接重新发现并原子修复缓存。`validate` 分派的 `_validateFixedConfig` 等产品 hook 同样参与检查；Agent 配置损坏、adapter 装配、统一静态校验或保护根解析失败时 Agent 保存、checks、路径保存与库路径校验失败关闭；新增 adapter 仍不需要修改 LibView 产品分支。 |
| `_runInContext(context, ...) -> None` | 内部运行入口；由 Agent 调用，原子校验并持有上下文、序列化请求并管理运行资源；不存在公共 load／eject |
| 控制参数 | environment、cancellation、requiredFeatures、onEvent；会话定位取自 context.productSessionID；取消只经 context 的 cancellation |
| `_supports(feature) -> bool` | 内部能力查询：alwaysOn、sessionResume、nativeTools、cancellation、streaming、scopedEnvironment、loopback；未知 feature 名称报错；会话恢复受 persist_sessions 限制。`streaming` 表示事件观察能力；NativeHarness 的模型请求为非流式。下游不把它当公共入口。 |
| 只读执行值 | status、succeeded、text、error、artifacts；仅作为同步 run 结果读取，只读值中不含运行句柄、stderr 或 returncode |
| 状态 | 每次 run 记录 created → running → succeeded／failed／cancelled／unsupported；Harness 空闲时可再次运行 |
| `_executeNative` | 子类实现的抽象步骤，使用基类持有的 cfg、context、runner，更新受保护状态并返回 None；`_runInContext`／`_runLocked`／`_startRun`／`_validateContext`／`_validateRunArguments`／`_executeWithScope`／`tokenUsage` 为模板方法，具体 Harness 不重写。子类必须实现本抽象步骤 `_executeNative` 与 `listModels`，并按需覆盖 `_configure` hook（`listModels` 是构造期模型发现的必需抽象契约；无模型发现时显式抛 `NotImplementedError` 或返回合法列表），还可按需提供 `configSchema`、`validateConfig`／`_validateFixedConfig`／`validateConfigFile`／`validateExecutable`／`validateExecutionPolicy`、`requirements`、序列化器与内部 `_supports`；`validate` 由基类持有并分派，不覆写。`Agent` 只用模型发现结果验证构造期配置模型，不保存 catalog |
| `onEvent(kind, content)` | kind 与 content 均为字符串；text、reasoning、tool、step_start、step_finish、error、native；tool 诊断内容为含 name、status、arguments、output、error 的 JSON 文本 |

模型与工具循环负责工具调度，onEvent 用于运行观测。回调异常导致本次失败并停止实际执行，运行状态仍可读取。运行状态不含 timed_out；单次版本探测、HTTP 请求、环境探测或回收可用确定性操作超时，Agent 会话不设总运行时限。

## 4. 下游任务、系统提示词与上下文

### 4.1 来源和内容的归属

| 内容 | 所有者 | 协调方式 |
| --- | --- | --- |
| 业务任务与业务系统提示词 | 下游 | 作为显式消息、来源与启动数据提供；上游包不解释业务字段 |
| 通用运行指导与上游工具使用提示 | 对应的上游实现 | 若需要正文，以同包资源提供并记录来源；不依赖下游提示词目录 |
| 技能发现提示（skills-cue）与项目约定 | 技能提供方、项目与配置维护者 | 明确来源、发现机制与装载范围；不同产品可使用工具描述、提示词或其他机制，装载方式由具体产品决定 |
| 多轮对话内容 | 调用方持有的 AgentContext | 用户、模型与工具往返按序写入正文；原生会话由产品解释 |
| 原生模型基础提示、原生工具说明 | 对应 harness 产品 | 由具体实现按其原生机制交付，并记录已知的追加与替换限制 |
| 外部文件和证据 | 调用方显式选择 | 资源解析器按声明读取；读取权限由调用方的资源策略确定 |
| 工具执行限制 | 调用方策略与 exec 机制 | exec 执行文件与网络访问约束，工具执行遵守资源授权 |

AgentContext 承载托管的正文、资源与规则，并承载本次 run 的 environment／cancellation／observer／requiredCapabilities。运行时输入只作用于本次调用，不写入保存文档；run 结束后清空。具体 Harness 按原生机制组织每轮输入，实际输入可经过上下文选择、扩展变换和模型请求格式转换，依据见 [产品调研](research/harness-products-and-modeling-evidence.md)。系统提示词的交付方式与支持的编辑阶段由具体实现声明。

### 4.2 上下文类型与约束

| 类型 | 字段／职责 |
| --- | --- |
| AgentContext | id、base、revision、productSessionID，以及单次运行输入 environment／cancellation／observer／requiredCapabilities；setAlwaysOn/setAlwaysOnText、injectEachTurn/injectEachTurnText、insertFile、消息追加、按 id 编辑、规则与 validate 的对外接口 |
| BodyManager | 内部有序正文和轮次管理；Entry 有稳定 id、turnId、section、role、content、toolCalls、toolCallId |
| ResourceManager | 内部资源登记、引用、materialize/refresh/close；管理资源句柄与缓存 |
| Entry／ToolCall | content 为文本或 ResourceRef；role 受支持集合为 system／user／assistant／tool，section 受支持集合为 alwaysOn／eachTurn／body；assistant 内含工具调用，单独 tool Entry 以 toolCallId 配对；常驻段使用 section=alwaysOn |
| ResourceRef | id、kind、mediaType、digest、origin、size；文本要求 UTF-8，二进制按媒体类型处理 |
| ContextSerializer | Harness 组合，读取 context；支持原生格式与显式回退，记录事件；元数据定位回退不替代必需正文 |

来源支持完整正文、明确摘录或仅引用。reference 只登记引用位置，后续读取正文需要实际可用的工具。required=false 仅在文件不存在时允许 unresolved／skip；symlink、非普通文件、非 UTF-8、修订不符、摘录越界等均拒绝。来源声明描述读取意图，不自行创造权限。

validate() 对文件资源重新读盘核对 sha256 与 size，因此加载后外部改动文件会使校验失败；refresh(id) 重新读取并建立新的 digest。序列化器只接受受支持的 Entry role／section 与 content 类型，结构不支持时直接报错；不支持的媒体按显式回退文本处理。

context.base 为 Path，相对资源按它解析。文件按引用登记，正文在序列化或计数时物化；digest 由实际字节计算。setAlwaysOn 与 injectEachTurn 接受 `str`、`Path` 或路径序列，参数全部按文件来源解析（相对路径按 context.base 解析），可直接传入 `str` 或 `Path`；字面文本用 setAlwaysOnText 与 injectEachTurnText。setAlwaysOn 替换/追加常驻段，injectEachTurn 每轮前注入，四者均返回 AgentContext 并可链式调用，属于 beforeRequest 阶段。轮次视图 turns() 支持切片与 last/first/exceptLast/range，轮次规则通过链式视图表达：`turns().last(6).keep()` 保留当前最后六轮，`turns().last(6).dropUserMessages()` 删除所选轮次的用户消息，二者立即编辑正文；`onEachTurn().turns().last(6).keep()` 注册每轮重新应用的保留规则，retain／drop 规则在 afterTurn 阶段执行。具体规则在 load/run 时核对 contextStages。

`agent.tokenUsage(context, unit="tokens") -> int | None` 委托序列化器；可靠计数返回整数，不支持的模型/媒体返回 None。范围为托管输入；产品隐式附加内容不计入该范围。`saveContext` 与 `tokenUsage` 在 Agent 运行中拒绝（均使用 Agent 空闲锁）。显式 saveContext 写 cfg.paths.adapter/contexts，cfg.save 写 config.json；`AgentConfig.save`／`AgentConfig.saveTo` 的 `expectedRevision` 与 saveContext 的 revision 都做冲突检查，省略该参数的 `AgentConfig.save` 才是显式覆盖；run 不自动保存，本次 run 的 environment／cancellation／observer／requiredCapabilities 不进入保存文档。目录权限 0700、文件权限 0600，写入采用同目录临时替换；仓库不保存句柄。同一 adapter 被多个 Agent 共享时，并发 saveContext 仍可能竞争同一 context 文件；revision 冲突检查与单文件原子替换只能拒绝已发现的旧 revision，不能消除同时读改写的时间窗，调用方须自行串行化共享 adapter 的保存，不能宣称已完全解决。

### 4.3 业务提示词组合边界

业务 startup/finish 模板由调用方的提示词模块组合为本次消息；稳定来源由调用方通过 AgentContext 对外接口设置。Agent 与 Harness 使用显式消息、资源及规则，业务阶段与授权由下游控制面解释。

来源解析检查普通文件、UTF-8、修订与摘录范围；来源记录保存在资源引用中。正文、工具结构或必需来源无效时在请求前报错。

仅引用来源的定位呈现由 `openlibr/agent/prompts/reference-location.md` 提供，不读取下游辅助模板。业务状态变更通过下游任务入口交付；该入口只交付业务状态变更，不改写一次调用中固定的常驻指导。

## 5. 模型、系统工具与执行环境

### 5.1 两种 harness 的协作位置

```mermaid
sequenceDiagram
    participant D as 下游调用方
    participant A as Agent
    participant C as ContextSerializer
    participant R as Harness
    participant X as exec 本次作用域
    participant O as OpenCode 原生执行
    participant M as Native 模型 HTTP 请求子进程
    participant T as 工具命令进程
    participant B as 下游业务入口
    D->>A: run(context, message)
    A->>A: 从 context 读取单次运行输入
    A->>A: 追加本次用户消息
    A->>R: _runInContext(context, 本次控制值)
    R->>R: 原子装载 context，校验正文、阶段规则与参数
    R->>R: 能力、取消与策略检查
    opt context 含 productSessionID
        R->>R: 核对原生恢复能力与持久化策略
    end
    alt 不可运行
        R->>R: 记录不支持或失败，不开始模型会话
    else 可运行
        R->>X: open()
        R->>C: serialize(context)，解析资源
        alt OpenCode 实现
            R->>X: 通过作用域启动原生命令
            X->>O: 原生配置、上下文与任务
            O->>O: 原生模型与工具往返
            opt 下游业务操作
                O->>B: 调用显式提供的入口
                B-->>O: 结果、拒绝或后续任务
            end
            O-->>R: 原生事件、文本与结束状态
        else NativeHarness
            loop 按模型响应继续，直到结束、取消或失败
                R->>C: 按本轮 context 序列化请求
                R->>X: ProcessRunner 在本次作用域启动 HTTP 请求子进程
                X->>M: POST /chat/completions（通过 stdin 传入请求数据）
                M-->>X: HTTP 响应
                X-->>R: stdout 返回的 HTTP 请求结果（JSON）
                R->>R: 校验 choice、content、tool_calls 与响应结束原因
                alt 最终文本
                    R->>R: 校验 content 非空并记录本次文本
                else 工具请求
                    R->>R: 校验 allowedTools 与 argv／input
                    R->>X: ProcessRunner.run(argv, input, cwd)
                    X->>T: 在 RunEnvironment 中执行命令
                    opt 命令调用业务入口
                        T->>B: 调用显式业务 CLI／入口
                        B-->>T: 结果、拒绝或后续任务
                    end
                    T-->>X: stdout／stderr／returncode
                    X-->>R: ProcessExecution
                    R->>R: 将执行结果转换为工具反馈并写入 AgentContext
                end
            end
        end
        R->>X: finish(artifacts, success)，退出作用域
        X-->>R: 允许保留的产物；临时资源已回收
    end
    R-->>A: run 返回 void
    A->>A: 清空 context 的本次运行输入
    A->>R: 读取状态、文本与产物的值快照
    A-->>D: AgentResult
    D->>D: 判断业务完成及后续动作
```

OpenCode 按原生机制运行；NativeHarness 通过 ProcessRunner 在 exec 作用域内启动 HTTP 请求子进程和 run_command，正文写回传入的 AgentContext。图示覆盖通过 exec 启动的进程；其他原生工具、插件和远程服务的执行位置及隔离范围须分别核验。异常、取消与观察回调失败同样经过公共清理路径。

### 5.2 系统工具的最小职责

系统工具需要明确可调用名称、说明、参数约束、实际执行与反馈。模型提出调用后，由调度端检查名称与参数并执行，实际结果再回到模型历史。工具定义描述可调用能力，事件诊断描述运行观察结果，二者分别定义。

NativeHarness 只提供 `run_command`：

- `allowedTools` 默认空；没有授权时请求中不发送工具定义，模型即使请求也不会执行。
- 工具参数只接受 `argv`（非空数组，`argv[0]` 非空，后续字符串可为空，所有项不含 NUL）和 `input`（字符串）；不接受 cwd、环境或其他字段。
- 执行固定使用本次 `RunEnvironment.workDirectory`、已校验的 `argv` 和 `input`，复用 `ProcessRunner` 且 `timeout=None`；不经过 shell，不允许工具自行扩大资源或网络范围。
- 未授权、未知或参数无效的调用作为工具反馈返回，不启动进程；非零退出是正常工具结果，只有进程基础设施失败或取消才停止当前运行。
- 工具反馈进入模型历史，只有显式允许的工具才出现在请求定义中。OpenCode 的工具协议由原生产品定义，Native 的工具协议由 NativeHarness 定义。

Native 的模型响应、工具请求、工具结果和 HTTP 请求数据仅在具体实现内部处理。模型请求和 `run_command` 都通过声明的 exec 路径执行；sandbox 由后端落实隔离，host 用于显式选择的可信本地开发，不提供隔离。HTTP 请求子进程的 API key 只从已声明的运行环境读取，不进入该子进程的环境变量。

### 5.3 exec 的独立接口

| 类型 | 字段／操作 |
| --- | --- |
| AgentConfig.exec（EnvironmentPolicy 值分组） | mode、backend_executable、temp_root、artifact_directory、workspace_access、inherit_environment、read_only_paths、writable_paths、runtime_paths、bindings、protected_roots、network、persist_sessions、retain_on_failure、inherit_home；定义在 utils，默认值、校验、来源与保存统一归 AgentConfig |
| EnvironmentRequirements | workDirectory、executable、readOnlyPaths、statePaths、environment；Harness 根据统一配置和显式资源声明产生的运行需求 |
| PathBinding（utils 值契约） | source、target、writable；target 可用 HOME／WORKSPACE／RUN 占位，禁止父目录跳转；由 cfg.exec.bindings 持有；占位符只由 exec 的 `BindingTargets` 解析 |
| BindingTargets（exec 解析器） | `resolve(target) -> Path`；接收本次 home／workspace／run 上下文，拒绝未知占位符、相对路径和父目录跳转；下游预检只传上下文，不复制替换规则 |
| ExecutionEnvironment | 构造接收 AgentConfig 与 requirements，保留 cfg 引用，读取 cfg.exec 检查资源和后端；`open()` |
| RunEnvironment | cfg、root、home、tmp、contextDirectory、workDirectory；`environment`、`statePath`、`contextPath`、`launch`、`finish(artifacts, *, success)` |
| ProcessRunner | `run(command, *, cwd, environment, input, timeout=None, cancellation, onLine, runEnvironment, encodingErrors="strict")`；进程组终止、取消及输出收集；非法 encodingErrors 在启动前拒绝，`replace` 保留非法 UTF-8 输出 |
| ProcessExecution | 进程本地 status、returncode、stdout、stderr、error；timed_out 只用于有界命令，不成为 Agent 状态 |

`encodingErrors` 只作用 stdout／stderr 文本解码：Native HTTP worker 使用 `strict`，`run_command` 输出使用 `replace` 以保留非法 UTF-8 输出；stdin input 与 argv 按 UTF-8 严格编码，非法输入在启动前拒绝。

AgentConfig 为 cfg.exec.temp_root 与 cfg.exec.artifact_directory 提供上游默认值 `~/.cache/agent/tmp` 和 `~/.cache/agent/artifacts`。EnvironmentPolicy 是该固定字段分组的值表示，配置来源、静态校验和持久化由 AgentConfig 负责；EnvironmentPolicy 自身默认 `mode="sandbox"`，独立 `AgentConfigBuilder` 以 `mode="host", inherit_home=True` 起步。应用 pipeline 不生成或覆盖 exec 策略，只消费 AgentConfig.exec；workflow 装配只接受 sandbox，显式 `AgentConfig(...)` 构造仍默认 sandbox。构建时由 `ExecConfigBuilder` 的同名字段方法写入，如 `exec.mode(value)`、`exec.network(value)`；`exec.policy()` 读取，`exec.policy(value)` 整体替换。EnvironmentRequirements 描述本次运行所需的实际设施。执行设置在本次 run 期间固定。Binding target 的占位符替换与绝对路径校验统一由 `BindingTargets` 承担：`RunEnvironment` 传入真实 home／workspace／run，下游 workflow 预检传入已知的近似上下文，不另写解析逻辑。字段行为如下：

| 策略 | 执行语义 |
| --- | --- |
| mode | sandbox 使用系统隔离后端；host 仅用于显式降级，不提供隔离 |
| workspace_access | 工作区访问模式为 none／read-only／read-write；进程工作目录由 workDirectory 指定 |
| read_only_paths／writable_paths／bindings | 按声明目标投影；可写绑定须显式声明；target 支持 HOME／WORKSPACE／RUN 占位并禁止父目录跳转 |
| runtime_paths | 默认只暴露系统运行路径，不暴露宿主 HOME、/var 或任意祖先 |
| network | false 时 sandbox 切断网络；host 不提供隔离或网络限制，Native 在 host + `network=false` 时拒绝构建；回环任务通道需求在启动前检查 |
| persist_sessions／retain_on_failure | persist_sessions=false 不持久绑定；retain_on_failure 只保留 context 与运行自有 work |
| inherit_home | 仅 host 可用；host + inherit_home=true 使用宿主 HOME 与 XDG 目录，sandbox 禁止 |

保护根同时检查投影的源和目标；原生资源例外只授权精确声明的路径。状态文件及其伴随文件按专用目录规则校验。

临时 HOME、TMP、XDG 目录默认由本次作用域拥有；`inherit_home` 仅允许在 host 模式启用，启用后 RunEnvironment 直接使用宿主 HOME 与 XDG 目录，宿主 OpenCode 配置、认证与会话由原生产品读取；sandbox 模式禁止该设置。继承环境采用显式列表。持久目录在调用结束后保留；persist_sessions=false 时拒绝原生会话恢复。失败时只保留允许的诊断和运行自有资源，认证 HOME 不在保留范围内。finish 仅导出校验通过的产物，运行句柄在作用域结束后失效。

exec 使用显式声明的配置与运行资源。应用默认路径、源码位置、解释器、客户端与依赖由装配方或具体运行实现提供；OpenLibr 的 workflow 装配通过 `ClientResources.readOnlyPaths()` 声明解释器、库以及 `agent`／`openlibr` 包资源。

### 5.4 配置对象与单次执行的生命周期

```mermaid
stateDiagram-v2
    state "工作设置已绑定，可调用" as Ready
    state "本次输入与上下文校验" as Preparing
    state "本次 Harness 运行" as Running
    [*] --> Ready: 构造校验与绑定成功
    Ready --> Preparing: run
    Preparing --> Ready: 输入、来源或规则校验失败
    Preparing --> Running: 装载 context，打开本次环境
    Running --> Ready: 成功、失败、取消或不支持；完成本次清理
```

此图表达 Agent 对象与单次调用的生命周期。`Agent.run(context, message)` 只接收 context 与 message，从 context 读取单次运行输入；运行结束后清空 context 的 environment、cancellation、observer 与 requiredCapabilities，已追加轮次保留。Agent 每次 run 直接传入调用方持有的 context，不维护可切换的当前 context，也不提供 Agent 级 eject；Harness 只在内部运行入口持有引用，保留到下一次 run 或 Agent 释放，run 结束只清空本次运行输入。run 每次打开并回收 RunEnvironment。重叠 run 在请求前拒绝；取消只经 context 的 cancellation；更换 harness、模型或静态配置需重新构造 Agent。模型由 `AgentConfig` 在构造期固定，只公开 `model()` 读取；不存在运行期切换、目录刷新或 catalog 维护。输入错误、执行错误与取消均释放本次调用的资源，调用方持久文件与对话实例独立存续。

## 6. 两个实现与会话边界

### 6.1 OpenCode：原生接入

OpenCodeHarness 由应用边界从 Agent `config.json` 的 `harness.impl` 显式映射绑定，Agent 以 `cfg.harness.impl(cfg)` 构造，读取固定字段 executable／config_file／provider 与 residual options；`listModels()` 从原生配置发现并验证模型，`Agent(builder)` 构造时用它验证配置模型；模型构造后固定，每次执行读取 cfg.model()，reasoning 映射为 `--variant`。工作目录来自 cfg.paths.workspace，进程环境按 root AgentConfig.environment → cfg.harness.environment → 本次 run environment 合并。已核验 **OpenCode 1.19.4 CLI**；其他版本及 HTTP／SDK 接入另行验证。未提供固定 config_file、options.database 与 options.alwaysOnFile 时，OpenCode 使用原生 config/model/auth/session；host + inherit_home 是零配置本地路径，直接复用宿主 HOME／XDG 下的原生资源；sandbox 仍要求显式资源（至少显式模型或原生配置文件，以及需要持久会话时的数据库与授权绑定）。原生 provider、认证、插件、MCP 和配置合并由 OpenCode 处理。executable 与 config_file 只由固定字段提供，不读取 options 中的同名键。

`Harness.prepare(builder, *, paths=None, configDirectory=None, settings=None) -> AgentConfig` 是下游产品配置准备入口，具体产品以内部 `_configure` hook 解释安装来源；它不是 Agent 构造路径，也不执行安装静态校验。OpenLibr 的 pipeline 和 LibView 生产路径不调用该入口，只读取已保存的 Agent 配置；独立调用方仍可直接调用 `Harness.prepare(builder, ...)`，需要静态校验时调用 `AgentConfigBuilder.build()` 或 `Harness.validate()`。prepare 幂等，合并完整 root／harness environment，产品安装来源由内部 `_configure` hook 解释；无本机安装配置的实现（如 Native）令 `_configure` 为 no-op。OpenCode 按本节规则配置：只补缺失的固定 `config_file` 与 `options.database`，不读取 auth/session，也不改动 exec，不承诺 exec 或模型就绪。宿主发现仅在 `host` 且 `inherit_home=True` 时进行：此时读取宿主 `os.environ` 并探测 XDG config／data；其他模式不读取宿主环境。root common 与 `cfg.harness.environment` 的显式值始终覆盖宿主值。`OPENCODE_CONFIG` 一旦显式出现（包括空值）就按显式值处理，不回退 XDG；显式无文件的决定会在 prepare 结果中规范化为普通 environment `OPENCODE_CONFIG=''`，返回快照经 `toBuilder()` 再 prepare／Agent 构造仍保留该决定。`OPENCODE_DB` 非空时覆盖，`:memory:` 不填入 database。首次 Agent `config.json` 由应用显式使用 `AgentConfigBuilder` 和 `AgentConfig.saveTo(expectedRevision=None)` 创建；pipeline 之后只读取该已保存配置，不再从 OpenLibr `paths` 现场推导，也不调用 prepare。`Harness.prepare` 仍可供独立下游按需调用。配置歧义交给 OpenCode 原生处理。`validate` 与 Native 共用同一规则：显式 `config_file` 非普通文件或显式 `executable` 不存在时失败，不启动模型请求。

| 设置 | 原生含义 |
| --- | --- |
| 固定 executable | executable 指定 OpenCode 程序路径；只从固定字段读取 |
| 固定 config_file；options.database | 原生配置文件与原生 SQLite 会话路径；运行 cwd 来自 cfg.paths.workspace；config_file 只从固定字段读取 |
| options.promptMode、agent、alwaysOnFile | OpenCode 专属提示词交付设置；agent 指定原生 Agent 的配置名称，默认 build，OpenLibr 可显式选择其他名称 |
| options.permissions；root environment 与 cfg.harness.environment | 原生工具权限与显式进程环境；exec 资源边界仍由 cfg.exec 定义 |
| 固定 provider | 受控 provider 配置；provider id 必填，基类 `validate` 按 `providerRequired=False`／`providerId=None` 不作固定要求，`_validateFixedConfig` 在保存／构造阶段要求当前模型为 provider/model 且 model.provider 与 ProviderConfig.provider 相等，随后映射到 OPENCODE_CONFIG_CONTENT 的 provider.<provider>.options.baseURL／apiKey，保留已有 provider 和其他选项；不改写原生 config file，不读取 auth/session；缺少 provider id 或 provider 不匹配时失败关闭 |

provider.api_key_env 指向合并环境中的变量；运行前读取该值作为原生 provider 的 apiKey，并在子进程环境中移除该变量。provider 只影响本次 OPENCODE_CONFIG_CONTENT；未设置时 provider、baseURL、认证和配置合并完全交给 OpenCode 原生处理。provider 是 provider 级配置：`listModels()` 在已有配置模型时应用同一配置；未配置模型时只能按原生配置发现模型，不读取 provider 凭据。构造时配置模型必须出现在发现结果中且与配置 provider 匹配，否则构造失败。该限制是构造期发现语义的一部分，运行时仍要求模型并应用 overlay。

append 将常驻文本写入本次 AGENTS.md 并追加 instructions，保留原生基础提示词；replace 只覆盖所选原生 agent 的 system 配置字段，保留其他原生配置、instructions、skills 和会话历史。用户消息经 stdin 单独交付。用户原生配置文件保持原样。

命令为 `opencode run --format json --dir <workspace>`；replace 增加 `--agent`，模型及恢复增加 `--model`／`--session`。版本探测使用有界超时，模型会话不传总 timeout。非零退出、error 事件、非法 JSON 或无事件按失败处理；事件解码由具体实现负责。

V1 permissions 为 allow／deny／ask 字符串或原生对象；1.19.4 CLI 不接受 V2 action/resource/effect 数组。非交互 ask 会被拒绝。配置校验检查结构；运行检查核验版本、权限与环境。模型服务自身请求超时由原生配置处理，本接入不自动重试。

具体实现类接受显式设置、路径、资源和环境；OpenLibr 在 `openlibr.pipeline` 中完成 Config、路径与环境的转换并映射到类。历史实测、应用调用示例和来源见 [WORKFLOW 6.1](WORKFLOW.md#61-opencode-接入与既有验证)。

OpenCode 声明 beforeRequest 阶段；需要修改原生历史的 afterTurn 规则返回不支持。一次 OpenCode 运行成功结束（或保留到部分文本）后，最终 assistant 文本写回 `AgentContext` 的 assistant Entry；原生工具调用/结果仍由原生产品内部历史管理，不伪造为托管 tool Entry。原生数据库属于产品内部状态，托管对话在 AgentContext 中，恢复前须检查两者兼容性。

### 6.2 Native harness：最小 OpenAI-compatible 实现

NativeHarness 是 Harness 的子类；独立 Builder 默认选择 Native，OpenLibr 应用 Config 可显式选择 opencode 或 native。它复用 Harness 内部运行入口和 exec，自行处理非流式 chat completions、工具往返、AgentContext 正文写回和事件映射；配置准备与类型绑定见 2.1。

NativeHarness 由 Builder 的 `impl` 显式选择（无参 `harness()` 或 `harness(NativeHarness)`），Agent 以 `cfg.harness.impl(cfg)` 构造，读取固定字段 executable／config_file／provider 与 residual options。`validate` 与 OpenCode 共用同一规则：显式 `config_file` 非普通文件或显式 `executable` 不存在时失败，不启动模型请求。Native 声明 `providerRequired=True`／`providerId="native"`，由基类 `validate(cfg)` 在 `validateConfig` 之后统一核实 Provider 存在与固定 ID；transport 资源存在性由受保护 `_validateFixedConfig(cfg)` 核实。第三 adapter 只需声明这两个元数据字段，不需要复制 provider 校验或读源码。executable 选择 Python transport 解释器：未设置时使用当前进程的 `sys.executable`，并以当前进程 `sysconfig` 提供标准库与动态库路径；固定自定义解释器时，构造期以 10 秒超时启动该解释器探测其 `sysconfig`（stdlib、platstdlib、LIBDIR、LDLIBRARY 等），解释器、标准库／动态库与 `transport.py` 均按目标解释器清单进入 EnvironmentRequirements，探测超时、无法启动、非零退出或输出无效时以 RuntimeError 明确失败。config_file 读取只读 Native options JSON，只提供 residual options 的底层，与 options 合并时 options 优先；provider 是固定字段，只从 cfg.harness.provider 读取 provider id、base_url 与 api_key_env，缺失即失败；provider id 必须为 `native`，但只用于静态一致性校验，不参与端点选择。模型由 `listModels()` 从 provider／配置发现并验证，`Agent(builder)` 构造时验证配置模型属于发现结果；模型构造后固定，不存在运行期切换或刷新入口；当前模型来自 cfg.model()，每次请求读取，未设置模型时运行前失败；reasoning 映射为请求的 `reasoning_effort` 字段，是否支持由 provider 响应决定。options 的 residual 项只有 requestTimeout、allowedTools，不接受 baseUrl／apiKeyEnv：

| 设置 | 契约 |
| --- | --- |
| executable | 固定字段，选择运行 transport 的 Python 解释器。未设置时使用当前进程的 `sys.executable` 及其 `sysconfig`；固定自定义解释器时在构造期以 10 秒超时探测目标解释器的 `sysconfig`，标准库与动态库资源取自目标解释器，探测失败以 RuntimeError 明确失败。取值须存在且可执行；解释器与探测所得资源连同 `transport.py` 作为只读资源进入 EnvironmentRequirements |
| config_file | 固定字段，只读 Native options JSON 文件；须为存在的普通 UTF-8 文件并含 JSON 对象。内容作为 residual options 的底层，options 覆盖同名 residual 项；文件含 baseUrl／apiKeyEnv 等未知项时失败；文件本身作为只读资源进入 EnvironmentRequirements |
| provider | 固定字段且必需；provider.provider 必填且必须为 `native`，provider.base_url 必须是绝对 HTTP／HTTPS URL，不能含用户信息、查询、片段或控制字符；请求地址追加 `/chat/completions`。provider 缺失或 provider id 不是 `native` 时静态校验失败，不从 config_file 或 options 读取端点 |
| provider.api_key_env | 可选的环境变量名，只从 provider 固定字段读取。执行时只从本次 `RunEnvironment` 已合并的 environment（root AgentConfig.environment → cfg.harness.environment → 本次 run environment，加 cfg.exec.inherit_environment 白名单）读取 bearer token，缺失时在 HTTP 请求前失败。该变量在 worker 和 `run_command` 环境中移除，只作为 HTTP bearer token；凭据解析只使用上述 environment，OpenCode 配置与宿主外部 auth 文件不参与 |
| requestTimeout | options 中的单次 HTTP 请求超时时间，默认 60 秒；`run_command` 使用 `timeout=None` |
| allowedTools | options 中的工具授权，默认空；只允许已知工具名，当前仅 `run_command`；重复或未知名称拒绝 |
| cfg.paths.workspace、environment | 本次工作目录；root environment 提供 common 值，cfg.harness.environment 提供 harness 作用域覆盖，本次 run environment 提供允许的增量 |

模型请求只支持非流式 OpenAI-compatible chat completions。每次请求由序列化器读取 AgentContext 中的常驻段和有序 user/assistant/tool 正文，执行受支持的轮次规则。模型响应缺少完整 choice、合法 finish reason 或工具调用结构时直接失败，不自动重试。无 tool_calls 的最终响应必须有非空白 content；空／None／仅空白按协议缺少最终文本直接 failed，最终文本必须来自本次非空白 content。带 tool_calls 的中间轮 content=None 仍合法，工具结果继续进入正文。

HTTP 传输模块为 `openlibr/agent/harness/native/transport.py`，只使用标准库，由 `ProcessRunner` 作为 `python -I` 子进程在 exec 作用域内启动；请求数据经 stdin 传入，stdout 只返回一个 JSON 结果，HTTP 错误不回显响应体或认证头。模型请求和 `run_command` 始终通过声明的 exec 路径执行：sandbox 由隔离后端实施隔离，host 用于显式选择的可信本地开发，不提供隔离。

NativeHarness 作为具体运行实现，通过 EnvironmentRequirements 显式声明自身资源：工作目录、Python 解释器、标准库／动态库路径、`transport.py` 与所需库文件、只读的 config_file（若提供），以及公共 environment。解释器未设置时使用当前进程 `sys.executable`，资源清单来自当前进程 `sysconfig`；固定 executable 时资源清单来自构造期探测的目标解释器 `sysconfig`，不由当前进程推断。exec 只消费该声明，按声明投影这些路径与库资源，不按源码位置推断或自动投影解释器和包资源。

Harness 从调用方持有的 AgentContext 读取托管历史。恢复时检查 productSessionID、模型与策略兼容性；同一 context/原生会话的并发运行在模型请求前拒绝。persist_sessions 约束产品原生会话的持久化与恢复，对话保存由调用方显式 saveContext 完成。模型和工具的私有 JSON 由子类解释。

最小 API 示例（provider.api_key_env 指向 cfg.harness.environment 中的显式变量）：

```python
import os
from pathlib import Path
from openlibr.agent import Agent, AgentConfigBuilder, ModelSpec, ProviderConfig

builder = AgentConfigBuilder().paths.workspace(Path("/project"))
builder.harness().exec.mode("sandbox").exec.backend_executable("bwrap")
builder.harness.provider(
    ProviderConfig(
        "http://127.0.0.1:8000/v1", "NATIVE_API_KEY", provider="native",
    )
)
builder.harness.environment.set("NATIVE_API_KEY", os.environ["NATIVE_API_KEY"])
builder.harness.options["allowedTools"] = ["run_command"]
builder.model(ModelSpec("native", "configured-model"))
agent = Agent(builder)
result = agent.run(agent.newContext(), "检查项目并报告结果")
```

OpenCode 用同一组固定字段设置程序与原生配置，产品残留项直接写入 `harness.options`：

```python
from openlibr.agent.harness.entry.opencode import OpenCodeHarness

builder = (
    AgentConfigBuilder()
    .paths.workspace(Path("/project"))
    .harness(OpenCodeHarness)
    .harness.executable("/usr/local/bin/opencode")
    .harness.config_file(Path("/etc/opencode/opencode.json"))
    .harness.provider(ProviderConfig(
        "https://provider.example/v1", "PROVIDER_KEY", provider="vendor",
    ))
    .harness.environment.set("PROVIDER_KEY", os.environ["PROVIDER_KEY"])
)
builder.harness.options["promptMode"] = "append"
builder.model(ModelSpec("vendor", "model"))
agent = Agent(builder)
```

`harness(impl)` 保存要构造的实现类；无参 `harness()` 选择 Native。固定字段与 `options` 写入同一单个 harness，`options` 直接使用字典赋值／update／del；需要产品默认时显式调用 `harness.default()`，Agent 不自动调用。Builder 的嵌套写入方法返回 root，可在 `exec` 与 `harness` 之间继续链式设置；`options` 的字典赋值／update／del 不返回 root，需另起语句。更换实现时从现有 builder 派生新 builder 并重新构造 Agent。示例通过 `exec.mode` 指定 sandbox 边界，要求本机 Linux 命名空间与 bwrap；真实端点、模型名和密钥由调用方提供。受信任的本地开发可以显式设置 `cfg.exec.mode("host")`，但 host 不提供隔离。

### 6.3 会话与业务恢复

sessionID 标识某个 harness 的原生会话；持久化关闭或实现不支持恢复时，运行前拒绝恢复请求。

AgentContext 承载托管对话，productSessionID 定位产品内部会话。业务 checkpoint 是下游控制面的业务恢复记录，记录业务进度；会话恢复与业务恢复分别判断。原生历史可能含旧指导或旧材料；重写常驻文件只更新当前文件，已记录的历史保持不变。历史不符合本次材料范围时，调用方选择新会话。压缩或恢复必须保持必需正文；正文无法维持时明确失败，或由调用方发起新调用。

## 7. 边界与扩展点

上游执行包的责任边界如下：

- `openlibr.agent` 子包包含 agent、harness、exec 三个职责分区，包内执行依赖为 agent → harness → exec；导入根包不加载具体产品实现类。
- Agent(builder) 持有所选 Harness；调用方通过 AgentContext 提供消息、指导与材料。
- 业务组合由下游提示词（prompts）提供；上下文来源与正文通过公开接口交付。
- Harness 使用 AgentConfig 和显式运行资源；exec 只处理显式声明的路径与资源。
- exec 未配置时的临时根和产物根为 `~/.cache/agent/tmp` 与 `~/.cache/agent/artifacts`；解释器、包资源和业务客户端由下游显式声明。
- NativeHarness 通过子类配置准备与显式类型绑定接入，提供非流式 OpenAI-compatible 请求和 run_command，历史由调用方 context 持有。

扩展边界：

- **新 harness**：继承 Harness，必须实现抽象方法 `_executeNative` 与 `listModels`，并按需覆盖内部 `_configure` hook 解释产品安装来源；按需声明 `providerRequired`／`providerId`，并按需实现 `configSchema`、`parseModel`／`formatModel`、`requiredSettings`、`pathSettings`／`configPathSettings`、`protectedPaths`、`prerequisitePaths`、`supportedVersion`、`features`／`contextStages`、`requirements` 与序列化器，以及产品静态规则 `validateConfig`／`_validateFixedConfig`／`validateConfigFile`／`validateExecutable`／`validateExecutionPolicy`。Provider 必需性与固定 ID 由基类 `validate` 读取声明统一落实；`_validateFixedConfig(cfg)` 是受保护 hook，仅用于模型／provider 一致性、transport 等产品专属跨固定字段规则；第三 adapter 按 hook 接入，不需要读源码。`Harness.prepare` 只是可选的下游产品配置 helper，不执行安装静态校验，OpenLibr 生产路径不调用；`requiredSettings`／`pathSettings`／`configPathSettings` 是可选的 adapter 声明，当前没有生产消费者。`validate(cfg)` 是基类不可覆写的唯一静态校验入口，按 `cfg.harness.impl` 依次分派上述产品规则；`protectedPaths(cfg, *, environment)` 使用完整装配环境覆盖 config／database／auth 等受保护资源；`prerequisitePaths` 声明运行所需安装资源。有已验证产品版本时把版本字符串写入 `supportedVersion`，没有版本约束保持基类默认 `None`；下游据此做版本检查，不读取 docstring 或产品名。应用边界用显式导入的具体 Harness 类映射产品名并绑定 Builder，Agent 构造时验证配置模型，内部运行入口管理生命周期；下游 pipeline／LibView 不增加产品分支。公共 `resolve`／`assembleWith`／`implementations()` 已删除，不恢复产品目录或按名称查找执行类的入口。
- **Native 工具**：在 native 工具定义与校验中加入已知名称，并由 `allowedTools` 显式授权；工具调用与模型响应的 JSON 由具体实现内部处理。
- **Native 传输**：HTTP worker 位于 exec 子进程，requestTimeout 只约束单次 HTTP；更换传输遵守 Harness 的公共退出状态、事件与会话边界。
- **Agent 配置与上下文持久化**：`AgentConfig` 是 Agent 目录与配置持久化的唯一所有者，默认 `~/.agents/adapter`，显式 root 或 `OPENLIBR_AGENT_DIR` 覆盖；新建 `AgentConfigBuilder()` 的默认 adapter 委托 `AgentConfig.adapterDirectory()`，不复制目录规则；迁移提示与安装脚本也经同一入口取得 `config.json` 位置。目录保存 AgentConfig schema v5 `config.json`、`models.json` 模型发现缓存与 `contexts/`；配置文档↔值转换归 `AgentConfigCodec`，缓存状态、stale 转换与 `models.json` 编解码归 `ModelConfig`，`AgentConfig` 不保留第二套解析或缓存实现，也不存在 `AgentSettings`／`AgentProfile` 平行 facade；OpenLibr 业务 `config.json` 位于 `~/.config/openlibr`，只保存业务路径、logging 和默认 model 选择。`harness.config_file` 相对路径按 Agent 目录锚定，不按进程 cwd；`AgentConfig` 只保存锚定后的绝对路径，`saveTo` 时通过 `reanchoredTo` 按目标目录重新锚定并保留已发布 revision。`loadFrom` 校验文档 `paths.adapter` 必须等于目标 Agent 目录，不匹配失败关闭，防止相对 `config_file` 被重定向到 Agent 目录外。`models.json` 只是 LibView 使用的发现缓存，pipeline 与 Agent 构造不读取；Agent 构造实时调用 `Harness.listModels()`，缓存损坏只影响 LibView 模型展示／选择与 Agent checks，refresh 重新发现并原子修复。仅显式 save／saveContext 写入：`saveTo(expectedRevision=None)` 只在文件缺失时创建，`saveTo(expectedRevision=<当前 revision>)` 在冲突时拒绝覆盖，不带 `expectedRevision` 的 save／saveTo 才是显式覆盖并保留当前 revision；模型缓存不含凭据。Agent 保存先写 `config.json`，成功后再 best-effort 失效缓存：配置写失败时缓存保持不变；配置已发布时缓存失效失败不回滚配置。模型刷新从发现结果原子重写缓存，损坏或缺失缓存可据此修复。

待定事项包括仓库格式/保存互斥、文件首次 digest 时点、媒体回退的正文交付、模型查询的返回结构、所选 Harness 释放失败及原生会话兼容检查。EnvironmentRequirements 的显式资源声明入口需在构造签名中明确；固定执行配置通过 AgentConfig.exec 提供，字段与执行接口见 5.3。

## 8. 原稿保留与逐节迁移

原稿是完整的 AGENT.md 历史版本，包含原接口、示例、实测记录和模型迁移依据；原稿中的链接按原 docs 位置理解，现行接口与约束以本文为准。

| 原章节 | 当前去向 |
| --- | --- |
| 1 两条主线与明确入口 | 本文 1—2 的通用边界；WORKFLOW 1 的下游入口和业务任务表 |
| 1.1 全局设施 | WORKFLOW 1.1；应用全局设施以 DESIGN 8 为准 |
| 2.0 职责与依赖 | 本文 2；原应用依赖图保留在原稿，不带入上游 |
| 2.1 类模型 | 本文 3；应用 Config／RunLog 移出公共类图，接口以 DESIGN 8 为准，接入归 WORKFLOW 1—2 |
| 2.2 公共流程 | 本文 1.2、3.2、5；不改变资源所有权 |
| 2.3 构造与选择 | 本文 2.4—2.6、3.1、6—7；应用优先级、管理 UI 与 CLI 归 WORKFLOW 2 |
| 2.4 通信对象 | 本文 3.1—3.2 |
| 2.5 生命周期 | 本文 3、5 |
| 2.6 调用边界与旧结构迁移表 | 本文 2—3、7；原接口的逐项迁移依据完整保留在原稿 2.6，图源见归档 |
| 2.7 执行设施 | 本文 5.3—5.4；业务保护、原生 state 例外、素材投影归 WORKFLOW 2—3 |
| 3.1 常驻与启动 | 本文 4；应用特定投放归 WORKFLOW 3.1、3.4 |
| 3.2 阶段材料范围 | WORKFLOW 3.2 |
| 3.3 装载与上限 | 本文 4.2、6.3；业务完整材料要求归 WORKFLOW 3.3 |
| 3.4 启动提示与任务说明 | WORKFLOW 3.4；通用提示词所有权见本文 4 |
| 3.5 装配类型与实现 | 本文 4.2—4.3；当前业务模板接入状态归 WORKFLOW 3.5 |
| 3.6 逐调用任务与 CLI | WORKFLOW 3.6 |
| 4.1 操作范围 | WORKFLOW 4.1 |
| 4.2 两类失败 | WORKFLOW 4.2；通用 complete 见本文 3.1 |
| 4.3 调用时序 | 本文 5.1 的上游时序；WORKFLOW 4.3 的应用时序；原全展开查询时序保存在原稿 4.3，规则见 WORKFLOW 4.7 |
| 4.4 业务提交 | 归 WORKFLOW 4.4 |
| 4.5 完成状态 | 本文 3.1、3.2；应用完成矩阵归 WORKFLOW 4.5 |
| 4.6 workflow 命令接入 | WORKFLOW 4.6 |
| 4.7 查询管道与历史 | WORKFLOW 4.7，保留命令、实例传递、格式与例子 |
| 5 续会话、压缩与恢复 | 本文 6.3；应用阶段和 checkpoint 恢复归 WORKFLOW 5 |
| 6 接入待核验项 | 本文 6—7；业务可见范围验收归 WORKFLOW 6 |
| 6.1 OpenCode 接入 | 本文 6.1；下游 Python／CLI 示例、配置映射、实测及依据归 WORKFLOW 6.1 |

本表提供原稿索引与章节对应关系。Native 最小实现见第 6 节，扩展接口见第 7 节。
