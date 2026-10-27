# Agent 整体交互活动图

状态：交互讨论图。入口是调用方明确发起的业务请求，不设置“是否需要 Agent”的模糊判断，也不预设用模型猜测请求类型。下图沿用既有更新与检索流程，业务入口名称不代表已经确定的 CLI 命令名。

## 1. 整体活动图

```mermaid
flowchart TB
    S((开始)) --> IN["调用方提交明确的业务请求<br/>以及项目位置与该业务所需输入"]
    IN --> LOAD["程序解析请求并核对所需输入<br/>读取项目及 base／desc、派生 JSONL<br/>构建 graph 和 exp"]
    LOAD -.->|输入缺失或项目加载失败| ERROR
    LOAD --> ENTRY{"由请求入口分派"}

    ENTRY -->|指定工具操作与参数| TOOL["CLI 解析参数／JSON<br/>调用对应 graph 或 exp 接口"]
    TOOL --> RETURN["向调用方返回实际结果<br/>错误、暂停或未完成事项一并说明"]

    ENTRY -->|提交迭代上下文与文件索引| AUTHOR[["AgentExecutor.run：经验化<br/>经验化方法＋项目背景＋迭代上下文＋文件索引<br/>通过 CLI 提交候选 base／desc 与材料定位"]]
    AUTHOR --> FACTOK{"本次调用有成功提交的结果？"}
    FACTOK -->|会话失败或结束但未成功提交| ERROR["返回具体错误与未完成事项"]
    FACTOK -->|是| CREATE["程序取得 ExperienceBuilder<br/>调用 createFactual 创建事实经验<br/>将其加入待处理队列"]
    CREATE --> QUEUE{"队列与预算状态"}

    QUEUE -->|队列为空| SUMMARY["汇总本轮经验与组织修改<br/>保留尚未解决的事项"]
    QUEUE -->|队列非空，预算不足| PAUSE["保留未处理工作并暂停"]
    QUEUE -->|队列非空，预算充足| TAKE["取出经验，调用 exp.toText()<br/>调用 graph.getAllTags() 取得标签索引"]

    TAKE --> CATALOG[["AgentExecutor.run：编目<br/>管理整合方法＋标签索引＋经验内容<br/>输出已有标签中的关联建议、理由与划分缺口"]]
    CATALOG --> REVIEW[["AgentExecutor.run：复核与重组<br/>管理整合方法＋经验＋编目结果<br/>按需读取关联经验，输出复核结论与必要的重组方案"]]
    REVIEW --> DECISION{"复核结论"}

    DECISION -->|接受编目或已有获准重组方案| APPLY["程序校验后调用 graph 修改接口<br/>updateExperience／updateTagAssociations<br/>更新内容与实际拓扑"]
    DECISION -->|只需修正编目| REQUEUE["将当前经验连同修正意见重新入队"]
    DECISION -->|材料不足或触及硬边界| UNRESOLVED["记录具体缺口或冲突<br/>保留待处理事项"]
    REQUEUE --> QUEUE
    UNRESOLVED --> QUEUE
    APPLY --> IMPACT{"有实际影响需继续检查？"}
    IMPACT -->|是| AFFECTED["根据涉及的旧标签及实际变更<br/>将受影响经验入队"]
    AFFECTED --> QUEUE
    IMPACT -->|否| QUEUE
    APPLY -.->|操作失败| ERROR

    ENTRY -->|提交问题描述与参考目录| SEARCH[["AgentExecutor.run：检索<br/>检索方法＋项目背景＋问题＋参考目录＋标签索引<br/>通过 CLI 探索并提交经验条目与分析摘要"]]
    SEARCH --> SEARCHOK{"本次调用有成功提交的结果？"}
    SEARCHOK -->|会话失败或结束但未成功提交| ERROR
    SEARCHOK -->|是| RETURN

    SUMMARY --> RETURN
    PAUSE --> RETURN
    ERROR --> RETURN
    RETURN --> END((结束))

    classDef program fill:#eef2ff,stroke:#64748b,color:#0f172a
    classDef agent fill:#ecfdf5,stroke:#059669,color:#0f172a
    classDef cli fill:#fff7ed,stroke:#ea580c,color:#0f172a
    class IN,LOAD,ENTRY,FACTOK,CREATE,QUEUE,TAKE,DECISION,APPLY,IMPACT,AFFECTED,REQUEUE,UNRESOLVED,SUMMARY,PAUSE,SEARCHOK,ERROR,RETURN program
    class AUTHOR,CATALOG,REVIEW,SEARCH agent
    class TOOL cli
```

## 2. 为什么在这些位置调用模型

