# Agent 执行包：Agent、Harness 与 Execution

本文讨论通用 Agent 执行包的参与者、用例、功能边界与结构模型。它协调调用方任务、上下文、模型执行和系统工具，业务流程由调用方管理。`openlibr.agent` 下的 agent、harness、exec 集中在同一 Python 包，执行依赖方向为 **agent → harness → exec**；具体 Harness 实现继承公共基类。

**范围与状态：本文定义 `openlibr.agent` 子包的设计，AgentConfig、AgentContext 与 Harness 公共接口以本文为设计基线。** Agent 是工作对象，持有配置和所选 Harness；调用方持有上下文实例。包入口为 `openlibr.agent`；OpenLibr 通过应用装配模块 pipeline 转换 Config 和资源声明后调用该入口。默认 harness 为 opencode，另一实现为 native。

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
| 对话式工作与任务交付 | Agent、AgentContext、AgentResult、Harness 公共 run | 调用方显式提供对话实例；每次运行创建并回收运行环境 |
| 常驻内容与完整上下文 | AgentContext、Entry、ResourceRef、ContextSerializer | 严格解析授权来源；托管上下文与产品实际模型请求分别表达 |
| 适配不同 harness | Harness 基类、entry 子类、单 harness 配置 | 公共生命周期统一，产品配置由子类声明和校验 |
| 执行系统工具 | ProcessRunner、原生工具事件 | Native 只提供显式授权的 `run_command`；工具执行进入 exec 约束范围，OpenCode 使用其原生工具 |
| 沙箱及资源回收 | AgentConfig.exec、EnvironmentRequirements、ExecutionEnvironment、RunEnvironment | 上游只使用显式策略；应用默认路径、Config 读取和客户端自动投影不属于上游职责 |
| 会话恢复 | AgentContext、productSessionID、persist_sessions、原生数据库 | 托管历史由调用方持有或显式加载，原生恢复须校验模型与策略兼容性 |
| 验证任务成果 | 下游任务通道（如 `task --set`） | 业务成果由下游控制面验证和推进 |

### 1.2 设计约束

- 执行职责分为 Agent 编排、Harness 模型与工具迭代、exec 系统操作；通用配置与上下文定义在 utils。
- Agent 通过 Harness 协调执行，双方通过通用的 AgentContext 交换上下文；Entry 中的 ToolCall 记录模型消息中的工具调用。
- `Harness.run` 统一参数及能力检查、状态转换、打开环境、执行原生步骤和回收。公共 `run`／`load`／`eject`／`_executeWithScope`／`tokenUsage` 不重写；子类实现 `_executeNative`，并可按需提供 `configSchema`、`validateConfig`、`requirements`、序列化器、`listModels` 与 `supports`，不能绕过公共流程。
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
| 新 harness | Harness 子类的配置抽象与 entry 自动登记 | 产品规则由子类提供 |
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
        U[utils：配置、上下文与通用类型]
        A[agent：调用、上下文与结果]
        subgraph H[harness]
            R[公共 Harness 基类]
            E[entry：发现子类与按名称选择]
            O[OpenCode 具体实现]
            M[NativeHarness]
        end
        X[exec：运行环境、隔离、进程与回收]
        A -->|配置与上下文| U
        R -->|使用通用契约| U
        X -->|读取 AgentConfig.exec| U
        A -->|运行协作| R
        A -.->|构造所选 Harness| E
        E -.->|导入| O
        E -.->|导入| M
        O -->|依赖基类| R
        M -->|依赖基类| R
        R -->|公共作用域管理| X
    end
```

Harness 基类定义 name、configSchema、validateConfig、features/contextStages、requirements 与序列化器；entry 发现具体子类，基类通过 `__init_subclass__` 按 name 登记。Agent 构造时按 cfg.harness.name 选择子类；重名或未知名称报错。配置和上下文定义位于上游 utils，Agent、Harness 和 exec 按需使用通用契约。Builder 只依赖配置定义，native residual options 的解释与校验属于 Harness 子类。

执行职责集中在 `openlibr.agent` 子包，Agent 编排代码位于该子包根模块。通用配置与上下文契约归 utils，布局如下：

```text
openlibr/agent/
  __init__.py         # Agent 与明确的公共出口
  executor.py         # Agent 与 AgentResult
  utils/              # AgentConfig、Builder、AgentContext 及其内部值契约
  harness/            # 公共基类、产品序列化器（serializer）与 entry 子类
  exec/               # environment、process 及系统执行机制
  prompts/            # 通用系统／工具资源
```

普通装配函数属于包的构造入口。包初始化、默认资源解析、环境变量处理、提示词组合与路径挂载遵守第 2.2 节的依赖规则。

### 2.2 依赖规则

| 所在位置 | 可以依赖 | 不可以依赖 |
| --- | --- | --- |
| `openlibr.agent` | utils 配置/上下文、Harness、标准库；构造阶段使用 entry | 在运行逻辑中直接使用 exec 或具体产品类；下游 Config、业务提示词、领域类型和业务 CLI |
| `openlibr.agent.harness` 基类 | utils 配置/上下文契约、exec、标准库；上游 prompts 的引用定位文本，serializer 生成 reference 来源定位时使用同包 prompts 资源 | 具体 harness 实现、模型供应商协议、Agent 执行主体、下游业务对象 |
| `openlibr.agent.harness.entry` | Harness 子类与内部名称索引 | 下游应用及配置发现 |
| `openlibr.agent.harness` 具体实现 | Harness、exec、utils 契约、HarnessConfig 的固定字段、native residual options 及原生协议 | Agent 执行主体、下游应用及其配置文件协议 |
| `openlibr.agent.exec` | utils.AgentConfig、通用绑定值、标准库及系统设施；运行资源声明 | Agent 执行主体、harness 状态和原生事件、下游 Config、业务命令或源码位置 |
| `openlibr.agent.utils` | 自身值对象、标准库、显式资源解析 | Agent/Harness/exec 执行实现、产品协议、下游业务对象 |
| 下游应用 | 包的公开入口与值类型 | 包私有运行句柄；不得要求包回读下游全局设施 |

AgentConfig 统一持有公共字段、exec 配置和按 harness 分组的固定字段与 options。Harness 和 exec 使用同一配置；显式运行资源由调用方声明，应用 Config 的转换留在下游。固定字段由 AgentConfig 静态校验，options 只承载所选子类的 native residual，其产品语义由子类校验。

调用方注入提示词组合回调时，上游不导入下游调用方；接口只约束通用参数与返回值，业务含义由回调闭包及其拥有者解释。

### 2.3 协调责任

**Agent 负责协调任务与执行契约，具体 Harness 负责模型响应解析和工具迭代，exec 负责系统操作与隔离。**

| 参与者 | 提供或决定 | 不承担 |
| --- | --- | --- |
| 外部下游任务 | 目标、业务提示词、材料、可用业务入口、确定性验证与业务完成条件 | 拼装原生命令、解析原生事件 |
| Agent | 持有 cfg 和所选 Harness，接收 context 与消息，提供上下文仓库 | 模型供应商协议、系统工具的宿主执行、下游状态推进与业务提交 |
| AgentContext | 托管正文、资源引用与编辑规则；实例由调用方持有 | 业务阶段判定、模型执行、选择 harness |
| Harness | 产品校验、上下文序列化、公共运行、取消、结束状态和作用域所有权 | 业务成功判定、解释领域答案 |
| 具体 harness | 原生提示词交付、模型响应、工具请求／反馈、会话标识和产品内部历史 | 改变调用方授权、扩大挂载范围或将内部对象传给 Agent |
| exec | 运行环境投影、系统进程、隔离、输出采集、产物导出与清理 | 工具描述的语义、模型消息和下游数据模型 |

下游业务工具通过调用方提供的命令或服务访问；上游不内置 OpenLibr 业务动作集合。NativeHarness 的 `run_command` 属上游通用执行设施，与下游业务工具分属不同所有权。

### 2.4 外部视角与单一包入口

**外部看到的是一个可配置、可复用的 Agent 执行器。** 调用方为它选择执行实现、提供指导与执行条件，再提交任务，取得结果或继续已有会话。agent／harness／exec 是内部责任划分，调用方通过单一入口使用。

子包名为 **`openlibr.agent`**，日常入口导出 Agent、AgentConfig、AgentConfigBuilder、AgentContext、AgentResult；AgentConfig、AgentConfigBuilder、PathConfigBuilder、EnvironmentConfigBuilder、ExecConfigBuilder、HarnessConfig、HarnessConfigBuilder、GatewayConfig 与 AgentContext 定义在 utils，根入口再导出，Harness 是扩展点。EnvironmentPolicy、PathBinding 是 utils 中的配置值；EnvironmentRequirements、ExecutionEnvironment、ProcessRunner、ProcessExecution、EnvironmentUnavailable 提供运行资源与执行设施。BodyManager、ResourceManager、原生事件与 RunEnvironment 句柄留在内部；entry 在选择执行实现时发现子类。

普通调用使用 Agent、AgentConfigBuilder、AgentContext 与 AgentResult；`Agent` 直接承担任务，持有已绑定的配置与执行实现，接受任务文本并返回可读取结果。高级接入与具体实现扩展复用已有设施：

| 使用场景 | 根入口的公共名称 | 对外含义 |
| --- | --- | --- |
| 普通任务调用 | Agent、AgentConfigBuilder | 组合 Builder 后构造 Agent(builder)，调用 run(context, message)，读取结果 |
| 声明指导与材料 | AgentContext | 通过公开接口组织常驻来源、用户／模型／工具正文与资源 |
| 保存或延续对话 | Agent 的上下文仓库方法 | newContext/loadContext 返回调用方持有的实例，saveContext 显式保存 |
| 设置执行约束 | AgentConfig.exec、PathBinding | 调用方设置统一配置中的执行约束；沙箱由公共 run 打开和回收 |
| 接入新 harness（扩展点） | Harness | 子类实现配置抽象、序列化器与执行步骤，由 entry 发现 |
| 声明具体实现所需设施（扩展点） | EnvironmentRequirements、ExecutionEnvironment、ProcessRunner | 供具体实现构造和执行使用，不进入 Agent 调用结果 |

RunEnvironment 句柄、原生事件解析、产品内部历史与工具执行状态不进入普通调用接口。根入口仅导出公共名称，私有运行对象留在包内。

调用形式如下：

```python
from pathlib import Path
from openlibr.agent import Agent, AgentConfigBuilder, Harness

