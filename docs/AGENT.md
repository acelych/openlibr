# Agent 执行 package：Agent、Harness 与 Execution

本文先从参与者、用例和功能边界讨论通用 Agent 执行 package，再检查结构模型。它协调外部下游任务、上下文与系统提示词、模型执行和系统工具；不拥有下游的业务流程。`openlibr.agent` 下的 `agent`、`harness`、`exec` 集中在同一 Python package，内部执行依赖方向为 **agent → harness → exec**；具体 harness 继承公共基类，而非公共基类依赖具体实现。

**范围与状态：本文描述 `openlibr.agent` 子 package 的当前实现。** 三分区、唯一 `HarnessRuntime` 抽象基类及其公共生命周期已经实现；`Agent` 是真实工作对象，不另包一层执行器。包入口为 `openlibr.agent`，不要求独立安装、独立发行或另建配置文件；OpenLibr 通过自身 pipeline 转换 Config 和资源声明后调用该入口。`native` 是已注册的第二个最小 harness，默认 harness 仍是 `opencode`。

**建模目标：提炼已调研产品的共同能力语义及扩展边界，不覆盖产品功能并集。** [调研](research/harness-products-and-modeling-evidence.md) 保存证据与差异，本文据此收敛用例和接口职责。先看第 1.0 节的产品目标与第 1.3 节的核心／扩展分界，再核对既有结构；不要求所有原生实现公开相同内部结构，也不把举例当作组成穷举。

业务编排与下游 Agent 接入见 [WORKFLOW.md](WORKFLOW.md)，其中 CLI 只是运行期间的工具交互方式；上游设计不以该下游的 Config、提示词或命令为前提。拆分前原稿完整保存在 [归档](others/originals/AGENT-before-upstream-package.md)，逐章节去向见第 8 节。

## 1. 问题、需求与已有基础

### 1.0 产品用例：收敛为工作、配置与扩展

建模主体是 package 提供的 Agent／harness 软件能力。角色按交互目标区分，同一人或下游应用可以承担多个角色，不新增账号或权限系统：使用者借助它完成工作；配置维护者使它适用于工作；扩展开发者接入新的执行实现或工作能力。CLI、GUI 与 Python 是交互载体，不是三套功能。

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

采用普通 Mermaid 图元表达 UML 用例语义，避免专用 usecase-beta 解析器的关键字兼容问题：角色框、椭圆用例、系统边界和关系分别表示 Actor、Use Case、Subject 与 Association／Include／Extend，不表示调用流程。

- `«include»` 从基础用例指向必须纳入的共同行为。处理任务需要组织本次模型上下文、开展模型交互；延续会话还需要恢复已有工作基础，并复用处理任务的行为。不要求所有产品使用相同历史存储，也不由图中的位置规定步骤先后。
- `«extend»` 从可选行为指向被扩展的用例。工具执行扩展“与模型开展任务交互”，扩展点是处理模型的行动请求，条件是请求了工具操作且该操作被允许；纯对话不必经过该行为，拒绝或执行失败属于相应异常场景。
- 配置工作方式和接入新能力是独立交互目标。已绑定的工作配置是任务执行的前提；不能画成每次任务都 include 一次配置或开发接入，也不能用箭头将“配置被运行使用”伪装成用例关系。其制品与运行对象关系由结构图表达。

图中的共同行为用于说明用例结构，不据此新增同名公共类或调用入口。指导、材料、工具和环境的细节在用例说明中展开，不将它们逐项变成菜单节点。

| 用例 | 最小目标 | 公共层不强求的产品细节 |
| --- | --- | --- |
| UC-01 委托任务并取得成果 | 提供要求和材料，Agent 在配置的能力与环境中工作，返回真实成果及执行情况 | 不要求固定工作模式、工具名称、界面或原生事件格式；最终文本不自动等于业务成功 |
| UC-02 延续已有工作会话 | 在已保留工作基础上补充要求、继续处理 | 不要求统一历史文件、分支树、记忆系统或压缩算法；调用时检查实现支持及兼容条件 |
| UC-03 配置 Agent 的工作方式 | 选择执行实现／模型，提供指导、材料来源、可用能力和环境约束 | 不统一供应商配置、技能目录、原生 prompt 槽位或审批界面 |
| UC-04 接入新的执行实现或工作能力 | 增加 harness，或通过现有扩展面提供指导／工具／运行资源 | 新增 harness 遵循公共契约；工具等扩展按实现能力接入，不要求所有实现支持任意 Python 工具回调 |

观察、取消、错误处理与回收保留在交互过程和异常路径。用例代表工作目标，不据此新增四套服务或接口层次；候选公共契约由第 1.3 节约束。

### 1.1 已发现的组成线索，不是封闭定义

context 不能写成 always-on 与多轮内容两项相加的定义，也不预设由此得到一个完整的组成图。system prompt、skills-cue、AGENTS.md、多轮内容、exec-env、tools 等是分析线索，不是穷举，也没有确认它们只有一种组织关系。

