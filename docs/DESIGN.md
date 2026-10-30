# OpenLibr：系统如何工作

**从这份文档开始阅读。** 当前设计只有三个主文件：

第一次先看第 1 节原则、3.3 更新与整理活动图及其转换条件，状态拓扑见 3.5；检索流程见第 5 节。需要实现细节时再查 DATA、AGENT。第 8 节统一说明全局配置、资源与运行记录，区分已实现设施、已接入业务和仍未实现的预算、事务与恢复；第 9 节是合并核对记录。

| 文档 | 回答的问题 |
| --- | --- |
| **本文** | 系统原则与控制流，以及全局配置、资源、日志和运行状态 |
| [数据结构与经验文件](DATA.md) | Tag、Exp、Graph 的类图、接口、JSON 和材料目录怎样组织 |
| [Agent、Harness 与 CLI 交互](AGENT.md) | 上下文如何进入 harness，模型如何使用工具和提交结果，调用如何消费全局设施 |

文献证据在 [research/](research/)，背景及不宜混入当前设计的材料在 [others/](others/README.md)。本文区分已确认规则与待定实现；设计不等于已经实现的代码。合并前检查点为 `eaa756f`，旧文档去向见本文末尾。

## 1. 已确认的设计原则

### 1.1 事实优先，派生解释后置

派生经验是管理员根据事实、标签和世界知识作出的**事后解释**，不是等待检索命中的标准答案。它可以解释关系、提出原因和模型，也可以修订或删除，但不能用来裁定本轮事实应该如何划分。

事实贴标签、质疑、扩展问题范围和 tag 重组阶段，管理员只读取事实经验。禁止材料包括派生正文、标题、cue、摘要、转述及含这些内容的旧会话；不能换成一份摘要后继续充当分类准则。

回答需要回溯事实的条件、结果和关系怎样形成当前认识，而不是把旧解释宣布为早已存在的答案。事后解释不能把原记录中的失败、未知或偶然改写成当时已知、必然成立的结论。

这不要求模型没有世界知识，也不禁止检索使用派生线索。限制的是旧派生在本轮标签组织中的地位。事实经验的可编辑结论仍是认识，不等同于 fact.jsonl 中的固定事实与依据。

### 1.2 一个网络，一种范围递归

标签和经验属于同一网络。概念上经验连接多个标签；程序采用两类节点的二分关联，同类节点不直接连边。Tag 只有名称，范围由实际事实关联体现，不靠自带定义、边界或别名列表裁定。

递归只用于**重组前的问题范围发现**：标记问题 tag，沿事实邻接扩展待查事实；不边检查边重组，也不在候选 B、D 间反复改写。后续内容修改不自动重开本轮发现范围。

目录、树和局部谱系是阅读视图，不是知识唯一合法的形态。同一经验可以通过多条有依据的路径发现，不因一个树视图只能指定一个父节点就删除其他联系。

无法贴标签可能因为缺少区别、旧组过宽或混杂、条件或关联角色不足、并行问题框架，或者记录本身不充分；不能一律自动增加标签。新的划分应改变事实的发现、区分或使用方式，不以穷尽正文或为每篇文档增加名字为目标。

### 1.3 两类经验的更新顺序

- **派生经验**：tag 重组后才加载；先修正、补充、新建或删除内容，再为保留条目贴标签。
- **事实经验**：先贴更新后的标签，再修改 title、cue 和 conclusion；固定事实及依据不变，不能整体删除。

两类都使用相同标签关联，不意味着可以采用相同的无顺序编辑过程。

### 1.4 程序与模型的责任

模型承担语义判断；程序负责可确定执行的操作、阶段顺序、读取范围、队列去重和实际结果。提出建议不等于已经写入，进程退出不等于成功交付。

结果格式由**提交 CLI 当场检查**，错误直接返回当前 Agent。会话结束后的问题是“本次有没有成功提交”，不是追加一轮 LLM 自检。cue 是可编辑内容，不单设 LLM 核实流程。

## 2. 产品目标、职责与用例

### 2.1 核心需求

OpenLibr 由软件和内部图书管理员 Agent 共同构成，主要服务外部工作 Agent，人类也可使用。

| 需求 | 产品行为 |
| --- | --- |
| R-01 归纳外界信息 | 接收成功、失败、过程、观察、文档和零散经验；保留条件与来源，信息不足时不强行生成普遍方法 |
| R-02 找到问题需要的知识 | 支持自然语言问题、目标和约束，找回方法、反例和限制；继续查找而非停在第一次相似结果，返回定位和适用性 |
| R-03 整合而非只追加 | 新事实可以要求重新划分，后置解释可以修订、增删；重复、条件差异和冲突不能靠盲目新增或删除一方解决 |
| R-04 管理员是内部职责 | 参与知识存取、归纳和组织；程序执行确定性操作，模型处理理解和判断，不把内部职责推给调用方 |
| R-05 面向 Agent | 常规管理能力可通过 CLI 调用，返回明确结果；改进要体现为实际组织、发现和使用效果，而非条目数或提示词数量 |

成功与失败具有同等入口。一次成功不能直接推广为普遍规律，一次失败也不能当成方法无效。观察、解释和可推广限制分开；外界信息不意味着第一版接入所有文件类型或无限量采集。

### 2.2 角色与边界

- **调用方**提供问题、材料和已知结果，并决定如何用于外部行动。
- **管理员**参与归纳、组织和查找，判断条件、关系与适用性，不接管调用方的实际任务。
- **软件**准确落实操作、维护引用和拓扑，报告实际完成、失败、暂停和未完成事项。

“管理员是产品内部 Agent”和“它是知识管理子系统的 Actor”不矛盾。Actor 身份取决于建模主体，不表示必须是人类或外部进程；也不规定 Agent 数量和常驻方式。

精确操作只授权给定范围，不能借此改写其他经验。检索不自动授予写入权限。事实记录固定，派生可删改；关系调整仍需处理引用影响。

### 2.3 对外用例

四个用例可独立发起，不构成所有请求都必须经过的流水线：提交信息并归纳、按问题查找、知识 CRUD、指定范围整理。

提交信息并归纳、指定范围整理采用第 3 节的更新流程；按问题查找采用第 5 节的检索流程；精确 CRUD 按 DATA 中的操作契约执行。

| 用例 | 输入与结果 | 例子 |
| --- | --- | --- |
| UC-01 提交信息并归纳 | 输入外界信息及条件、过程、来源；形成可定位事实和必要后置认识，报告缺口 | 优化失败成为有限条件下的事实与后续解释，不只追加孤立日志 |
| UC-02 按问题查找 | 输入问题、目标、环境和已尝试方法；返回条目、依据及适用性，没有合适内容时说明 | 同时找回某方法和相关失败记录，让调用方判断当前情形 |
| UC-03 知识 CRUD | 指定内容或组织对象，单项或批量执行允许操作；返回实际结果，不暗中扩大范围 | 修改某事实的可编辑描述并维持引用，不借此改固定事实 |
| UC-04 整理知识 | 指定范围和目标，经事实范围发现后重组并维护内容；保留条件、区别与未解冲突 | 将同一问题的多次记录联系起来，而非删除不符合旧解释的一方 |

```mermaid
usecase-beta
direction LR
accTitle: 知识管理子系统用例图
accDescr: 调用方与内部图书管理员是知识管理子系统的 Actor，产品整体包含管理员及该子系统。
actor Caller("知识使用方")
actor Librarian("图书管理员")
systemBoundary KnowledgeManagement["知识管理子系统"]
    Ingest("UC-01 提交信息并归纳")
    Retrieve("UC-02 按问题查找知识")
    Manage("UC-03 知识 CRUD")
    Organize("UC-04 整理知识")
end
Caller -- Ingest
Caller -- Retrieve
Caller -- Manage
Caller -- Organize
Librarian -- Ingest
Librarian -- Retrieve
Librarian -- Manage
Librarian -- Organize
```

CRUD 指允许对象与范围内的操作，不取消事实不可整体删除的规则。归纳可能涉及整理，但不因底层会 CRUD 就把所有用例连成强制包含关系。“查找—外部使用—提交结果”是跨系统的闭环，不是库内三个必经步骤。

同一用例可由调用方与管理员共同参与；连线不表示他们执行相同工作。即使二者都由 Agent 承担，也不因此合并职责。

## 3. 更新流程：先发现范围，再重组和解释

### 3.1 业务活动及其约束

控制流由 3.3 的活动图定义：活动之间有带条件的转换，范围发现有循环，失败与未完成有退出路径。下表说明各活动所需的材料、职责和结果。

新输入先整理为事实记录和初始可编辑描述，按 DATA 文档写入 fact.jsonl，依据内容内嵌固定事实；派生写入 deriv.jsonl。两类共同继承 Experience 的 id、title、cue、conclusion 和标签关联，不单列扩展思考；派生子类以 desc 自由展开理解。也可以从已有事实发起整理，跳过输入准备。

业务状态按承担任务的 Agent 合并：初始化经验包含事实整理与暂定标签；经验质疑由同一 Agent 持续处理 CLI 返回的待判断经验；先验知识重组包含标签重组与派生内容维护；经验再标签化包含派生标签与事实新标签；最后保留事实描述维护状态。下表描述状态内活动，不表示每项活动都启动新的 Agent。