builder = AgentConfigBuilder().paths.workspace(Path("/project"))
builder.harness.name("opencode").harness.assembleWith(
    Harness.resolve("opencode").assembleConfig
)
coder = Agent(builder)
context = coder.newContext()
result = coder.run(context, "检查项目，修复失败的测试")
print(result.text)
```

`assembleConfig` 只补装缺失的安装配置（如 OpenCode 的 config_file、database），不读取 auth/session，也不改动 exec。独立 Builder 默认 host + inherit_home：宿主原生 auth/session 由产品自行读取；sandbox 下凭据仍须显式提供（至少显式模型或原生配置文件，以及需要持久会话时的数据库与授权绑定），否则构造会在启动前失败。应用侧 Config 到这些设置和资源声明的转换由下游完成，见 WORKFLOW 2。

### 2.5 Agent 对象与输入契约

#### 2.5.0 API 设计哲学

构造 API 以对象链为入口，用户沿对象链操作真实对象，方法名由所属对象与字段直接表达。以下原则是 2.5 及后续配置示例的约定。

1. **链式构造、一切皆对象。** 用户直接与所属对象交互。root `AgentConfigBuilder` 只展开 `paths`、`environment`、`exec`、`harness`，以及 `validate()`／`build()`；每个字段只出现在其所属对象上。`workspace` 归属于 `paths`，通过 `paths.workspace` 访问。
2. **builder 字段就是 cfg 字段 setter。** 链式末梢方法名与最终值对象字段同名：`cfg.exec.network(False)` 写 `EnvironmentPolicy.network`，`cfg.harness.gateway("https://gateway.example/v1")` 写 `HarnessConfig.gateway`。对象、字段和方法在调用点直接对应。
3. **命名规则固定。** 单个词的字段 setter 用原词：`workspace`、`gateway`、`network`、`executable`。超过一个词的字段用 snake_case：`read_only_paths`、`config_file`、`backend_executable`、`base_url`、`api_key_env`。偏正／动宾短语和双字词动作是小驼峰方法：`assembleWith`、`injectEachTurn`、`dropUserMessages`、`useModel`。字段与方法在调用点可直接区分。
4. **模块化自由装配。** `AgentConfigBuilder(source)` 复制整套配置；派生 builder 可以覆盖任意对象／字段；高级对象的显式值覆盖低级默认值和来源值。
5. **builder 返回 builder，builder 复用 builder。** 每个 builder 对应一套固定语境下的具体设计。换 harness、workspace 或 gateway 时派生新 builder 并重新 `build()`，每个 builder 只保存一套 harness setup。`AgentConfig` 是不可变快照，builder 是可变构造器；`build()` 是静态配置与动态配置的边界。
6. **静态字段自由输入，build 时统一校验。** builder 只承载 build 前的静态配置，静态字段的值是自由输入；`build()`／构造时由 builder、`AgentConfig` 与所选 Harness 统一校验、核实并失败关闭，未通过核实的静态值不进入运行。`build()` 是静态配置与动态状态的边界。
7. **动态状态只在已验证选项集内切换。** `build()` 之后，`AgentConfig` 保存模型与模型选项集，`AgentContext` 保存上下文与会话定位，`Agent` 负责模型发现调度与空闲切换。动态状态只能切换到已经发现并验证过的有限选项，不能无中生有；新增模型、上下文或选项不是切换，必须先经发现／刷新进入选项集，之后才可切换。目标不在选项集内时直接拒绝。
8. **模型选择是选项集成员关系（catalog membership）。** `Agent.listModels()` 调度所选 Harness 发现并验证产品模型，把结果写回 `AgentConfig`，由 `AgentConfig` 保存并刷新当前可切换的模型选项集 catalog（`tuple[ModelConfig, ...]`），`availableModels()` 读取它；运行中拒绝，不支持时明确报错。`AgentConfig.useModel(model)` 在 catalog 尚未建立时接受传入模型作为初始模型；catalog 建立后只接受与集合中某个成员值相等的模型，集合外抛出 `ValueError`；传 `None` 清空。`Agent.useModel(model)` 只加空闲锁并委托 `AgentConfig.useModel()`，运行中拒绝。`useModel` 不解析字符串、不接收 reasoning 参数，后续切换也不接受随手构造的 `ModelConfig`。新增模型不是切换：必须先再次 `listModels()` 刷新 catalog，之后才可切换。`ModelConfig` 是发现结果与状态值对象，不进入 `HarnessConfig` 或 `HarnessConfigBuilder`。
9. **新增与切换分离（上下文类比）。** `AgentContext` 的 `newContext` 新增、`loadContext` 切换到已有、`eject` 离开、`listContexts` 列出可切换状态；模型遵循同一模式：初始模型可在 catalog 建立前经 `useModel()` 设置并由 `AgentConfig` 保存，后续新增模型先由 `listModels()` 发现并刷新 catalog，再在集合内切换。
10. **三类输入分离。** 静态字段在 build／构造时校验；动态状态在已验证选项集内切换；单次 run 输入（environment、cancellation、onEvent、requiredCapabilities）只作用于本次调用，不改变静态配置，也不扩充动态选项集。
11. **目的。** 用户每一步操作的语境都清晰可辨；scope、字段名和方法形态直接表达对象和语义。禁止 `active`、`harnesses` 多组、`useHarness`、`withActiveHarness`、`group` 这类把“选择配置组”与“设置字段”混在一起的入口。

Agent(builder) 在初始化时构建配置并成为 AgentConfig 的唯一所有者，同时构造所选 Harness。AgentConfig 的静态字段为 paths、environment、exec、harness 和 revision：paths 为 `PathConfig(workspace, adapter)`，exec 为第 5.3 节的 `EnvironmentPolicy`，harness 为单个 `HarnessConfig`。构建完成后，`AgentConfig` 保存当前模型值和模型 catalog：`Agent.model()` 与 `AgentConfig.model()` 读取当前值，`AgentConfig.availableModels()` 读取 catalog；空闲切换经 `Agent.useModel()`，它只加空闲锁并委托 `AgentConfig.useModel()`，catalog 由 `Agent.listModels()` 调度 Harness 发现后写回 `AgentConfig`。`ModelConfig(provider, name, reasoning=None)` 是模型选择的不可变值对象，provider 与 name 标识产品模型，reasoning 为可选推理档位；catalog 未建立时 `AgentConfig.useModel()` 接受传入模型作为初始模型，catalog 建立后只接受与集合成员值相等的模型，`ModelConfig` 仅作为发现结果与状态值对象，不提供字符串解析入口，后续切换也不作为随手构造的参数。HarnessConfig 含 name（实现名）、executable、gateway、config_file、environment 和 options；gateway 为不可变 `GatewayConfig(base_url, api_key_env=None)`；options 只承载所选子类的 native residual。AgentConfig 只持有单个 harness，不保留任何多组选择状态。

`AgentConfigBuilder` 是可变 fluent 构建器。root 只提供四个 scope 与 validate／build：`paths` 返回 `PathConfigBuilder`，`environment` 返回 `EnvironmentConfigBuilder`，`exec` 返回 `ExecConfigBuilder`，`harness` 返回 `HarnessConfigBuilder`；workspace、adapter 与 environment 映射分别通过这些 scope 的入口访问。`AgentConfigBuilder(source)` 复制来源 builder 的整套设置形成独立副本，之后两者互不影响；`build()` 返回 `AgentConfig`，静态部分为不可变快照，之后修改 builder 不影响已 build 的配置。`AgentConfig` 的静态部分是快照，`toBuilder()` 从快照复制 paths、environment、exec 与单个 harness，返回独立的 `AgentConfigBuilder`，revision 从 0 开始；它是由静态快照回到动态构造的唯一入口，`AgentConfigBuilder(source)` 仍只接受 builder。

各 scope 遵循同一约定：单字段使用同名 getter/setter，无参调用读取当前值，有参调用写入；映射或整体对象使用动作方法（如 `policy`、`native`、`environment.set`、`__call__`、`assembleWith`）。所有嵌套写入都返回 root，便于继续链式选择 root 或另一个 scope 的操作。

`PathConfigBuilder` 暴露 `workspace(value)` 与 `adapter(value)`。`EnvironmentConfigBuilder` 是开放键 map scope：`set(name, value)` 写单键，`update(mapping)` 合并整份映射，`__call__()` 读取当前映射。pipeline 中根 AgentConfig.environment 只承载 common 值，单个 HarnessConfig.environment 承载 harness 作用域；运行时环境按 root AgentConfig.environment → HarnessConfig.environment → 单次 run environment 的顺序合并，后者覆盖前者。

`ExecConfigBuilder` 为每个 `EnvironmentPolicy` 字段提供同名 getter/setter：mode、backend_executable、temp_root、artifact_directory、workspace_access、inherit_environment、read_only_paths、writable_paths、bindings、protected_roots、runtime_paths、network、persist_sessions、retain_on_failure、inherit_home；`policy()` 读取整份策略，`policy(value)` 整体替换。`exec.mode("sandbox")` 会清除 inherit_home。

`HarnessConfigBuilder` 操作唯一的 HarnessConfig：`name(value)` 改实现名；固定字段各有同名 getter/setter：executable、gateway、config_file、environment；gateway 接受 URL 字符串、GatewayConfig、None 或来源 builder，URL 字符串按 `GatewayConfig(base_url)` 构造；environment.set(name, value) 写单项，environment.update(mapping) 合并整份映射。`native([name[, value]])` 读写 options：无参返回整份 native residual，传 mapping 整体替换，传 name/value 写单项，传来源 builder 复制 options；`default(name, value)` 只在尚未设置时写入。`cfg.harness()` 无参返回当前 HarnessConfig 快照；`cfg.harness(HarnessConfig)` 或 `cfg.harness(rootBuilder)` 整体替换 harness 快照，后者取来源 builder 的单个 harness。`assembleWith(callable)` 把当前 scope 交给装配回调。所有这些嵌套操作都返回 root。

切换 harness 通过派生 builder 完成，每个 builder 保存一套 setup：

```python
base = AgentConfigBuilder().paths.workspace(repo)
base.harness.name("opencode").harness.gateway(
    GatewayConfig("https://gateway.example/v1", "GATEWAY_KEY")
)