调研已给出反例和需要区分的层面，详见 [研究第 4—5 节](research/harness-products-and-modeling-evidence.md#4-需要纠正的组成认识)：

| 分析线索 | 已查到的事实 | 尚不能据此确定的事项 |
| --- | --- | --- |
| context 与历史 | pi 区分会话树、活动分支、消息转换和 provider 请求；Hermes 区分持久历史、缓存提示词和 request-only context selection | 不能将来源计划、持久记录、工作状态和本次模型输入当作同一个对象；公共层需要表达哪些，仍需讨论 |
| 常驻指导与技能发现 | OpenCode 在 skill 工具描述中列技能；pi 的系统提示组织受所选工具影响；Hermes 有固定技能与可变索引、缓存及临时附加的不同机制 | 不预设所有 skills-cue 进入同一文本块，也不将持续生效等同于永不变化或固定 system 槽位 |
| tools 与反馈 | pi 区分模型 content、UI details 和不发送给模型的 structuredContent；Hermes 使用不同 handler 协议且部分工具由 loop 截获 | 需要分析定义、发现、执行、权限和结果投影，不从 ProcessRunner 或一个事件回调推出完整工具模型 |
| exec-env 与执行位置 | Claude Code 的 Bash sandbox 不覆盖全部工具；pi 默认工具和扩展沿用宿主权限；Hermes 有多种 terminal backend | 不预设所有工具共用一个执行环境或隔离边界，需逐项说明实际覆盖与本 package 承诺 |
| 指导、记忆与扩展 | 产品还具有项目规则、跨会话记忆、hooks、子 agent、资源发现和嵌入接口等不同机制 | 此处列举仍非完整组成清单；不能把样本功能并集直接变成我们的公共类或首版需求 |

现有 AlwaysOnContext、ContextPlan、sessionID 与运行环境类型分别提供已有基础，但它们不构成已完成的产品模型。结构核对应依据有出处的角色与用例、信息生效与转换以及实际执行路径，未明确的关系保留为问题，不补未经论证的“完整图”。

下游提供任务目标、业务系统提示词、授权的材料来源、业务工具入口、完成要求及资源约束。package 不读取下游全局配置，不发现下游知识库，不理解业务状态、队列、标签或领域权限，也不调用下游 CLI 来实现自身功能。下游通过公开参数或回调接入，依赖不能反向形成。

| 需求 | 已有基础 | 需要保持的边界或当前范围 |
| --- | --- | --- |
| 对话式工作与任务交付 | Agent、AgentInvocation、AgentResult、Runtime 公共 run | 保持直接消息、显式会话和逐次 Runtime；不把一次 run 当作完整多轮产品会话 |
| always-on 与完整 context | ContextProfile、ContextAssembler、ReferenceResolver、ContextPlan、manifest | 保持严格来源解析和直接消息；Native 最小实现不扩展技能系统、项目发现或完整会话上下文 |
| 适配不同 harness | HarnessRuntime、registry、OpenCodeRuntime | 保持唯一抽象基类与普通构造函数；NativeRuntime 作为第二实现验证边界，不预建产品族 |
| 执行系统工具 | ProcessRunner、原生工具事件 | Native 只提供显式授权的 `run_command`；工具执行进入 exec 约束范围，OpenCode 继续使用其原生工具 |
| 沙箱及资源回收 | EnvironmentPolicy、EnvironmentRequirements、ExecutionEnvironment、RunEnvironment | 上游只消费显式策略；应用默认路径、Config 读取和客户端自动投影已移出 |
| 会话恢复 | sessionID、persistSessions、原生数据库 | 保持调用与会话的区别；Native 会话是 descriptor 进程内历史，仅显式 session 续接 |
| 验证任务成果 | SubmissionChannel、SubmissionReceipt、validator、complete | 通用回执可选并使用中性 `AGENT_*` 协议；不承担业务推进 |

### 1.2 保持不变的设计约束

- 三个职责分区足够；不增加第四个业务控制分区、抽象工厂、配套 Adapter 或 ResultAdapter。
- Agent 与 harness 的唯一通信对象是 `HarnessRuntime`。不恢复跨界的 HarnessRequest、HarnessExecution、HarnessCapabilities 或 ToolCall 实体。
- `HarnessRuntime.run` 统一参数及能力检查、状态转换、打开环境、执行原生步骤和回收。子类只实现 `_executeNative`，不能绕过公共流程。
- 每次调用创建全新 Runtime；原生会话可以跨调用恢复，Runtime 对象和运行句柄不能复用。
- 不设 Agent 总运行时长、状态墙钟 deadline、预算门禁或默认自动重试。资源不足明确失败，不静默裁剪必需输入。
- 下游通过自身控制面判断业务完成；模型说“完成”、进程退出或工具事件都不能代替有效成果。

### 1.3 最大公约数与扩展边界

最大公约数取的是**共同能力的语义与责任**，不是四种产品字段的交集，更不是它们全部功能的并集。公共层应能说明下列问题，但不要求 Agent 直接持有所有具体实现的内部对象：

| 共同核心 | 公共契约需要表达 | 留给具体实现的部分 |
| --- | --- | --- |
| 任务与会话 | 当前要求、调用身份、已有会话定位及执行结果 | 历史存储、分支、记忆、压缩与原生会话操作 |
| 上下文交付 | 显式提供指导与材料，区分来源、装配与实际交付；说明需要持续生效的内容 | 原生指导载体、技能发现、历史选择、额外注入和最终模型请求；不统一完整 context 对象 |
| 模型执行 | 选择与绑定可用实现／模型，让模型参与工作 | provider 协议、认证、请求格式、模型专有参数；不让公共基类依赖某家模型服务 |
| 工具行动 | 明确可用能力及工具行动的实际结果，能力不能扩大授权 | 原生工具集、MCP、插件、参数／结果协议、调度方式与工具实现；不强制所有原生工具经同一内部路由 |
| 运行环境 | 显式声明所需资源与实际执行约束，落实所声明的覆盖范围 | 具体后端和工具执行位置；不能声称未被约束的路径也受统一沙箱保护 |

这些是本次调研后用于收敛设计的核心责任，不是完整组成等式，也不表示每项都必须新增公共类型或 run 参数。例如工具行动属于 harness 的共同能力，但 Agent 不必为此跨边界操作某个原生 ToolCall；会话延续属于共同目标，但具体实例仍可因策略或能力而拒绝恢复。

扩展优先复用已经存在的边界：

| 扩展位置 | 既有承载点与最小调整 | 不引入的额外要求 |
| --- | --- | --- |
| 新 harness | HarnessRuntime 子类、普通构造 callable 与 registry | 不重建抽象工厂或配套产品族 |
| 指导与材料的装配 | ContextAssembler／ReferenceResolver；业务组合经显式 `composeStartup` 回调接入 | 不为所有产品统一技能系统、记忆系统或完整历史格式 |
| 模型与工具的接入 | 具体 harness 的构造与原生扩展机制；NativeRuntime 内部提供最小模型循环与工具执行 | 不要求外部产品接受统一 provider 客户端或任意本地执行函数 |
| 执行资源与隔离 | EnvironmentPolicy／Requirements／RunEnvironment 的声明与执行 | 不重新包装一套环境框架，也不将原生工具审批当作系统隔离 |
| 运行期间协作 | 现有事件回调、可选 validator／SubmissionChannel；下游业务入口显式提供 | 不让上游解释业务任务状态机，不建立通用工作流／插件平台 |

记忆、子 agent、hooks、会话分支、调度、消息网关等可以帮助判断扩展位置，但不因为出现在样本产品中就进入公共核心。也不为每项预建空接口：真实接入需要时，先判断能否使用已有边界。

核心责任已经映射到现有类，下游依赖已从上游 package 移除。NativeRuntime 作为第二实现检验扩展边界；没有为产品功能并集预建公共类型或空接口。

## 2. package 依赖与职责 UML

### 2.1 依赖图

这里只画 package 内部的依赖，不混入外部模型服务或消息数据流。实线标运行协作，虚线标构造装配依赖；具体实现对基类的继承关系由第 3 节类图表达。普通绑定函数只是构造设施，不是第四个运行子系统。

```mermaid
flowchart TB
    subgraph P[同一个执行 package]
        A[agent：调用、上下文、提交与结果]
        B[普通绑定函数：只绑定设置与构造 callable]
        subgraph H[harness]
            R[公共 HarnessRuntime 基类]
            G[通用注册记录与选项校验]
            E[产品注册入口]
            O[OpenCode 具体实现]
            M[NativeRuntime]
        end
        X[exec：运行环境、隔离、进程与回收]
        A -->|唯一通信类型| R
        A -.->|构造阶段的装配协作| B
        B -.->|选择已注册入口| G
        B -.->|绑定资源与策略| X
        E -.->|注册具体实现| G
        E -.->|导入| O
        E -.->|导入| M
        G -->|构造结果的公共类型| R
        O -->|依赖基类；类图另画继承| R
        M -->|依赖基类；类图另画继承| R
        R -->|公共作用域管理| X
        O -->|原生执行设施| X
        M -->|系统操作执行设施| X
    end
```

公共基类和通用 registry 不导入 OpenCode 或 NativeRuntime。具体实现依赖并继承基类；只有具体实现使用其模型服务或原生产品。普通装配／产品注册入口可以显式知道需要注册的实现，将构造 callable 交给 registry；这不等于 registry 的公共定义依赖具体产品。现有 `openlibr/agent/harness/entry/__init__.py` 的内置产品注册属于装配，不并入通用 registry 职责。

三个职责集中在 `openlibr.agent` 子包，`exec` 不再嵌套在某个 harness 内。Agent 编排代码放在该子包根模块中，不再造 `openlibr/agent/agent/`。当前布局如下：

```text
openlibr/agent/
  __init__.py         # Agent 与明确的公共出口
  executor.py         # Agent 执行主体及内部调用／结果记录
  context.py          # 声明、装配与来源解析
  submission.py       # 可选的通用成果接收
  bootstrap.py        # 上游普通绑定函数，不读取应用 Config
  harness/            # runtime、registry、entry/opencode、native
  exec/               # environment、process 及系统执行机制
  prompts/            # 按实际需要提供的通用系统／工具资源，不含业务正文
```

普通装配函数属于 package 的构造入口，不形成第四个子系统。目录集中不等于依赖消除：包的初始化、默认资源、环境变量、提示词组合和隐式挂载也必须满足上游边界。

### 2.2 依赖规则

| 所在位置 | 可以依赖 | 不可以依赖 |
| --- | --- | --- |
| `openlibr.agent` | 运行逻辑使用 HarnessRuntime、自身上下文和提交通道、标准库及显式回调；构造阶段可调用上游普通绑定函数 | 在运行逻辑中直接使用 exec 或具体产品类；下游 Config、业务 prompts、领域类型和业务 CLI |
| `openlibr.agent.harness` 基类 | exec、标准库 | 具体 harness 实现、模型供应商协议、agent、ContextPlan、SubmissionReceipt、下游业务对象 |
| `openlibr.agent.harness` 通用 registry／descriptor 定义 | HarnessRuntime 公共类型、通用选项和构造 callable | 具体实现模块及其服务客户端；产品注册由普通装配入口完成 |
| `openlibr.agent.harness` 具体实现 | HarnessRuntime、exec、自己的配置及原生协议 | agent 类型、下游应用及其配置文件协议 |
| `openlibr.agent.exec` | 标准库及明确的系统设施依赖；自身资源声明 | agent、harness 状态和原生事件、下游 Config、业务命令或源码位置 |
| `openlibr.agent.bootstrap` 普通绑定函数 | registry、选中 entry、exec 与显式设置；返回 Runtime 构造 callable | 反向导入 Agent 执行主体、创建第二个执行器、下游配置发现、业务状态和模型调用 |
| 下游应用 | package 的公开入口与值类型 | package 私有运行句柄；不得要求 package 回读自身全局设施 |

descriptor 的 build 签名只接收显式 settings、projectDirectory、overrides 和可选 EnvironmentPolicy，不接收应用 Config；应用配置到这些值的转换留在下游。

调用方注入 validator 或提示词组合回调不意味着上游可以导入该调用方。接口只要求通用参数和返回值；业务含义由回调闭包及其拥有者解释。

### 2.3 协调责任

**Agent 负责协调任务与执行契约，Harness 负责模型与工具的迭代，exec 负责真实系统操作的边界。** 不能把“Agent 协调模型与工具”误写成 Agent 直接解析每一种模型响应。

| 参与者 | 提供或决定 | 不承担 |
| --- | --- | --- |
| 外部下游任务 | 目标、业务提示词、材料、可用业务入口、确定性验证与业务完成条件 | 拼装原生命令、解析原生事件 |
| Agent | 持有已绑定的工作方式，接收任务，协调上下文与 Runtime，管理可选提交并关联结果 | 模型供应商协议、系统工具的宿主执行、下游状态推进 |
| ContextAssembler | 来源解析、always-on 与启动消息装配、顺序及 manifest | 业务阶段判定、隐式扫描；不能将装配计划冒称完整的多轮 context |
| HarnessRuntime | 公共运行、功能与策略适配、取消、结束状态和作用域所有权 | 业务成功判定、解释领域答案 |
| 具体 harness | 原生提示词交付、模型响应、工具请求／反馈、会话标识和产品内部历史 | 改变调用方授权、私自扩大挂载或把内部对象传给 Agent |
| exec | 环境投影、系统进程、隔离、输出采集、产物导出与清理 | 工具描述的语义、模型消息和下游数据模型 |

下游业务工具可以继续通过调用方提供的命令或服务访问；上游不内置 OpenLibr 业务动作集合。NativeRuntime 的 `run_command` 与这些下游工具不是同一所有权。

### 2.4 外部视角与单一包入口

**外部看到的是一个可配置、可复用的 Agent 执行器。** 调用方为它选择执行实现、提供指导与执行条件，再提交任务，取得结果或继续已有会话。agent／harness／exec 是内部责任划分，不是调用方必须自行协调的三套 API。

子包名为 **`openlibr.agent`**，日常根入口为 `from openlibr.agent import Agent`。根包导出 `Agent`、`AgentInvocation`、`AgentResult`；上下文类型 `ContextProfile`、`ContextSource`、`ContextAssembler`、`ContextPlan`、`AlwaysOnContext`、`ContextBlock`、`StartupMessage`、`ContextManifest`、`ReferenceResolver`；提交类型 `SubmissionChannel`、`SubmissionReceipt`、`submit`、`JsonValue`；执行环境类型 `EnvironmentPolicy`、`EnvironmentRequirements`、`PathBinding`、`ExecutionEnvironment`、`ProcessRunner`、`ProcessExecution`、`EnvironmentUnavailable`；扩展面 `HarnessRuntime`、`HarnessRegistry`、`HarnessDescriptor`、`HarnessOption`。具体 `OpenCodeRuntime`／`OpenCodeConfig`、`NativeRuntime`／`NativeConfig`／`SessionStore`、`RunEnvironment` 句柄、原生事件和 `openlibr.agent.harness.entry.registry` 实例不进入根导出。导入根包不加载内置产品；普通绑定入口在需要时才加载 `openlibr.agent.harness.entry`。

普通调用不要求理解 Executor／Invocation／Result 类型名。`Agent` 是真实工作对象，不是大写工厂或第二层包装执行器。它持有已绑定的工作方式，直接接受任务文本并返回可读取结果。高级接入与具体实现扩展继续复用已有设施：

| 使用场景 | 根入口的公共名称 | 对外含义 |
| --- | --- | --- |
| 普通任务调用 | Agent | 配置一个 Agent，调用 run(message)，读取结果；不手工创建调用信封或分配 id |
| 声明指导与材料 | ContextProfile、ContextSource、ContextAssembler | 提供显式来源及必要组合逻辑，不要求应用手工管理 Runtime 上下文 |
| 使用显式装配计划 | ContextPlan 及其现有内容类型 | 保留已解析 plan 路径；不把它当作原生会话历史或完整模型请求 |
| 设置执行约束 | EnvironmentPolicy、PathBinding | 调用方声明资源与边界，不管理本次沙箱的打开／关闭 |
| 配置通用成果接收 | SubmissionReceipt | 在确有需要时消费已有有效成果；validator 沿用调用参数，不新增提交配置类 |
| 接入新 harness（扩展面） | HarnessRuntime、HarnessRegistry、HarnessDescriptor、HarnessOption | 实现基类、提供普通构造入口并显式注册，不改变普通任务 API |
| 声明具体实现所需设施（扩展面） | EnvironmentRequirements、ExecutionEnvironment、ProcessRunner | 供具体实现构造和执行使用，不作为 Agent 调用结果返回 |

RunEnvironment 句柄、原生事件解析、产品内部历史与工具执行状态不进入普通调用面。根入口不会以 `import *` 暴露私有运行对象。

当前调用形式如下：

```python
from openlibr.agent import Agent

coder = Agent(
    harness="opencode",
    workspace="./project",
    model="provider/model",
)
result = coder.run("检查项目，修复失败的测试")
print(result.text)
```

`model` 只是示例；OpenCode 沙箱要求显式模型或原生配置文件，否则构造会在启动前失败。应用侧 Config 到这些设置和资源声明的转换由下游完成，见 WORKFLOW 2。

### 2.5 Agent 对象与输入契约

`Agent` 构造时冻结工作设置：关键字参数 `harness`、`workspace`、`model`、`harnessOptions`、`environmentPolicy`、`registry`、`profile`、`assembler`、`buildRuntime`。未提供 `harness` 时使用 `opencode`；`workspace` 未提供时由绑定入口取构造时 cwd；显式 `model` 与 `harnessOptions.model` 冲突时拒绝。`profile` 与 `assembler` 作为构造输入保留，并以只读属性公开；不提供运行中原地修改设置的协议。改变绑定设置需要重新构造 Agent。

`buildRuntime` 是高级入口，用于测试或自定义绑定，必须单独使用，不能与 `harness`、`workspace`、`model`、`harnessOptions`、`environmentPolicy`、`registry` 同时提供。它返回无参 callable，每次调用产生全新的 `HarnessRuntime`。普通入口 `openlibr.agent.bootstrap.bindRuntime(...)` 只返回同样的 Runtime 构造 callable，不构造 Agent，也不打开运行资源。

#### 2.5.1 对象语义和生命周期

| 对象／概念 | 语义 | 不等同于 |
| --- | --- | --- |
| Agent | 已配置的工作主体：绑定所选 harness／模型、工作区、指导与材料装配规则、工具设置及执行约束；可以承担多次任务 | 某个业务 controller、一次 Runtime、默认唯一会话或整个知识库 |
| 一次调用 | 当前任务消息、实际使用的来源与控制值，以及调用身份、执行和提交记录 | Agent 的全部工作配置；调用输入也不强制要求预先装配完整 plan |
| 原生会话 | 由具体 harness 保存和解释的历史工作基础，用标识定位并检查恢复条件 | Runtime 对象或跨 harness 可交换的标准历史 |
| Runtime／RunEnvironment | 本次实际执行对象和运行作用域；每次创建、结束回收 | 随 Agent 对象常驻的进程、可复用沙箱句柄或业务 checkpoint |

`Agent.run(message)` 发起独立调用，不自动续用上次历史；需要延续时显式指定 `session`。`session` 由已绑定的 harness 和会话存储解释，不能跨实现或无条件恢复。同一实例串行调用，重叠调用在建立通道或 Runtime 前拒绝。Agent 不因保存了执行配置就自动拥有全部历史。

```python
first = coder.run("检查登录流程")
second = coder.run("按刚才的结论继续修改", session=first.sessionID)
```

#### 2.5.2 构造与输入默认值

- 普通消息直接作为本次任务，不要求 profile、plan 或磁盘模板；`requireSubmission` 默认 false，未要求成果时不创建通用 SubmissionChannel。
- 构造 `profile` 提供默认稳定来源；直接消息路径的 `run(profile=...)` 本次覆盖，显式 `profile=None` 清空构造默认。存在有效 profile 时必须按它装配；`AgentInvocation.profile=None` 仍会套用构造默认。
- `AgentInvocation` 是高级标准化调用记录，可直接传给 `run`；此时不能同时传入其他 run 控制参数（`onEvent` 观察除外）。其 `profile` 为 None 时套用构造 profile。
- `AgentInvocation` 的第二个字段是 `message`；文档示例一律使用关键字字段，不为旧的 `AgentInvocation(id, plan)` 位置调用保留兼容层。
- `startupSource` 与 `startupData` 只用于显式模板组合；没有 startupSource 时非空 startupData 被拒绝。模板组合需要构造时绑定的 `composeStartup` 回调。
- `invocationId` 可由调用方显式提供；缺省生成新的随机身份。能力要求只增加需求，不放宽绑定策略；环境映射不能修改挂载或网络策略。
- 输入、来源、组合和 Runtime 构造错误在模型启动前报错；执行失败、取消或不支持保留对应状态、错误和已有成果。

#### 2.5.3 装配与运行如何连接

`Agent` 构造时可调用包内普通绑定函数，复用 descriptor 选择、设置冻结和 Runtime callable 绑定；绑定函数不创建第二个 Agent、不回调模型，也不反向导入 Agent 类型。

构造路径可以使用 registry 和 exec；**Agent 的执行逻辑仍以 HarnessRuntime 为唯一运行通信对象**。具体产品判断留在构造和具体实现中，不进入运行方法。原生产品注册不进入基类或通用 registry。

运行时只有一条实际路径：本次消息及可选控制值规范化 → assembler 装配／校验 → 构造全新 Runtime → 按需建立通用提交通道 → 公共 run → 身份与已有成果关联 → 返回结果。构造 Runtime 只绑定设置和本次对象，不打开运行资源；运行作用域由公共 run 打开和回收。低层兼容调用也必须进入这条路径，不能保留两套不同校验和默认行为的执行器。

构造与默认值还需满足：不读取下游 Config；不自动装载业务指导；资源默认值归上游或由调用方显式传入；沙箱不可用时仍按已确认规则失败，不因简洁调用而静默 host。工具选择和扩展由选中实现检查支持，公共构造不能假装所有 harness 都接受任意 Python 工具。

#### 2.5.4 下游接入约束

OpenLibr 的 Config 转换、业务保护根、素材和客户端资源声明、WorkflowChannel、任务绑定与提交推进继续留在下游；应用将明确设置、已授权来源、入口数据、身份与环境交给 Agent。业务状态仍由下游独立调度，复用已绑定的 Agent 配置不合并状态，也不默认跨状态续用会话。下游接入映射见 WORKFLOW 2.4；上游只保证显式输入、统一执行路径和通用结果，不解释业务状态。

### 2.6 接口契约与输入模式

普通调用只需要 `Agent(harness=..., workspace=...).run(message)`；其余参数服务显式接入，不要求日常使用者手工填写调用信封，也不增加新的配置类。

| 位置 | 输入 | 语义 |
| --- | --- | --- |
| Agent 构造 | harness、workspace、model、harnessOptions、environmentPolicy、registry | harness 明确选择产品；workspace 未提供时取构造时 cwd；model 未提供时采用该实现的原生模型选择；harnessOptions 由所选 entry 校验。不接收下游 Config，不使用无约束 kwargs |
| Agent 构造 | profile、assembler | profile 是默认稳定指导／材料来源声明，不含本次 startup；assembler 默认可处理直接消息，只有显式模板组合才需要组合回调 |
| Agent 构造 | buildRuntime | 高级入口，返回无参 Runtime 构造 callable；不能与 harness 绑定设置同时提供 |
| run | message、session | message 为直接消息或 AgentInvocation；session 为显式恢复定位，默认不续会话；模板或显式 plan 模式可以不提供直接消息 |
| run 的显式上下文控制 | profile、contextPlan、startupSource、startupData | 本次 profile 覆盖构造默认，显式 None 清空默认；contextPlan 是候选或显式计划；startupSource 单独声明本次模板，startupData 只供该显式组合使用 |
| run 的协作控制 | invocationId、requiredCapabilities、environment、cancellation、onEvent | 身份缺省自动生成，显式身份原样关联通道和结果；能力要求只增加需求，不放宽绑定策略。environment 不能改挂载／网络策略；取消和事件保持既有契约 |
| run 的成果控制 | requireSubmission、validateSubmission | 普通调用 requireSubmission 默认 false；要求通用成果时启用现有通道与即时 validator。业务自有通道不冒充通用成果 |

`ContextProfile` 的 `alwaysOnSources` 不再接受 `purpose=startup`；本次模板通过独立的 `startupSource` 输入。

装配输入模式按以下规则确定，歧义在启动前拒绝：

1. **直接消息**：message 非空且无 startupSource；profile／plan 可以都为空。assembler 以直接消息和已声明稳定来源生成计划，不要求模板文件。传入未被使用的非空 startupData 拒绝。
2. **显式模板组合**：startupSource 与 startupData 提供，不同时提供直接消息；resolver 严格读取模板并记录来源，assembler 调用构造时明确绑定的 `composeStartup(template, data) -> str` 普通回调。缺少回调、来源无效或结果为空时拒绝。上游不解释业务数据键。
3. **显式计划**：无 profile 时校验并采用 contextPlan，其 startupMessage 是任务消息；若还提供直接消息，必须与计划消息一致，不能覆盖。存在有效 profile 时仍按声明装配，plan 只作候选复核，且必须与装配结果一致；未提供 message／startupSource 时，候选 plan 的 startupMessage 可作为本次消息，但最终计划仍须与 profile 装配一致。
4. **profile 一致性**：先解析构造默认与本次覆盖，得到唯一有效 profile；assemble 的显式参数与内部记录同时出现且不相等时拒绝。全量、摘录、仅引用、必需来源、修订及 manifest 的既有约束继续保留。

内部 AgentInvocation 保留身份与控制值，并区分尚待组合的消息／来源；startupData 要求字符串键的有限 JSON 值映射，拒绝循环、非 JSON 值及 NaN／Infinity。最终可执行消息以 ContextPlan.startupMessage 为准，不把内部记录当作第二份会话历史。run 返回既有 AgentResult 语义，不再包装新 Result。

通用 SubmissionChannel 只在 `requireSubmission=true` 时建立，环境键为 `AGENT_SUBMISSION_URL`、`AGENT_SUBMISSION_TOKEN`、`AGENT_INVOCATION_ID`；下游需要旧入口时在自己的客户端适配。exec 默认资源目录为 `~/.cache/agent`；Python 解释器、包资源和业务客户端路径由下游显式声明，不由 exec 按源码位置推断。

根入口导出公共契约不能触发下游加载，也不因此强制导入所有产品和可选依赖；内置产品的发现／注册归普通装配入口，具体实现按选择装配。下游只依赖根公共面，包内仍按第 2.2 节的直接依赖规则导入，不能为方便而从根入口循环导入整个包。

## 3. 当前类模型与职责

下面是当前实现的类模型。Agent 是真实对象；本次消息进入内部调用记录，来源装配不以业务模板为普遍前提。NativeRuntime 是第二个实现；模型响应、工具请求和工具结果等私有 JSON 对象不提升为公共实体。

```mermaid
classDiagram
    direction TB
    namespace Orchestration {
        class Agent {
            +Agent(harness, workspace, model, harnessOptions, environmentPolicy, registry, profile, assembler, buildRuntime)
            -assembler : ContextAssembler
            -profile : Optional~ContextProfile~
            -buildRuntime : Callable
            +profile : Optional~ContextProfile~
            +assembler : ContextAssembler
            +run(message, session, controls) AgentResult
        }
        class AgentInvocation {
            <<internal>>
            +id : String
            +message : Optional~String~
            +contextPlan : Optional~ContextPlan~
            +profile : Optional~ContextProfile~
            +startupSource : Optional~ContextSource~
            +startupData : Mapping
            +sessionID : Optional~String~
            +requiredCapabilities : Set~String~
            +requireSubmission : bool = false
            +validateSubmission : Optional~Callable~
            +cancellation : Optional~Event~
            +environment : Mapping
        }
        class AgentResult {
            +invocationId : String
            +status : String
            +text : String
            +sessionID : Optional~String~
            +error : Optional~String~
            +stderr : String
            +returncode : Optional~int~
            +artifacts : Mapping
            +submission : Optional~SubmissionReceipt~
            +requireSubmission : bool
            +submitted : bool
            +complete : bool
        }
        class ContextAssembler {
            -composeStartup : Optional~Callable~
            +ContextAssembler(composeStartup=None)
            +assemble(invocation, profile) ContextPlan
        }
        class ReferenceResolver {
            +resolve(source) ContextBlock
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
        class SubmissionChannel {
            +accept(invocationId, payload) SubmissionReceipt
            +receipt : Optional~SubmissionReceipt~
            +environment() Mapping
        }
        class SubmissionReceipt {
            +invocationId : String
            +receiptId : String
            +payload : JsonValue
        }
    }
    namespace Harness {
        class HarnessRuntime {
            <<abstract>>
            +run(invocationId, alwaysOnText, message, controls) void
            +supports(feature) bool
            +cancel() void
            +invocationId : String
            +status : String
            +succeeded : bool
            +text : String
            +sessionID : Optional~String~
            +error : Optional~String~
            +stderr : String
            +returncode : Optional~int~
            +artifacts : Mapping
            #_executeNative()*
        }
        class OpenCodeRuntime
        class OpenCodeConfig {
            +model : Optional~String~
            +executable : String
            +configFile : Optional~Path~
            +workDirectory : Path
            +database : Optional~Path~
            +permissions : Optional~Mapping~
            +agent : Optional~String~
            +promptMode : String
            +alwaysOnFile : Optional~Path~
            +environment : Mapping
        }
        class NativeRuntime {
            -config : NativeConfig
            -sessions : SessionStore
            -runner : ProcessRunner
            #_executeNative()*
        }
        class NativeConfig {
            +model : String
            +baseUrl : String
            +apiKeyEnv : Optional~String~
            +requestTimeout : float
            +allowedTools : Tuple~String~
            +workDirectory : Path
            +environment : Mapping
            +endpoint : String
            +fingerprint : Tuple
        }
        class SessionStore {
            +acquire(sessionID, fingerprint) Tuple
            +commit(sessionID, messages) void
            +release(sessionID) void
            +messages(sessionID) List
            +isActive(sessionID) bool
        }
    }
    namespace Execution {
        class ExecutionEnvironment {
            +policy : EnvironmentPolicy
            +requirements : EnvironmentRequirements
            +open(invocationId) RunEnvironment
        }
        class EnvironmentPolicy
        class EnvironmentRequirements
        class PathBinding
        class RunEnvironment {
            +owner : ExecutionEnvironment
            +policy : EnvironmentPolicy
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
    Agent --> ContextAssembler : 装配职责
    Agent --> ContextProfile : 构造默认来源，可为空
    Agent --> HarnessRuntime : 本次调用唯一运行通信对象
    Agent ..> AgentInvocation : 内部规范化
    Agent ..> AgentResult
    Agent ..> SubmissionChannel : 可选通用提交
    AgentInvocation --> ContextPlan : 可选显式计划
    AgentInvocation --> ContextProfile : 可选来源声明
    AgentInvocation --> ContextSource : 可选本次启动模板
    ContextAssembler ..> ContextProfile
    ContextAssembler ..> ReferenceResolver
    ContextAssembler ..> ContextPlan
    ContextProfile --> ContextSource : 显式来源
    ReferenceResolver ..> ContextSource
    ReferenceResolver ..> ContextBlock
    ContextPlan *-- AlwaysOnContext
    ContextPlan *-- StartupMessage
    ContextPlan *-- ContextManifest
    AlwaysOnContext *-- ContextBlock : 有序 blocks
    SubmissionChannel --> SubmissionReceipt : 已接受成果
    AgentResult --> SubmissionReceipt : 可选值快照
    OpenCodeRuntime --|> HarnessRuntime
    NativeRuntime --|> HarnessRuntime
    OpenCodeRuntime --> OpenCodeConfig
    HarnessRuntime --> ExecutionEnvironment : 构造时绑定
    HarnessRuntime --> RunEnvironment : 仅本次运行有效
    ExecutionEnvironment *-- EnvironmentPolicy
    ExecutionEnvironment *-- EnvironmentRequirements
    EnvironmentPolicy --> PathBinding
    ExecutionEnvironment ..> RunEnvironment
    OpenCodeRuntime --> ProcessRunner
    NativeRuntime --> ProcessRunner : transport／run_command
    NativeRuntime --> NativeConfig
    NativeRuntime --> SessionStore
    ProcessRunner ..> RunEnvironment
    ProcessRunner ..> ProcessExecution
```

Orchestration 是图中的职责分区名，对应包内 agent 分区，不是新增模块或基类；与具体 Agent 类名分开避免图中同名。图中 controls 是第 2.6 节列出的普通可选参数的缩写，不是新对象或任意参数袋。类图中的组合表示计划内容与构建期设置的组成，不表示 Runtime 拥有调用方的持久目录。RunEnvironment 的作用域由 Runtime 公共流程唯一管理；Agent 不打开或关闭它。

### 3.1 调用与完成接口

| 类型／入口 | 当前接口 | 契约 |
| --- | --- | --- |
| AgentInvocation | `id`、`message`、`contextPlan`、`profile`、`startupSource`、`startupData`、`sessionID`、`requiredCapabilities`、`requireSubmission=false`、`validateSubmission`、`cancellation`、`environment` | 高级标准化调用记录；可直接传给 `run`，不能与其他 run 控制参数混用（`onEvent` 除外）。`profile` 为 None 时套用构造 profile；`startupSource` 与 `startupData` 只用于显式模板组合 |
| Agent | 构造参数见 2.6；`run(message, *, session, profile, contextPlan, startupSource, startupData, invocationId, requiredCapabilities, environment, cancellation, onEvent, requireSubmission, validateSubmission) -> AgentResult` | 持有已绑定工作设置和 Runtime callable，每次调用创建新 Runtime；普通调用自动生成身份；串行调用，重叠在建立通道／Runtime 前拒绝 |
| AgentResult | invocationId、status、text、sessionID、error、stderr、returncode、artifacts、submission、requireSubmission | 只保存普通值与副本；submitted 表示本次有效回执；complete 要求运行成功，且要求提交时有本次回执 |
| SubmissionReceipt | invocationId、receiptId、payload；`toDict()` | 本次接受的 JSON 成果，不是领域写入授权 |
| SubmissionChannel | `accept`、`receipt`、`environment`、进入／退出作用域 | validator 读取副本，成功返回 None、失败抛错；拒绝新提交不抹掉旧有效回执；临时服务不保存业务队列；环境键为 `AGENT_*` |
| 普通构造入口 | `openlibr.agent.bootstrap.bindRuntime(...) -> Callable[[], HarnessRuntime]`；`openlibr.pipeline.createExecutor`／`createWorkflowExecutor` 返回 `Agent` | 上游绑定函数只返回 Runtime callable，不构造 Agent；应用负责 Config 转换和资源声明 |

`JsonValue` 在 `openlibr.agent.submission` 定义，不从下游经验领域导入。构造与组合规则见第 2.6 节；中性提交环境键见 4.4。本机回环提交是可选机制，不是所有任务必须使用的业务协议。业务服务可以在运行期间接收成果并提供后续任务，Agent 仍只核对通用执行结果；它不认识该服务的状态机。

这些入口是 Python package 内的本地调用，不是远程执行服务。validator、事件回调与取消信号是本地 Python 对象，不能直接当作 JSON RPC 参数；临时回环通道只接收本次成果，不提供远程 run。若未来需要远程执行，应另行讨论序列化、取消和服务生命周期；拆分执行 package 不隐含增加该能力。

### 3.2 Runtime 通信契约

| 操作／属性 | 契约 |
| --- | --- |
| `run(invocationId, alwaysOnText, message, *, ...) -> None` | 内容均为已装配字符串；不接收 ContextPlan、来源声明、通道或业务对象 |
| 控制参数 | sessionID、environment、cancellation、requiredFeatures、onEvent；普通值和标准库对象 |
| `supports(feature) -> bool` | 保留 alwaysOn、sessionResume、nativeTools、cancellation、streaming、scopedEnvironment、loopback；未知名称报错；会话恢复受 persistSessions 限制。`streaming` 表示事件观察能力，不承诺具体产品的 HTTP 流；NativeRuntime 当前模型请求是非流式的。 |
| 只读执行值 | invocationId、status、succeeded、text、sessionID、error、stderr、returncode、artifacts；副本中不含运行句柄 |
| 状态 | created → running → succeeded／failed／cancelled／unsupported；实例不能再次运行或并发运行 |
| `_executeNative` | 唯一抽象步骤，更新受保护状态并返回 None；产品不能重写公共 run |
| `onEvent(kind, content)` | 两个字符串；text、reasoning、tool、step_start、step_finish、error、native；tool 诊断内容是含 name、status、arguments、output、error 的 JSON 文本，不是执行接口 |

事件不承担工具调度或成果接受。回调异常导致本次失败并停止实际执行；已接受的成果保留。运行对象没有 timed_out 状态：单次版本探测、HTTP 请求、环境探测或回收可以有确定性操作超时，实际 Agent 会话没有总 deadline。

## 4. 下游任务、系统提示词与上下文

### 4.1 来源和内容的归属

| 内容 | 所有者 | 协调方式 |
| --- | --- | --- |
| 业务任务与业务系统提示词 | 下游 | 作为显式消息、来源与启动数据提供；包不理解业务字段 |
| 通用运行指导与上游工具使用提示 | 对应的上游实现 | 若需要正文，以同包资源提供并记录来源；不依赖下游提示词目录 |
| skills-cue 与项目约定 | 技能提供方、项目与配置维护者 | 明确来源、发现载体和装载范围；不同产品可能使用工具描述、提示词或其他机制，不能预设统一槽位 |
| 多轮对话内容 | 使用者交流及具体 harness 的运行过程 | 用户、模型与工具往返按序保留并参与后续 context；不是单个 StartupMessage 或一个 sessionID 值 |
| 原生模型基础提示、原生工具说明 | 对应 harness 产品 | 由具体实现投递，记录已知追加／替换限制；不冒称公共层控制了全部 system |
| 外部文件和证据 | 调用方显式选择 | resolver 按声明读取；文件内容不是系统授权 |
| 工具执行限制 | 调用方策略与 exec 机制 | 不靠提示词实现文件边界；工具说明不能扩大资源授权 |

这里讨论来源归属与既有接口，不以表中内容定义完整 context。具体 harness 按原生机制组织每轮输入，还可能经过上下文选择、扩展变换和 provider 转换，见调研。现有 AlwaysOnContext 是有序文本块，不具有完整的模型消息角色层次；ContextPlan 也不是完整会话或最终请求。不能因字段里有 system 字样，就声称所有 harness 都能提供同等强度的 system 通道。

### 4.2 上下文类型与约束

| 类型 | 字段／职责 |
| --- | --- |
| ContextProfile | role、systemPromptReference、projectBackgroundReferences、alwaysOnSources；后两者为稳定来源元组，不含本次 startup 模板；`alwaysOnSources` 中 `purpose=startup` 在构造时拒绝 |
| ContextSource | reference、purpose、loadMode、required、revisionHint；loadMode 为 full／reference 或明确的 excerpt 起止行 |
| ContextAssembler | 构造参数 `composeStartup=None`；`assemble(invocation, profile=None)` 解析稳定来源与可选 startupSource，按第 2.6 节处理直接消息／显式组合／显式计划；生成计划及 manifest，不解释业务状态 |
| ReferenceResolver | `resolve(source) -> ContextBlock`；只读取显式声明的 UTF-8 普通文件，不扫描项目或业务库 |
| ContextBlock | sourceReference、resolvedRevision、contentKind、loadedRange、content；修订为实际字节的 sha256 |
| AlwaysOnContext | 有序 blocks；不重复本次用户任务，也不伪造原生 system 能力 |
| StartupMessage | role=user、content；续会话时是继续任务消息，不必是整个原生会话第一条消息 |
| ContextPlan | id、assemblyStatus、alwaysOnContext、startupMessage、manifest；不含预算评估字段 |
| ContextManifest | sourceStates、loadDecisions、unresolvedReferences；记录来源、修订、范围和可选缺失，不是匿名合并文本 |

来源支持完整正文、明确摘录或仅引用。reference 不等于已经读到正文；需要后续读取时必须有实际可用的工具。required=false 仅在文件不存在时允许 unresolved／skip；symlink、非普通文件、非 UTF-8、修订不符、摘录越界等均拒绝。来源声明描述读取意图，不自行创造权限。

profile 存在时必须据它装配；显式参数与 invocation.profile 冲突即拒绝，不能静默忽略。显式 plan 存在时必须与按 profile 装配的结果一致，只作候选复核；没有 profile 且提供 plan 时直接校验并采用计划；profile 与 plan 都没有时仍可处理合法的直接消息。必需内容不能自动降为摘要或截断；任何模式不能静默丢弃另一条显式输入。

### 4.3 业务提示词组合边界

现有 startup 来源解析和结构化 `startupData` 可以服务显式模板组合，但不能成为通用用户消息的前置要求；装配器不能导入下游业务模块，也不能识别 finishOnly、activity、action 或业务材料目录格式；组合只能经受控回调。直接消息、稳定指导来源和可选模板组合必须分别表达，不能在 alwaysOnSources 中强制塞入 startup 才允许调用。

当前职责是：resolver 取得显式模板；assembler 调用构造时绑定的 `composeStartup(template, data) -> str` 普通回调并记录来源；下游组合逻辑只通过该显式回调参与，不由包导入下游实现，也不新增渲染器类。缺少回调、来源无效或结果为空时在启动前拒绝。

仅引用来源的定位呈现由 `openlibr/agent/prompts/reference-location.md` 提供，不读取下游辅助模板。业务状态变更应通过下游任务入口交付；不借此静默改写一次调用中固定的常驻指导。

## 5. 模型、系统工具与执行环境

### 5.1 两种 harness 的协作位置

```mermaid
sequenceDiagram
    participant D as 下游调用方
    participant A as Agent
    participant C as ContextAssembler
    participant R as 本次 HarnessRuntime
    participant X as exec 本次作用域
    participant O as OpenCode 原生执行
    participant M as Native 模型 HTTP worker
    participant T as 工具命令进程
    participant B as 下游业务入口或可选提交
    D->>A: run(message, 显式来源与本次可选控制值)
    A->>A: 规范化本次输入；采用显式身份或生成新身份
    A->>C: assemble(invocation, profile)
    C->>C: 解析显式稳定来源；按声明校验候选 plan
    alt 显式 startupSource
        C->>C: resolver 读取模板；调用已绑定的组合回调
    else 直接 message
        C->>C: 使用本次消息，不要求模板或 profile
    else 显式 plan 的任务消息
        C->>C: 核对计划身份、消息及 manifest
    end
    C->>C: 生成或校验 ContextPlan，保留实际来源记录
    C-->>A: ContextPlan 或启动前错误
    alt 装配不可执行
        A-->>D: 具体来源或组合错误，不创建 Runtime
    else 计划可执行
    A->>A: buildRuntime() 得到全新 Runtime；按需建立通用提交通道
    A->>R: run(id, 常驻文本, 用户任务, 本次控制值)
    R->>R: 参数、能力、取消与策略检查
    opt 指定 session
        R->>R: 核对原生恢复能力与持久化策略
    end
    alt 不可运行
        R->>R: 记录不支持或失败，不开始模型会话
    else 可运行
        R->>X: open(invocationId)
        alt OpenCode 实现
            R->>X: 通过作用域启动原生命令
            X->>O: 原生配置、上下文与任务
            O->>O: 原生模型与工具往返
            opt 下游业务操作或通用提交
                O->>B: 调用显式提供的入口
                B-->>O: 结果、拒绝或后续任务
            end
            O-->>R: 原生事件、文本与结束状态
        else NativeRuntime
            loop 按模型响应继续，直到结束、取消或失败
                R->>X: ProcessRunner 在本次作用域启动 transport HTTP worker
                X->>M: POST /chat/completions（stdin payload）
                M-->>X: HTTP 响应
                X-->>R: stdout 私有 JSON（worker 结果）
                R->>R: 校验 choice／content／tool_calls 与 finish reason
                alt 最终文本
                    R->>R: 校验 content 非空并记录本次文本
                else 工具请求
                    R->>R: 校验 allowedTools 与 argv／input
                    R->>X: ProcessRunner.run(argv, input, cwd)
                    X->>T: 在 RunEnvironment 中 exec command
                    opt command 调用业务入口
                        T->>B: 调用显式业务 CLI／入口
                        B-->>T: 结果、拒绝或后续任务
                    end
                    T-->>X: stdout／stderr／returncode
                    X-->>R: ProcessExecution
                    R->>R: Native 转换为 tool feedback 并写入本轮历史
                end
            end
        R->>X: finish(artifacts, success)，退出作用域
        X-->>R: 允许保留的产物；临时资源已回收
    end
    R-->>A: run 返回 void
    A->>R: 读取状态、文本、会话及产物的值快照
    A->>A: 关联本次有效提交，关闭自己的通道
    A-->>D: AgentResult
    D->>D: 判断业务完成及后续动作
    end
```

这是当前职责时序。OpenCode 按原生机制运行；NativeRuntime 通过 `ProcessRunner` 在 exec 作用域内启动 HTTP worker 和 `run_command`。图中的工具分支只示意已绑定 exec 路径的系统操作，不表示所有原生工具、插件、远程服务都经过同一个环境；模型循环仍属于具体 harness，`NativeRuntime` 与 `OpenCodeRuntime` 并列继承同一个基类。异常、取消与观察回调失败同样经过公共清理路径，不只成功路径关闭环境。

### 5.2 系统工具的最小职责

系统工具需要明确可调用名称、说明、参数约束、实际执行与反馈；模型提出调用不等于系统已经执行。调度端检查名称与参数，exec 落实操作边界，实际结果再回到模型历史。工具定义与事件诊断不是同一个协议。

NativeRuntime 当前只提供 `run_command`：

- `allowedTools` 默认空；没有授权时请求中不发送工具定义，模型即使请求也不会执行。
- 工具参数只接受 `argv`（非空数组，`argv[0]` 非空，后续字符串可为空，所有项不含 NUL）和 `input`（字符串）；不接受 cwd、环境或其他字段。
- 执行固定使用本次 `RunEnvironment.workDirectory`、已校验的 `argv` 和 `input`，复用 `ProcessRunner` 且 `timeout=None`；不经过 shell，不允许工具自行扩大资源或网络范围。
- 未授权、未知或参数无效的调用作为工具反馈返回，不启动进程；非零退出是正常工具结果，只有进程基础设施失败或取消才停止当前运行。
- 工具反馈进入模型历史，只有显式允许的工具才出现在请求定义中。OpenCode 继续使用其原生工具，不要求两个实现共用内部工具协议。

Native 模型响应、工具请求、工具结果和 HTTP worker 载荷都是实现私有对象，不跨 Runtime 边界，也不新增公共 provider 或工具实体。模型请求和 `run_command` 都通过声明的 exec 路径执行；sandbox 由后端落实隔离，host 只是显式可信开发模式，不提供隔离。HTTP worker 的 API key 只从已声明的运行环境读取，不进入 worker 的环境变量。

### 5.3 exec 的独立接口

| 类型 | 字段／操作 |
| --- | --- |
| EnvironmentPolicy | mode、backendExecutable、tempRoot、artifactDirectory、workspaceAccess、inheritEnvironment、readOnlyPaths、writablePaths、runtimePaths、bindings、protectedRoots、network、persistSessions、retainOnFailure |
| EnvironmentRequirements | workDirectory、executable、readOnlyPaths、statePaths、environment；由运行实现明确声明，不从业务配置猜测 |
| PathBinding | source、target、writable；target 可用 HOME／WORKSPACE／RUN 占位，禁止父目录跳转 |
| ExecutionEnvironment | 绑定 policy 与 requirements，检查资源和后端；`open(invocationId)` |
| RunEnvironment | root、home、tmp、contextDirectory、workDirectory；`environment`、`statePath`、`contextPath`、`launch`、`finish(artifacts, *, success)` |
| ProcessRunner | `run(command, *, cwd, environment, input, timeout=None, cancellation, onLine, runEnvironment, encodingErrors="strict")`；进程组终止、取消及输出收集；非法 encodingErrors 在启动前拒绝，`replace` 保留非法 UTF-8 输出 |
| ProcessExecution | 进程本地 status、returncode、stdout、stderr、error；timed_out 只用于有界命令，不成为 Agent 状态 |

`encodingErrors` 只作用 stdout／stderr 文本解码：Native HTTP worker 使用 `strict`，`run_command` 输出使用 `replace` 以保留非法 UTF-8 输出；stdin input 与 argv 仍按 UTF-8 严格编码，不会静默替换任务材料或命令参数。

`EnvironmentPolicy.tempRoot` 与 `artifactDirectory` 的上游默认值分别为 `~/.cache/agent/tmp` 和 `~/.cache/agent/artifacts`。策略是构建期边界，不是模型每次请求可修改的值。字段行为如下：

| 策略 | 执行语义 |
| --- | --- |
| mode | sandbox 使用系统隔离后端；host 只用于显式降级，不冒充沙箱 |
| workspaceAccess | none／read-only／read-write；工作目录不等于访问边界 |
| readOnlyPaths／writablePaths／bindings | 按声明目标投影；可写绑定须显式声明；target 支持 HOME／WORKSPACE／RUN 占位并禁止父目录跳转 |
| runtimePaths | 默认只暴露系统运行路径，不暴露宿主 HOME、/var 或任意祖先 |
| network | false 时 sandbox 切断网络；host 不提供隔离或网络限制，Native 在 host + `network=false` 时拒绝构建；回环提交通道需求在启动前检查 |
| persistSessions／retainOnFailure | persistSessions=false 不持久绑定；retainOnFailure 只保留 context 与运行自有 work |

保护根同时检查投影的源和目标；精确声明的原生资源例外不能扩大为整个受保护父目录。状态文件旁文件的现有专用目录检查继续保留。

临时 HOME、TMP、XDG 目录由本次作用域拥有；继承环境采用显式列表。持久目录不因调用退出删除；persistSessions=false 不可续会话。失败保留只涵盖允许的诊断和运行自有资源，不复制认证 HOME。finish 只导出允许的产物，不把失效句柄或任意宿主文件返回 Agent。

exec 不读取下游 Config，不选择 `~/.config/<应用名>` 默认资源，不定位下游源码，也不为提交客户端自动投影 Python 或应用包。所需解释器、客户端与依赖由装配方或具体运行实现显式声明；OpenLibr 在自身 pipeline 中通过 `clientReadOnlyPaths` 声明解释器、库以及 `agent`／`openlibr` 包资源。

### 5.4 配置对象与单次执行的生命周期

```mermaid
stateDiagram-v2
    state "工作设置已绑定，可调用" as Ready
    state "本次输入规范化与上下文装配" as Preparing
    state "本次 Runtime 执行" as Running
    [*] --> Ready: 构造校验与绑定成功
    Ready --> Preparing: run
    Preparing --> Ready: 输入、来源、组合或 Runtime 构造失败
    Preparing --> Running: 计划可执行，构造 Runtime 并按需建立通道
    Running --> Ready: 成功、失败、取消或不支持；完成本次清理
```

此图表达 Agent 对象与单次调用的生命周期，不新增 Agent.status 字段、后台 job 或第二份状态机存储。Ready 不代表业务完成或原生会话已清除；每次 Running 都使用全新的 Runtime，历史仅在显式指定 session 时参与。计划可执行后先构造本次 Runtime，再按需建立通用提交通道并进入公共 run；构造本身不打开运行资源，作用域由公共 run 打开和回收。重叠 run 在进入本次资源作用域前拒绝。输入错误、执行错误与取消均释放本次 Agent 所拥有的通道／调用资源，Runtime 回收自身作用域；不互相关闭，也不删除调用方持久资源。构造失败时不返回可用 Agent，不能假报 Ready。

## 6. 两个实现与会话边界

### 6.1 OpenCode：保留已验证的原生接入

保留现有 OpenCodeRuntime、OpenCodeConfig 与普通 entry；已核验的是 **OpenCode 1.19.4 CLI**，不是所有版本或 HTTP／SDK。配置、数据库、工作目录和授权资源分别显式提供；原生 provider、认证、插件、MCP 和配置合并由 OpenCode 处理。

| 设置 | 原生含义 |
| --- | --- |
| model、executable | provider/model 覆盖与程序定位，不是共同模型协议或 harness 选择 |
| configFile、workDirectory、database | 原生配置文件、运行 cwd 与原生 SQLite 会话路径 |
| promptMode、agent、alwaysOnFile | OpenCode 专属上下文投递设置；不提升为公共 run 参数。`OpenCodeConfig.agent` 默认 `build`；OpenLibr 配置可选择自己的原生槽位 |
| permissions、environment | 原生工具权限与显式进程环境；不替代 exec 资源边界 |

append 将常驻文本写入本次 AGENTS.md 并追加 instructions，保留原生基础提示词；replace 只覆盖所选原生 agent 的 system 槽位。replace 不会删除其他环境／instructions／skills，也不会清除历史。用户消息经 stdin 单独交付。两者都不修改用户原生配置文件。

命令仍为 `opencode run --format json --dir <workspace>`；replace 增加 `--agent`，模型及恢复增加 `--model`／`--session`。版本探测有界，真实会话不传总 timeout。非零退出、error 事件、非法 JSON 或无事件不能判成功；事件解码保留在具体实现内部。

V1 permissions 为 allow／deny／ask 字符串或原生对象；1.19.4 CLI 不接受 V2 action/resource/effect 数组。非交互 ask 会被拒绝；不能因为 schema 通过就宣称可运行。模型服务自身请求超时由原生配置处理，接入不新增自动重试。

当前 entry 只接受显式设置、路径、资源和环境；OpenLibr 在 `openlibr.pipeline` 中完成 Config、路径与环境的转换。历史实测、应用调用示例和来源在 [WORKFLOW 6.1](WORKFLOW.md#61-opencode-接入与既有验证) 保留。

### 6.2 Native harness：最小 OpenAI-compatible 实现

`NativeRuntime` 是已注册的第二个 harness，默认 harness 仍是 `opencode`。它复用公共 `HarnessRuntime.run` 和 exec，自行处理非流式 chat completions、工具往返、进程内会话和事件映射；`nativeDescriptor` 由 `openlibr/agent/harness/entry/__init__.py` 注册，根包不导出具体 provider。

`NativeConfig` 的显式设置：

| 设置 | 契约 |
| --- | --- |
| model、baseUrl | 必填；baseUrl 必须是绝对 HTTP／HTTPS URL，不能含用户信息、查询、片段或控制字符；请求地址追加 `/chat/completions` |
| apiKeyEnv | 可选的环境变量名；执行时只从本次 `RunEnvironment` 已合并的 environment（`NativeConfig.environment`、本次 run environment 及 `EnvironmentPolicy.inheritEnvironment` 白名单）读取 bearer token，缺失时在 HTTP 请求前失败。该变量在 worker 和 `run_command` 环境中移除，只作为 HTTP bearer token；不读取 OpenCode 配置、宿主外部 auth 文件或隐藏凭据 |
| requestTimeout | 默认 60 秒，只约束单次 HTTP 请求；不是 Agent 总运行时长或状态 deadline，`run_command` 使用 `timeout=None` |
| allowedTools | 默认空；只允许已知工具名，当前仅 `run_command`；重复或未知名称拒绝 |
| workDirectory、environment | 本次工作目录和显式环境覆盖；由 descriptor 构建时冻结 |

模型请求只支持非流式 OpenAI-compatible chat completions。每次请求重新发送当前 `alwaysOnText` 作为 system，并把进程内历史与本次 user/tool 消息按顺序拼接；system 不写入会话历史，续接时使用本次新 system。模型响应缺少完整 choice、合法 finish reason 或工具调用结构时直接失败，不自动重试。无 tool_calls 的最终响应必须有非空白 content；空／None／仅空白按协议缺少最终文本直接 failed，不把上一轮工具结果解释为最终文本。带 tool_calls 的中间轮 content=None 仍合法，工具结果继续进入历史。

HTTP transport 是 `openlibr/agent/harness/native/transport.py`，只使用标准库，由 `ProcessRunner` 作为 `python -I` 子进程在 exec 作用域内启动；请求数据经 stdin 传入，stdout 只返回一个 JSON 结果，HTTP 错误不回显响应体或认证头。模型请求和 `run_command` 始终走声明的 exec 路径：sandbox 由隔离后端落实边界，host 只是显式可信开发模式，不提供隔离。

`SessionStore` 由 descriptor 的注册生命周期持有，是纯进程内消息历史，不写宿主文件，也不跨进程恢复；直接调用 `buildRuntime` 且未注入 sessions 时，每次构造使用新的 store，不能跨调用续接。它不增加持久化、LRU 淘汰或 budget 机制。`commit` 只发布消息快照，不释放会话；`NativeRuntime` 在 `finally` 中唯一持有 `release`，无论发布成功或失败都解除活动标记，避免发布释放后另一 Runtime 刚 acquire 又被旧 Runtime 误释放。新 Runtime 可显式传 `sessionID` 续接；缺失、配置／策略 fingerprint 不兼容或同一会话并发运行都在模型请求前拒绝。`persistSessions=false` 不创建可恢复会话，显式 session 在启动前 `unsupported`，不会暗中续接。模型和工具私有响应对象不越过 Runtime 边界。

最小 API 示例（`apiKeyEnv` 指向显式传入的 environment；不要写死凭据）：

```python
import os
from pathlib import Path
from openlibr.agent import Agent, EnvironmentPolicy

agent = Agent(
    harness="native",
    workspace=Path("./project"),
    model="provider/model",
    harnessOptions={
        "baseUrl": "http://127.0.0.1:8000/v1",
        "apiKeyEnv": "NATIVE_API_KEY",
        "allowedTools": ["run_command"],
        "environment": {"NATIVE_API_KEY": os.environ["NATIVE_API_KEY"]},
    },
    environmentPolicy=EnvironmentPolicy(mode="sandbox", backendExecutable="bwrap"),
)
result = agent.run("检查项目并报告结果")
```

示例使用默认 sandbox 边界，要求本机 Linux 命名空间与 `bwrap`；真实端点、模型名和 `NATIVE_API_KEY` 由调用方提供。受信任的本地开发可以显式传 `EnvironmentPolicy(mode="host", ...)`，但 host 不提供隔离，不能冒充 sandbox。

### 6.3 会话不是业务 checkpoint

sessionID 标识某个 harness 的原生会话，不是跨 harness 可交换历史，也不是业务进度。持久化关闭或实现不支持恢复时，在运行前明确拒绝恢复要求。

现有接口每次调用重新提供本次常驻内容和用户消息；它们与原生历史等内容按具体实现参与请求准备，不能据此给完整 context 下封闭定义，也不能把新调用的 ContextPlan 当作会话的全部上下文。原生历史可能含旧指导或旧材料，重写常驻文件不等于删除历史。调用方必须在历史不符合本次材料范围时选择新会话。压缩不能把缺失正文伪装为已恢复；必需内容无法维持时应明确失败或由调用方发起新调用，不静默续跑。

## 7. 当前实现边界与扩展点

上游 package 已按以下边界实现：

- `openlibr.agent` 子包包含 agent、harness、exec 三个职责分区，包内执行依赖为 agent → harness → exec；导入根包不加载具体产品 entry。
- `Agent` 接受直接消息，默认独立调用、显式 session、默认不要求通用提交；`buildRuntime` 是高级入口，普通绑定函数只返回 Runtime callable。
- 业务来源通过 `ContextProfile`、`ContextSource` 和独立的 `startupSource` 提供；业务组合只经受控 `composeStartup` 回调，不导入下游模块。
- descriptor 只接收显式设置、项目目录、选项和 `EnvironmentPolicy`，不接收应用 Config；exec 不读取下游 Config、不隐式投影 Python 或应用包。
- 通用 SubmissionChannel 使用 `AGENT_*` 环境键；OpenLibr 的 `openlibr.cli.submit` 负责把旧 `OPENLIBR_*` 业务变量适配到中性客户端。
- exec 未配置时的临时根和产物根为 `~/.cache/agent/tmp` 与 `~/.cache/agent/artifacts`；解释器、包资源和业务客户端由下游显式声明。
- `NativeRuntime` 由 `nativeDescriptor` 注册，默认 harness 仍是 `opencode`；它提供非流式 OpenAI-compatible 请求、`run_command` 和 descriptor 进程内会话，不导出具体 provider 类型。

扩展边界：

- **新 harness**：继承 `HarnessRuntime`，实现 `_executeNative`，提供普通 build callable 并通过 descriptor／registry 注册；公共 run 生命周期、exec 和结果值不复制。
- **Native 工具**：在 native 工具定义与校验中加入已知名称，并由 `allowedTools` 显式授权；不引入跨 harness 的通用工具对象，不把私有 JSON 响应提升为公共实体。
- **Native 传输**：HTTP worker 保持在 exec 子进程和 Runtime 内部，`requestTimeout` 只约束单次 HTTP；更换传输不改变 `NativeRuntime` 的公共退出状态、事件或会话边界。
- **Native 会话**：`SessionStore` 是 descriptor 进程内历史，显式 `sessionID` 才续接；`persistSessions=false` 不保存且不暗续。它不提供宿主文件、跨进程或跨 harness 历史格式。

## 8. 原稿保留与逐节迁移

原稿为拆分前的完整 AGENT.md，包含原接口、示例、实测记录和旧模型迁移依据；原稿中的链接按原 `docs/` 位置理解，历史描述不作为上游新契约。

| 原章节 | 当前去向 |
| --- | --- |
| 1 两条主线与明确入口 | 本文 1—2 的通用边界；WORKFLOW 1 的下游入口和业务任务表 |
| 1.1 全局设施 | WORKFLOW 1.1；应用全局设施继续以 DESIGN 8 为准 |
| 2.0 职责与依赖 | 本文 2；原应用依赖图保留在原稿，不带入上游 |
| 2.1 类模型 | 本文 3；应用 Config／RunLog 移出公共类图，接口以 DESIGN 8 为准，接入归 WORKFLOW 1—2 |
| 2.2 公共流程 | 本文 1.2、3.2、5；不改变资源所有权 |
| 2.3 构造与选择 | 本文 2.4—2.6、3.1、6—7；应用优先级、管理 UI 与 CLI 归 WORKFLOW 2 |
| 2.4 通信对象 | 本文 3.1—3.2 |
| 2.5 生命周期与提交 | 本文 3、5；旧应用命名传输的兼容归 WORKFLOW 4.4 |
| 2.6 调用边界与旧结构迁移表 | 本文 2—3、7；已删除三件套的逐项迁移证据完整保留在原稿 2.6，旧图继续保留既有归档 |
| 2.7 执行设施 | 本文 5.3—5.4；业务保护、原生 state 例外、素材投影归 WORKFLOW 2—3 |
| 3.1 常驻与启动 | 本文 4；应用特定投放归 WORKFLOW 3.1、3.4 |
| 3.2 阶段材料范围 | WORKFLOW 3.2 |
| 3.3 装载与上限 | 本文 4.2、6.3；业务完整材料要求归 WORKFLOW 3.3 |
| 3.4 启动提示与任务说明 | WORKFLOW 3.4；通用提示词所有权见本文 4 |
| 3.5 装配类型与实现 | 本文 4.2—4.3；当前业务模板接入状态归 WORKFLOW 3.5 |
| 3.6 逐调用任务与 CLI | WORKFLOW 3.6 |
| 4.1 操作范围 | WORKFLOW 4.1 |
| 4.2 两类失败 | WORKFLOW 4.2；通用 complete 仍见本文 3.1 |
| 4.3 调用时序 | 本文 5.1 的上游时序；WORKFLOW 4.3 的应用时序；原全展开查询时序保存在原稿 4.3，规则见 WORKFLOW 4.7 |
| 4.4 本次提交通道 | 本文 3.1；当前客户端、环境键和示例归 WORKFLOW 4.4 |
| 4.5 完成状态 | 本文 3.1、3.2；应用完成矩阵归 WORKFLOW 4.5 |
| 4.6 workflow 命令接入 | WORKFLOW 4.6 |
| 4.7 查询管道与历史 | WORKFLOW 4.7，保留命令、实例传递、格式与例子 |
| 5 续会话、压缩与恢复 | 本文 6.3；应用阶段和 checkpoint 恢复归 WORKFLOW 5 |
| 6 接入待核验项 | 本文 6—7；业务可见范围验收归 WORKFLOW 6 |
| 6.1 OpenCode 接入 | 本文 6.1；下游 Python／CLI 示例、配置映射、实测及依据归 WORKFLOW 6.1 |

上游接口已迁移；本次文档同步不改变业务活动图、任务提交格式或配置文件，Native 最小实现和扩展点见第 7 节。