| 活动 | 所需材料 | 任务及结果 |
| --- | --- | --- |
| 事实贴标签 | 当前事实、现有标签和事实关联 | 提出暂定标签及关系理由，由程序应用 |
| 质疑当前事实 | 当前事实和不变的既有组织 | 同一 Agent 逐项提交问题 tag，CLI 消费后返回下一条事实或本轮工作已完成 |
| 扩展问题范围 | 有效质疑结果、新标记 tag 的事实邻接 | 程序记已查、扩大标记，未查且未入队的事实去重入队 |
| 出队 | 去重队列及已查集合 | 有待查时取下一事实，返回质疑活动；执行受全局预算门禁约束 |
| tag 重组 | 闭合范围内的事实、标记集合与硬边界 | 检查完成后重组标签，或确认无需改组；仍不可见派生 |
| 派生内容维护 | 此时首次加载相关旧派生，附事实与重组结果 | 修正、补充、新建或删除内容 |
| 派生贴标签 | 已维护的保留及新建派生内容、新组织 | 内容维护后再更新关联；删除的派生不再贴标签 |
| 事实贴新标签 | 受影响事实及新组织 | 先更新事实标签关联 |
| 事实描述维护 | 已贴新标签的事实、必要后置认识 | 后修改共有可编辑字段；固定事实及依据不变 |

标记为空时可以确认无需实际重组，之后仍可根据新事实判断是否需要更新解释。派生与事实的后置维护不倒回本轮问题范围发现；新问题可留为后续工作。

派生不是低价值内容，而是后置解释。相关派生的索引和迁移信息可以由程序保存，但从事实初步贴标签到 tag 重组完成，均不向管理员展示派生内容或摘要。程序初始化完整 graph 不等于模型获得完整库。

### 3.2 事实队列如何终止

本轮程序保存问题标签集合、待查事实集合、已成功检查记录，不增加 Tag 的问题标志、版本或自判断成员。

1. 问题标记只增加；旧组织和事实在问题范围发现循环中不改写。
2. 一个 tag 第一次被标记时，只加入相关的未查事实；待查项不重复加入。
3. 一条事实的判断经 CLI 校验且被程序成功消费后即记为已查；入口事实也计入，不等待整个质疑 Agent 会话退出。
4. 质疑根据这条事实与固定旧组织发现更多问题；综合整批材料如何改组，只能在范围检查完成后决定。
5. 未成功提交或未消费的当前项不能算已检查。后续调用失败或预算阻塞不抹掉此前已消费的判断，范围未闭合时不提前重组。