native = AgentConfigBuilder(base).harness.name("native")
```

既有 `Agent` 的配置快照可通过 `AgentConfig.toBuilder()` 转回动态 builder，用于切换静态设置或派生新的 setup；派生后重新 `build()`，原 `AgentConfig` 保持不变。`toBuilder()` 只复制静态字段，不携带当前模型：

```python
next_agent = Agent(agent.cfg.toBuilder().paths.workspace(other_repo))
```

模型管理是 `AgentConfig` 的动态状态：`Agent.listModels()` 调度所选 Harness 发现并验证产品模型，把结果写回 `AgentConfig`，由 `AgentConfig` 保存 catalog（`tuple[ModelConfig, ...]`），建立当前可切换的选项集，具体实现不支持时明确报错，运行中拒绝；`AgentConfig.model()` 与 `Agent.model()` 返回当前 `ModelConfig`，`AgentConfig.availableModels()` 返回 catalog；`AgentConfig.useModel(model)` 在 catalog 尚未建立时接受传入模型作为初始模型，catalog 建立后只接受与集合成员值相等的模型，集合外抛出 `ValueError`，传 `None` 清空。`Agent.useModel(model)` 只加空闲锁并委托 `AgentConfig.useModel()`，运行中拒绝。`useModel` 不解析字符串、不接收 reasoning 参数，后续切换也不接受随手构造的 `ModelConfig`；目录与成员校验归 `AgentConfig`，模型发现归 Harness。新增模型不是切换：必须先再次 `listModels()` 刷新 catalog，之后才可切换。构造 Agent 不连接网关，模型发现与校验在运行时按需进行。初始模型可在 `listModels()` 之前直接设置：

```python
agent.useModel(initial_model)  # catalog 尚未建立：作为初始模型
models = agent.listModels()
agent.useModel(models[0])  # catalog 建立后：集合内成员
agent.useModel(None)
```

`AgentConfig` 保存静态生效值；来源合并（包默认、config.json、显式环境覆盖、显式设置）由 Builder 或 pipeline 在构造前完成，写入后即为当前值。explain(key) 返回当前值、键有效性（无效键报错）与来源标记 `current`，不追溯包默认、config.json、环境或显式层。单 harness 下键路径为 `paths.workspace`、`exec.read_only_paths`、`harness.name`、`harness.gateway.base_url`、`harness.config_file` 等，不包含多组选择状态。固定字段的默认值、静态校验与保存入口统一归 AgentConfig；Builder 对 native residual options 只做原样赋值。options 只接受 JSON 值（None、str、bool、int、有限 float、str 键 dict、list），构造时深拷贝；不接受 Path 等非 JSON 对象，路径配置须在进入 options 前转成字符串。构建时只校验路径、单 harness 结构、固定字段和 options 字典形状；options 只承载 native residual，由子类 validateConfig 在 Harness 构造时校验。`build()` 冻结静态配置；Agent/Harness 构造再完成动态校验，产品请求不在 build 阶段发送。配置界面读取固定字段与子类 configSchema；`agent.listModels()` 调度 Harness 发现模型并把结果写回 `AgentConfig`，由 `AgentConfig` 保存已验证的产品模型选项集，不支持时明确报错。切换 harness 需要以新 builder 重新构造 Agent，既有 Agent 不提供空闲切换入口；cfg.save 显式保存静态配置。

持久化与加载兼容：AgentConfig 保存为 schemaVersion 2 文档，只含单个 `harness` 字段；模型属于动态状态，不进入静态文档，`toDocument`／`save` 均不持久化模型。`fromDocument` 同时接受 schemaVersion 1 文档，读取旧 `harnesses` map 与 `activeHarness` 时只取 active 项折叠为单个 harness；旧文档中的 model 字段在加载时忽略并丢弃。现行 API 只提供单 harness 结构，构造入口不包含 useHarness／withActiveHarness。旧键只出现在加载迁移说明中，不作为构造契约。

GatewayConfig 的 base_url 必须是绝对 HTTP／HTTPS URL，且不含 userinfo、query、fragment、空白或控制字符；api_key_env 为可选环境变量名（None 表示不使用）。gateway 是固定字段，具体子类负责把它映射到产品协议（OpenCode 的 provider overlay、Native 的 chat completions 端点），gateway 只由固定字段承载，产品选项不重复设置 gateway。

独立 Builder 也支持零配置本地运行：

```python
from openlibr.agent import Agent, AgentConfigBuilder, Harness

