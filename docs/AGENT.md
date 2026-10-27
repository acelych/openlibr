# OpenLibr：Agent 与 CLI 交互

业务顺序以 [DESIGN.md](DESIGN.md) 为准；字段、存储和 graph／exp 接口见 [DATA.md](DATA.md)。本文合并 harness 工厂、上下文装配、CLI 工具、提交和会话恢复。接口草图不代表已经核验各 harness 的 SDK、CLI 或原生协议。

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

## 2. Harness 抽象工厂与统一执行器

### 2.1 配套产品

| 产品接口 | 职责 |
| --- | --- |
| HarnessContextAdapter | 必要时归一化原生迭代材料，将 ContextPlan 转成原生上下文和启动消息 |
| HarnessRuntime | 报告能力、执行请求，保留运行失败、中断和取消状态 |
| HarnessResultAdapter | 取得提交 CLI 已接收的本次成果与执行状态，不猜测最后一条自然语言回复 |

```mermaid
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
    class HarnessContextAdapter {
        <<interface>>
        +normalizeIteration(nativeInput)
        +prepare(contextPlan)
    }
    class HarnessRuntime {
        <<interface>>
        +capabilities()
        +execute(nativeRequest)
    }
    class HarnessResultAdapter {
        <<interface>>
        +normalize(submittedResult, executionState)
    }
    OpenCodeHarnessFactory ..|> HarnessFactory
    ClaudeCodeHarnessFactory ..|> HarnessFactory
    PiHarnessFactory ..|> HarnessFactory
    HarnessFactory ..> HarnessContextAdapter : 创建
    HarnessFactory ..> HarnessRuntime : 创建
    HarnessFactory ..> HarnessResultAdapter : 创建
```

具体产品对应为 OpenCodeContextAdapter／OpenCodeRuntime／OpenCodeResultAdapter，ClaudeCode 与 Pi 同样成套。接口声明创建契约，不持有具体产品状态；具体产品分别实现其接口。

启动装配按显式配置选择工厂，将同一产品族交给 AgentExecutor。一次执行器装配绑定一个产品族，不在每个业务步骤重复判断 harness 名称。输入材料的来源 harness 与内部执行选择可以不同；是否让各职责选择不同 harness 尚未确定。

### 2.2 执行器协作者

```mermaid
classDiagram
    direction LR
    class AgentExecutor {
        +run(invocation) AgentExecutionResult
    }
    class ContextAssembler {
        +assemble(invocation, profile, capabilities) ContextPlan
    }
    class HarnessContextAdapter {
        <<interface>>
        +prepare(contextPlan)
    }
    class HarnessRuntime {
        <<interface>>
        +capabilities()
        +execute(nativeRequest)
    }
    class HarnessResultAdapter {
        <<interface>>
        +normalize(submittedResult, executionState)
    }
    AgentExecutor --> ContextAssembler : assembler
    AgentExecutor --> HarnessContextAdapter : contextAdapter
    AgentExecutor --> HarnessRuntime : runtime
    AgentExecutor --> HarnessResultAdapter : resultAdapter
```

实线关联表示具体执行器持有协作者引用，不是接口自身持有成员。业务提交当前职责、任务、材料、工具范围、输出契约与预算，执行器检查能力、装配、转换、执行并取得提交状态。

能力不足时返回不支持或未完成，不假设所有 harness 有相同工具协议、系统消息 API、结构化输出或会话恢复。实际使用 SDK、CLI、扩展或宿主调用须按目标版本核验。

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