调用任务及派生权限见 [AGENT 3.6](AGENT.md#36-逐调用的任务与-cli-契约)。程序启动一个质疑 Agent，提供入口事实 ID；Agent 通过 CLI 按需查询并提交当前判断。CLI 在同次提交响应中返回下一条待判断事实或工作完成，新增标记、去重、已查记录和出队由程序完成。队列清空后还须确认本状态工作完成且 Agent 正常结束，才进入先验知识重组。

例如，e1 连 a、b，e2 连 b、c，e3 连 c：

| 操作 | 标记 tag | 待查 | 已查 |
| --- | --- | --- | --- |
| 入口 e1 质疑 a、b | a、b | e2 | e1 |
| e2 进一步质疑 c | a、b、c | e3 | e1、e2 |
| e3 无更多问题 | a、b、c | 空 | e1、e2、e3 |

期间没有 A→B、C→D 的实际重组，因此 e1 不会因为已经改变的候选而再次入队。有限集合、单调标记和事实去重使范围遍历可结束；它不保证模型没有漏判。

这取代了边检查边重组、候选往返和事后复查整个范围的旧方案。预算不足会阻塞当前处理，不证明范围已经闭合；若因此结束本轮，则报告未完成。

### 3.3 更新与整理活动图

本图定义更新与整理的 Agent 状态、状态内循环及转换条件。每个绿色节点对应承担该状态的 Agent；经验质疑循环返回同一会话，不启动新 Agent。状态内提交可即时消费，跨状态推进则要求本状态工作已由 CLI 确认完成且 Agent 正常结束。工具往返和错误处理见 AGENT。

```mermaid
flowchart TB
    S((更新或整理请求)) --> CONFIG["加载或创建 Config<br/>取得资源位置与环境设置"]
    CONFIG --> INPUT["取得项目位置与处理范围<br/>加载经验与 graph"]
    INPUT --> INIT[["初始化经验：同一 Agent<br/>整理输入事实并贴暂定标签<br/>已有事实跳过创建；派生禁读"]]
    INIT -->|本状态工作完成且会话正常结束| CURRENT["固定旧组织，将入口事实作为当前项"]
    CURRENT --> QUESTION[["经验质疑：同一 Agent<br/>查询当前经验并提交判断；派生禁读"]]
    QUESTION -->|CLI 接收当前判断| MARK["即时消费：记已查、求新增标记<br/>相关未查事实去重入队"]
    MARK --> QUEUE{"是否还有待查事实"}
    QUEUE -->|有待查| TAKE["CLI 响应返回下一经验"]
    TAKE -->|原 Agent 继续判断| QUESTION
    QUEUE -->|均已检查| DONE["CLI 响应本状态工作完成"]
    DONE -->|会话正常结束| PRIOR[["先验知识重组：同一 Agent<br/>先重组标签，提交应用后开放派生<br/>再维护派生内容"]]
    PRIOR -->|本状态工作完成且会话正常结束| RETAG[["经验再标签化：同一 Agent<br/>先为派生贴标签，再为事实贴新标签"]]
    RETAG -->|本状态工作完成且会话正常结束| FACTUAL_DESC[["事实描述维护<br/>修改共有可编辑字段，固定事实不变"]]
    FACTUAL_DESC -->|本状态工作完成且会话正常结束| RETURN["返回实际结果与未完成事项"]
    QUESTION -.->|会话失败或提前结束| STOP["保留已消费结果与未完成工作"]
    PRIOR -.->|受阻或未完成| STOP
    STOP --> RETURN
    RETURN --> END((结束))
    classDef agent fill:#ecfdf5,stroke:#059669,color:#0f172a
    class INIT,QUESTION,PRIOR,RETAG,FACTUAL_DESC agent
```

状态内的合法提交由 CLI 即时校验并交程序消费，响应可携带下一对象或下一阶段。跨状态边要求完整的状态完成记录和正常会话结果，不能把任意一次中间提交当作状态完成。后续失败不自动回滚已应用结果；图不重复画每个状态的同一错误出口。无需实际改组时确认旧组织不变，重组受阻时不能进入派生内容维护。

预算门禁作用于所有活动和处理阶段，不属于队列判断的分支。任意位置发生预算不足时暂停当前处理并记录阻塞，具体规则见 6.1。

### 3.4 更新交互时序

每个业务状态启动承担该状态的 Agent，同一状态内的阶段和对象循环保持原会话。程序提供任务和对象定位，知识通过 CLI 查询；CLI 负责格式说明、校验和向业务状态处理转交提交，并在响应中返回后续工作。预算门禁覆盖整个交互。图中省略重复查询，不在结束后追加 LLM 自检。

控制面是本次运行的唯一状态持有者，保存当前 activity／action、工作项、队列与已查记录、阶段权限和状态完成记录；知识正文与关联仍由存储层持有。Agent 不保存或自行推进这些状态，只通过 CLI 取任务、读取允许的数据并提交当前结果。控制面在可响应的请求路径内完成校验、消费和下一步选择，不等待会话退出；职责、命令与回执契约见 3.7。

```mermaid
sequenceDiagram
    actor U as 调用方
    participant P as 程序编排
    participant A as 管理员
    participant C as 查询与提交 CLI
    participant G as graph／经验存储
    U->>P: 已准备事实或迭代材料
    Note over P,A: A 表示当前状态 Agent；切换业务状态才启动下一 Agent
    P->>A: 初始化经验：整理输入并贴暂定标签；派生禁读
    A->>C: task --get 与 seek 查询任务、允许材料与提交格式
    C-->>A: 任务定位、阶段过滤后的数据或不可见说明
    opt 新输入需要创建事实
        A->>C: task --set 提交事实候选
        C->>P: 校验通过，消费输入提交
        P->>G: 创建事实
        P-->>C: 事实 ID 与后续贴标签任务
        C-->>A: 返回事实 ID，原 Agent 继续
    end
    A->>C: seek 查询标签，task --set 提交暂定关联
    C->>P: 校验通过，消费关联提交
    P->>G: 应用初始事实关联
    P-->>C: 初始化工作已完成
    C-->>A: 当前状态工作完成
    A-->>P: 会话正常结束
    P->>P: 固定旧组织
    P->>A: 经验质疑：入口事实 ID；派生禁读
    loop 同一 Agent 持续判断当前经验
        A->>C: task --get／seek 取当前工作项、允许材料与提交格式
        C-->>A: 工作项、可读数据或不可见说明
        A->>C: seek 查询后 task --set 提交当前判断
        C->>P: 校验当前项与提交内容
        alt 格式、工作项或动作不符
            P-->>C: 拒绝，不消费、不推进
            C-->>A: 具体错误，当前工作项仍待提交
        else 本次提交有效
            P->>P: 记已查、求新增标记并去重入队
            alt 有待查事实
                P-->>C: 取出下一待判断事实
                C-->>A: 提交结果及下一事实，原 Agent 继续
            else 队列为空
                P-->>C: 本轮质疑工作已完成
                C-->>A: 没有下一事实，当前状态工作完成
            end
        end
    end
    A-->>P: 会话结束及执行状态
    alt 范围未闭合、当前项未提交或会话异常
        P-->>U: 保留未完成状态，不重组
    else 范围检查完成
        P->>A: 先验知识重组：先重组标签，再维护派生内容
        Note over A,C: 当前为标签重组阶段，派生仍禁读
        A->>C: 查询事实，提交重组或无需改组结果
        C->>P: 校验通过，消费重组结果
        P->>G: 应用重组或确认组织不变
        alt 重组受阻
            P-->>U: 保留冲突，不继续后置维护
        else 重组完成或确认无需改组
            P->>P: 切换到派生内容维护阶段，开放派生读取
            P-->>C: 重组结果及同一 Agent 的后续维护任务
            C-->>A: 当前阶段完成，可查询并维护派生
            A->>C: 按需查询相关派生与事实
            C->>G: 按当前阶段权限读取
            G-->>C: 查询结果
            C-->>A: 查询结果
            A->>C: 提交派生内容修改、增删
            C->>P: 校验通过，消费内容提交
            P->>G: 先应用派生内容
            P-->>C: 先验知识重组工作已完成
            C-->>A: 当前状态工作完成
            A-->>P: 会话正常结束
            P->>A: 经验再标签化：先派生关联，再事实关联
            A->>C: 按需查询并提交派生标签
            C->>P: 校验通过，消费派生关联提交
            P->>G: 后应用派生关联
            P-->>C: 事实关联任务与对象
            C-->>A: 派生关联完成，原 Agent 继续事实关联
            A->>C: 查询事实与新组织，提交事实新标签
            C->>P: 校验通过，消费事实关联提交
            P->>G: 先应用事实关联
            P-->>C: 再标签化工作已完成
            C-->>A: 当前状态工作完成
            A-->>P: 会话正常结束
            P->>A: 事实描述维护任务与对象
            A->>C: 按需查询并提交可编辑描述
            C->>P: 校验通过，消费描述提交
            P->>G: 后更新共有可编辑字段，固定事实及依据不变
            P-->>C: 描述维护工作已完成
            C-->>A: 当前状态工作完成
            A-->>P: 会话正常结束
            P-->>U: 完成情况及未解决事项
        end
    end
```

标签重组及后置内容维护需保持引用可用。旧标签清理时机、跨文件一致发布和恢复协议尚未确定，不能把这个时序视为已经实现的事务系统。

### 3.5 更新与整理状态图及日志快照

一次更新或整理运行对应一份持久日志和一份临时 `state.json`。每个业务状态由一个 Agent 承担，同一 Agent 在状态内部完成多个阶段或逐项判断；阶段切换与 CLI 返回下一对象不重建 Agent。日志保存事件历史，状态文件保存最近快照。`openlibr/logging.py` 已实现运行记录和执行描述校验；`workflows/` 已实现五个业务状态、状态内 CLI 即时消费、跨状态完成检查及实时任务消费日志。预算门禁、跨文件事务和进程重启后的恢复仍未实现。全局运行记录设施见第 8 节。

状态拓扑只包含承担业务职责的状态。快照用 `activity` 标明当前或最后停留的业务状态，`action` 标明状态内阶段；`status` 是执行描述，不是业务状态。succeeded、incomplete、failed、cancelled 描述运行如何结束，不作为转换目标。准备、等待 Agent、消费和应用结果等细节可放在 current 元数据中，HarnessRuntime.status 则描述当前 Agent 调用的执行情况。

```mermaid
stateDiagram-v2
    [*] --> initialize_experience
    state "初始化经验" as initialize_experience
    state "经验质疑" as question_experiences
    state "先验知识重组" as reorganize_prior
    state "经验再标签化" as retag_experiences
    state "事实描述维护" as edit_facts

    initialize_experience : 整理输入事实，再判定暂定标签
    question_experiences : 内部循环：判断、提交、CLI 返回下一经验
    reorganize_prior : 先重组标签，应用后开放派生，再维护内容
    retag_experiences : 先判定派生标签，再判定事实新标签

    initialize_experience --> question_experiences : 初始化已完成且会话正常结束
    question_experiences --> reorganize_prior : 队列为空、本状态工作完成且会话正常结束
    reorganize_prior --> retag_experiences : 标签与内容重组完成且会话正常结束
    retag_experiences --> edit_facts : 两类关联已应用且会话正常结束
    edit_facts --> [*] : 描述维护完成且会话正常结束

    note right of question_experiences : 预算门禁作用于所有状态；阻塞不改变业务状态
```

question_experiences 的循环是同一 Agent 内部的 CLI 往返，不是业务状态的退出和重新进入。Agent 提交当前判断，CLI 即时消费并返回下一经验，原 Agent 继续；activity、invocationId、sessionID 和状态进入时间在整个质疑状态内保持不变。循环拓扑在 3.3 活动图展开，状态图用内部行为表示，避免把自环误解为启动新 Agent。

`state_advanced` 记录本身没有 invocation：在下一状态真正启动 Agent 前，`current.invocationId` 为空；下一状态启动后才分配新的 invocation ID 和状态进入时间。任务消费在 CLI 请求路径内实时写入日志，不等待会话退出。`scopeIteration` 等于本次成功消费的质疑判断数，即 `checkedFactCount`，不是遍历轮次。

先验知识重组内部先执行 reorganize_tags，派生禁读；CLI 确认重组已应用或无需改组后，才切换到 edit_derived 并开放派生读取。同一 Agent 继续查询和维护派生内容，不能凭自行修改命令参数提早取得权限，也不能在读到派生后回退重做标签重组。经验再标签化内部先完成派生关联，再完成事实关联；这些都是 action 的变化。

监控同时记录状态进入时间、阶段开始时间、当前经验开始时间和循环进度。质疑循环换对象时只更新当前经验、对象计时和计数，不重置状态计时或调用 ID。因而可以区分同一 Agent 正在处理下一经验，还是仍等待当前经验。具体元数据示意见 8.4。

预算门禁独立于图中的业务转换，按 6.1 的全程规则执行。阻塞时保留当前业务状态和处理阶段，通过 reason 说明预算不足。任一业务状态都可能提前结束运行；结束时保留最后的 activity／action，记录相应执行描述和原因，不跳到一个名为“失败”或“未完成”的业务状态。

| status 执行描述 | 含义 |
| --- | --- |
| initializing | 已取得本次运行所有权，正在建立日志、状态和业务资源；Config 加载失败时尚不能保证存在日志 |
| running | 正在装配、调用 Agent、执行程序操作或应用结果；活动中等待提交也属于运行中 |
| finalizing | 已停止发起新动作，正在关闭通道、回收执行资源并整理最终结果；此时不能提前报告成功 |
| succeeded | 入口要求的业务动作确已完成；需要写入的结果已经实际应用，不只是模型运行成功或收到回执 |
| incomplete | 本轮已决定结束且仍有工作未完成，例如无成功提交、范围未闭合或预算阻塞后结束；保留原因，不执行后续业务活动 |
| failed | 配置后的初始化、调用、存储、记录或收尾发生执行错误；保留失败活动及原因 |
| cancelled | 取消请求已经被落实，运行中的动作已停止；若回收本身失败则报告 failed |

强制终止、断电等异常不一定有机会写结束描述；遗留的 running 不能被当成“进程仍活着”。`state.json` 的存在、更新时间或 PID 都不能单独作为活性证明。日志／状态是观测记录，不保证和知识库写入跨文件原子提交。

### 3.6 业务状态与处理阶段的观测对应

日志与 state.json 记录 Agent 状态、内部阶段及当前处理对象。状态内的合法提交即时消费，跨状态转换则检查状态工作完成记录和会话执行结果。

下表中的 activity 对应 3.5 的更新／整理业务状态；action 在同一业务状态内变化。这些 activity／action 已由控制面和 runner 实际发布。检索只观测 `compose_answer`；`locate_entry`、`explore` 是同一 Agent 的认知方法，不是独立控制面任务。不规定每个状态必须新增一个类。

| activity 建议值 | 同一 Agent 内的 action 阶段与完成条件 |
| --- | --- |
| initialize_experience | prepare_input → tag_fact；已有事实跳过创建，暂定关联应用且会话正常结束后完成 |
| question_experiences | judge_current，包含判断、提交和获取下一项的内部循环；队列已空、CLI 确认工作完成且会话正常结束后完成 |
| reorganize_prior | reorganize_tags → edit_derived；标签重组应用后才开放派生，相关内容维护完成且会话正常结束后完成 |
| retag_experiences | tag_derived → tag_facts；派生关联、事实关联依次应用且会话正常结束后完成 |
| edit_facts | edit_description；共有可编辑字段应用且会话正常结束后完成，固定事实及依据不变 |

action 表达同一状态中的任务阶段；current 可另记 preparing、waiting_agent、consuming_result、updating_queue 等当前处理情况。提交格式修正留在原会话和当前工作项，不因无效提交推进阶段、计数或队列。

状态、阶段和对象的耗时分别统计。同一 Agent 内换阶段只更新阶段开始时间，换经验只更新对象开始时间及循环计数；仅跨业务状态启动新 Agent 时更新调用 ID 和状态进入时间。CLI 消费当前判断与选择下一对象时，一致发布本项消费结果和下一工作项，避免重复提交造成重复入队或连续弹出多项。本次进程内按 taskId 缓存重复提交回执已实现；持久恢复协议仍待实现。

会话失败、取消、提前结束或显式结束本轮时，保留最后的业务状态和阶段，完成必要收尾并记录执行描述。已经消费的判断、已应用修改和回执保留，当前未完成项不能记为已查，不自动回滚或重放。预算不足先阻塞当前处理，不自动结束。普通日志和模型文本不决定状态完成；先验重组及后置维护不返回本轮经验质疑。

临时状态只记录当前活动、工作项和计数，不承担完整标记集合、队列、已查记录或回执的恢复存储。v1 不自动恢复运行中断：进程结束后队列和已查集合丢失，已应用的知识修改保留，下次运行从当前图重新开始；持久检查点、写入事务和事件重放留待后续，不能凭 state.json 自动续跑。

### 3.7 控制面与命令行契约（已实现；恢复与事务除外）

控制面是 `workflows/` 中的业务编排，不是第二个知识库，也不是 harness。它由主程序持有，保存本次业务运行的状态和进度，经 storage 读写知识。Agent 由主程序启动，通过本机 CLI 读取主程序中的数据、领取任务和提交答案；CLI 不自行保存业务状态，也不推进队列。

| 职责 | 控制面（主程序）负责 | 不负责 |
| --- | --- | --- |
| 状态所有权 | activity／action、当前任务、队列、已查集合、完成记录、阶段权限 | 不把 state.json 当状态源；不从模型文本推断完成 |
| 任务分发 | `task --get` 返回当前任务与提交格式，`task --set` 成功后返回下一任务或完成 | 不要求 Agent 保存队列，不让 CLI 自行推进 |
| 知识读取 | `seek` 只读，按请求时的阶段过滤后交给 storage | 不改状态、不预拼材料包、不接受放宽范围的参数 |
| 提交处理 | 核对当前任务与格式，应用修改，消费并选择下一任务 | 不把业务修改放进纯 validator，不等会话结束后才消费 |

命令行分为两类：查询命令不改变状态；任务命令通过传输 taskId 定位主程序内存中的任务。新提交必须匹配当前任务，旧任务的相同提交只重放缓存回执，不消费当前任务。二者都通过本次调用的本机回环通道访问主程序，并使用现有调用凭据。查询的“静态”指不改状态，不是绕过阶段权限；实现上 `seek` 是只读路由，`task` 是状态路由。workflow 使用独立的 WorkflowChannel 提供这些路由，复用 `OPENLIBR_SUBMISSION_URL`、`OPENLIBR_SUBMISSION_TOKEN`、`OPENLIBR_INVOCATION_ID` 的环境变量命名；它不是通用 SubmissionChannel，也不保存通用提交回执。runner 设置 AgentInvocation.requireSubmission=false 只关闭通用 submit 回执要求，不表示业务不需要提交；跨状态成功由 Runtime status 为 succeeded 且 `stateComplete` 共同检查。

| 命令 | 性质 | 用途 | 返回 |
| --- | --- | --- | --- |
| `python -m openlibr seek --tags` | 只读 | 全部 tag | 文本，一行一个 tag |
| `python -m openlibr seek --tags TAG` | 只读 | 该 tag 关联的 exp | 文本，每行 id、title、cue；禁读阶段过滤派生 |
| `python -m openlibr seek --exp EXP-ID` | 只读 | 单个 exp | 该经验的文本渲染；禁读阶段拒绝派生 |
| `python -m openlibr task --get` | 只读 | 当前任务 | 平实文本：任务、对象、说明与提交方式；无任务时告知完成或阻塞 |
| `python -m openlibr task --set "<json>"` | 写 | 提交当前任务答案 | 文本：是否有效；有效则附下一任务或完成 |

`seek` 不提供解除派生禁读或扩大范围的参数。禁读阶段由主程序裁掉派生正文、标题、cue、摘要和转述；拒绝信息也不能回显。`seek --tags TAG` 返回 title、cue 时同样按阶段过滤，不能先返回再让 Agent 忽略。`seek --exp` 只输出经验文本，不另附结构化依据字段；文本渲染沿用 DATA 的 `toText`。

CLI 返回给终端的内容不做 JSON：查询与任务用平实文本、Markdown 或 YAML，`config`、`chat`、`submit`、`add`、`ask` 的结果用 YAML，采用规整缩进。JSON 只用于声明或解释提交格式的示例，并须与实际输出分开标注。提交答案本身仍为 JSON；本机回环 HTTP 的请求／响应、JSONL、日志和 `config.json` 的格式不变。`ask` 的 `abstract`／`reference` 以 YAML 输出，内部 `compose_answer` 的提交使用相同字段结构的 JSON。CLI 在 cli/main.py 内直接使用 PyYAML 的 safe_dump 输出，任务文本由 workflows/channel.py 的接口格式化函数组织；controller 不依赖 YAML，不另设根目录输出模块。PyYAML 为正式运行时依赖。

检索复用同一控制面：`task --get` 返回 `answer_question / compose_answer`；`seek` 只读；`task --set` 只提交一次最终 `abstract`／`reference` 回答。`locate_entry`、`explore`、`compose_answer` 表示同一 Agent 的认知方法顺序，不是三个可分别提交的控制面任务，也不要求中间提交。检索没有队列，完成一次有效提交后即告知任务完成。

`task --get` 的常规输出用 YAML 组织；JSON 只出现在明确标注的提交格式示例中，例如：

```yaml
任务:
  activity: question_experiences
  action: judge_current
  item: exp-example
说明: 判断该事实是否需要新增问题 tag。
提交格式（task --set 使用 JSON）:
  {"questionTags": [{"tag": "packing", "reason": "该事实涉及打包条件"}]}
```

只有需要说明提交结构时才在文本中附 JSON 示例；没有额外格式要求时不重复 schema。`task --set` 只发送答案本身，不重复携带 activity／action／item：

```json
{"questionTags": [{"tag": "packing", "reason": "该事实涉及打包条件"}]}
```

主程序按 CLI 携带的 taskId 绑定请求；成功后应用修改，并用文本返回下一任务（格式同 `task --get`）或告知任务完成。失败时返回可修正的错误文本，当前任务不变，例如“无效：questionTags 必须是数组”。

各 action 的答案字段（按当前控制面实现；提交始终是 JSON 对象）：

| action | 必要字段与类型 | 应用 |
| --- | --- | --- |
| prepare_input | `facts`：非空 `FactInput[]` | 创建事实，返回新 id 与 tag_fact |
| tag_fact | `expId`：string（必须等于当前对象）；`connect`：可省略的 `Association[]` | 应用入口事实的暂定关联 |
| judge_current | `questionTags`：`{tag: string, reason: string}[]`，可为空 | 记已查、求新增标记并入队 |
| reorganize_tags | 二选一：`noChange: true`，或非空 `changes: Change[]` | 应用标签重组 |
| edit_derived | 可选 `create: DerivedCreate[]`、`update: {expId: string, patch: DescPatch}[]`、`delete: string[]` | 先维护派生内容 |
| tag_derived | `changes: Change[]` | 后应用派生关联 |
| tag_facts | `changes: Change[]` | 先应用事实关联 |
| edit_description | `changes: {expId: string, patch: FactPatch}[]` | 后更新共有可编辑字段，固定事实及依据不变 |
| compose_answer | `abstract: string`；`reference: {id: string, title: string, cue: string}[]` | 提交检索结果，与 ask 输出结构一致 |

嵌套类型：

- `FactInput`：可选 `id: string`；必需 `title: string`；可选 `cue`、`conclusion: string`；可选 `tagAsso`（新事实只能为空数组）；必需 `facts`：`{environment: string[], background: string, process: string, results: [string, Reference[]][]}`。
- `Reference`：`{source: nonempty string, content: string, lines?: [positive int, positive int]}`。
- `Association`：`{tag: nonempty string, relation: "Dependency"|"Association"|"Aggregation"|"Composition"|"Generalization"|"Realization", reason: string}`。
- `Change`：`{expId: nonempty string, detach?: string[], connect?: Association[], revise?: Association[]}`。
- `DerivedCreate`：可选 `id`；必需 `title`；可选 `cue`、`conclusion`、`desc`（均为 string）；可选 `tagAsso`（本阶段只能为空数组）。
- `DescPatch`：`{title?, cue?, conclusion?, desc?}`，值均为 string。
- `FactPatch`：`{title?, cue?, conclusion?}`，值均为 string。

空数组规则：`judge_current.questionTags`、`tag_derived`／`tag_facts`／`edit_description` 的 `changes`、`edit_derived` 的 `create`／`update`／`delete` 允许为空；`prepare_input.facts` 与 `reorganize_tags.changes` 必须非空，无需改组时提交 `noChange:true`。

`detach`、`connect`、`revise` 的字段和校验按 DATA 的关联操作；`prepare_input` 按 fact.jsonl 的记录契约，固定事实及依据内嵌 JSON；派生正文为 desc 文本。检索提交与 ask 返回统一使用 abstract、reference，具体见 5.4；不另加 answer、references 或 uncovered 字段。

提交格式没有独立的 JSON Schema 文件，也不是由某一处机器可读定义生成的统一 schema。当前可执行的约束分散在：本节 action 字段表与 5.4 的检索结构；DATA 第 2—5 节的数据与补丁约束；`workflows/controller.py` 的 task 示例和各 handler 校验；`core/builder.py` 的 `parseAssociations`／`_editable`，`core/factual.py` 的 `parseFacts`／`validateReference`，以及 `core/experience.py` 的可编辑字段校验。因此字段示例、handler 校验和文档表格可能漂移；`task --get` 是当前任务格式的运行时说明，提示词不复述 schema。不要为统一输出再引入新协议或新 schema 类。

| 重复或异常提交 | 处理 |
| --- | --- |
| 同一任务重复提交同一答案 | 返回同一结果，不重复应用或再弹一项 |
| 内容不符合当前格式 | 立即拒绝，不消费，当前任务保留 |
| 当前任务已完成或没有任务，且 taskId 未命中缓存 | 拒绝提交，告知完成或返回当前任务 |
| 存储应用失败 | 不返回有效结果，不推进；跨文件原子性按 DATA 第 7 节待定 |

`task --set` 的答案仍是纯 JSON；`invocationId`、`payload` 和 `taskId` 只是 HTTP 传输层字段，不构成业务队列。CLI 自动把 `task --get` 返回的 taskId 写入本次私有任务文件（`OPENLIBR_TASK_FILE`）。绑定规则如下：

- 同一任务的 `task --get` 不改变绑定；状态完成后再次 `task --get` 也不清除最后提交的 taskId，以便重放最后一次提交。
- `task --set` 只读取当前绑定，不更新绑定。未重新 `task --get` 时重复执行相同 `--set` 会重放旧 taskId 的缓存结果，不会消费当前任务。
- 要继续下一项，必须先执行 `task --get` 绑定新任务；此时再提交相同 JSON 是针对新任务的答案，不是旧请求的重试。
- 本次控制面生命周期内，任何时刻带旧 taskId 的 HTTP 请求都返回该任务的缓存结果，不消费当前任务。同一 taskId 携带不同 payload 会被拒绝。
- 本设计只保证上述协议行为，不承诺跨 `task --get`、shell 历史或文件读取的信息论不可区分性。

同一 invocation 的 `seek`、`task --get` 与 `task --set` 串行处理；读取只看到某次提交应用前或应用后的完整状态。`complete` 是当前业务状态的完成记录，Agent 正常结束会话；跨状态仍要核对执行结果，后续失败不回滚已消费项。

v1 不自动恢复运行中断：主程序内存中的队列、已查集合和完成记录随进程结束丢失；已经应用的知识修改保留；下次 `add`／`ask` 从当前图重新开始，不重放旧答案。检查点恢复和事件重放留待后续，状态文件不作为恢复源。

实现状态：`workflows/controller.py` 已实现五个更新／整理状态和 `answer_question` 的任务绑定、校验、即时消费、进程内 taskId 缓存与完成记录；`workflows/runner.py` 为每个业务状态启动一个 Agent，并且只在 Runtime 正常结束且 `stateComplete` 时跨状态；`workflows/channel.py` 提供 task／seek 路由，`cli/knowledge.py`、`cli/workflows.py`、`add`／`ask` 入口均已接入。预算门禁、跨文件事务、进程重启恢复和持久回执仍未实现。

## 4. 可见范围与操作边界

| 当前活动／条件 | 可读经验 | 可修改内容 |
| --- | --- | --- |
| 事实暂定标签 | 事实与实际关联 | 入口事实的暂定标签 |
| 质疑与范围发现循环 | 事实与旧组织 | 只修改程序的标记、待查和已查状态 |
| 范围已闭合，正在重组标签 | 收集的事实与标签 | 标记范围的组织；不读派生 |
| 重组完成后的派生维护 | 此时加载相关派生，附事实和新组织 | 派生先内容后关联，允许新增与删除 |
| 事实后置维护 | 相关事实与新组织、必要后置认识 | 事实先关联后描述，固定事实及依据不变 |
| 检索 | 两类经验及依据 | 不因检索而写库 |

过滤覆盖上下文、查询、按 id 读取、全文／向量召回、文件索引及会话恢复。程序可以持有完整图，但模型不能通过普通文件工具绕过阶段范围读取派生 JSONL。具体限制方式须按 harness 能力落实，不能只靠“忽略派生”的提示词。详见 AGENT。

后置维护中的新认识不自动倒回本轮范围发现。后续工作调度、涉及派生的索引规则和标记状态存储尚未确定。

## 5. 检索：回溯形成当前回答

检索同样受 6.1 的全程预算门禁约束，预算不足可在任意查询或判断期间阻塞，不作为探索循环的业务分支。

### 5.1 探索方式

调用方不必知道答案关键词。管理员从问题、条件、项目背景和参考目录选择入口，读经验 cue，选择正文，再沿该经验的其他标签探索。

cue 是线索而非无损正文。每次跨越应能解释是哪条经验、什么共同条件支持它；图上可达或语词相近不自动表示可用。条件不成立时撤回路径推荐，不因已经走过就继续联想。

构造例子：调用方只说总耗时很高、计算只占少部分。管理员可从开销或数据整理进入，经经验找到此前未说出的 packing、复用、布局等概念，再找相关事实。例子说明语言之间的联系，不是具体优化结论。

入口可用 LLM 索引匹配或向量召回，是否组合及具体索引实现未定。标签索引由实际条目关联形成，不是独立的标签定义数据库。

### 5.2 检索状态图

检索由一个 Agent 承担一个业务状态 `answer_question`。选择入口（locate_entry）、沿路径探索（explore）和组织回答（compose_answer）是同一 Agent 的认知方法顺序，不是三个需要分别提交的控制面任务，也不分别启动 Agent；探索循环在同一 Agent 内完成。v1 控制面只把 compose_answer 作为可观察、可提交的 action；locate_entry、explore 不产生独立任务或中间提交，当前未接入它们的细粒度 action 观测。未来若需要再补充观测，不新增 CLI。运行如何结束仍只是 `status` 执行描述，不作为状态节点。

```mermaid
stateDiagram-v2
    [*] --> answer_question
    state "回溯检索" as answer_question
    answer_question : 选择入口 → 沿经验与标签探索 → 提交一次最终回答
    answer_question --> [*] : 提交结果或结束本轮
    note right of answer_question : 探索循环在同一 Agent 内进行；仅 compose_answer 是可观察提交；预算不足阻塞当前处理，不新增状态
```

| 认知方法 | 说明 |
| --- | --- |
| locate_entry | 从问题、条件、项目背景或参考目录确定入口及检索方法；不单独提交 |
| explore | 读取 cue、正文、事实引用与其他标签关联，逐条判断路径是否成立；条件不成立时撤回，直到无有效路径或已足够；不单独提交 |
| compose_answer | 一次性提交条目、依据状态、适用条件、信息缺口和未覆盖范围；这是 v1 唯一可观察的检索 action |

检索只读，不因本状态写回知识库。入口未命中、路径全部失效或预算阻塞时，以当前 activity／action 记录结束，不能把未覆盖范围描述为已查完。

### 5.3 访问时序

```mermaid
sequenceDiagram
    actor U as 调用方
    participant P as 程序编排
    participant A as 检索管理员
    participant C as CLI 工具与提交
    participant G as graph／经验存储
    U->>P: 问题、参考目录和项目位置
    P->>A: 方法、项目背景、问题与资料索引
    A->>C: 查询标签、经验 cue 与关联
    C->>G: 读取所选材料
    G-->>A: 可区分类型的事实和派生解释
    loop 有有效路径需要继续探索
        A->>C: 读取正文、事实引用及其他标签关联
        G-->>A: 内容与依据
        A->>A: 比较条件与区别，选择是否继续
    end
    A->>C: 提交最终 abstract 与 reference
    C-->>P: 本次成功提交或未提交状态
    P-->>U: 调查结果或未完成原因
```

检索使用 3.7 的 task／seek：`task --get` 返回 `answer_question / compose_answer` 和读取范围，`seek` 按请求时的阶段权限返回数据，`task --set` 只提交一次最终回答；命令参数不能开放被禁读的派生，也不因检索写库。

### 5.4 返回内容

`ask` 向调用方输出 YAML（不是 JSON）。abstract 为摘要文本，reference 为引用数组，每项列出经验的 id、title、cue：

```yaml
abstract: Summary of findings, applicability, and remaining uncertainty.
reference:
  - id: factual-example
    title: A recorded check
    cue: Conditions and observations from one check.
```

检索 Agent 在 compose_answer 阶段通过 `task --set` 提交相同字段，但提交本身使用 JSON。下面是提交格式示例，不是 JSON Schema 文件，刻意与实际 YAML 输出分开标注，不表示 ask 的返回格式：

```json
{
  "abstract": "Summary of findings, applicability, and remaining uncertainty.",
  "reference": [
    {
      "id": "factual-example",
      "title": "A recorded check",
      "cue": "Conditions and observations from one check."
    }
  ]
}
```

程序检查引用 id 存在，title、cue 与当前经验一致，不接受虚构或改写的引用条目。没有引用时 reference 可为空数组。提交字段的分散位置和没有统一 schema 的说明见 3.7。以下内容要求在摘要中按实际需要表达，不扩展成额外返回字段：

- 有用经验的定位、必要内容和发现的新入口。
- 与问题的联系、适用条件、关键区别及依据。
- 区分事实记录、可编辑认识和派生解释；区分直接支持、条件未确认及仅供启发。
- 已知不适用的经验可以作为反例或排除依据，不作为可行方法推荐。
- 信息缺口、未覆盖范围及停止原因；预算阻塞后决定结束时报告未完成，不表示所有路径已查完。

缺少条件时只询问会改变选择的信息；无法补充时仍可给有条件候选。检索输出不等于完成外部任务，也不悄悄改写本次引用的事实或模型。

## 6. 硬边界、演化与未完成

人可以指定不可由 Agent 自主改动的硬点和硬边。Agent 能读取它们，并围绕其建立软组织，但不能删除、合并、改义或用替代名字消解承诺。硬点不自动冻结全部软邻接；哪些连接被锁定需要明确。

例如保留 SME、GEMM 工程对象不意味着永远固定它们在目录里的父节点。触及硬边界时保留事实和冲突，交由人判断，而非自动取得越界权限。

RSI 可演化的是知识文本、软组织与管理员指导；固定流程、程序架构及人设硬边界不在自主改写范围。自改常驻方法、多职责 Agent 和主动整理是候选实现能力，不预设首期必须多进程或多 Agent。

失败、缺失材料、硬边界阻塞和预算暂停需报告实际状态，不把停止称为自洽。不以附加 LLM 审查所有产物来填补设计缺口。

### 6.1 全程预算阻塞（执行门禁待实现）

预算不足是独立于业务状态拓扑的全程阻塞条件，可以在任务准备、Agent 调用、CLI 往返、结果消费或状态转换期间触发。阻塞时保留当前 activity、action、工作项及已发生的进度，在 reason 中记录预算不足；不再发起新的业务动作或推进状态。正在执行的调用按执行控制机制停止，确定性操作在安全边界暂停并记录实际结果，不假定回滚。

仅发生阻塞时，运行作用域尚未结束，不能直接将执行描述记为 incomplete。决定结束本轮后才开始收尾，以 finalizing 描述收尾过程，结束后按剩余工作记录 incomplete；预算补充后的恢复策略尚未实现，不自动重试或重放已应用操作。状态记录、诊断和必要资源回收不被业务预算门禁阻断。监控应把预算阻塞造成的停留与 Agent 实际执行等待区分开。

## 7. 验收与待定事项

### 7.1 验收场景

| 场景 | 应有行为 |
| --- | --- |
| 成功、失败或零散输入 | 保留条件和观察，不凭一次结果泛化，不因失败而忽略 |
| 多次出现相似证据 | 保留必要区别和来源，整合认识而非无限新增孤立文档 |
| 新事实与旧模型不一致 | 事实优先，后置修订模型，不以模型覆盖反例 |
| 标记 tag 共享事实 | 待查去重，不在检查中重组，不因再次遇到就重查 |
| 本次未成功提交，或预算阻塞后决定结束 | 返回未完成，不跳入重组或宣称完成 |
| 问题不含关键术语 | 通过有依据的经验跨越找到新入口 |
| 相关但条件不匹配 | 区分相关与适用，返回限制或有条件候选 |
| 重组后再次检索 | 原来有效的事实仍可找到，新旧引用可解释 |

评价同时关注归纳、组织和找回效果，不能只统计记录数量。

### 7.2 尚未确定

- 首次建库、没有现有标签时的入口，以及无法初步归类的记录。
- 外界信息的接入范围、是否主动采集，以及内部行为记忆、方法自改、多职责和主动维护的首期范围。
- 标记、队列、已查状态和暂停恢复的保存方式；3.5—3.6 的观测记录不充当恢复检查点，运行记录的实现及业务接入边界见第 8 节。
- 重组结果的具体格式、旧标签清理和跨文件提交、并发及恢复。
- 派生维护涉及范围的索引和后续任务调度；派生正文已确定为自由撰写的 desc。
- 入口召回、索引规模、预算、排序和最终返回协议。
- 对外最终交付是条目、组织后的上下文或综合回答，以及是否提供 Skill 等导出；Skill 不作为当前两类经验之外的新数据类型。
- harness 原生指令载体、文件与工具范围、提交关联本次调用的具体方式。
- 固定事实录入错误的更正协议、历史追溯粒度；不把它混入日常可编辑补丁。

## 8. 全局配置、资源与运行记录

Config、资源路径、日志和运行状态都是程序级设施，覆盖确定性操作、业务控制流和 Agent 调用，不归某个 Agent 或 harness 所有。Config、RunLog、chat 入口运行记录及 workflow 业务进度日志已实现；组件内部事件、预算门禁和持久恢复仍未实现。业务转换以 3.3 活动图为准，运行生命周期与观测对应见第 3.5—3.6 节；调用侧使用边界见 [AGENT 第 1.1 节](AGENT.md#11-全局设施的使用边界)。

### 8.1 统一配置与资源管理（已实现）

`openlibr/config.py` 的 Config 是项目资源管家。正常启动时读取 `~/.config/openlibr/config.json`；目录或文件不存在时创建，并将完整默认配置写入 JSON。可通过 CLI 全局 `--config FILE` 或 `Config.load(FILE)` 指定另一位置。默认定位规则是启动入口，实际加载的 configFile／configDirectory 由实例保管，不在 JSON 内再保存一份可冲突的自身位置。`python -m openlibr config` 只显示配置文件与目录，输出为平实文本或 YAML；`config.json` 本身仍是 JSON，不随 CLI 输出格式改变。

Config.load 不启动 harness，也不创建全部资源目录。已有文件先解析校验，错误时报告位置并保留原文。缺少的已知项在内存中补默认值，不自动改写已有文件；save 才持久化当前完整配置。首次创建采用完整文件的原子发布且不覆盖并发创建的文件，save 采用同目录临时文件原子替换；这只是配置写入方式，不是会话沙箱或额外运行记录。配置文件可能包含环境变量凭据，创建和保存后的权限为 0600，不通过日志或错误信息输出配置值。

| Config 成员／接口 | 类型或返回值 |
| --- | --- |
| 私有 `_configFile`、`_values` | Path、dict |
| configFile、configDirectory、defaultHarness | Path、Path、String |
| load(configFile) | Config，类方法 |
| getPath(name)、resolvePath(value)、ensureDirectory(name) | Optional Path、Path、Path |
| getEnvironment(scope)、getHarnessSettings(name)、toDict() | dict |
| getLoggingSettings() | dict，返回日志设置的独立副本 |
| update(patch)、save() | void |

load 是类方法；getPath 可返回 None，表示资源交由调用方或原生默认配置决定。路径解析统一展开 `~`，相对资源路径以配置文件所在目录为基准，不随进程 cwd 改变。只有显式 ensureDirectory 才创建相应资源目录。配置值的导出和查询返回独立副本，update 先合并校验再应用，对象键递归合并、列表和标量整体替换；这不改变 DATA 中经验内容补丁的逐键替换契约。

当前默认配置全文如下：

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
    "artifacts": "artifacts",
    "logs": "logs",
    "state": "state.json"
  },
  "logging": {"level": "INFO"},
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

executionEnvironment 是构建时绑定的运行边界，不是每次请求的自由参数：它声明后端、工作区访问、只读／可写资源、运行时系统路径、网络和会话持久化。ExecutionEnvironment／RunEnvironment 位于 `harness/exec/`，由 HarnessRuntime 基类管理本次使用；实际文件投影、临时 HOME／TMP 和回收由这些设施落实，详见 [AGENT 第 2.7 节](AGENT.md#27-执行环境策略与资源生命周期)。产品装配、配置覆盖优先级和 CLI 消费方式见 AGENT 第 2.3 节。

`protectedRoots` 不是用户配置项，默认 JSON 中没有该键；workflow 装配时把知识库根注入 EnvironmentPolicy。RunEnvironment 在每次实际 `_bind` 时同时检查 source 与 target，拒绝任何与 protected root 重叠的投影；这覆盖原生数据库父目录、`OPENCODE_DB`／`OPENCODE_CONFIG` 等环境路径、always-on 路径和 executable。workflow 只接受 sandbox 模式，只投影运行包和本次素材，不挂载整个仓库；host 模式在装配前直接拒绝。

### 8.2 日志文件与 Config 的关系

运行记录的资源路径由 Config 管理，默认在用户配置目录下保存 `logs/<timestamp>.log`，同时维护临时 `state.json`。日志包含时间戳、等级、归属和内容，并记录程序状态转换。

日志相关配置如下，完整默认配置见 8.1。logging.level 接受 DEBUG、INFO、WARNING、ERROR、CRITICAL；加载旧配置时在内存补充默认值，保存前不改写原文件。

```json
{
  "paths": {
    "logs": "logs",
    "state": "state.json"
  },
  "logging": {
    "level": "INFO"
  }
}
```

默认目录关系：

```text
~/.config/openlibr/
  config.json
  logs/
    20261028T102030.123456Z.log
  state.json                         # 运行期间的最新快照
```

- 所有路径通过 Config 解析；使用 `--config /somewhere/config.json` 时，相对 logs／state 跟随该配置目录，不跟随 cwd。state 是文件路径，不能传给 ensureDirectory 当目录创建。
- Config.load 仍只加载／创建配置。开始顶层运行时才建立日志目录与临时状态；知识库、原生会话和临时 HOME 保持各自的生命周期。
- 一次顶层运行分配一个 runId、一份日志；同一轮业务运行中的多次 invocationId 共用它。日志文件名采用 UTC、微秒精度的启动时间，排他创建；时间戳冲突时重新取值，不能覆盖旧日志。
- 日志持久保留，首版不自动清理或按大小轮转。文件采用 UTF-8；日志及状态文件创建权限为 0600。
- 受控退出时先记录结束描述、刷新并关闭日志，再删除本次 state.json；成功、未完成、可控失败和取消都遵循该流程。异常崩溃或记录故障可能遗留 state.json，保留为诊断线索。

### 8.3 日志记录格式与归属

`.log` 使用每行一个 JSON 对象的结构化格式，便于 CLI、测试和后续界面使用同一份记录，不靠拆分自然语言恢复字段。例如：

```json
{"timestamp":"2026-10-28T10:20:32.100Z","level":"INFO","owner":"openlibr.workflow","message":"同一 Agent 开始判断下一经验","event":"work_item_started","runId":"run-example","invocationId":"invoke-example","seq":12,"data":{"activity":"question_experiences","factId":"E-123","revision":4}}
```

| 字段 | 契约 |
| --- | --- |
| timestamp | UTC ISO 8601 时间，带毫秒及 Z；耗时使用单调时钟计算，不能用墙上时间差判断超时 |
| level | DEBUG、INFO、WARNING、ERROR、CRITICAL，沿用 Python logging 语义 |
| owner | 稳定的模块／职责名称，例如 openlibr.workflow、openlibr.agent.executor、openlibr.harness.runtime、openlibr.harness.entry.opencode、openlibr.harness.exec.process |
| message | 面向人的简短事件说明，不靠它作为业务协议 |
| event | 运行设施使用 run_started、state_changed、previous_state_found、run_finished；调用方可用 extra 指定自己的事件名 |
| runId、invocationId | 顶层运行标识和可空的本次 Agent 调用标识；原生 sessionID 不代替二者 |
| seq | 在本次日志中单调递增的记录序号；由日志写入端统一分配，不能靠时间戳排序并发事件 |
| data | 已明确允许记录的结构化元数据，例如当前活动、工作项 ID、计数、退出码和耗时；没有附加数据时为空对象 |

DEBUG 用于受控的实现诊断；INFO 记录生命周期、活动转换、成功提交和实际应用；WARNING 记录可修正的提交拒绝或业务未完成；ERROR 记录执行／写入失败；CRITICAL 记录无法继续维持运行的故障。没有成功提交通常是未完成，不能一律写成系统崩溃。

等级阈值只过滤普通诊断。状态转换及 run_started／run_finished 是必要运行记录，即使阈值为 ERROR 也保留，不能形成“state 已前进但转换日志被等级过滤”的空洞。每条记录必须单行序列化，内容中的换行留在 JSON 字符串内。

生命周期或业务活动发生转换时，必要记录还应包含 data 中的 from、to、trigger：分别说明原状态／活动、新状态／活动以及哪项条件已满足，例如“当前事实质疑完成且结果已消费”“队列非空，取出下一事实”。记录的是程序确认的转换，不是模型声称的完成。state.json 保存转换后的快照，日志保留如何走到这里的历史；普通诊断没有转换就不伪造这些字段。

默认只记录控制元数据，不转储提示词、经验正文、推理、工具输入输出、提交 payload、环境变量、认证头、提交 token 或完整配置。异常记录也只选择安全的类型、错误码和摘要，不能把含原始材料的 exception／stderr 无条件输出。日志和状态不作为事实暂定标签、问题范围发现与标签重组活动的模型材料，不把用户配置根目录整体挂入沙箱来取得日志。

### 8.4 state.json 的快照契约

快照格式如下；字段用于观测，不写入 Tag、Experience 或 HarnessRuntime 的业务模型：

```json
{
  "schemaVersion": 1,
  "runId": "run-example",
  "pid": 12345,
  "operation": "merge",
  "status": "running",
  "activity": "question_experiences",
  "action": "judge_current",
  "startedAt": "2026-10-28T10:20:30.123Z",
  "updatedAt": "2026-10-28T10:20:32.100Z",
  "logFile": "logs/20261028T102030.123456Z.log",
  "revision": 4,
  "lastEventSeq": 12,
  "current": {
    "factId": "E-123",
    "invocationId": "invoke-example",
    "stateEnteredAt": "2026-10-28T10:20:31.000Z",
    "actionStartedAt": "2026-10-28T10:20:32.100Z",
    "itemStartedAt": "2026-10-28T10:20:32.100Z",
    "processingStage": "waiting_agent",
    "runtimeStatus": "running",
    "itemConsumed": false
  },
  "progress": {
    "scopeIteration": 2,
    "markedTagCount": 2,
    "pendingFactCount": 3,
    "checkedFactCount": 1
  },
  "reason": null
}
```

- operation 说明顶层入口，例如 add、merge、ask、chat。activity 对应同一 Agent 承担的业务状态，action 记录其中的任务阶段；status 是运行及结束情况的描述值，不能代替 activity，也不对应业务状态图中的节点。尚未进入业务状态时 activity 为 null，结束时保留最后的业务状态。
- current 为业务控制器提供的工作项 JSON 元数据，RunLog 不解释业务含义。invocationId 关联当前状态的 Agent；同一 Agent 换经验不换此 ID，当前经验通过 factId 及循环计数区分。`state_advanced` 记录发生在下一状态 Agent 启动前，此时 invocationId 为空；实际会话启动后才分配新的 invocation ID。运行状态和是否已消费当前项来自实际处理记录，不能由会话曾经收到过回执推断。
- stateEnteredAt、actionStartedAt、itemStartedAt、processingStage 和 scopeIteration 由业务控制面和 runner 提供，不是 RunLog 自动推断的字段。current.elapsed 的 state、action、item 分别为对应状态、阶段和当前对象区间自开始以来的秒数，使用程序单调时钟计算，时间戳用于展示与关联；itemId 为空时，item 计时对应没有当前对象的区间，不表示某条经验的处理耗时。重放回执不重置时钟。
- scopeIteration 是本次成功消费的质疑判断数，等于 checkedFactCount，不是遍历轮次。pendingFactCount 只计仍在队列中的待查项，不含 CLI 已返回给 Agent 的当前项；checkedFactCount 在该项经校验且成功消费后增加，不等整个 Agent 会话结束，仅收到格式合法的提交仍不足以增加计数。任务消费由 CLI 请求路径实时写入日志。
- progress 只记录适用入口的统计；不保存完整标签、队列、材料或 payload。检索／chat 没有事实队列时使用空对象，不把活动编号换算成完成百分比。
- revision 每发布一个新快照递增；lastEventSeq 指向描述这份快照的日志记录。普通日志可以继续增加 seq，而不改 revision；updatedAt 是状态最后变更时间，不是心跳，长调用中不更新不等于卡死。
- logFile 默认相对 Config.configDirectory 表达；配置到目录外时使用绝对路径。reason 是可空的受控原因码及简短说明，结束或受阻时说明原因；不包含原始材料。
- 预算阻塞时可由业务控制器保持当前状态、阶段与进度，发布 reason.code=budget_exhausted；这不新增业务状态，也不自动请求结束本轮。该全程门禁及恢复接入尚未实现。

### 8.5 写入顺序、所有权与异常

同一个 Config 状态路径只允许一个顶层业务运行写入。RunLog 在进入作用域时取得该状态路径对应的独立文件锁，默认锁文件为同目录 `.state.json.lock`；自定义状态文件时，锁名为 `.<状态文件名>.lock`。锁不会绑定到被原子替换的 state.json 本身。竞争者立即抛出 RunAlreadyActive，不覆盖活动快照。锁文件仅作互斥，进程退出自动释放操作系统锁，不因遗留空文件判定仍在运行。

运行锁只在显式建立 RunLog 作用域时取得。config、submit 不开启顶层运行；submit 只向已有 SubmissionChannel 提交，不争抢该锁。读取状态也不取写锁。未来若要同时执行多个顶层任务，需重新设计状态聚合，不能让多个进程交替覆盖同一文件。

状态变化由拥有该状态的程序逻辑显式报告，统一写入端用进程内锁串行发布：

1. 取得运行所有权后检查遗留快照；若前次非正常结束，先在新日志中记录旧 runId、日志位置及最后活动，再建立本次初始快照。不能从遗留快照自动继续写库。
2. 确认本次真实发生的状态变化，构造完整新快照并分配 revision。
3. 先追加对应日志记录，刷新并同步该必要记录；取得 seq，作为新快照的 lastEventSeq。
4. 在 state 文件同目录写 0600 临时文件，刷新后原子替换 state.json；读者只会得到旧版或完整新版。发布失败时不得将新快照标为已发布。
5. 业务资源在收尾过程中回收完毕后才判定执行结果，收尾过程用 status=finalizing 描述；结束描述发布后刷新并关闭日志，按 8.2 清理临时状态。删除前核对仍属于本次 runId，最后释放运行锁。收尾失败不得先发布 succeeded 再靠删除状态掩盖错误。

日志追加与状态替换不是一个磁盘事务。崩溃可能出现“日志已有新事件、state 仍是上一版”；用 runId／revision／lastEventSeq 识别这一窗口，不声称恰好一次或自动恢复。知识操作也不是由日志驱动重放。

必要日志或状态发布失败时，报告记录故障，停止发起下一业务动作，并走资源回收。不能静默忽略故障后继续宣称状态已可靠记录；已经发生的知识写入不因此被宣称回滚。日志本身不可写时，向 stderr 输出最小诊断并返回非零，不递归调用故障 logger。普通 DEBUG／INFO 诊断写入失败也应显式暴露故障；不由观察回调抛错来间接修改提交协议。

### 8.6 模块接口与接入

`openlibr/logging.py` 的 RunLog 使用标准库 logging 处理等级与模块归属，以运行作用域协调文件、序号与快照。它不增加 harness 抽象产品，不进入 Runtime.run 的通信参数，也不决定业务下一步。

| 接入位置 | 职责与实现状态 |
| --- | --- |
| 顶层 CLI／Python 业务入口 | chat 由 CLI 在 Config.load 后建立 RunLog，记录调用前后的元数据并根据 AgentResult 请求结束及相应结果；Python 调用方显式建立作用域。配置加载前的错误输出 stderr |
| 业务控制流 | 已由 `workflows/runner.py` 依据活动图发布 activity、action、当前工作项与进度；在 CLI 请求路径消费任务后实时记录，确认实际应用后才推进，不用读取日志来调度 |
| AgentExecutor／SubmissionChannel | 内部事件尚未接入；接入时只记录调用与有效提交的元数据，不记录提交正文、不替代回执。workflow 的任务消费由 runner 观察 WorkflowChannel 的提交并写日志 |
| HarnessRuntime／entry／exec | 内部事件尚未接入；后续使用运行绑定的命名 logger，不认识业务活动转换、不读写 state.json |
| core／Config | core 保持无 I/O；Config 只管理资源设置，不因 load／getPath 自动启动日志运行 |

RunLog.open(config, operation) 构造上下文管理器，进入时取得运行锁并发布 initializing 执行描述。logger(owner, invocationId=None) 返回运行绑定的 LoggerAdapter；publish(status, *, activity, action, current, progress, reason, trigger) 发布完整快照，其中 trigger 必填，其他关键字参数默认为 None。finish(outcome, reason=None) 请求结束并以 finalizing 描述收尾，退出作用域时才发布结束描述；未请求结果记为 incomplete，KeyboardInterrupt 记为 cancelled，其他异常记为 failed。state 返回最后成功发布快照的独立副本。记录故障抛出 RunLogError，保留诊断快照并释放锁。调用方负责业务条件与资源回收，publish 不执行 graph 操作。

run.logger 返回的适配器显式绑定 runId／invocationId，可以传入服务线程使用；普通 logging.getLogger 不会自动写入该运行文件。每次日志与快照发布由进程内锁串行执行，避免全局 logger 状态把不同运行混在一起。记录设施不根据工具文本切换业务活动，也不把文本当作有效回执。

### 8.7 验证与剩余接入

测试已覆盖配置路径与旧配置补默认值、等级过滤及必需记录、工作项替换、运行与结束清理、跨线程连续序号、并发原子读取、跨进程运行锁、崩溃后的遗留快照，以及记录故障的停止与锁释放。入口测试覆盖 AgentResult 到结束描述的映射、已提交后失败、初始化异常和 submit 不争抢父运行状态。日志使用 JSON Lines，受控退出清理快照，强制终止和记录故障保留诊断信息。

测试已覆盖五个业务状态、CLI 逐项消费与续任务、taskId 绑定与重放、状态完成核对、阶段权限切换、运行日志中的实时任务消费和跨状态记录。预算门禁、跨文件事务、持久恢复检查点仍未实现；日志保留周期、并行任务聚合后续单独设计。

## 9. 合并对照与背景材料

本次合并以 `eaa756f` 的完整文件为核对源。九份设计原稿原样移入 `others/originals/`，先留底再合并；它们与检查点中的 Git 内容哈希逐项一致。两份背景材料保留在 others/，调整入口链接并标明早期流程的背景地位。表中“替代”表示旧提案不再作为当前流程，不表示丢失原文；原始版本还保存在 Git 检查点。

| 原文件／章节 | 当前去向 |
| --- | --- |
| PRD：定位、R-01—05、角色、用例及交互 | 本文第 2、3、5 节，保留用例图；旧“先查既有结论”的归纳顺序由当前活动图替代 |
| PRD：演化候选、验收与未定问题 | 本文第 6、7 节 |
| DESIGN-PRINCIPLES：解释地位、七步、材料范围、边界 | 本文第 1、3、4 节；接入落实见 AGENT |
| TAG-EXPERIENCE-NETWORK：对象、多元关系、联系类型、视图 | DATA 第 1、2 节及本文第 1、6 节 |
| TAG-EXPERIENCE-NETWORK：重组、递归、检索、例子 | 本文第 3、5 节 |
| DYNAMIC-WORKFLOWS：七步、队列、更新及访问时序 | 本文第 3—5 节 |
| AGENT-ACTIVITIES：整体入口、职责输入与提交状态 | 本文第 2 节独立用例、第 3 节更新图、第 5 节检索；AGENT 第 1、2、4 节；旧即时重组分支由当前范围发现循环替代 |
| REORGANIZATION-ACTIVITY：候选 B／D 往返、重新检查 | 已被当前活动图替代；终止依据和例子在本文 3.2；不保留为另一种现行算法 |
| CLASS-MODEL：核心类图、字段、补丁、关联变更、经验工厂 | DATA 第 1—4 节 |
| CLASS-MODEL：harness 工厂与执行器 | AGENT 第 2 节 |
| EXPERIENCE-CONTENT：固定事实、引用、desc、补丁、目录、JSONL及初始化 | DATA 第 3—7 节 |
| AGENT 原 1.1 全局配置（原文保存在提交 ecafd2e） | 本文 8.1 保留 Config 接口、完整默认 JSON、路径与环境规则；产品装配、覆盖优先级和 CLI 消费说明移至 AGENT 2.3 |
| CONTEXT-ASSEMBLY：阶段可见性、常驻内容、启动消息、引用、预算、装配图、恢复及接入待核验项 | AGENT 第 3—6 节 |
| KNOWLEDGE-ORGANIZATION-NARRATIVE | [背景论述](others/KNOWLEDGE-ORGANIZATION-NARRATIVE.md)，保留原文与引文，不作为操作流程 |
| SEMIOTIC-DESIGN-NOTES | [早期问题备忘](others/SEMIOTIC-DESIGN-NOTES.md)，保留研究线索，当前规则以本文为准 |

研究报告和论文清单继续保存在 research/，其假设、证据范围和历史结论不改造成当前流程。合并只保留一个流程基线，不新增状态机、类型注册或后台审查机制。

### 合并检查记录

- 九份原稿与 `eaa756f` 对应文件的 Git 内容哈希全部一致。
- 原核心类模型和上下文装配图中的 82 处成员／声明逐项在 DATA、AGENT 中覆盖，包含字段、操作与枚举声明。
- 原类模型和经验内容文件的 7 处 JSON／JSONL 示例均在 DATA 中覆盖；相同补丁示例合并保留一份。
- 三份主文档共 10 个 Mermaid 图；本次未生成图片或新增检查脚本，环境无现成解析工具时不以渲染结果冒充验证。
- 当前入口及调整过的背景／研究文档共 68 处本地文件和目录链接核对有效。原稿保留历史路径，不通过重写原文来凑链接检查。
- 人工对照补回了四个用例的输入／结果／例子、容器构造例、cue 例和独有未定问题，并检查了七步顺序与派生可见范围。

以上是内容和文档一致性核对，不是 graph 实现、harness 接入或实验结论的运行验证。