builder = AgentConfigBuilder().paths.workspace(repo)
builder.harness.name("opencode").harness.assembleWith(
    Harness.resolve("opencode").assembleConfig
)
agent = Agent(builder)
context = agent.newContext().setAlwaysOnText("...")
result = agent.run(context, "...")
```

独立 `AgentConfigBuilder` 默认 `mode="host", inherit_home=True`，使用宿主 HOME／XDG 与 OpenCode 原生 config/model/auth/session，无需显式 config_file、database 或认证绑定；`assembleConfig` 只在缺失时补装安装配置，不读取 auth/session，也不改 exec。OpenLibr 应用 pipeline 仍由 Config 生成显式策略（默认 sandbox）。直接 `AgentConfig(...)` 构造仍默认 sandbox。

#### 2.5.1 对象语义和生命周期

| 对象／概念 | 语义 | 生命周期与使用范围 |
| --- | --- | --- |
| Agent | 持有 cfg（含当前模型与选项集）和所选 Harness，可承担多次任务 | 构造后供调用方重复使用；对话实例由调用方持有 |
| ModelConfig | provider、name、reasoning 的不可变模型选择值对象 | 作为发现结果与当前选择状态由 `AgentConfig` 的模型选项集持有；是状态快照，不由用户构造为切换参数，仅在空闲时切换，不进入静态配置与持久化文档 |
| AgentContext | 调用方持有的正文、资源、规则与产品会话定位 | 按需创建、加载和显式保存；装载后在同一 Agent 内保持，run 结束不自动释放；模型请求由产品序列化器生成 |
| 一次调用 | 当前消息、context、调用身份与控制值 | 一次 run 的执行过程 |
| 原生会话 | 由具体 harness 保存和解释的历史工作基础，用标识定位并检查恢复条件 | 仅在兼容的产品、模型与执行策略下恢复 |
| Harness／RunEnvironment | Harness 随 Agent 存续；RunEnvironment 每次调用打开、结束后回收 | 进程和临时资源随本次运行管理，业务恢复记录由下游持有 |

独立工作通过 newContext 创建实例；延续工作显式使用同一实例或 loadContext 的结果。原生 productSessionID 在 context 上定位，并受产品与策略兼容性约束。同一 Agent/context/原生会话的重叠运行在请求前拒绝。

```python
first = coder.run(context, "检查登录流程")
second = coder.run(context, "按刚才的结论继续修改")
coder.saveContext(context)
```

#### 2.5.2 构造与输入默认值

- 普通消息追加为本次用户 Entry，稳定文件来源通过 context.setAlwaysOn 提供，字面文本通过 context.setAlwaysOnText 提供。
- 业务模板由调用方组合为消息；上游使用正文与资源引用。
- context.base 是创建/加载时确定的 Path，相对资源按它解析，默认取显式传入的 workspace。
- adapter 默认位置：独立 AgentConfigBuilder 为 `~/.agents/adapter`；OpenLibr 应用 pipeline 使用 `configDirectory/agent`。
- `invocationId` 可由调用方显式提供；缺省生成新的随机身份。能力要求仅叠加需求，绑定策略不变；环境映射不改变挂载或网络策略。
- 配置在 Agent/Harness 构造时校验；context 的来源、结构与阶段规则在 load/run 前校验。执行失败、取消或不受支持时，保留对应状态、错误与已有成果。

#### 2.5.3 装配与运行如何连接

Agent 构造时通过 entry 解析 cfg.harness.name 并构造对应子类；公共初始化持有 cfg、提供 ProcessRunner 并完成动态选项校验，不发送模型请求。子类使用基类提供的受保护执行设施。运行时装载调用方 context，校验后追加消息，进入公共 run。

Agent 的执行逻辑通过 Harness 协调，产品协议由具体实现和序列化器处理。Harness 的 load/eject 只在空闲时操作装载引用；未装载时 run 报错。run 结束不自动 eject context，装载保持到同一 Agent 的后续轮次续用；只有下一次 load 替换或 Agent 释放时结束；更换 harness 需重新构造 Agent。

公共 run 打开并回收本次 RunEnvironment，模型/工具正文写回传入实例。返回结果与调用方持有的身份作用域关联；保存对话由调用方另行请求。

调用方显式提供 AgentConfigBuilder 和业务指导；来源合并由 Builder 或 pipeline 完成并形成当前生效值，资源默认值由执行包提供，调用方可显式覆盖。沙箱不可用时直接失败，不回退到 host 模式。工具选择和扩展由选中实现检查支持。

#### 2.5.4 下游接入约束

OpenLibr 的 Config 转换、业务保护根、素材和客户端资源声明、WorkflowChannel、任务绑定与提交推进由下游负责；应用将明确设置、已授权来源、入口数据、身份与环境交给 Agent。目标流程是：pipeline 在构造 Agent 后先以 `agent.useModel(initial)` 设置初始模型，此时 `AgentConfig` 的 catalog 尚未建立；后续需要切换时，先经 `listModels()` 建立并刷新已验证的模型选项集，再切换到集合内值相等的成员。模型集合由 `AgentConfig` 持有，`Agent.listModels()` 只触发发现并写回结果；`Agent.useModel` 只加空闲锁并委托 `AgentConfig.useModel`，由 `AgentConfig` 对集合成员做值校验，集合外抛出 `ValueError`，运行中拒绝；`ModelConfig` 仅作为发现结果与状态值对象，用户入口不解析字符串，后续切换也不构造任意 `ModelConfig`。静态 HarnessConfig 不包含模型。业务状态由下游独立调度；复用已绑定的 Agent 配置时，各状态保持独立，会话不默认跨状态续用。下游接入映射见 WORKFLOW 2.4；上游负责显式输入、统一执行路径和通用结果，业务状态由下游解释。

### 2.6 接口契约与输入模式

普通调用使用 Agent(builder).run(context, message)，配置、上下文与本次协作控制分别提供。

| 位置 | 输入 | 语义 |
| --- | --- | --- |
| Agent 构造 | AgentConfigBuilder | 构建时静态校验，所选 Harness 选项由子类动态校验 |
| 模型选择 | model()、availableModels()、useModel(model or None)、listModels() | `AgentConfig` 持有当前模型与 catalog：model() 读取当前模型，availableModels() 读取 catalog；listModels() 每次调度 Harness 发现、验证并把结果写回 `AgentConfig`，不支持时明确报错，运行中拒绝；useModel 在 catalog 尚未建立时接受传入模型作为初始模型，catalog 建立后只切换到与集合成员值相等的模型，集合外抛出 `ValueError`；传 `None` 清空；不解析字符串、不接收 reasoning 参数，后续切换也不接受随手构造的 `ModelConfig`；仅在空闲时切换，运行中拒绝；目录与成员校验归 `AgentConfig`，模型发现归 Harness；新增模型须先刷新 catalog |
| 上下文入口 | newContext、loadContext、saveContext、listContexts | 调用方持有实例，显式保存；存储位置为 cfg.paths.adapter/contexts |
| run | context、message | 装载上下文，追加本次用户消息并执行 |
| run 的协作控制 | invocationId、requiredCapabilities、environment、cancellation、onEvent | 身份缺省自动生成，显式身份原样关联结果；能力要求仅叠加需求，绑定策略不变。environment 不改变挂载／网络策略；取消与事件遵循公共契约 |

消息与来源通过显式的 Entry／资源引用进入上下文。validate 检查必需内容、工具配对、规则冲突与产品阶段支持；资源解析遵守第 4.2 节的文件与修订约束。

任务成果由下游控制面通过自己的 CLI／通道验证和推进。exec 默认资源目录为 `~/.cache/agent`；Python 解释器、包资源和业务客户端路径由下游显式声明，不由 exec 按源码位置推断。

根入口导出公共契约时不触发下游加载，也不导入全部产品或可选依赖；内置产品的发现／注册归普通装配入口，具体实现按选择装配。下游只依赖根入口的公共接口；包内按第 2.2 节的直接依赖规则导入，避免经根入口循环导入整个包。

## 3. 类模型与职责

Agent 持有 AgentConfig 和当前 Harness，调用方通过 AgentContext 组织对话。Harness 组合面向产品的序列化器，并在每次运行时创建 exec 运行作用域。三个分区的所有权、接口及依赖如下。

```mermaid
classDiagram
    direction TB
    namespace Orchestration {
        class Agent {
            +Agent(builder)
            +cfg : AgentConfig
            +model() ModelConfig
            +useModel(model)
            +run(context, message, controls) AgentResult
            +newContext() AgentContext
            +loadContext(id) AgentContext
            +saveContext(context)
            +listContexts()
            +listModels()
            +tokenUsage(context, unit)
        }
        class AgentResult {
            +status : String
            +text : String
            +error : Optional~String~
            +artifacts : Mapping
            +complete : bool
        }
    }
    namespace Utils {
        class AgentConfig {
            +paths : PathConfig
            +environment : Mapping
            +exec : EnvironmentPolicy
            +harness : HarnessConfig
            +revision
            +model() ModelConfig
            +availableModels() Optional~tuple~
            +useModel(model)
            +toBuilder() AgentConfigBuilder
            +validateStatic()
            +explain(key)
            +save()
        }
        class ModelConfig {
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
        class GatewayConfig {
            +base_url : String
            +api_key_env : Optional~String~
        }
        class HarnessConfig {
            +name
            +executable : Optional~String~
            +gateway : Optional~GatewayConfig~
            +config_file : Optional~Path~
            +environment : Mapping
            +options : dict
        }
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
            +name(value)
            +executable(value)
            +gateway(value)
            +config_file(value)
            +environment : EnvironmentConfigBuilder
            +native(name, value)
            +default(name, value)
            +assembleWith(assembler)
            +__call__(value)
        }
        class AgentContext {
            +id
            +base : Path
            +revision
            +productSessionID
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
    namespace HarnessLayer {
        class Harness {
            <<abstract>>
            #cfg : AgentConfig
            #context : Optional~AgentContext~
            #runner : ProcessRunner
            +name
            +configSchema()
            +validateConfig(options)
            +assembleConfig(configBuilder)
            +features
            +contextStages
            +Harness(config)
            +load(context)
            +eject()
            +run(controls) void
            +listModels()
            +tokenUsage(context, unit)
            +supports(feature) bool
            +cancel() void
            +invocationId : String
            +status : String
            +succeeded : bool
            +text : String
            +error : Optional~String~
            +stderr : String
            +returncode : Optional~int~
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
            +open(invocationId) RunEnvironment
        }
        class EnvironmentRequirements
        class RunEnvironment {
            +owner : ExecutionEnvironment
            +cfg : AgentConfig
            +requirements : EnvironmentRequirements
            +invocationId : String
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
    Agent ..> AgentConfig : listModels() 将模型发现结果写回
    AgentConfig ..> ModelConfig : 保存当前值与 catalog／useModel() 成员校验
    HarnessConfig *-- GatewayConfig : gateway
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
    ExecutionEnvironment ..> RunEnvironment
    Harness --> ProcessRunner : runner
    ProcessRunner ..> RunEnvironment
    ProcessRunner ..> ProcessExecution
```

Utils 对应 openlibr.agent.utils，定义配置、上下文与通用类型；Orchestration、HarnessLayer、Execution 分别对应 agent、harness、exec 三个执行职责。controls 指第 2.6 节列出的显式控制参数。实线单向关联表示字段持有引用，虚线依赖表示作为参数使用，或表示创建／返回结果，组合与聚合表示所有权。Agent 组合配置与所选 Harness，调用方持有 AgentContext；Harness 在装载期间持有 context 引用。Harness、ExecutionEnvironment 和 RunEnvironment 均关联同一 AgentConfig。ProcessRunner 由 Harness 基类持有并提供给子类；RunEnvironment 的作用域由公共 run 管理。

### 3.1 调用与完成接口

| 类型／入口 | 接口 | 契约 |
| --- | --- | --- |
| AgentContext | 正文、资源、规则、base、revision、productSessionID | 调用方持有的实例；文件与工具结构在运行前校验 |
| Agent | 构造参数见 2.6；`model()`、`availableModels()`、`useModel(model or None)`、`listModels()`；`run(context, message, *, invocationId, requiredCapabilities, environment, cancellation, onEvent) -> AgentResult` | 持有 cfg 和当前 Harness；当前模型与 catalog 由 `AgentConfig` 保存，`listModels()` 调度 Harness 发现模型并把结果写回 `AgentConfig`，`useModel()` 只加空闲锁并委托 `AgentConfig`；模型仅在空闲时切换，catalog 未建立时可设置初始模型，建立后须为集合内值相等的成员；串行调用，每次调用回收运行资源 |
| AgentResult | status、text、error、artifacts | 值快照；complete 为 status == succeeded；诊断信息由事件或日志给出，会话定位由 context 承载 |
| 普通构造入口 | `Agent(builder)`；应用 createExecutor／createWorkflowExecutor 返回 Agent | 应用负责 Config 转换和资源声明 |

`JsonValue` 定义于 utils，不依赖下游经验领域。构造与组合规则见第 2.6 节。业务成果由下游控制面验证和推进。

这些入口是 Python 包内的本地调用。事件回调与取消信号是本地 Python 对象；远程执行需要另行设计序列化、取消与服务生命周期，不在当前范围。

### 3.2 Harness 通信契约

| 操作／属性 | 契约 |
| --- | --- |
| `load(context)`／`eject()` | 空闲时装载/释放调用方实例的引用；装载后可运行，运行中拒绝变更 |
| `run(...) -> None` | 执行已装载上下文，序列化器生成产品请求，公共 run 模板方法管理运行资源 |
| 控制参数 | invocationId、environment、cancellation、requiredFeatures、onEvent；会话定位取自 context.productSessionID |
| `supports(feature) -> bool` | 支持 alwaysOn、sessionResume、nativeTools、cancellation、streaming、scopedEnvironment、loopback；未知 feature 名称报错；会话恢复受 persist_sessions 限制。`streaming` 表示事件观察能力；NativeHarness 的模型请求为非流式。 |
| 只读执行值 | invocationId、status、succeeded、text、error、stderr、returncode、artifacts；只读值中不含运行句柄 |
| 状态 | 每次 run 记录 created → running → succeeded／failed／cancelled／unsupported；Harness 空闲时可再次运行 |
| `_executeNative` | 子类实现的抽象步骤，使用基类持有的 cfg、context、runner，更新受保护状态并返回 None；公共 `run`／`load`／`eject`／`_executeWithScope`／`tokenUsage` 为模板方法，具体 Harness 不重写。子类还可按需提供 `configSchema`、`validateConfig`、`requirements`、序列化器、发现模型候选的 `listModels` 与 `supports`；`listModels` 的结果由 `Agent` 写回 `AgentConfig` |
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

AgentContext 承载托管的正文、资源与规则。具体 Harness 按原生机制组织每轮输入，实际输入可经过上下文选择、扩展变换和模型请求格式转换，依据见 [产品调研](research/harness-products-and-modeling-evidence.md)。系统提示词的交付方式与支持的编辑阶段由具体实现声明。

### 4.2 上下文类型与约束

| 类型 | 字段／职责 |
| --- | --- |
| AgentContext | id、base、revision、productSessionID；setAlwaysOn/setAlwaysOnText、injectEachTurn/injectEachTurnText、insertFile、消息追加、按 id 编辑、规则与 validate 的对外接口 |
| BodyManager | 内部有序正文和轮次管理；Entry 有稳定 id、turnId、section、role、content、toolCalls、toolCallId |
| ResourceManager | 内部资源登记、引用、materialize/refresh/close；管理资源句柄与缓存 |
| Entry／ToolCall | content 为文本或 ResourceRef；role 受支持集合为 system／user／assistant／tool，section 受支持集合为 alwaysOn／eachTurn／body；assistant 内含工具调用，单独 tool Entry 以 toolCallId 配对；常驻段使用 section=alwaysOn |
| ResourceRef | id、kind、mediaType、digest、origin、size；文本要求 UTF-8，二进制按媒体类型处理 |
| ContextSerializer | Harness 组合，读取 context；支持原生格式与显式回退，记录事件；元数据定位回退不替代必需正文 |

来源支持完整正文、明确摘录或仅引用。reference 只登记引用位置，后续读取正文需要实际可用的工具。required=false 仅在文件不存在时允许 unresolved／skip；symlink、非普通文件、非 UTF-8、修订不符、摘录越界等均拒绝。来源声明描述读取意图，不自行创造权限。

validate() 对文件资源重新读盘核对 sha256 与 size，因此加载后外部改动文件会使校验失败；refresh(id) 重新读取并建立新的 digest。序列化器只接受受支持的 Entry role／section 与 content 类型，结构不支持时直接报错；不支持的媒体按显式回退文本处理。

context.base 为 Path，相对资源按它解析。文件按引用登记，正文在序列化或计数时物化；digest 由实际字节计算。setAlwaysOn 与 injectEachTurn 接受 `str`、`Path` 或路径序列，参数全部按文件来源解析（相对路径按 context.base 解析），可直接传入 `str` 或 `Path`；字面文本用 setAlwaysOnText 与 injectEachTurnText。setAlwaysOn 替换/追加常驻段，injectEachTurn 每轮前注入，四者均返回 AgentContext 并可链式调用，属于 beforeRequest 阶段。轮次视图 turns() 支持切片与 last/first/exceptLast/range，轮次规则通过链式视图表达：`turns().last(6).keep()` 保留当前最后六轮，`turns().last(6).dropUserMessages()` 删除所选轮次的用户消息，二者立即编辑正文；`onEachTurn().turns().last(6).keep()` 注册每轮重新应用的保留规则，retain／drop 规则在 afterTurn 阶段执行。具体规则在 load/run 时核对 contextStages。

`agent.tokenUsage(context, unit="tokens") -> int | None` 委托序列化器；可靠计数返回整数，不支持的模型/媒体返回 None。范围为托管输入；产品隐式附加内容不计入该范围。显式 saveContext 写 cfg.paths.adapter/contexts，cfg.save 写 config.json；run 不自动保存。目录权限 0700、文件权限 0600，写入采用同目录临时替换与 revision 冲突检查；仓库不保存句柄。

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
    D->>A: run(context, message, 本次控制值)
    A->>A: 规范化本次输入；采用显式身份或生成新身份
    A->>R: load(context)，校验正文与阶段规则
    A->>A: 追加本次用户消息
    A->>R: run(id, 本次控制值)
    R->>R: 参数、能力、取消与策略检查
    opt context 含 productSessionID
        R->>R: 核对原生恢复能力与持久化策略
    end
    alt 不可运行
        R->>R: 记录不支持或失败，不开始模型会话
    else 可运行
        R->>X: open(invocationId)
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
| PathBinding（utils 值契约） | source、target、writable；target 可用 HOME／WORKSPACE／RUN 占位，禁止父目录跳转；由 cfg.exec.bindings 持有 |
| ExecutionEnvironment | 构造接收 AgentConfig 与 requirements，保留 cfg 引用，读取 cfg.exec 检查资源和后端；`open(invocationId)` |
| RunEnvironment | cfg、root、home、tmp、contextDirectory、workDirectory；`environment`、`statePath`、`contextPath`、`launch`、`finish(artifacts, *, success)` |
| ProcessRunner | `run(command, *, cwd, environment, input, timeout=None, cancellation, onLine, runEnvironment, encodingErrors="strict")`；进程组终止、取消及输出收集；非法 encodingErrors 在启动前拒绝，`replace` 保留非法 UTF-8 输出 |
| ProcessExecution | 进程本地 status、returncode、stdout、stderr、error；timed_out 只用于有界命令，不成为 Agent 状态 |

`encodingErrors` 只作用 stdout／stderr 文本解码：Native HTTP worker 使用 `strict`，`run_command` 输出使用 `replace` 以保留非法 UTF-8 输出；stdin input 与 argv 按 UTF-8 严格编码，非法输入在启动前拒绝。

AgentConfig 为 cfg.exec.temp_root 与 cfg.exec.artifact_directory 提供上游默认值 `~/.cache/agent/tmp` 和 `~/.cache/agent/artifacts`。EnvironmentPolicy 是该固定字段分组的值表示，配置来源、静态校验和持久化由 AgentConfig 负责；EnvironmentPolicy 自身默认 `mode="sandbox"`，独立 `AgentConfigBuilder` 以 `mode="host", inherit_home=True` 起步，应用 pipeline 与显式 `AgentConfig(...)` 构造仍默认 sandbox。构建时由 `ExecConfigBuilder` 的同名字段方法写入，如 `exec.mode(value)`、`exec.network(value)`；`exec.policy()` 读取，`exec.policy(value)` 整体替换。EnvironmentRequirements 描述本次运行所需的实际设施。执行设置在本次 run 期间固定，字段行为如下：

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

exec 使用显式声明的配置与运行资源。应用默认路径、源码位置、解释器、客户端与依赖由装配方或具体运行实现提供；OpenLibr 在自身 pipeline 中通过 `clientReadOnlyPaths` 声明解释器、库以及 `agent`／`openlibr` 包资源。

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

此图表达 Agent 对象与单次调用的生命周期。Harness 随 Agent 存续，load 装载调用方 context，run 每次打开并回收 RunEnvironment。重叠 run 以及运行中的 load／eject 在请求前拒绝；更换 harness 或静态配置需在空闲后重新构造 Agent。当前模型与 catalog 由 `AgentConfig` 持有；空闲时经 `Agent.useModel()` 委托 `AgentConfig.useModel()` 设置：catalog 未建立时可设置初始模型，建立后只能切换到集合内值相等的成员，运行中拒绝；catalog 由 `Agent.listModels()` 调度 Harness 发现后写回。输入错误、执行错误与取消均释放本次调用的资源，调用方持久文件与对话实例独立存续。

## 6. 两个实现与会话边界

### 6.1 OpenCode：原生接入

OpenCodeHarness 由 entry 在 cfg.harness.name 为 `opencode` 时构造，读取 cfg.harness 的固定字段 executable／config_file／gateway 与 residual options；`listModels()` 从原生配置发现并验证模型，结果由 `Agent` 写回 `AgentConfig` 保存为 catalog；`Agent.useModel(...)` 只加空闲锁并委托 `AgentConfig.useModel()`，在 catalog 尚未建立时接受传入模型作为初始模型，catalog 建立后只切换到与集合成员值相等的模型，集合外抛出 `ValueError`，运行中拒绝；每次执行读取 cfg.model() 的当前模型，reasoning 映射为 `--variant`。工作目录来自 cfg.paths.workspace，进程环境按 root AgentConfig.environment → cfg.harness.environment → 本次 run environment 合并。已核验 **OpenCode 1.19.4 CLI**；其他版本及 HTTP／SDK 接入另行验证。未提供固定 config_file、options.database 与 options.alwaysOnFile 时，OpenCode 使用原生 config/model/auth/session；host + inherit_home 是零配置本地路径，直接复用宿主 HOME／XDG 下的原生资源；sandbox 仍要求显式资源（至少显式模型或原生配置文件，以及需要持久会话时的数据库与授权绑定）。原生 provider、认证、插件、MCP 和配置合并由 OpenCode 处理。固定 executable／config_file 优先于 options 中同名键；旧 options 键只作兼容回退。

`Harness.assembleConfig(configBuilder)` 在基类只声明抽象接口，子类必须实现，供调用方经 `harness.assembleWith(...)` 显式装配；构造 Agent 不会自动调用。无本机安装配置的实现（如 Native）显式提供 no-op，OpenCode 按本节规则装配：只补缺失的固定 `config_file` 与 `options.database`，不读取 auth/session，也不改动 exec。发现规则：`OPENCODE_CONFIG`／`OPENCODE_DB` 环境变量优先；否则在 XDG config 目录取唯一的 `opencode.json`／`opencode.jsonc`（两者同时存在视为歧义并跳过），并在 XDG data 目录取存在的 `opencode.db`；`OPENCODE_DB=:memory:` 不填入 database。显式设置优先，装配只填空缺；配置歧义交给 OpenCode 原生处理。

| 设置 | 原生含义 |
| --- | --- |
| 固定 executable | executable 指定 OpenCode 程序路径；固定字段优先，旧 options.executable 只作兼容回退 |
| 固定 config_file；options.database | 原生配置文件与原生 SQLite 会话路径；运行 cwd 来自 cfg.paths.workspace；固定 config_file 优先，旧 options.configFile 只作兼容回退 |
| options.promptMode、agent、alwaysOnFile | OpenCode 专属提示词交付设置；agent 指定原生 Agent 的配置名称，默认 build，OpenLibr 可显式选择其他名称 |
| options.permissions；root environment 与 cfg.harness.environment | 原生工具权限与显式进程环境；exec 资源边界仍由 cfg.exec 定义 |
| 固定 gateway | 受控 provider overlay；要求当前模型为 provider/model，映射到 OPENCODE_CONFIG_CONTENT 的 provider.<provider>.options.baseURL／apiKey，保留已有 provider 和其他选项；不改写原生 config file，不读取 auth/session |

gateway.api_key_env 指向合并环境中的变量；运行前读取该值作为原生 provider 的 apiKey，并在子进程环境中移除该变量。gateway 只影响本次 OPENCODE_CONFIG_CONTENT overlay；未设置时 provider、baseURL、认证和配置合并完全交给 OpenCode 原生处理。

append 将常驻文本写入本次 AGENTS.md 并追加 instructions，保留原生基础提示词；replace 只覆盖所选原生 agent 的 system 配置字段，保留其他原生配置、instructions、skills 和会话历史。用户消息经 stdin 单独交付。用户原生配置文件保持原样。

命令为 `opencode run --format json --dir <workspace>`；replace 增加 `--agent`，模型及恢复增加 `--model`／`--session`。版本探测使用有界超时，模型会话不传总 timeout。非零退出、error 事件、非法 JSON 或无事件按失败处理；事件解码由具体实现负责。

V1 permissions 为 allow／deny／ask 字符串或原生对象；1.19.4 CLI 不接受 V2 action/resource/effect 数组。非交互 ask 会被拒绝。配置校验检查结构；运行检查核验版本、权限与环境。模型服务自身请求超时由原生配置处理，本接入不自动重试。

entry 接受显式设置、路径、资源和环境；OpenLibr 在 `openlibr.pipeline` 中完成 Config、路径与环境的转换。历史实测、应用调用示例和来源见 [WORKFLOW 6.1](WORKFLOW.md#61-opencode-接入与既有验证)。

OpenCode 声明 beforeRequest 阶段；需要修改原生历史的 afterTurn 规则返回不支持。一次 OpenCode 运行成功结束（或保留到部分文本）后，最终 assistant 文本写回 `AgentContext` 的 assistant Entry；原生工具调用/结果仍由原生产品内部历史管理，不伪造为托管 tool Entry。原生数据库属于产品内部状态，托管对话在 AgentContext 中，恢复前须检查两者兼容性。

### 6.2 Native harness：最小 OpenAI-compatible 实现

NativeHarness 是 entry 下的子类，默认 harness 为 opencode。它复用公共 Harness.run 和 exec，自行处理非流式 chat completions、工具往返、AgentContext 正文写回和事件映射；配置抽象与登记见 2.1。

NativeHarness 由 entry 在 cfg.harness.name 为 `native` 时构造，读取 cfg.harness 的固定字段 executable／config_file／gateway 与 residual options。executable 选择 Python transport 解释器：未设置时使用当前进程的 `sys.executable`，并以当前进程 `sysconfig` 提供标准库与动态库路径；固定自定义解释器时，构造期以 10 秒超时启动该解释器探测其 `sysconfig`（stdlib、platstdlib、LIBDIR、LDLIBRARY 等），解释器、标准库／动态库与 `transport.py` 均按目标解释器清单进入 EnvironmentRequirements，探测超时、无法启动、非零退出或输出无效时以 RuntimeError 明确失败。config_file 读取只读 Native options JSON，合并优先级为 config_file < options < gateway；gateway 是固定字段。模型选项集由 `listModels()` 从 provider／配置发现并验证，结果由 `Agent` 写回 `AgentConfig` 保存为 catalog，运行中拒绝；`Agent.useModel(...)` 只加空闲锁并委托 `AgentConfig.useModel()`，在 catalog 尚未建立时接受传入模型作为初始模型，catalog 建立后只切换到与集合成员值相等的模型，集合外抛出 `ValueError`，运行中拒绝；新增模型须先刷新 catalog；当前模型来自 cfg.model()，每次请求读取，未设置模型时运行前失败；reasoning 映射为请求的 `reasoning_effort` 字段，是否支持由 provider 响应决定。options 的 residual 项为 requestTimeout、allowedTools，旧 options.baseUrl／apiKeyEnv 只作兼容 fallback，gateway 优先：

| 设置 | 契约 |
| --- | --- |
| executable | 固定字段，选择运行 transport 的 Python 解释器。未设置时使用当前进程的 `sys.executable` 及其 `sysconfig`；固定自定义解释器时在构造期以 10 秒超时探测目标解释器的 `sysconfig`，标准库与动态库资源取自目标解释器，探测失败以 RuntimeError 明确失败。取值须存在且可执行；解释器与探测所得资源连同 `transport.py` 作为只读资源进入 EnvironmentRequirements |
| config_file | 固定字段，只读 Native options JSON 文件；须为存在的普通 UTF-8 文件并含 JSON 对象。内容作为 residual options 的底层，合并优先级 config_file < options < gateway；文件本身作为只读资源进入 EnvironmentRequirements |
| gateway | gateway.base_url 必须是绝对 HTTP／HTTPS URL，不能含用户信息、查询、片段或控制字符；请求地址追加 `/chat/completions`。gateway 未设置时才兼容读取 options.baseUrl，最终 base_url 仍必需 |
| gateway.api_key_env | 可选的环境变量名；只在 gateway 缺失时兼容回退到 options.apiKeyEnv。执行时只从本次 `RunEnvironment` 已合并的 environment（root AgentConfig.environment → cfg.harness.environment → 本次 run environment，加 cfg.exec.inherit_environment 白名单）读取 bearer token，缺失时在 HTTP 请求前失败。该变量在 worker 和 `run_command` 环境中移除，只作为 HTTP bearer token；凭据解析只使用上述 environment，OpenCode 配置与宿主外部 auth 文件不参与 |
| requestTimeout | options 中的单次 HTTP 请求超时时间，默认 60 秒；`run_command` 使用 `timeout=None` |
| allowedTools | options 中的工具授权，默认空；只允许已知工具名，当前仅 `run_command`；重复或未知名称拒绝 |
| cfg.paths.workspace、environment | 本次工作目录；root environment 提供 common 值，cfg.harness.environment 提供 harness 作用域覆盖，本次 run environment 提供允许的增量 |

模型请求只支持非流式 OpenAI-compatible chat completions。每次请求由序列化器读取 AgentContext 中的常驻段和有序 user/assistant/tool 正文，执行受支持的轮次规则。模型响应缺少完整 choice、合法 finish reason 或工具调用结构时直接失败，不自动重试。无 tool_calls 的最终响应必须有非空白 content；空／None／仅空白按协议缺少最终文本直接 failed，最终文本必须来自本次非空白 content。带 tool_calls 的中间轮 content=None 仍合法，工具结果继续进入正文。

HTTP 传输模块为 `openlibr/agent/harness/native/transport.py`，只使用标准库，由 `ProcessRunner` 作为 `python -I` 子进程在 exec 作用域内启动；请求数据经 stdin 传入，stdout 只返回一个 JSON 结果，HTTP 错误不回显响应体或认证头。模型请求和 `run_command` 始终通过声明的 exec 路径执行：sandbox 由隔离后端实施隔离，host 用于显式选择的可信本地开发，不提供隔离。

NativeHarness 作为具体运行实现，通过 EnvironmentRequirements 显式声明自身资源：工作目录、Python 解释器、标准库／动态库路径、`transport.py` 与所需库文件、只读的 config_file（若提供），以及公共 environment。解释器未设置时使用当前进程 `sys.executable`，资源清单来自当前进程 `sysconfig`；固定 executable 时资源清单来自构造期探测的目标解释器 `sysconfig`，不由当前进程推断。exec 只消费该声明，按声明投影这些路径与库资源，不按源码位置推断或自动投影解释器和包资源。

Harness 从调用方持有的 AgentContext 读取托管历史。恢复时检查 productSessionID、模型与策略兼容性；同一 context/原生会话的并发运行在模型请求前拒绝。persist_sessions 约束产品原生会话的持久化与恢复，对话保存由调用方显式 saveContext 完成。模型和工具的私有 JSON 由子类解释。

最小 API 示例（gateway.api_key_env 指向 cfg.harness.environment 中的显式变量）：

```python
import os
from pathlib import Path
from openlibr.agent import Agent, AgentConfigBuilder, GatewayConfig

builder = (
    AgentConfigBuilder()
    .paths.workspace(Path("/project"))
    .harness.name("native")
    .exec.mode("sandbox")
    .exec.backend_executable("bwrap")
    .harness.gateway(
        GatewayConfig("http://127.0.0.1:8000/v1", "NATIVE_API_KEY")
    )
    .harness.environment.set("NATIVE_API_KEY", os.environ["NATIVE_API_KEY"])
    .harness.native("allowedTools", ["run_command"])
)
agent = Agent(builder)
agent.useModel(agent.listModels()[0])
result = agent.run(agent.newContext(), "检查项目并报告结果")
```

OpenCode 用同一组固定字段设置程序与原生配置，产品残留项经 `native` 写入：

```python
builder = (
    AgentConfigBuilder()
    .paths.workspace(Path("/project"))
    .harness.name("opencode")
    .harness.executable("/usr/local/bin/opencode")
    .harness.config_file(Path("/etc/opencode/opencode.json"))
    .harness.gateway(GatewayConfig("https://gateway.example/v1", "GATEWAY_KEY"))
    .harness.environment.set("GATEWAY_KEY", os.environ["GATEWAY_KEY"])
    .harness.native("promptMode", "append")
)
agent = Agent(builder)
agent.useModel(agent.listModels()[0])
```

`harness.name` 指定要构造的实现名，固定字段与 `native` 写入同一单个 harness；嵌套写入都返回 root，可在 `exec` 与 `harness` 之间继续链式设置。更换实现时从现有 builder 派生新 builder 并重新构造 Agent。示例通过 `exec.mode` 指定 sandbox 边界，要求本机 Linux 命名空间与 bwrap；真实端点、模型名和密钥由调用方提供。受信任的本地开发可以显式设置 `cfg.exec.mode("host")`，但 host 不提供隔离。

### 6.3 会话与业务恢复

sessionID 标识某个 harness 的原生会话；持久化关闭或实现不支持恢复时，运行前拒绝恢复请求。

AgentContext 承载托管对话，productSessionID 定位产品内部会话。业务 checkpoint 是下游控制面的业务恢复记录，记录业务进度；会话恢复与业务恢复分别判断。原生历史可能含旧指导或旧材料；重写常驻文件只更新当前文件，已记录的历史保持不变。历史不符合本次材料范围时，调用方选择新会话。压缩或恢复必须保持必需正文；正文无法维持时明确失败，或由调用方发起新调用。

## 7. 边界与扩展点

上游执行包的责任边界如下：

- `openlibr.agent` 子包包含 agent、harness、exec 三个职责分区，包内执行依赖为 agent → harness → exec；导入根包不加载具体产品 entry。
- Agent(builder) 持有所选 Harness；调用方通过 AgentContext 提供消息、指导与材料。
- 业务组合由下游提示词（prompts）提供；上下文来源与正文通过公开接口交付。
- Harness 使用 AgentConfig 和显式运行资源；exec 只处理显式声明的路径与资源。
- exec 未配置时的临时根和产物根为 `~/.cache/agent/tmp` 与 `~/.cache/agent/artifacts`；解释器、包资源和业务客户端由下游显式声明。
- NativeHarness 通过子类配置抽象与 entry 登记，提供非流式 OpenAI-compatible 请求和 run_command，历史由调用方 context 持有。

扩展边界：

- **新 harness**：继承 Harness，实现配置声明、校验与序列化器，实现 `_executeNative`；entry 负责发现，公共 run 管理生命周期。
- **Native 工具**：在 native 工具定义与校验中加入已知名称，并由 `allowedTools` 显式授权；工具调用与模型响应的 JSON 由具体实现内部处理。
- **Native 传输**：HTTP worker 位于 exec 子进程，requestTimeout 只约束单次 HTTP；更换传输遵守 Harness 的公共退出状态、事件与会话边界。
- **上下文持久化**：adapter 目录保存 config.json 与 contexts；独立 `AgentConfigBuilder` 默认 `~/.agents/adapter`，应用 pipeline 使用 `configDirectory/agent`；仅 cfg.save/saveContext 写入，revision 冲突拒绝覆盖，持久化内容仅含数据与资源引用。

待定事项包括仓库格式/保存互斥、文件首次 digest 时点、媒体回退的正文交付、entry 发现方式、模型查询的返回结构、单 harness 默认值、所选 Harness 释放失败及原生会话兼容检查。EnvironmentRequirements 的显式资源声明入口需在构造签名中明确；固定执行配置通过 AgentConfig.exec 提供，字段与执行接口见 5.3。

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