| 已明确的请求或阶段 | 调用前已经具备的信息 | 模型承担的判断 | 程序承担的操作 |
| --- | --- | --- | --- |
| 精确工具操作 | 操作名称、目标及参数 | 无需再解释操作意图 | 调用 graph／exp，执行格式与操作约束检查 |
| 经验化 | 全部迭代上下文、文件索引、项目背景及经验化方法 | 从输入材料中整理环境、背景、发生过程、有引用的结果，以及可编辑描述 | 接收候选文件，按格式读取，再调用创建工厂 |
| 编目 | 经验内容、给定标签索引及管理整合方法 | 选择相关标签和关系，说明理由，判断现有划分是否充分 | 提供图查询、经验读取能力，接收结构化建议 |
| 复核与重组 | 经验、编目建议、理由和可读取的关联经验 | 评价实际划分，必要时提出重组方案 | 校验可执行操作，应用修改并维护拓扑与队列 |
| 检索 | 问题描述、参考目录、标签索引及检索方法 | 理解问题，选择入口，根据经验判断相关性并继续探索 | 提供查询、文本和材料读取，返回最终结果 |

因此不是先收到一段任意信息，再决定“要不要 Agent”。请求入口已经确定业务；程序在该业务的既定位置调用模型承担语义判断。

## 3. 每个 AgentExecutor.run 内部的共同交互

图中四个调用使用同一套接入过程，区别在传入的职责方法、任务材料和输出要求：

1. 按项目的 harness 配置，由 `HarnessFactory` 取得配套的上下文适配器、执行接口和结果适配器。
2. 程序准备常驻内容：OpenLibr 系统提示词、当前职责方法、项目背景和当前可用工具说明；将该次任务、输入与输出要求组织为初始用户消息。
3. 上下文适配器转换为目标 harness 的原生形式，由执行接口运行。
4. 模型按需调用 CLI 工具。CLI 解析请求并调用同一套 graph／exp 能力，将数据或错误返回当前会话；这里是任务内的工具循环，不是创建新的业务阶段。
5. 模型通过结果提交 CLI 提交该阶段结果。CLI 按任务约定检查格式，不合法则直接报错给当前 Agent，不接收这份结果；Agent 可以在会话内修正后再次提交。合法时接收结果，使程序能够取得本次调用的成功提交。
6. 调用结束后，程序检查是否存在属于本次调用的成功提交。没有则返回未完成及相应错误，不能因为会话正常退出或最后回复“已完成”就继续业务。结果适配器读取的是 CLI 已接收的结果，而不是从最后一条自然语言回复中猜测输出。

编目和复核子调用同样必须成功提交，才沿图中的正常边继续。提交格式错误发生在 CLI 工具回路内；会话失败或结束时仍未成功提交，才走调用未完成出口。会话内的修正仍受任务预算约束，不额外调用一个核实 Agent。

具体输出文件名、CLI 命令名和各 harness 的原生载入方式尚未确定；不能把这些未定接口假定为已经实现。

## 4. 两条主线与修改边界

- **harness 交互线**负责把任务上下文送入模型，维持工具交互并收集该次结果。
- **CLI 工具线**提供确定性的 graph／exp 操作，可由外部直接调用，也可在 Agent 任务中调用。
- 编目先提出建议，再进入既定复核。程序在允许的位置应用修改，不把模型提出的建议直接等同于写入成功。
- 检索在一个任务内循环探索，最后返回条目与分析摘要，不自动写入知识库。
- 结果格式由提交 CLI 检查，错误直接返回当前 Agent；调用结束后的检查是本次结果是否成功提交，不是重新做一轮格式检查。语义复核仅指图中已经定义的业务职责，不增加通用自检 Agent。
- 需要尚未定义的 graph 修改操作时记录未完成，不假定已存在相应 CLI 命令。队列为空也不能抹去已有的缺口或阻塞。

相关设计：[动态流程](DYNAMIC-WORKFLOWS.md)、[上下文装配](CONTEXT-ASSEMBLY.md)、[类模型](CLASS-MODEL.md)、[经验内容组织](EXPERIENCE-CONTENT.md)。

## 5. 提交错误与调用未完成

| 情况 | 处理位置 | 含义 |
| --- | --- | --- |
| 提交的内容格式错误 | 提交 CLI | 拒绝接收，错误返回当前 Agent；不因此自动结束会话 |
| 提交报错后会话结束，仍无成功提交 | 程序的调用完成检查 | 本次调用未完成，不能推进下一业务步骤 |
| 会话失败或正常结束，但根本没有提交 | 程序的调用完成检查 | 本次调用未完成；不能把正常退出当作成功交付 |
| 已由 CLI 成功接收本次结果 | 程序的业务流程 | 按原有业务顺序消费结果；接收不等于直接批准 graph 修改 |

运行状态和提交状态应分别保留。成功提交后又发生运行异常是另一种组合情况，不称为格式错误；是否继续消费该结果的策略尚需确定。成功提交必须属于本次调用，不能以历史结果文件的存在代替。