```mermaid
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

ContextProfile 引用已有职责方法，不复制第二套方法真相；ContextSource 组合的是配置声明，不是原文件。ContextManifest 记录实际装入、摘录、仅引用及未装入内容；ContextPlan 装配失败时不可执行，不能以存在一个计划对象冒充上下文完整。

通用 ContextAssembler 决定装入什么，适配器决定如何送入原生 harness，不自行扫描并拼接全部项目文件。必要时可用原生指令文件等载体，但文件名、位置及作用域尚未选择。阶段选择来自编排，不新增 Tag 或 Exp 可见性属性。

## 4. CLI 工具与结果提交

### 4.1 操作范围

CLI 提供 DATA 已定义能力：标签查询、按标签找经验、经验转文本、非标签内容补丁、三组标签关联修改、两种经验工厂创建，以及任务结果提交。具体命令名和参数封装未定，不把示意命令当作已实现接口。

读取返回可用数据和定位，修改报告实际结果；格式错误可定位配置项。输出应适合程序消费，以明确状态和退出码区分成功与失败，不要求模型解析装饰性终端文本。外部精确操作不额外经过语义判断；阶段内模型则受其材料与修改范围限制。

第 1 步允许保存入口事实的暂定标签关联；第 2—4 步质疑只提交标记，不再修改关联或重组。之后由流程调度第 5—7 步的实际修改。结果提交成功不等于已经批准全部 graph 写入，不能把初步贴标签扩大为提前完成整轮改组。

### 4.2 两类失败不能混用

| 情况 | 谁处理 | 结果 |
| --- | --- | --- |
| 提交内容格式错误 | 提交 CLI | 当场拒绝并报错给当前 Agent，可在会话内修正；未接收这份结果 |
| 会话失败，或正常结束却未成功提交 | 程序完成检查 | 本次调用未完成，不推进下一阶段 |
| 本次成功提交 | 结果适配与业务编排 | 消费 CLI 接收的结果，按既定顺序继续；不再追加格式或 LLM 自检 |

本次成功必须关联本次调用，历史输出文件或模型最后说“完成了”都不能代替。运行状态与提交状态分别保留；已提交后又发生运行异常的消费策略尚未确定，不将它统称为格式错。

结构校验复用数据与操作格式，不在每一层维护一套互相矛盾规则。路径、行范围存在也不等于事实已证实；reason 的一句话要求不引出额外语义审查模型。

### 4.3 调用时序

```mermaid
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
                S-->>O: 接收本次结果
            end
        end
        R-->>E: 会话结束或运行异常
        E->>O: 取得本次提交及执行状态
        O-->>E: 已提交成果或未成功提交
        E-->>B: 可用结果或未完成原因
    else 能力或材料不足
        E-->>B: 未执行状态和具体缺口
    end
```

## 5. 续会话、压缩与恢复

先装载常驻上下文，再发送首条用户消息。各职责可以复用同一方法文件，但不默认复用全部历史；阶段 1—5 不续用已读过派生内容的会话，要求“忽略”或删几条消息不等于不可见。

工具往返仍受当前阶段范围约束。压缩或原生启动指令只读一次时，适配必须维持或恢复必需上下文；不能用一份历史摘要假称恢复完整方法和事实。无法在原会话可靠恢复时，用新调用明确装载任务进度。

输入装配状态固定到一次调用；组织或方法变化由后续调用重新装配，不静默替换正在执行的指导。是否中止旧调用及版本校验的实现仍待定。

恢复业务先读程序保存的阶段、标记、待查和已查记录，再组装调用。不能仅凭原生 session id 恢复，也不能把未提交计为检查完成。复用原生会话时发送继续任务消息，不冒称第一条用户消息。阶段 6、7 不回填早期上下文或自动重新扩标记。

## 6. 接入待核验项

对每个 harness 分别核验：原生接入及目标版本；系统／项目指令载体和自动加载范围；材料路径与实际已读内容；首条消息、工具、权限范围；结构化成果与产物定位；错误、中断、压缩和恢复；上下文上限及估算；阶段 1—5 派生过滤和第 6 步首次加载。

尚未确定具体提示词正文、CLI 命令、提交与本次调用的绑定方式、原生会话策略、预算估算、装配记录持久化，以及无法满足阶段范围的 harness 应如何接入。这里不假设三种 harness 同一协议，也不新增后台通用审查或无限自动修复链。
