# OpenLibr：系统如何工作

**从这份文档开始阅读。** 当前设计按以下职责组织：

阅读顺序为：先读第 1 节原则、3.3 更新与整理活动图及其转换条件，状态拓扑见 3.5；检索流程见第 5 节。数据约定见 DATA，纯上游执行 package 的 UML 见 AGENT；业务控制面、下游 Agent 接入和运行期间的工具协议见 WORKFLOW，CLI 是其中的交互载体，不另立设计文档。第 8 节统一说明全局配置、资源、运行记录与 checkpoint，区分已实现设施、已接入业务和仍未完成的跨文件事务与并发承诺；第 9 节是合并核对记录。

| 文档 | 回答的问题 |
| --- | --- |
| **本文** | 系统原则与控制流，以及全局配置、资源、日志和运行状态 |
| [数据结构与经验文件](DATA.md) | Tag、Exp、Graph 的类图、接口、JSON 和材料目录怎样组织 |
| [Agent 执行包](AGENT.md) | agent → harness → exec 的通用执行模型，协调外部任务、系统提示词、模型与系统工具 |
| [Workflow 控制面与 Agent 接入](WORKFLOW.md) | OpenLibr 如何持有业务任务与进度、调用上游 Agent、消费提交、提供工具交互并恢复运行；落实本文活动／状态基线 |

文献证据在 [research/](research/)，背景材料在 [others/](others/README.md)。本文区分已确认规则与待定实现，各设施的当前实现范围按相应章节注明。合并前检查点为 `eaa756f`，旧文档去向见本文末尾。

通用执行由 AgentConfig、调用方持有的 AgentContext、Agent 持有的 Harness 与逐次 exec 作用域协作，接口见 AGENT。AgentContext 是调用方持有的独立内存对象，与 Agent 是依赖关系而非组合或从属；`Agent.close` 只释放 Agent 自己的运行资源，不删除、不失效 AgentContext 或其保存文件。Agent 是同步执行对象，模型在构造时从已有配置项选定并固定，构造需要 Harness 打开和模型发现；失败、取消或 unsupported 都保留 AgentContext 的真实历史，`AgentResult.turns` 只表示本次运行新增且运行结束后仍保留的轮数。Agent/Harness 执行层不持有运行 invocationId；workflow 的 `OPENLIBR_INVOCATION_ID` 是提交协议身份。**实现状态：AgentConfig、AgentContext、Agent、Harness 公共接口与业务 controller、提交通道、checkpoint 均已实现。**

## 1. 已确认的设计原则

### 1.1 事实优先，派生解释后置

派生经验是管理员根据事实、标签和世界知识作出的**事后解释**，不是等待检索命中的标准答案。它可以解释关系、提出原因和模型，也可以修订或删除，但不能用来裁定本轮事实应该如何划分。

事实贴标签、质疑、扩展问题范围和 tag 重组阶段，管理员只读取事实经验。禁止材料包括派生正文、标题、cue、摘要、转述及含这些内容的旧会话；不能换成一份摘要后继续充当分类准则。

回答需要回溯事实的条件、结果和关系怎样形成当前认识，而不是把旧解释宣布为早已存在的答案。事后解释不能把原记录中的失败、未知或偶然改写成当时已知、必然成立的结论。

这不要求模型没有世界知识，也不禁止检索使用派生线索。限制的是旧派生在本轮标签组织中的地位。事实经验的可编辑结论仍是认识，不等同于 fact.jsonl 中的固定事实与依据。

### 1.2 一个网络，一种范围递归

标签和经验属于同一网络。概念上经验连接多个标签；程序采用两类节点的二分关联，同类节点不直接连边。Tag 是冻结的 `Tag(id, name)` 资源：id 稳定且默认由 graph 的共享 SHA-256 分配器生成，名称唯一、可使用中文、不得含空白字符且最长 32 个字符；范围由实际事实关联体现，不靠自带定义、边界或别名列表裁定。

递归只用于**重组前的问题范围发现**：标记问题 tag，沿该标签的 Primary 事实关联扩展待查事实；Related 关联保留给组织与查询，不因标记而把事实入队。不边检查边重组，也不在候选 B、D 间反复改写。后续内容修改不自动重开本轮发现范围。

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
- **软件**准确落实操作、维护引用和拓扑，报告实际完成、失败和未完成事项。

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

新输入先整理为事实记录和初始可编辑描述，按 DATA 文档写入 fact.jsonl，依据内容内嵌固定事实；派生写入 deriv.jsonl，标签资源写入 tag.jsonl。两类共同继承 Experience 的 id、title、cue、conclusion 和标签关联，不单列扩展思考；派生子类以 desc 自由展开理解。默认资源 id 由 graph 按 name 或经验 title 的 SHA-256 前八位生成，标签用 `tag` 前缀，事实和派生共用 `exp` 前缀；显式 id 原样使用。冲突重哈希及名称／标题与 id 的交叉唯一性由 graph 的分配器和统一校验器负责，工厂只决定生成来源；加载从不生成 id。也可以从已有事实发起整理，跳过输入准备。

业务状态按承担任务的 Agent 合并：初始化经验包含事实整理与暂定标签；经验质疑由同一 Agent 持续处理 CLI 返回的待判断经验；先验知识重组包含标签重组与派生内容维护；经验再标签化包含派生标签与事实新标签；最后保留事实描述维护状态。下表描述状态内活动，不表示每项活动都启动新的 Agent。

| 活动 | 所需材料 | 任务及结果 |
| --- | --- | --- |
| 事实贴标签 | 当前事实、现有标签和事实关联 | 提出暂定标签及关系理由，由程序应用 |
| 质疑当前事实 | 当前事实和不变的既有组织 | 同一 Agent 逐项提交问题 tag，CLI 消费后返回下一条事实或本轮工作已完成 |
| 扩展问题范围 | 有效质疑结果、新标记 tag 的 Primary 事实邻接 | 程序记已查、扩大标记，仅将 Primary 关联中未查且未入队的事实去重入队 |
| 出队 | 去重队列及已查集合 | 有待查时取下一事实，返回质疑活动；资源不足时按执行错误停止，不等待补充 |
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
2. 一个 tag 第一次被标记时，只加入通过 Primary 关联到该 tag 的未查事实；Related 关联仍可读取和用于组织，但不触发入队；待查项不重复加入。
3. 一条事实的判断经 CLI 校验且被程序成功消费后即记为已查；入口事实也计入，不等待整个质疑 Agent 会话退出。
4. 质疑根据这条事实与固定旧组织发现更多问题；综合整批材料如何改组，只能在范围检查完成后决定。
5. 未成功提交或未消费的当前项不能算已检查。后续调用失败或资源不足不抹掉此前已消费的判断，范围未闭合时不提前重组。

调用任务及派生权限见 [WORKFLOW 3.6](WORKFLOW.md#36-逐调用的任务与-cli-契约)。程序启动一个质疑 Agent，提供入口事实 ID；Agent 通过 CLI 按需查询并提交当前判断。CLI 在同次提交响应中返回下一条待判断事实或工作完成，新增标记、去重、已查记录和出队由程序完成。队列清空后还须确认本状态工作完成且 Agent 正常结束，才进入先验知识重组。

例如，以下连接均为 Primary：e1 连 a、b，e2 连 b、c，e3 连 c；同名 tag 的 Related 连接不会进入待查队列：

| 操作 | 标记 tag | 待查 | 已查 |
| --- | --- | --- | --- |
| 入口 e1 质疑 a、b | a、b | e2 | e1 |
| e2 进一步质疑 c | a、b、c | e3 | e1、e2 |
| e3 无更多问题 | a、b、c | 空 | e1、e2、e3 |

期间没有 A→B、C→D 的实际重组，因此 e1 不会因为已经改变的候选而再次入队。有限集合、单调标记和事实去重使范围遍历可结束；它不保证模型没有漏判。

这取代了边检查边重组、候选往返和事后复查整个范围的旧方案。资源不足不会扩大范围或证明范围已经闭合；本轮以失败或未完成结束并保留 checkpoint，不自动等待重试。

### 3.3 更新与整理活动图

本图定义更新与整理的 Agent 状态、状态内循环及转换条件。每个绿色节点对应承担该状态的 Agent；经验质疑循环返回同一会话，不启动新 Agent。状态内提交可即时消费，跨状态推进则要求本状态工作已由 CLI 确认完成且 Agent 正常结束。业务工具往返、提交和错误处理见 WORKFLOW 3—4；上游执行边界见 AGENT。

```mermaid
flowchart TB
    S((更新或整理请求)) --> CONFIG["加载或创建 Config<br/>取得资源位置与环境设置"]
    CONFIG --> INPUT["取得项目位置与处理范围<br/>加载经验与 graph"]
    INPUT --> INIT[["初始化经验：同一 Agent<br/>整理输入事实并贴暂定标签<br/>已有事实跳过创建；派生禁读"]]
    INIT -->|本状态工作完成且会话正常结束| CURRENT["固定旧组织，将入口事实作为当前项"]
    CURRENT --> QUESTION[["经验质疑：同一 Agent<br/>查询当前经验并提交判断；派生禁读"]]
    QUESTION -->|CLI 接收当前判断| MARK["即时消费：记已查、求新增标记<br/>Primary 关联的未查事实去重入队"]
    MARK --> QUEUE{"是否还有待查事实"}
    QUEUE -->|有待查| TAKE["CLI 响应返回下一经验"]
    TAKE -->|原 Agent 继续判断| QUESTION
    QUEUE -->|均已检查| DONE["CLI 响应本状态工作完成"]
    DONE -->|会话正常结束| PRIOR[["先验知识重组：同一 Agent<br/>先重组标签，提交应用后开放派生<br/>再维护派生内容"]]
    PRIOR -->|本状态工作完成且会话正常结束| RETAG[["经验再标签化：同一 Agent<br/>先为派生贴标签，再为事实贴新标签"]]
    RETAG -->|本状态工作完成且会话正常结束| FACTUAL_DESC[["事实描述维护<br/>修改共有可编辑字段，固定事实不变"]]
    FACTUAL_DESC -->|本状态工作完成且会话正常结束| FINALIZE["程序收尾 finalizing<br/>准备提交 → 提交或核验已有版本 → 确认版本"]
    FINALIZE -->|版本确认或无变化| RETURN["返回实际结果与未完成事项"]
    FINALIZE -.->|提交或确认失败| STOP
    QUESTION -.->|会话失败或提前结束| STOP["保留已消费结果与未完成工作"]
    PRIOR -.->|受阻或未完成| STOP
    STOP --> RETURN
    RETURN --> END((结束))
    classDef agent fill:#ecfdf5,stroke:#059669,color:#0f172a
    class INIT,QUESTION,PRIOR,RETAG,FACTUAL_DESC agent
```

状态内的合法提交由 CLI 即时校验并交程序消费，响应可携带下一对象或下一阶段。跨状态边要求完整的状态完成记录和正常会话结果，不能把任意一次中间提交当作状态完成。后续失败不自动回滚已消费结果；图不重复画每个状态的同一错误出口。无需实际改组时确认旧组织不变，重组受阻时不能进入派生内容维护。

资源不足、记录失败或 Git 收尾失败直接按失败停止并保留现场，不静默裁剪输入，也不阻塞等待补充。整轮成功完成后由程序收尾执行 Git 提交或确认无变化；它不增加业务状态，也不由 Agent 提交。具体规则见 6.1 与 8.4。

### 3.4 更新交互时序

程序按业务状态通过工厂创建并启动一个承担该状态的 Agent；同一状态内的阶段切换和对象循环保持在原会话中，状态推进后必须由工厂创建下一个 Agent，不能复用上一状态的实例。程序先非阻塞取得知识库写锁，再重新读取知识并确定基线；锁被占用立即报错，不等待。程序提供任务和对象定位，知识通过 CLI 查询；CLI 负责格式说明与校验，将提交转交业务状态处理，并在响应中返回后续工作。资源不足或记录失败直接停止并保留现场。图中省略重复查询与逐次 checkpoint 写入，不在结束后追加 LLM 自检。

同一 Agent 换阶段时，提交响应返回的新 WorkflowTask.instruction 携带该 action 已授权的完整方法与边界，以及该阶段的任务说明；`nextTask` 与随后 `task --get` 显示同一快照，旧回执作为不可变快照保留原文，并由 checkpoint 保存。AgentContext 的 always-on section 只保留 system 与状态内稳定的辅助／工具文本，不重复方法与边界，也不冻结随任务返回的当前权限值。runner 选择已授权来源与启动数据，经下游 prompts 读取 `prompts/startup.md`／`finish.md` 并组合消息；随后通过 AgentContext 的公开接口设置稳定来源，并调用 `run(context, message)` 交付消息。阶段提示随任务交付，不重启模型；会话结束后只核对执行结果与状态完成记录，不追加 LLM 自检或评估。

控制面是本次运行的唯一状态持有者，保存当前 activity／action、工作项、队列与已查记录、阶段权限和状态完成记录；知识正文与关联仍由存储层持有。Agent 不保存或自行推进这些状态，只通过 CLI 取任务、读取允许的数据并提交当前结果。控制面在请求处理路径内完成校验、消费和下一步选择，不等待会话退出；职责、命令与回执契约见 3.7。

```mermaid
sequenceDiagram
    actor U as 调用方
    participant P as 程序编排
    participant A as 管理员
    participant C as 查询与提交 CLI
    participant G as graph／经验存储
    U->>P: 已准备事实或迭代材料
    Note over P,A: A 表示当前状态 Agent；切换业务状态才启动下一 Agent
    P->>P: 校验材料为普通文件并计算相对 path／size／sha256；清单参与请求 key
    P->>G: 非阻塞取得库锁；取得后 reload 并确定知识原文与基线
    G-->>P: 当前版本与知识快照；锁被占用则 LibraryBusyError 停止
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
            P->>P: 先写前后知识快照 journal，再安装 JSONL、更新已查与队列并保存 checkpoint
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
            P->>P: 发布 finalizing / preparing_commit，再固定收尾 checkpoint
            P->>P: 发布 finalizing / committing_knowledge
            P->>G: finalize 核对自身仓库、基线与精确快照，只在有变化时提交一次
            G-->>P: 已有本轮提交则确认；无匹配或外部移动则拒绝
            P->>P: 发布 finalizing / confirming_commit，再登记版本凭据
            P-->>U: 完成情况及 Git 版本确认结果
        end
    end
```

标签重组及后置内容维护需保持引用可用。三份 JSONL 文件不是跨文件原子写入，但 checkpoint journal 保存每次提交前后的知识快照，使本流程能识别并恢复“仅一个文件已安装”的混合状态；外部并发读取只承诺看到某个文件的完整版本，不承诺跨文件同一时刻。Git 提交不替代操作 checkpoint。

### 3.5 更新与整理状态图与运行 checkpoint

一次更新或整理运行对应一份持久日志和一份 `state.json`。每个业务状态由一个 Agent 承担，同一 Agent 在状态内部完成多个阶段或逐项判断；阶段切换与 CLI 返回下一对象不重建 Agent。日志保存事件历史，`state.json` 同时保存最近观测快照和完整 workflow checkpoint。`openlibr/logging.py` 已实现运行记录、执行描述校验和 checkpoint 持久化；`workflows/` 已实现五个业务状态、状态内 CLI 即时消费、跨状态完成检查、实时任务消费日志、journal 恢复和整轮 Git 收尾。三份 JSONL 文件仍不是跨文件原子写入。全局运行记录设施见第 8 节。

状态拓扑只包含承担业务职责的状态。快照用 `activity` 标明当前或最后停留的业务状态，`action` 标明状态内阶段；`status` 是执行描述，不是业务状态。succeeded、incomplete、failed、cancelled 描述运行如何结束，不作为转换目标。准备、等待 Agent、消费和应用结果等细节可放在 current 元数据中，Harness.status 则描述当前 Agent 调用的执行情况。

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

    note right of question_experiences : 每个有效提交持久保存 checkpoint；资源或记录失败直接停止并保留现场
```

question_experiences 的循环是同一 Agent 内部的 CLI 往返，不是业务状态的退出和重新进入。Agent 提交当前判断，CLI 即时消费并返回下一经验，原 Agent 继续；activity、invocationId、sessionID 和状态进入时间在整个质疑状态内保持不变。循环拓扑在 3.3 活动图展开，状态图用内部行为表示该循环。

`state_advanced` 记录本身没有 invocation：在下一状态真正启动 Agent 前，`current.invocationId` 为空；下一状态启动后才分配新的 invocation ID 和状态进入时间。`stateComplete` 表示本业务状态的工作已全部消费，`stateEndConfirmed` 另行表示对应 Agent 正常结束；只有二者都成立才跨状态。若状态已完成但 Agent 异常结束，重试只重开该状态的收尾路径，不重做已消费任务。任务消费在 CLI 请求路径内实时写入日志，不等待会话退出。`scopeIteration` 等于本次成功消费的质疑判断数，即 `checkedFactCount`，不是遍历轮次。

先验知识重组内部先执行 reorganize_tags，派生禁读；CLI 确认重组已应用或无需改组后，才切换到 edit_derived 并开放派生读取。同一 Agent 继续查询和维护派生内容，不能凭自行修改命令参数提早取得权限，也不能在读到派生后回退重做标签重组。经验再标签化内部先完成派生关联，再完成事实关联；这些都是 action 的变化。

监控同时记录状态进入时间、阶段开始时间、当前经验开始时间和循环进度。质疑循环换对象时只更新当前经验、对象计时和计数，不重置状态计时或调用 ID。因而可以区分同一 Agent 正在处理下一经验，还是仍等待当前经验。具体元数据示意见 8.4。

已校验且成功应用的提交另记录 `workflow_work_completed`，使用本次 `SubmissionResult.text` 的业务结果摘要，并绑定消费前任务的 activity／action／itemId；重复回执不重复记录。摘要说明实际创建、修改、关联、质疑与范围扩展结果，无净变化明确说明未修改，不保存完整提交、证据或答案正文。`workflow_state_completed` 只在 confirmStateEnd 持久化成功后记录，不能以 Agent 退出或提交成功代替整个状态完成。两类工作事件经现有 logger 的 `extra.required=true` 标记为必要记录，不受普通诊断日志等级过滤；必要记录写入失败仍执行既有报错停止协议。

资源不足、记录失败或 Git 收尾失败独立于图中的业务转换，按 6.1 直接停止并保留当前业务状态、处理阶段和 checkpoint。任一业务状态都可能提前结束运行；结束时保留最后的 activity／action，记录相应执行描述和原因，不跳到一个名为“失败”或“未完成”的业务状态。Git 收尾属于程序 finalizing，不增加业务状态。

| status 执行描述 | 含义 |
| --- | --- |
| initializing | 已取得本次运行所有权，正在建立日志、状态和业务资源；Config 加载失败时尚不能保证存在日志 |
| running | 正在装配、调用 Agent、执行程序操作或应用结果；活动中等待提交也属于运行中 |
| finalizing | 已停止发起新动作，正在关闭通道、回收执行资源、完成必要 Git 收尾并整理最终结果；此时不能提前报告成功 |
| succeeded | 入口要求的业务动作确已完成，需要写入的结果已实际应用；有 JSONL 变化时 Git 版本已确认，或确认无变化，不只是模型运行成功或收到回执 |
| incomplete | 本轮已决定结束且仍有工作未完成，例如无成功提交、范围未闭合或资源不足后结束；保留原因和 checkpoint，不执行后续业务活动 |
| failed | 配置后的初始化、调用、存储、记录、Git 收尾或资源检查发生执行错误；保留失败活动、原因和现场 |
| cancelled | 取消请求已经被落实，运行中的动作已停止；若回收本身失败则报告 failed |

强制终止、断电等异常不一定有机会写结束描述；遗留的 running 不能被当成“进程仍活着”。`state.json` 的存在、更新时间或 PID 都不能单独作为活性证明。`state.json` 是观测记录也是恢复 checkpoint，但不保证与三份 JSONL 文件跨文件原子提交；journal 只保证本流程能识别提交前后的混合状态，不能据此宣称任意外部读者看到一致快照。

### 3.6 业务状态与处理阶段的观测对应

日志与 state.json 记录 Agent 状态、内部阶段及当前处理对象。状态内的合法提交即时消费，跨状态转换则检查状态工作完成记录和会话执行结果。

下表中的 activity 对应 3.5 的更新／整理业务状态；action 在同一业务状态内变化，由控制面和 runner 发布。检索观测 `compose_answer`，`locate_entry`、`explore` 由同一 Agent 在该任务内使用。activity／action 记录业务状态及状态内的任务阶段。

| activity 建议值 | 同一 Agent 内的 action 阶段与完成条件 |
| --- | --- |
| initialize_experience | prepare_input → tag_fact；已有事实跳过创建，暂定关联应用且会话正常结束后完成 |
| question_experiences | judge_current，包含判断、提交和获取下一项的内部循环；队列已空、CLI 确认工作完成且会话正常结束后完成 |
| reorganize_prior | reorganize_tags → edit_derived；标签重组应用后才开放派生，相关内容维护完成且会话正常结束后完成 |
| retag_experiences | tag_derived → tag_facts；派生关联、事实关联依次应用且会话正常结束后完成 |
| edit_facts | edit_description；共有可编辑字段应用且会话正常结束后完成，固定事实及依据不变 |

action 表达同一状态中的任务阶段；current 可另记 preparing、waiting_agent、consuming_result、updating_queue 等当前处理情况。提交格式修正留在原会话和当前工作项，不因无效提交推进阶段、计数或队列。

`openlibr/prompts/` 是 OpenLibr 业务提示词英文正文和组合入口的唯一归属，controller、runner、CLI 只传状态、阶段、权限和任务数据，不保存正文。上游执行包的通用系统／工具提示词由上游自有资源提供，上游不读取本目录。业务正文以资源文件提供，例如 `prompts/tasks/<action>.md`、`prompts/methods/<file>.md`、`prompts/boundaries/<action>.md`、`prompts/auxiliary/<file>.md`、`startup.md`／`finish.md`；prompts 模块负责读取、映射和组合这些正文。任务说明、当前 action 的 method 与 boundary 通过 CLI `task --get` 的 `WorkflowTask.instruction` 呈现；AgentContext 的常驻段只放 system 与状态内稳定的辅助／工具文本，不重复 method／boundary。当前 activity／action、scope 和派生读取等权限值随 `WorkflowTask.details` 或 backend 结构化任务数据返回，由 CLI 统一呈现；details 仍是现有字符串元组，CLI 以“范围”键列出，权限行与 scope 行共用同一元组。startup 中的 activity、action、item 和权限记录启动时快照，当前值以最新 task 为准；辅助文本只说明状态内稳定规则，阶段切换由新任务的 instruction 说明方法和边界。controller 是合法 activity／action 与派生读取权限的唯一来源；提示词模块不得反向依赖 controller／storage／harness，也不授予权限。缺失必需来源或权限不一致在消费和启动前失败关闭，不裁剪或回退。finish-only 只保留系统文本、完成说明与状态内稳定辅助，不重发方法、任务或材料。runner 选择来源与启动数据，prompts 组合消息，AgentContext 的公开接口接收授权的稳定来源，Agent 执行本次调用。接口见 AGENT 2—5，组合职责见 WORKFLOW 3.5。

状态、阶段和对象的耗时分别统计。同一 Agent 内换阶段只更新阶段开始时间，换经验只更新对象开始时间及循环计数；仅跨业务状态启动新 Agent 时更新调用 ID 和状态进入时间。CLI 消费当前判断与选择下一对象时，先写 journal 再安装知识、保存 checkpoint 并返回下一工作项，避免重复提交导致重复入队或一次返回多个工作项。重复提交按 taskId 返回原回执；同一请求的重试从 checkpoint 恢复，不重做已消费判断。运行中只把最近确认持久化的原始知识当作 `knownKnowledge`，不会把运行期间被外部改写的 JSONL 当成下一次提交的 before 基线；submit、确认结束、推进和 finalize 都先核对当前原文仍等于该已知值，不等即拒绝。安装失败或安装后的 checkpoint 发布失败后，本进程标记为 faulted，task、seek、重复回执和后续成功提交都失败，只有新进程按 checkpoint 重试恢复后才可继续；安装前 journal 写入失败则回滚当前提交，不进入 faulted。

会话失败、取消、提前结束或显式结束本轮时，保留最后的业务状态和阶段，完成必要收尾并记录执行描述。已经消费的判断、已应用修改、回执和 checkpoint 保留，当前未完成项不能记为已查，不自动回滚或重放。资源不足直接报错停止，不阻塞等待补充。普通日志和模型文本不决定状态完成；先验重组及后置维护不返回本轮经验质疑。

checkpoint 保存 activity、action、当前任务、队列、已查集合、标记及理由、阶段权限、scope、回执、`reservedResourceIds` 和两份知识快照，用于同一请求的重试恢复，已消费的判断直接恢复。checkpoint 作为 state.json 内的字段持久化，正常请求的业务状态由 controller 维护。不同请求（包括 ask、chat）不能覆盖未完成 checkpoint；当前文件断损或知识被外部修改时拒绝自动续跑并保留现场。

所有纯 checkpoint 变更——`confirmStateEnd`、`advanceState`、`prepareFinalize`、`recordCommit` 及其他只更新 controller／finalize／commit 元数据的写点——都不安装任何 JSONL。若 checkpoint 持久化失败，必须把这些内存字段恢复到写入前状态并报错，不能保留“内存已推进、磁盘未持久化”的半成功状态；此类失败不进入 faulted。只有提交事务才涉及知识安装：安装前 journal 失败回滚本次提交且不进入 faulted；知识安装失败或安装后的 checkpoint 发布失败，本进程进入 faulted，知识可能处于“已安装但未确认”状态，只能由同一请求的 checkpoint 恢复继续，不能假报成功。checkpoint 写入以同目录临时文件刷新后原子替换 `state.json`，发布只在替换成功后视为成功；上层不得先写成功结果再以发布失败为由假报失败。该原子性只针对单个 `state.json`，不扩大为三份 JSONL 的跨文件事务，也不承诺崩溃后恰好一次。

### 3.7 控制面与命令行契约（业务控制流已接入）

控制面是 `workflows/` 中的业务编排，与知识库和 harness 职责分离。它由主程序持有，保存本次业务运行的状态和进度，经 storage 读写知识。Agent 由主程序启动，通过本机 CLI 读取主程序中的数据、领取任务和提交答案；CLI 不自行保存业务状态，也不推进队列。控制面类关系、上游 Agent 接入和完整模块协作见 [WORKFLOW](WORKFLOW.md)，本节保留业务状态与任务协议的基线。

| 职责 | 控制面（主程序）负责 | 不负责 |
| --- | --- | --- |
| 状态所有权 | activity／action、当前任务、队列、已查集合、完成记录、阶段权限；运行中为权威状态，重试时从 state.json 的 checkpoint 恢复 | 不从模型文本推断完成，不让普通读取方凭状态文件自行推进队列 |
| 任务分发 | `task --get` 返回当前任务与提交格式，`task --set` 成功后返回下一任务或完成 | 不要求 Agent 保存队列，不让 CLI 自行推进 |
| 知识读取 | `seek` 只读，按请求时的阶段过滤后交给 storage | 不改状态、不预拼材料包、不接受放宽范围的参数 |
| 提交处理 | 核对当前任务与格式，应用修改，消费并选择下一任务 | 不把业务修改推迟到会话结束后的纯校验，不等会话结束后才消费 |

控制面使用以下既有类型，不新增平行类族。下表是当前字段—操作—关系映射；DATA 的 core 接口表和 AGENT 的 harness 接口表继续保留，代码与字段逐项对应按此表核对。

| 类型 | 字段 | 操作 | 关系与职责 |
| --- | --- | --- | --- |
| WorkflowRequest | operation、text、materials、mergeIds、question | `__post_init__` 校验、`toDict`；请求 key 由公开薄入口 `requestKey(request)` 委托有界协作者 `_RequestIdentity` 计算（材料清单与 key 同属该对象），不是成员方法 | 一次 add／merge／ask 的不可变请求；controller 持有。材料清单的 path／size／sha256 参与请求 key，同路径内容变化即拒绝重试 |
| WorkflowTask | taskId、activity、action、itemId、instruction、example、details | `toDict`／`fromDict` | controller 创建并冻结当前任务；`instruction` 只放 prompts 组合的任务说明、method 与 boundary。`details` 是 `tuple[str, ...]`，首项为当前阶段权限行，后续可带 scope 行；CLI 以“范围”键列出，不新增详情对象或平行协议。`example` 是明确标注的提交 JSON 示例，CLI 只呈现，不自行拼任务 |
| SubmissionResult | text、stateComplete、finished、nextTask；派生 nextTaskId | `toDict`／`fromDict` | controller 消费提交后返回并缓存；`stateComplete` 只表示本业务状态完成，`finished` 只表示已跨最后状态边界；channel 只序列化，terminal 不把回执改写成完成 |
| WorkflowController | library、request、当前 task、entry／pending 队列、checked／marked 及理由、completed 与回执缓存、checkpoint 状态、faulted | 构造时调用私有 `_start`（没有公开 `start`）、`task`、`submit`、`confirmStateEnd`、`advanceState`、`checkpoint`、`recover`、`prepareFinalize`、`recordCommit`、`query`、`expectedDerivedVisible`、`validateStagePermissions`、`validateTaskPrompt` | 唯一业务状态持有者；只经 KnowledgeLibrary 公开接口读写，scope 校验使用 `parseContents` 返回图的公开方法，不自行解析 JSONL；负责队列、权限、校验、消费和 checkpoint，不打印、不保存终端文本 |
| WorkflowRunner | controller、task_directory、materials_file、material_paths、work_directory、python_path | `run(agentFactory, run)`、`_invoke`；以 activity 识别当前业务状态并在 activity 推进时调用工厂，action 仅作为状态内阶段；选择来源与启动数据、经 prompts 组合消息、创建 AgentContext；材料启动视图由 runner 方法持有，运行计时与时间戳归 `_RunObserver` | 每个业务状态由工厂创建独立 Agent 并获得一次独立上下文调用和一个 WorkflowChannel；同一状态内的 action 变化、task 与 finish-only 复用该实例，activity 推进后不复用；通过 AgentContext 的公开接口设置材料；跨状态要求执行状态为 succeeded，并满足 stateComplete 与 stateEndConfirmed |
| WorkflowChannel | invocation_id、controller、cancellation、私有 `_token`／`_lock`／`_query_encoder`；只读属性 `taskFile`、`fatalReason` | `environment`、GET／POST task、POST query、fatal 处理；错误分类由 channel 方法持有，查询结果编码由 `_QueryEncoder` 持有 | 单次 invocation 的本机回环路由；转发 controller 并只编码 HTTP JSON，不持有业务状态、不缓存终端排版、不写 checkpoint；token 私有，不成为公开字段 |
| WorkflowResult | status、activity、action、answer、counts、reason | 构造时校验结果形状并复制 counts，无持久化操作 | runner 返回给 CLI；只汇总实际运行结果，不写 graph／checkpoint，也不替代 AgentResult |

`add` 入口只负责装配和启动本轮；当前任务、队列、阶段权限、提交 JSON 示例和校验由 controller 持有，CLI 只通过统一终端出口渲染 YAML，不保存这些业务数据。命令行分为两类：查询命令不改变状态；任务命令通过传输 taskId 定位主程序内存中的任务。新提交必须匹配当前任务，旧任务的相同提交只重放缓存回执，不消费当前任务。二者都通过本次调用的本机回环通道访问主程序，并使用现有调用凭据。查询的“静态”指不改状态，不是绕过阶段权限；实现上 `seek` 是只读路由，`task` 是状态路由。workflow 使用独立的 WorkflowChannel 提供这些路由，复用 `OPENLIBR_SUBMISSION_URL`、`OPENLIBR_SUBMISSION_TOKEN`、`OPENLIBR_INVOCATION_ID` 的环境变量命名。跨状态成功由 Runtime status 为 succeeded、`stateComplete` 和 `stateEndConfirmed` 共同检查。

| 命令 | 性质 | 用途 | 返回 |
| --- | --- | --- | --- |
| `python -m openlibr seek --tag` | 只读 | 全部 tag | YAML 标签列表 `[{id, name}]`；链规则见 5.5 |
| `python -m openlibr seek --tag TAG` | 只读 | 按名称查找指定 tag 及其关联经验 | 末端由统一终端出口渲染 YAML `{id, name}` 与经验视图，后接 @ 传 Tag 实例；禁读阶段过滤派生 |
| `python -m openlibr seek --exp EXP-ID` | 只读 | 单个 exp | 该经验的末端视图，关联项显示 `{tag: id, name, relation, reason}`；禁读阶段拒绝派生 |
| `python -m openlibr task --get` | 只读 | 当前任务 | 结构化任务；统一终端投影为任务、对象、说明、范围（`details` 的权限与 scope 行）和 JSON 字符串示例；无任务时告知完成或错误 |
| `python -m openlibr task --set "<json>"` | 写 | 提交当前任务答案 | 结构化回执；有效则附下一任务或完成 |

`seek` 不提供解除派生禁读或扩大范围的参数。禁读阶段由主程序裁掉派生正文、标题、cue、摘要和转述；拒绝信息也不能回显。`seek --tag TAG` 返回 title、cue 时同样按阶段过滤，不能先返回再让 Agent 忽略。经验的内容与引用保留 DATA 的 toText 契约，管道查询的末端 YAML 和参数解析见 5.5。

CLI 的终端输出只由一个统一出口负责：handler 返回现有的 WorkflowTask、SubmissionResult、WorkflowResult、AgentResult、Config 等实例，不自行 print、safe_dump 或组织排版；查询链的 `@` 把实例传给下游，没有下游时由终端出口统一 safe_dump 到 stdout。单命令也按长度 1 的执行链处理。中途任一段失败都写 stderr 并以非零退出，信息带命令段索引、命令和具体问题，stdout 不保留部分成功结果。channel 只把实际对象编码为 HTTP JSON，runner／controller 不导入 YAML、不拼终端文本；服务端的查询链在段间保持同一批实例，不经过 YAML／JSON 往返。命令行业务输出不做 JSON：`config`、`chat`、`add`、`ask` 用 YAML 或平实文本，`task`、`seek`、`hist`、`trace` 用平实文本／Markdown／YAML，YAML 采用规整缩进。JSON 只用于明确标注的提交格式说明；`task --get` 的示例必须以明确的 JSON 字符串声明，示例对象不得呈现为命令输出。提交答案仍为 JSON；本机 HTTP 请求／响应、JSONL、日志和 `config.json` 内部仍是 JSON。`ask` 的 `abstract`／`reference` 以 YAML 输出，内部 `compose_answer` 的提交使用相同字段结构的 JSON。复用现有类型，不新增通用 Command 基类／框架、命令注册表、执行框架、根目录输出模块或临时业务属性；PyYAML 为正式运行时依赖，只在终端出口使用。

CLI 由有界协作者承担，不建立命令类族或执行框架：`CliApplication` 持有本次 argv／环境快照、显式分派、退出／错误翻译、命令编排及版本／banner 呈现；`CliParser` 持有 argparse 树、材料路径校验回调、全局选项拆分、查询链语法／校验、链式帮助与错误段定位及命令推断；私有 `_Parser` 只实现 argparse 帮助／错误和按命令懒加载的 epilog 来源，不写终端流；`TerminalOutlet` 是唯一 stdout／stderr 出口，只做 YAML／文本投影并在序列化失败时抛出 CLI 自有异常，不做业务判断；`WorkflowClient` 持有 task／查询的环境快照、HTTP 访问和 taskId 绑定；`WorkflowInvocation` 持有 add／ask 的 prepare／bind 生命周期，在打开 RunLog 前完成资源校验并缓存已解析材料与请求 key，再与 controller、runner、finalize 协作；`ChatInvocation` 持有 chat 的上下文装配、Agent 调用、作用域内 RunLog 阶段发布和结果收尾。`CliApplication` 在 Config.load 后打开并关闭顶层 chat RunLog，`ChatInvocation` 不建立该作用域。`openlibr/cli` 不保留模块级私有 `def _xxx()`，模块级只允许 `main`、`runAdd`、`runAsk`、`taskGet`、`taskSet`、`runQuery` 这些稳定的薄入口／适配函数。查询链在进程内以 `list[dict]` 段描述传递，不包装成 QueryChain 对象。CLI 仍是薄客户端，业务状态、队列、权限和提交校验归控制面，终端只经唯一出口输出。

检索复用同一控制面：`task --get` 返回 `answer_question / compose_answer`；`seek` 只读；`task --set` 只提交一次最终 `abstract`／`reference` 回答。`locate_entry`、`explore`、`compose_answer` 表示同一 Agent 的认知方法顺序，不是三个可分别提交的控制面任务，也不要求中间提交。检索没有队列，完成一次有效提交后即告知任务完成。

`task --get` 的常规输出用 YAML 组织；JSON 只出现在明确标注的提交格式示例中，且示例必须声明为 JSON 字符串，例如：

```yaml
任务:
  activity: question_experiences
  action: judge_current
  item: exp-example
说明: 判断该事实是否需要新增问题 tag。当前 action 的 method 与 boundary 由 prompts 组合后随任务返回。
范围:
  - 当前事实与固定旧组织
提交格式（task --set 使用 JSON 字符串）: '{"questionTags": [{"tag": "packing", "reason": "该事实涉及打包条件"}]}'
```

当前 `details` 是字符串元组，首项为阶段权限行，后续可带 scope 行；CLI 使用“范围”键，不另造“详情”键、详情对象或平行协议。

`提交格式` 的值是提交时使用的 JSON 字符串，不是嵌套的 YAML 对象；该字段只是在解释提交结构，命令业务输出本身仍不是 JSON。只有需要说明提交结构时才在文本中附此示例；没有额外格式要求时不重复 schema。`task --set` 只发送答案本身，不重复携带 activity／action／item：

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
- `Association`：`{tag: nonempty string, relation: "Primary"|"Related", reason: string}`；`tag` 是名称（允许中文），由 graph 边界解析为 canonical Tag。Primary 表示经验落在该标签的问题范围内，标记该标签时参与待查事实扩展；Related 表示可用于组织或查询但不触发范围扩展。`reason` 说明该关联为何成立以及为何选择该层级，不是事实证据、标签定义或递归深度。
- `Change`：`{expId: nonempty string, detach?: string[], connect?: Association[], revise?: Association[]}`；detach 也是标签名称输入。
- `DerivedCreate`：可选 `id`；必需 `title`；可选 `cue`、`conclusion`、`desc`（均为 string）；可选 `tagAsso`（本阶段只能为空数组）。
- `DescPatch`：`{title?, cue?, conclusion?, desc?}`，值均为 string。
- `FactPatch`：`{title?, cue?, conclusion?}`，值均为 string。

`FactInput.id` 和 `DerivedCreate.id` 都可省略：省略时由经验工厂按已校验 title 请求 graph 分配 `exp-XXXXXXXX`，显式 id 原样使用且不要求哈希格式。controller 只把可选 id 与内容交给现有工厂、在 `_mutate` 内创建并采用返回的 `experience.id`，不自行调用 `nextResourceId`、不维护前缀或身份预留集合；Tag 的 `createTag(name, id=None)` 同样只经 graph 分配器。分配算法和交叉唯一性校验收在 graph，不复制到 storage、CLI 或各 handler。

空数组规则：`judge_current.questionTags`、`tag_derived`／`tag_facts`／`edit_description` 的 `changes`、`edit_derived` 的 `create`／`update`／`delete` 允许为空；`prepare_input.facts` 与 `reorganize_tags.changes` 必须非空，无需改组时提交 `noChange:true`。

`detach`、`connect`、`revise` 的字段和校验按 DATA 的关联操作；`prepare_input` 按 fact.jsonl 的记录契约，固定事实及依据内嵌 JSON；派生正文为 desc 文本。检索提交与 ask 返回统一使用 abstract、reference，具体见 5.4；不另加 answer、references 或 uncovered 字段。

提交格式没有独立的 JSON Schema 文件，也不是由某一处机器可读定义生成的统一 schema。当前可执行的约束分散在：本节 action 字段表与 5.4 的检索结构；DATA 第 2—5 节的数据与补丁约束；`workflows/controller.py` 的 task 示例和各 handler 校验；`core/builder.py` 的 `parseAssociations`／`_editable`，`core/factual.py` 的 `parseFacts`／`validateReference`，以及 `core/experience.py` 的可编辑字段校验。因此字段示例、handler 校验和文档表格可能漂移；`task --get` 是当前任务格式的运行时说明，提示词不复述 schema。不要为统一输出再引入新协议或新 schema 类。

| 重复或异常提交 | 处理 |
| --- | --- |
| 同一任务重复提交同一答案 | 返回同一结果，不重复应用或再弹一项 |
| 内容不符合当前格式 | 立即拒绝，不消费，当前任务保留 |
| 当前任务已完成或没有任务，且 taskId 未命中缓存 | 拒绝提交，告知完成或返回当前任务 |
| 存储应用失败 | 不返回有效结果，不推进；保留 journal，重启后按前后快照恢复，跨文件原子性见 DATA 第 7 节 |

`task --set` 的答案仍是纯 JSON；`invocationId`、`payload` 和 `taskId` 只是 HTTP 传输层字段，不构成业务队列。CLI 自动把 `task --get` 返回的 taskId 写入本次私有任务文件（`OPENLIBR_TASK_FILE`）。绑定规则如下：

- 同一任务的 `task --get` 不改变绑定；状态完成后再次 `task --get` 也不清除最后提交的 taskId，以便重放最后一次提交。
- `task --set` 只读取当前绑定，不更新绑定。未重新 `task --get` 时重复执行相同 `--set` 会重放旧 taskId 的缓存结果，不会消费当前任务。
- 要继续下一项，必须先执行 `task --get` 绑定新任务；此时再提交相同 JSON 是针对新任务的答案，不是旧请求的重试。
- 本次或恢复后的控制面生命周期内，任何时刻带旧 taskId 的 HTTP 请求都返回该任务的缓存结果，不消费当前任务。同一 taskId 携带不同 payload 会被拒绝。
- 上述规则定义任务绑定、提交校验、即时消费和回执重放行为。task --get、shell 历史与文件读取的可见范围分别由接口和资源权限确定。

同一 invocation 的 `seek`、`task --get` 与 `task --set` 串行处理；读取只看到某次提交应用前或应用后的完整状态。`complete` 是当前业务状态的完成记录，Agent 正常结束会话；跨状态仍要核对执行结果，后续失败不回滚已消费项。

同一请求重试时，主程序读取 `state.json` 的 checkpoint，恢复 activity、action、当前任务、队列、已查集合、标记及理由、阶段权限、scope、回执和 `reservedResourceIds`，并继续未完成工作；不重做已消费判断。恢复按严格结构校验 bool、列表、任务、回执和知识快照，不做宽松类型转换；`checkpoint.knowledge` 是最近确认持久化的原始文本，运行中外部改写的 JSONL 不能成为新的 before 基线。恢复预留在 `reservedResourceIds` 基础上合并 base、当前和 journal 各知识快照里的资源 id，并由库 reload 重新读取可到达历史 blob 键与提交 trailer；该字段保存完整非 live 预留集合，不只是本轮删除。恢复还校验 activity／action 与任务、`stateComplete`、`finished`、`derivedVisible` 的跨字段不变量；派生权限按 activity／action 推导，不信任 checkpoint 中独立的权限 bit。不同请求（包括 ask、chat）遇到未完成 checkpoint 时拒绝启动，不覆盖它。请求身份包含材料清单的 path、size 和 sha256，同路径内容变化的重试也会被拒绝。已完成状态但 Agent 未正常结束时只重开该状态的收尾路径；整轮完成但 Git 提交失败时只补提交；提交后、清理 checkpoint 前崩溃时先验证已有 Git 版本，已有匹配提交就不再造第二个。checkpoint 断损、`state.json` 截断或非对象、顶层 digest 不符或知识文件被外部修改时报告错误并保留现场。

更新流程在取得非阻塞库锁后先重新读取知识库，再确定知识原文和基线版本；其他 config 已提交时不会被打开时的旧图覆盖。库锁被占用立即报 LibraryBusyError，不等待。阶段安装只写入图表示真正变化的 JSONL，未变文件保留原始字节。Git finalize 只跟踪三份 JSONL，要求库路径是自身仓库根；无变化不初始化旧库、不空提交；另一 config 已提交时，在最多 100 个祖先中按 message、父版本和 Git clean／filter 后的 blob oid 找到本 checkpoint 的提交，找到只确认，不覆盖新 HEAD；找不到则拒绝。工作区外变仍按原始文本比较，Git 匹配尊重 autocrlf 和 gitattributes。

实现状态：`workflows/controller.py` 已实现五个更新／整理状态、`answer_question` 的任务绑定、校验、即时消费、进程内 taskId 缓存、完成记录、材料清单与请求 key、已知持久化知识、外部变化检测、faulted 阻断、跨字段恢复校验、前后知识快照 journal 与 checkpoint 恢复；资源 id 由 graph 的 SHA-256 分配器和统一校验器生成／校验，controller 只经经验工厂取得新 id，不维护前缀或身份预留规则；`workflows/runner.py` 通过工厂为每个业务状态创建 Agent（同一实例不跨状态复用，状态内 task 与 finish-only 复用），并且只在调用正常结束且 `stateComplete` 且 `stateEndConfirmed` 时跨状态；`storage/library.py` 提供非阻塞知识库锁、锁内 reload、Git 版本检查、clean/filter blob 验证与整轮 finalize；`workflows/channel.py` 提供 task／seek 路由，`cli/knowledge.py`、`cli/workflows.py`、`add`／`ask` 入口均已接入。三份 JSONL 文件仍不是跨文件原子写入，外部并发读取语义不超出 DATA 第 7 节的说明。来源校验和业务提示词组合已有实现，AgentContext 公共接入的接口见 AGENT 2.6、3.1；提示词正文由 `prompts` 资源承担；controller 的 scope 与预留解析走 `KnowledgeLibrary.parseContents`／`resourceIds`；纯 checkpoint 写点均有失败回滚。这些归位不改变已实现的回执、队列和恢复语义。

## 4. 可见范围与操作边界

| 当前活动／条件 | 可读经验 | 可修改内容 |
| --- | --- | --- |
| 事实暂定标签 | 事实与实际关联 | 入口事实的暂定标签 |
| 质疑与范围发现循环 | 事实与旧组织 | 只修改程序的标记、待查和已查状态 |
| 范围已闭合，正在重组标签 | 收集的事实与标签 | 标记范围的组织；不读派生 |
| 重组完成后的派生维护 | 此时加载相关派生，附事实和新组织 | 派生先内容后关联，允许新增与删除 |
| 事实后置维护 | 相关事实与新组织、必要后置认识 | 事实先关联后描述，固定事实及依据不变 |
| 检索 | 两类经验及依据 | 不因检索而写库 |

过滤覆盖上下文、查询、按 id 读取、全文／向量召回、文件索引及会话恢复。程序可以持有完整图，但模型不能通过普通文件工具绕过阶段范围读取派生 JSONL。具体限制方式须按 harness 能力落实，不能只靠“忽略派生”的提示词。下游授权与资源装配见 WORKFLOW 2—3，上游通用执行边界见 AGENT。

后置维护中的新认识不自动倒回本轮范围发现。后续工作调度和涉及派生的索引规则尚未确定；标记、队列、已查与回执已由 checkpoint 保存。

## 5. 检索：回溯形成当前回答

检索遇到资源不足或记录失败时按 6.1 直接停止并报告失败，不阻塞等待补充；这不作为探索循环的业务分支。

### 5.1 探索方式

调用方不必知道答案关键词。管理员从问题、条件、项目背景和参考文件／目录选择入口，读经验 cue，选择正文，再沿该经验的其他标签探索。`ask "问题" [PATH ...]` 与 `add "说明" [PATH ...]` 共用材料通道：后续位置参数只能是已存在的绝对文件或目录路径，由 parser 区分；本次精确只读挂载及路径索引由程序提供，不因问题文字中出现路径就自动授权，也不因检索而入库。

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
    note right of answer_question : 探索循环在同一 Agent 内进行；仅 compose_answer 是可观察提交；资源不足直接停止，不新增状态
```

| 认知方法 | 说明 |
| --- | --- |
| locate_entry | 从问题、条件、项目背景或参考文件／目录确定入口及检索方法；不单独提交 |
| explore | 读取 cue、正文、事实引用与其他标签关联，逐条判断路径是否成立；条件不成立时撤回，直到无有效路径或已足够；不单独提交 |
| compose_answer | 一次性提交条目、依据状态、适用条件、信息缺口和未覆盖范围；这是 v1 唯一可观察的检索 action |

检索只读，不因本状态写回知识库，也不创建知识库目录、JSONL 或 Git 仓库。入口未命中、路径全部失效或资源不足停止时，以当前 activity／action 记录结束，不能把未覆盖范围描述为已查完。

### 5.3 访问时序

```mermaid
sequenceDiagram
    actor U as 调用方
    participant P as 程序编排
    participant A as 检索管理员
    participant C as CLI 工具与提交
    participant G as graph／经验存储
    U->>P: 问题、参考文件或目录的绝对路径
    P->>P: 校验材料及隔离边界，声明精确只读挂载
    P->>A: 方法、项目背景、问题与资料索引
    A->>C: 查询标签、经验 cue 与关联
    C->>C: 解析整条查询；按独立 @ 分段并校验衔接类型
    opt trace HASH 选择历史版本
        C->>G: 解析完整提交哈希，读取该版本 tag／fact／deriv 三个 JSONL
        G-->>C: 历史只读 graph，附所选提交来源
    end
    C->>G: 在当前或所选版本内查询，执行当前阶段权限
    G-->>C: 可见的 Tag／Experience 实例
    alt 后接 @ hist n
        C->>G: 传递实例及版本上下文，读取最多 n 条相关变更
        G-->>C: 可见历史记录及来源提交前八位哈希
    else 查询在此结束
        C->>C: 保留查询对象与来源
    end
    C-->>A: 查询链末端由唯一终端出口输出 YAML
    opt 任一段失败
        C-->>A: stderr 标注段索引、命令和具体问题；非零退出，stdout 无部分结果
    end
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
- 信息缺口、未覆盖范围及停止原因；资源不足或记录失败后结束时报告失败或未完成，不表示所有路径已查完。

缺少条件时只询问会改变选择的信息；无法补充时仍可给有条件候选。检索输出不等于完成外部任务，也不悄悄改写本次引用的事实或模型。

### 5.5 沿 Git 版本回溯

检索增加时间方向：除沿当前标签与经验关系探索外，可以查看对象的变更记录，再进入指定提交中的知识图。Git 提交时间表示本库完成一次更新的时间，事实发生时间仍以经验内容为依据。历史查询不修改工作区、不创建版本、不回退 workflow 或 checkpoint。

| 查询 | 语义 |
| --- | --- |
| `seek --tag` | 列出当前或所选版本的标签 |
| `seek --tag TAG`、`seek --exp EXP-ID` | 取得当前视图中的标签或经验 |
| `hist [n]` | 从 `HEAD` 回溯全库可见变更记录；`n` 为正整数，默认 `1` |
| `seek --tag TAG @ hist [n]` | 回溯该标签的相关变更 |
| `seek --exp EXP-ID @ hist [n]` | 回溯该经验的相关变更 |
| `trace HASH @ seek --tag TAG` | 在指定提交的知识图中查询标签 |
| `trace HASH @ seek --exp EXP-ID @ hist [n]` | 在指定提交定位经验，再从该版本向前回溯 |

所有查询共享同一输出规则：`@` 传递实例，中间结果不打印，只有查询链末端由统一终端出口渲染 YAML；命令 handler 不自行打印或排版，中途任一段失败写 stderr、以非零退出并标明段索引与命令，stdout 不留部分结果。这不属于某个单独命令的输出特例。查询链的段描述始终是 `list[dict]`，由 `CliParser` 解析、`WorkflowClient` 传输，不引入 QueryChain 或独立执行对象；历史查询不改变薄客户端与控制面的边界。

`hist` 每个提交返回一条记录：`{commit: 提交前八位, parent: 父提交前八位或 null, changes: [{kind: "experience", id, change} | {kind: "tag", id, name, change}]}`，其中 `change` 为 `created`、`updated` 或 `deleted`。提交来源只用 `commit`／`parent`，不另设 `commit8`／`parent8` 双协议；同一提交的多个可见对象变更合并在该条 `changes` 中。

`n` 限制返回的相关提交记录条数，不限制最多检查的 Git 提交数；一个提交对应一条记录，可包含多个可见对象变更，无关提交不占条数，找到不足 `n` 条时返回实际结果。默认沿起点提交的第一父提交主线从新到旧回溯；起点本身的变更也参与匹配。`trace` 改变同一条查询链的版本上下文，不改变后续独立命令或当前活动图。

回溯按对象身份筛选，不能把三份 JSONL 的文件级 `git log` 当作单个对象历史。经验按 `id` 比较内容和关联；标签按稳定 `id` 比较名称、成员关系与 `relation`／`reason`，改名是同一身份 `updated`，不作新旧名称的两次创建。相邻经验仅改正文不自动算作标签组织变化。全库 `hist` 展示可见对象的新增、修改和删除记录；纯排版变化不制造对象事件。孤立标签即使没有经验成员也保留并出现在历史；前后都只被隐藏派生关联的标签不产生可见历史事件，也不泄露隐藏成员或名称。

当前视图中已经删除的经验或已经消失的标签，普通 `seek` 返回不存在，后接 `hist` 也不会生成占位或幽灵对象。先用全库 `hist` 找到变更记录，再通过 `trace` 进入包含对象的历史版本进行 `seek`。删除记录须标明删除行为和删除提交；同时给出删除前父版本的定位，使调用方能够进入仍有该对象的版本。`trace 删除提交 @ seek 已删除对象` 仍返回不存在。

历史来源显示提交哈希前八位，命令直接传 `HASH`，不带 `#`。内部先解析为完整提交标识，短哈希不唯一、非提交对象、无效哈希均报错。当前图可能包含未提交更新，此时来源标注为当前未提交；`HEAD` 版本和 `hist` 记录均以真实提交为准，工作区和 checkpoint 不作为历史版本。来源由查询执行上下文保管，渲染时标注，不在 `Tag`／`Experience` 上增加版本或临时属性。

所有历史读取沿用请求时的阶段权限，包含 `hist` 的变更摘要、`trace` 后的标题／`cue`／正文、删除事件以及对象过滤。事实贴标签、质疑和标签重组期间仍不能看到历史派生；Git 原始提交说明也不能未经筛选转述派生内容。只能在完成过滤后计入 `n` 条可返回的记录。

该设计补充 `seek` 的读能力，不改变 `task` 的 JSON 提交和 `ask` 的 `abstract`／`reference` 字段结构；历史来源可在摘要中明确交代。当前 `ask` 的引用仍需通过既定校验，引用已删除对象或只在历史版本存在的 `title`／`cue` 的结构化提交尚未在本节扩展，不能自行添加 `reference.commit` 字段或绕过校验。命令解析和实例传递的详细契约见 WORKFLOW 4.7。

实现状态：只读查询链、唯一的 `--tag [TAG]` 参数、`hist`／`trace` 和末端统一 YAML 输出已实现；`storage/library.py` 已提供 `resolveCommit`、`readVersion` 和 `history`。整条只读链在一次 HTTP 请求内完成，服务端段间保持实例，不经过 YAML／JSON 往返。历史读取沿用当前请求的阶段权限，不写 graph、state 或 checkpoint，也不改变提交格式。

## 6. 硬边界、演化与未完成

人可以指定不可由 Agent 自主改动的硬点和硬边。Agent 能读取它们，并围绕其建立软组织，但不能删除、合并、改义或用替代名字消解承诺。硬点不自动冻结全部软邻接；哪些连接被锁定需要明确。

例如保留 SME、GEMM 工程对象不意味着永远固定它们在目录里的父节点。触及硬边界时保留事实和冲突，交由人判断，而非自动取得越界权限。

RSI 可演化的是知识文本、软组织与管理员指导；固定流程、程序架构及人设硬边界不在自主改写范围。自改常驻方法、多职责 Agent 和主动整理是候选实现能力，不预设首期必须多进程或多 Agent。

失败、缺失材料、硬边界拒绝和资源不足需报告实际状态，不把停止称为自洽。不以附加 LLM 审查所有产物来填补设计缺口。

### 6.1 资源不足与执行失败

资源不足可以发生在任务准备、Agent 调用、CLI 往返、结果消费或状态转换期间。程序直接报错停止，记录 failed 或明确的错误原因；不按预算设置启动条件，不等待补充资源或充值，也不裁剪输入、把必需材料换成摘要或跳过未完成工作。

HTTP 请求线程中的致命 I/O、内存或 checkpoint 故障会触发本次调用的 cancellation Event，停止正在执行的 Harness；runner 将此类停止记为 failed，而非用户主动 cancelled。不能只向模型返回 500 后让它继续运行；这类故障必须通过取消实际停止 Harness。Agent 调用不设总运行时长或状态墙钟 deadline，只有版本探测、HTTP 请求、环境探测和进程回收等确定性有界操作可各自使用底层超时。可修正的 JSON／字段错误仍在原会话返回，不触发取消。

停止时保留当前 activity、action、工作项、已消费判断、已应用修改和 checkpoint，不自动回滚知识写入，也不自动重放。正在执行的调用按执行控制机制停止，确定性操作在安全边界结束并记录实际结果。只有显式重试同一请求才从 checkpoint 继续；不自动重试，不把资源不足当作业务状态或完成条件。

日志、状态或 Git 收尾失败同样停止后续业务动作并报告错误；成功只有在 Git 版本确认后才清理运行检查点。诊断和必要资源回收不被业务错误阻断。

## 7. 验收与待定事项

### 7.1 验收场景

| 场景 | 应有行为 |
| --- | --- |
| 成功、失败或零散输入 | 保留条件和观察，不凭一次结果泛化，不因失败而忽略 |
| 多次出现相似证据 | 保留必要区别和来源，整合认识而非无限新增孤立文档 |
| 新事实与旧模型不一致 | 事实优先，后置修订模型，不以模型覆盖反例 |
| 标记 tag 共享事实 | 待查去重，不在检查中重组，不因再次遇到就重查 |
| 本次未成功提交，或资源不足后停止 | 返回未完成或失败，保留 checkpoint，不跳入重组或宣称完成 |
| 问题不含关键术语 | 通过有依据的经验跨越找到新入口 |
| 相关但条件不匹配 | 区分相关与适用，返回限制或有条件候选 |
| 重组后再次检索 | 原来有效的事实仍可找到，新旧引用可解释 |

评价同时关注归纳、组织和找回效果，不能只统计记录数量。

### 7.2 尚未确定

- 首次建库、没有现有标签时的入口，以及无法初步归类的记录。
- 外界信息的接入范围、是否主动采集，以及内部行为记忆、方法自改、多职责和主动维护的首期范围。
- 重组结果的具体格式、旧标签清理和外部并发读取的一致性语义；本流程的 checkpoint 恢复已确定，三份 JSONL 仍非跨文件原子。
- 派生维护涉及范围的索引和后续任务调度；派生正文已确定为自由撰写的 desc。
- 入口召回、索引规模、排序和最终返回协议。
- 对外最终交付是条目、组织后的上下文或综合回答，以及是否提供 Skill 等导出；Skill 不作为当前两类经验之外的新数据类型。
- harness 原生指令载体、文件与工具范围、提交关联本次调用的具体方式。
- 固定事实录入错误的更正协议、历史追溯粒度；不把它混入日常可编辑补丁。
路径规则已确认，不列入待定：`Config` 的路径读取入口只有 `Config.getPath`，它只做 `Path(value)`。默认配置中的相对值保持相对 Path 语义，不按配置目录拼接。公共路径入口只接受 `str | Path`，用 `isinstance(value, (str, Path))` 校验后转为 Path；不 `expanduser`、不 `resolve`、不 `abspath`、不做 base 拼接，也不判断相对／绝对。路径形态由调用方负责；相对 Path 由操作系统／Path 按 cwd 语义处理。只有显式 `ensureDirectory` 才创建目录。实现与接口说明见 8.1。

## 8. 全局配置、资源与运行记录

Config、资源路径、日志、运行状态和 checkpoint 都是程序级设施，覆盖确定性操作、业务控制流和 Agent 调用，不归某个 Agent 或 harness 所有。Config、RunLog、chat 入口运行记录、workflow 业务进度日志、checkpoint 持久化与恢复、知识库 Git 收尾已实现；组件内部事件仍未接入。业务转换以 3.3 活动图为准，运行生命周期与观测对应见第 3.5—3.6 节；应用调用侧边界见 [WORKFLOW 第 1.1 节](WORKFLOW.md#11-全局设施的使用边界)，上游包不读取这些应用设施。

### 8.1 统一配置与资源管理（已实现）

`openlibr/config.py` 的 Config 是项目资源管家。正常启动时读取 `~/.config/openlibr/config.json`；目录或文件不存在时创建，并将完整默认配置写入 JSON。可通过 CLI 全局 `--config FILE` 或 `Config.load(FILE)` 指定另一位置。默认定位规则是启动入口，实际加载的 configFile／configDirectory 由实例保管，不在 JSON 内再保存一份可冲突的自身位置。`python -m openlibr config` 只显示配置文件与目录，输出为平实文本或 YAML；`config.json` 本身仍是 JSON，不随 CLI 输出格式改变。

Config.load 不启动 harness，也不创建全部资源目录。已有文件先解析校验，错误时报告位置并保留原文。缺少的已知项在内存中补默认值，不自动改写已有文件；save 才持久化当前完整配置。首次创建采用完整文件的原子发布且不覆盖并发创建的文件，save 采用同目录临时文件原子替换；这只是配置写入方式，不是会话沙箱或额外运行记录。配置文件可能包含环境变量凭据，创建和保存后的权限为 0600，不通过日志或错误信息输出配置值。

仓库 `scripts/setup.sh` 是统一的英文交互安装管理入口，默认管理并显示 OpenLibr 和 LibView 两者，可用 `--component openlibr|libview|all` 选择范围；所选组件均未安装时自动安装，已有安装时显示当前 checkout 与上次成功安装的 commit，按 Git 祖先关系区分同版本、可更新、回退、分叉或未知，再选择更新、重装或卸载；更新或重装时补装所选范围内缺失的组件。更新只安装本地 checkout，不自动 fetch／pull；回退、分叉或未知安装需显式选择重装。`--action` 支持非交互调用，`--check` 不安装、不初始化、不修改 shell 或安装回执。各组件成功后在所选 Python 环境 scripts 目录的 `.openlibr-installation.json` 原子记录源码路径、commit 和工作树修改标记；editable 安装的源码修改即时生效，回执不是不可变安装快照，跨组件操作不承诺事务性。

内部组件脚本在所选现有 Python 环境中安装程序，再通过同一 `Config.load()` 初始化默认配置，不复制配置模板、不覆盖已有配置、不创建知识库 Git 或伪造运行状态。命令路径缺失时提供用户级入口及有标记的 shell PATH 接入；已可识别时不修改 shell。卸载只移除所选环境中的程序及其拥有的入口，保留配置、知识库、日志和 checkpoint；两组件一起卸载按依赖逆序执行，LibView 尚在时不能单独卸载 OpenLibr。程序安装、命令可识别与 Agent 沙箱／原生认证就绪是不同检查结果；安装器不以安装完成宣称模型已可调用。使用说明见仓库 [README](../README.md)。

| Config 成员／接口 | 类型或返回值 |
| --- | --- |
| 私有 `_configFile`、`_values` | Path、dict |
| configFile、configDirectory、model | Path、Path、Optional[str] |
| load(configFile) | Config，类方法 |
| getPath(name)、ensureDirectory(name) | Optional Path、Path |
| toDict() | dict，返回独立副本 |
| getLoggingSettings() | dict，返回日志设置的独立副本 |
| revision(configFile) | Optional[str]，静态方法；返回原始文件字节的 sha256，缺失为 None |
| lockFile(configFile) | 上下文管理器；在 `.<config 文件名>.lock` 上非阻塞独占，竞争抛 ConfigBusyError |
| update(patch)、save(*, expectedRevision=未传) | void；save 始终在该锁内 0600 原子替换 |

load 是类方法；getPath 可返回 None，表示资源交由调用方或原生默认配置决定。`Config` 的路径读取入口只有 `getPath(name)`，它只把配置值转换为 `Path(value)`，不按配置目录拼接，也不展开 `~`、不 `resolve`、不 `abspath`。默认配置中的相对值保持相对 Path 语义，由操作系统／Path 按 cwd 处理。所有公共路径入口接受 `str | Path`，用 `isinstance(value, (str, Path))` 校验并转为 Path 后使用；不 `expanduser`、不 `resolve`、不 `abspath`、不做 base 拼接，也不判断相对／绝对。路径形态由调用方负责。只有显式 ensureDirectory 才创建相应资源目录。配置值的导出和查询返回独立副本，update 先合并校验再应用，对象键递归合并、列表和标量整体替换；这不改变 DATA 中经验内容补丁的逐键替换契约。Agent 调用不设总运行时长或状态墙钟 deadline。OpenLibr 配置只保存 `harness`、`model`、`paths` 与 `logging`；加载 `config.json` 遇到 `defaultHarness`／`harnesses`／`environment`／`executionEnvironment` 以及 adapter 专属 `paths.opencodeConfig`／`opencodeDatabase`／`opencodeAlwaysOn` 时明确拒绝，不静默忽略、不保留双写，也不提供兼容别名。所选产品名只保存在单值 `harness`；workspace、paths、env_vals 与 mode 由应用运行输入提供。拒绝时保留原文件原样；调用方按提示迁移后重新保存。

配置保存的并发协议是“锁内比较后替换”，不是让读改写变成事务：`revision(configFile)` 只读原始文件字节并计算 sha256（不存在返回 None），`lockFile(configFile)` 使用与配置文件同目录的 `.<config 文件名>.lock` 取得非阻塞独占锁，竞争立即失败。每次正常 `save()` 都在该锁内执行；调用方若传入 `expectedRevision`，进入锁时先计算一次当前 revision，并在临时文件完整写完、发布前再次计算，与请求值不符时抛明确的 ValueError、保留外部原文并清理临时文件。传 None 表示要求文件仍不存在，此时以现有 createOnly 的 `os.link` 语义发布，竞争出现的文件不会被覆盖而是报冲突。两次检查把外部手工编辑的窗口收窄到最终 replace 之前的极短区间，但该协议仍不宣称原子 compare-and-swap，也不声称对抗绕过该锁的外部写者或提供跨文件事务。Config.load 的首次创建原语保持不变，仍不覆盖并发创建的文件。

当前默认配置全文如下：

```json
{
  "harness": "opencode",
  "model": null,
  "paths": {
    "library": "library",
    "workspace": null,
    "alwaysOn": null,
    "temporary": "tmp",
    "artifacts": "artifacts",
    "logs": "logs",
    "state": "state.json"
  },
  "logging": {"level": "INFO"}
}
```

paths 支持额外的命名资源路径，值为非空路径字符串或 null；library 是知识库根位置，alwaysOn 是可选的默认 UTF-8 上下文源文件，temporary 是运行临时根，artifacts 是显式产物导出根。路径值按调用方提供的形态使用；相对值保持相对 Path，由操作系统／Path 按 cwd 处理，不自动展开 `~`、不 `resolve`、不 `abspath`，也不按配置目录拼接。`paths.workspace` 是应用侧项目目录输入，装配时写入 `EnvConfig.workspace`；运行工作目录只来自 `EnvConfig.workspace`，不由进程当前目录回填。`paths.temporary` 与 `paths.artifacts` 保留为应用资源，不是 Agent 配置。默认只创建 OpenLibr `config.json`，不立即创建 library、Agent 目录、sessions 或上下文文件。知识库的 Git 仓库只管理 `tag.jsonl`、`fact.jsonl` 和 `deriv.jsonl`；配置、日志、认证、会话和 checkpoint 不在该仓库内，也不自动提交 OpenLibr 源码仓库。

Agent 自有 `~/.agents/adapter/config.json` 不含 `schemaVersion`，只保存 `provider_config` 与 `revision`；harness 由 OpenLibr 业务配置的 `harness` 选中并在加载时作为显式 `impl` 注入，不写入该文档。`provider_config` 是按 provider 名索引的映射，条目只含 `gateway`、`api_key` 与 `models`，不保存 `headers` 或 `api_key_env`。workspace、paths、env_vals 与 mode 是应用运行输入，不写入该文档。模型发现缓存由同目录 `models.json` 保存，包含模型列表、发现时间、stale 标记和来源 harness，不含凭据；上下文由 `contexts/` 保存。`AgentConfig` 的 `adapter_home` 默认 `~/.agents/adapter`，在 open／load 初始化时固定为只读；没有构造参数、builder 入口或 setter，`saveTo`、`refreshModels`、`toBuilder` 与 contexts 都不能改写它。该目录不由 OpenLibr `configDirectory` 推导或覆盖。`AgentConfig.save`／`AgentConfig.saveTo` 接受 `expectedRevision`：`None` 只在文件缺失时创建，整数要求已发布 revision 匹配，冲突不覆盖；不带该参数的 save 才是显式覆盖。JSON 读写只作为 load／saveTo 内部实现；同目录 `models.json` 的缓存状态（`specs`、发现时间、`stale`、来源 harness）与原子替换归同级 `ModelConfig`。模型缓存只服务 LibView，pipeline 与 Agent 构造不读取。Agent 构造实时发现并验证模型，缓存损坏只影响 LibView 模型展示／选择与 Agent checks，显式 refresh 原子修复。`model` 是 OpenLibr 保存的默认模型选择，可为 null；pipeline 在构造 Agent 时把它经 adapter 的 `parseModel` 写入 builder，Agent 层不保存该选择。

Agent 环境来自 `EnvConfig.env_vals`，再与本次 run environment 合并，不修改宿主 os.environ。隔离语义由 `EnvConfig.mode`、`workspace` 与 `paths` 承载，ExecutionEnvironment／RunEnvironment 位于 `openlibr/agent/exec/`，每次运行由 Harness 基类打开和回收资源；`openlibr.agent` 下的执行依赖为 agent → harness → exec，通用配置与上下文位于三者依赖的 utils。sandbox 的临时工作区、临时 HOME／TMP 与回收由 exec 内部处理，不进入应用配置；`workspace` 为空时创建临时工作区，产物通过 `Agent.copyWorkspace(destination)` 导出。应用装配、模型选择与 workflow 覆盖见 WORKFLOW 第 2 节。

执行隔离采用白名单：`EnvConfig.workspace` 是核心工作目录，`EnvConfig.paths` 列出 sandbox 额外可访问的宿主文件或目录及是否可写；workspace 天然可读写，无需重复授权。workflow 装配只把本次素材、任务目录和显式声明的客户端资源放入 `paths`，不挂载整个仓库；知识库根、OpenLibr config、state、日志和 Agent 自有目录不进入白名单。原生执行明确需要的 session／config 文件必须由应用先加入 `EnvConfig.workspace` 或 `EnvConfig.paths` 白名单；sandbox 校验白名单，host 不执行白名单校验并由 harness 负责。配置、日志或会话目录不得整体挂载。workflow 只接受 sandbox 模式；host 模式在装配前直接拒绝。

#### 8.1.1 Agent 执行系统配置与 OpenLibr 应用配置

Agent 配置与 OpenLibr 业务配置使用不同目录和不同所有者。Agent 配置位于 `~/.agents/adapter/config.json`，保存 `provider_config`（provider 名、gateway、api_key、models）与 `revision`，不保存 harness、workspace、paths、env_vals 或 mode；harness 由 OpenLibr 业务配置的 `harness` 选中并在加载时作为显式 `impl` 注入。同目录 `models.json` 保存模型发现缓存，`contexts/` 保存上下文；OpenLibr 配置位于 `~/.config/openlibr/config.json`，保存 `harness`、业务路径、logging 和默认 model 选择。首次 Agent 配置通过公开 `AgentConfigBuilder` 配合 `AgentConfig.saveTo(expectedRevision=None)` 显式创建；后续更新传已发布整数 revision（LibView HTTP 投影为其十进制文本），冲突不覆盖。`AgentConfig.saveTo` 不带 `expectedRevision` 时保留已发布 revision，带 `expectedRevision` 时校验并递增。pipeline 不读取 `models.json`，Agent 构造实时发现模型，缓存损坏只影响 LibView 模型展示／选择与 checks。pipeline 从 OpenLibr Config 读取 `harness` 与默认 model，打开 AgentConfig 后写入实现、默认 model 和工作区，并只使用已保存的 Agent 配置；`AgentConfigBuilder.validate()`／`build()` 与基类 `Harness.validate(cfg)` 仍是唯一静态校验入口。`openlibr.pipeline` 只保留薄公开入口，内部按所有权委托给 `openlibr.assembly`：composition root 只读取一次 OpenLibr `Config` 并把工作区、资源路径、library 和默认 model 等明确值传给协作者，只保留这一份 Config 及其快照；公开入口以 OpenLibr `harness` 在显式 `implementations` 映射中选出的 `impl` 调用 `AgentConfig.open` 读取 `AgentConfig`；`adapter_home` 在 open／load 内固定为只读，创建／更新用例（`createFrom`／`updateFrom` 及其候选 `withSections`）、`protectedPaths`、`contexts`／`products` 视图数据与模型缓存查询／刷新（`models`／`refreshModels`）归 `AgentConfig`，`protectedPaths` 只是 adapter 静态资源声明，不参与运行隔离，`HarnessAssembler` 只把显式 override 应用到调用方 builder，模型发现由 `Harness.listModels()` 负责并由 `AgentConfig.refreshModels` 写回（目录与文件持久化、revision、impl 映射归 `AgentConfig`，缓存状态与 `models.json` 读写归 `ModelConfig`），pipeline 与 `WorkflowAssembly` 从 `AgentConfig.toBuilder()` 派生并显式恢复 workspace、paths、env_vals 与 mode；已有 Agent 用还原构建输入的 `Agent.toBuilder()`，`client` 声明客户端资源；workflow 装配由 `target`／`protection`／`isolation`／`workflow` 中的 `WorkflowTarget`、`WorkflowPolicyAssembler`、`WorkflowIsolation` 与 `WorkflowAssembly` 分工。`WorkflowPolicyAssembler` 只从本次素材、任务目录和显式客户端只读资源生成 `paths` 白名单及静态校验路径，不定义运行可见范围。`WorkflowAssembly` 为一次 workflow 调用持有唯一已读取 Config 的明确值和 Agent 配置；Agent 配置缺失或 adapter 装配失败直接失败关闭，不裁剪显式资源声明。sandbox 只按 `EnvConfig.workspace` 与 `paths` 白名单投影，不做 source→target 映射；`library`、`config`、`state`、`logs` 不加入 `paths`，因此运行时不可见。模块级公开入口只做薄委托，不承载业务流程或平行装配。workspace 由应用运行输入提供；standalone Agent 使用调用方设置，workflow 始终使用自己的 workspace。

| 分区 | 配置项 | 所有者与使用者 |
| --- | --- | --- |
| Agent 区 | `~/.agents/adapter/config.json`、`models.json`、`contexts/`：provider_config、revision、模型发现缓存、上下文 | 由 `AgentConfig`、模型发现装配、Agent 和 Harness 使用；harness 由 OpenLibr 配置选中并在加载时注入，不写入 Agent 文档；LibView `AgentSettingsService` 只做 HTTP／DTO 适配，OpenLibr 只读取并以默认 model 覆盖构造期选择，不把 Agent 配置写回 OpenLibr Config |
| OpenLibr 区 | `harness`、`model`、`logging`，以及知识库、state、日志、临时／产物等业务设施路径（`paths.*`） | 由 RunLog、KnowledgeLibrary、workflow 和 LibView 管理界面使用；harness 选择在此保存并经 `HarnessProducts` 校验，不因通用 Agent 调用自动创建资源 |

`paths.library` 属于 OpenLibr 知识设施，Agent 执行系统不依赖该资源。通用 createAgent 与 AgentContext 可用于非知识管理的开发任务，此时 library 可以为 None 或不可读；这类调用不加载知识库、不创建 controller、不启动 workflow，也不获得业务读写权限。需要业务隔离的 workflow 使用 createWorkflowAgent，由它把本次素材、任务目录和显式客户端资源放入 EnvConfig.paths 白名单，并使用 sandbox 限制。接口及归属见 [WORKFLOW 2.1](WORKFLOW.md#21-构造入口与所有权)。createAgent 返回上游 Agent；Config 读取、AgentConfig 转换和资源声明由应用完成。接入映射见 AGENT 2.5 和 WORKFLOW 2.4。

adapter 仓库由 cfg.save/saveContext 显式保存。产品会话 id 与上下文 revision 定位通用对话及其文件版本；业务队列与阶段权限由 state.json 恢复，知识库 Git 只管理三份知识 JSONL。adapter 的默认位置、格式与并发保护见 AGENT 第 7 节。

OpenLibr 配置的 `harness` 与 Agent `config.json` 的 `provider_config` 由所选产品解释：

- `harness` 是显式产品名称；应用边界用 `HarnessProducts` 映射为具体 Harness 类，并在加载 Agent 配置时作为 `impl` 注入。
- `provider_config` 按 provider 名保存 `gateway`、`api_key` 与 `models`；各 Harness 自行组织请求头和模型调用。
- OpenLibr 顶层 `model` 是默认 model 选择；业务 Agent、业务状态和管理员身份由 workflow 调度。
- workspace、paths、env_vals 与 mode 由应用运行输入提供，不写入 Agent 配置。

LibView 的 Agent 区读取 Agent 配置、模型缓存与上下文，OpenLibr 区只展示业务路径、logging 和默认 model 选择；前端导航、Agent 配置编辑表单、模型刷新和两个独立检查入口均已实现，与 [LibView 设计](../libview/DESIGN.md)、[API](../libview/API.md) 和 [README](../libview/README.md) 一致。普通 OpenLibr 表单不编辑 Agent 的 `agent`、`promptMode`、`permissions`；HTTP API 和通用 CLI 的产品选项仍保留这些底层能力。

管理写入按范围分区：配置文件是否可写及运行锁／未处理 checkpoint 的全局保护决定配置保存能力；知识库初始化／重置等库操作能力另行判断。库路径未配置、库损坏、含外来条目或 symlink 指向，不阻止默认 model 和无关应用设置的保存；只有本次补丁修改 `paths.library` 时才验证对应路径范围，Agent 配置与原生配置路径由 Agent 区单独校验。新的安全库路径可以替换旧的坏库或外来库指向，旧目录保持原样。显式把已配置库改为 null 仍拒绝；原本为 null 且本次未编辑时，通用设置保存允许。字段细节和展示 DTO 由 LibView 第 11 节说明。

执行包随 OpenLibr 一同安装，应用配置通过 Config 统一持久化。上游读取配置转换结果，应用默认路径和业务资源由下游声明。执行包的 JsonValue 定义在 openlibr.agent.utils，领域类型别名属于经验接口。上下文组合、默认值、环境命名、资源挂载与包初始化的职责见 AGENT 第 7 节。

### 8.2 日志文件与 Config 的关系

运行记录的资源路径由 Config 管理。默认配置中的 `logs` 与 `state.json` 保持相对 Path 语义；当 cwd 为用户配置目录时，它们表现为 `logs/<timestamp>.log` 与 `state.json`。日志包含时间戳、等级、归属和内容，并记录程序状态转换；`state.json` 同时保存观测快照和完整 workflow checkpoint。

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

cwd 为用户配置目录时的相对路径布局：

```text
~/.config/openlibr/
  config.json
  logs/
    20261028T102030.123456Z.log
  state.json                         # 观测快照 + workflow checkpoint；成功提交后清理
```

- `Config.getPath` 只做 `Path(value)`；相对 logs／state 保持相对 Path，由操作系统／Path 按 cwd 处理，不因 `--config /somewhere/config.json` 改按配置目录拼接。state 是文件路径，不能传给 ensureDirectory 当目录创建。
- Config.load 仍只加载／创建配置。开始顶层运行时才建立日志目录与状态；知识库、原生会话和临时 HOME 保持各自的生命周期。
- 一次顶层运行分配一个 runId、一份日志；同一轮业务运行中的多次 invocationId 共用它。日志文件名采用 UTC、微秒精度的启动时间，排他创建；时间戳冲突时重新取值，不能覆盖旧日志。
- 日志持久保留，首版不自动清理或按大小轮转。文件采用 UTF-8；日志及状态文件创建权限为 0600。
- 受控退出时先记录结束描述、刷新并关闭日志；workflow 只有成功且 Git 版本确认后才删除本次 state.json。已有 checkpoint 的 workflow 运行，其 failed、incomplete、cancelled 及提交失败都保留 state.json 和 checkpoint，异常崩溃或记录故障同样保留现场供诊断和同一请求重试；尚未建立 checkpoint 的早期失败只保留日志，chat／ask 没有 workflow checkpoint 时按普通运行记录生命周期处理。删除前核对 runId 仍属于本次运行。

### 8.3 日志记录格式与归属

`.log` 使用每行一个 JSON 对象的结构化格式，便于 CLI、测试和后续界面使用同一份记录，不靠拆分自然语言恢复字段。例如：

```json
{"timestamp":"2026-10-28T10:20:32.100Z","level":"INFO","owner":"openlibr.workflows.runner","message":"同一 Agent 开始判断下一经验","event":"work_item_started","runId":"run-example","invocationId":"invoke-example","seq":12,"data":{"activity":"question_experiences","factId":"E-123","revision":4}}
```

| 字段 | 契约 |
| --- | --- |
| timestamp | UTC ISO 8601 时间，带毫秒及 Z；耗时使用单调时钟计算，不能用墙上时间差判断耗时或底层有界操作超时 |
| level | DEBUG、INFO、WARNING、ERROR、CRITICAL，沿用 Python logging 语义 |
| owner | 稳定的模块／职责名称，例如 openlibr.workflows.runner、openlibr.agent.agent、openlibr.agent.harness.base、openlibr.agent.harness.entry.opencode、openlibr.agent.exec.process |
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

快照格式如下；顶层字段用于观测，`checkpoint` 是恢复所需数据，二者都不写入 Tag、Experience 或 Harness 的业务模型：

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
    "itemId": "E-123",
    "invocationId": "invoke-example",
    "stateEnteredAt": "2026-10-28T10:20:31.000Z",
    "actionStartedAt": "2026-10-28T10:20:32.100Z",
    "itemStartedAt": "2026-10-28T10:20:32.100Z",
    "processingStage": "waiting_agent",
    "runtimeStatus": "running",
    "itemConsumed": false
  },
  "progress": {
    "scopeIteration": 1,
    "markedTagCount": 2,
    "pendingFactCount": 3,
    "checkedFactCount": 1
  },
  "reason": null,
  "checkpoint": {
    "schemaVersion": 1,
    "key": "sha256-request-identity",
    "libraryRoot": "/home/user/.config/openlibr/library",
    "request": {"operation": "merge", "text": null, "materials": [],
                "mergeIds": ["E-123"], "question": null},
    "materialManifest": [{"path": "/data/materials", "entries": [
        {"path": "note.txt", "size": 12, "sha256": "d2f..."}]}],
    "baseVersion": "abc123",
    "baseKnowledge": {"tag.jsonl": "…", "fact.jsonl": "…", "deriv.jsonl": "…"},
    "knowledge": {"tag.jsonl": "…", "fact.jsonl": "…", "deriv.jsonl": "…"},
    "controller": {"activity": "question_experiences", "action": "judge_current",
                   "task": {"taskId": "task-7", "itemId": "E-123"},
                   "pending": ["E-124"], "checked": ["E-123"],
                   "markedReasons": {"packing": ["该事实涉及打包条件"]},
                   "reservedResourceIds": ["derived-1"],
                   "derivedVisible": false, "stateComplete": false,
                   "stateEndConfirmed": false, "finished": false},
    "pending": null,
    "finalize": null,
    "commit": null
  },
  "checkpointDigest": "9f2c..."
}
```

- operation 说明顶层入口，例如 add、merge、ask、chat。activity 对应同一 Agent 承担的业务状态，action 记录其中的任务阶段；status 是运行及结束情况的描述值，不能代替 activity，也不对应业务状态图中的节点。尚未进入业务状态时 activity 为 null，结束时保留最后的业务状态。
- current 为业务控制器提供的工作项 JSON 元数据，RunLog 不解释业务含义。invocationId 关联当前状态的 Agent；同一 Agent 换经验不换此 ID，当前经验通过 itemId 及循环计数区分。`state_advanced` 记录发生在下一状态 Agent 启动前，此时 invocationId 为空；实际会话启动后才分配新的 invocation ID。运行状态和是否已消费当前项来自实际处理记录，不能由会话曾经收到过回执推断。
- 更新收尾由 CLI 编排在动作前发布 `status=finalizing`，`current.processingStage` 依次为 `preparing_commit`（固定收尾 checkpoint 前）、`committing_knowledge`（提交或核验已有 Git 版本前）、`confirming_commit`（登记版本凭据前）；trigger 使用同名值。activity／action 保留最后业务位置，progress 保留本轮计数，current 不沿用已结束 Agent 的 invocation、对象或时钟。只补提交的恢复在请求与库身份校验后直接进入 committing_knowledge，再进入 confirming_commit，不重跑准备或 Agent。RunLog 允许 finalizing 内继续发布阶段元数据，但不允许回到 running；任何阶段发布失败都阻止随后动作。
- stateEnteredAt、actionStartedAt、itemStartedAt、processingStage 和 scopeIteration 由业务控制面和 runner 提供，不是 RunLog 自动推断的字段。current.elapsed 的 state、action、item 分别为对应状态、阶段和当前对象区间自开始以来的秒数，使用程序单调时钟计算，时间戳用于展示与关联；itemId 为空时，item 计时对应没有当前对象的区间，不表示某条经验的处理耗时。重放回执不重置时钟。
- scopeIteration 是本次成功消费的质疑判断数，等于 checkedFactCount，不是遍历轮次。pendingFactCount 只计仍在队列中的待查项，不含 CLI 已返回给 Agent 的当前项；checkedFactCount 在该项经校验且成功消费后增加，不等整个 Agent 会话结束，仅收到格式合法的提交仍不足以增加计数。任务消费由 CLI 请求路径实时写入日志。
- progress 只记录适用入口的统计；不保存完整标签、队列、材料或 payload。检索／chat 没有事实队列时使用空对象，不把活动编号换算成完成百分比。
- revision 每发布一个新快照递增；lastEventSeq 指向描述这份快照的日志记录。普通日志可以继续增加 seq，而不改 revision；updatedAt 是状态最后变更时间，不是心跳，长调用中不更新不等于卡死。
- logFile 保存日志路径；默认值 `logs/<timestamp>.log` 保持相对 Path，由操作系统／Path 按 cwd 处理，不相对 Config.configDirectory 重写；配置到目录外时使用调用方提供的绝对路径。reason 是可空的受控原因码及简短说明，结束或失败时说明原因；不包含原始材料。
- checkpoint 是本轮恢复所需字段，不是新的 schema 类。`key` 标识同一请求；`request`、`materialManifest`、`libraryRoot`、`baseVersion` 和两份知识快照用于确认恢复对象、材料内容与知识版本；`controller` 保存 activity、action、当前任务、队列、已查、标记及理由、阶段权限、scope、回执、`reservedResourceIds` 和完成标记。`reservedResourceIds` 是完整非 live 预留集合，含历史已记录 id 和本轮尚未提交的删除。`pending` 是提交前后的 journal；`finalize` 保存待提交的最终快照、基线及 `prepareFinalize` 固定的 `reservedResourceIds`，为重试提供确定性的提交消息组成；`commit` 记录已验证的 Git 版本。知识快照保存最近确认持久化的三份原始 JSONL 文本（含 CRLF／空白）；`pending.desiredKnowledge` 只替换图表示真正变化的文件，无语义更新不重写文件。
- `state.json` 顶层保存 `checkpointDigest`，进入运行时按同一 JSON 序列化重算；缺 digest、digest 不符、文件截断或顶层不是对象都严格报错并保留现场。它不是业务字段，只用于检测 checkpoint 断损或外部编辑。
- `finalizeIteration` 对可选的 `finalize.reservedResourceIds` 做严格字符串数组校验，并以 compact sorted JSON 写入提交消息的 `OpenLibr-Reserved-Resource-Ids:` trailer；该 trailer 使删除后从未进入 JSONL 的 id 也能在后续 reload 时重新预留。只有存在 JSONL 净变化的成功轮次才提交一次；无净变化不提交，未提交-only id 只靠 live graph／checkpoint，checkpoint 清理后不能声称仍持久。
- 同一请求重试时据此恢复并继续；不同请求、断损 checkpoint、材料清单变化、知识文件或 Git HEAD 被外部修改时拒绝覆盖或续跑，保留现场。恢复按 bool、字符串数组、任务、回执和知识快照的严格结构校验，不做宽松类型转换，并校验 activity／action／task／`stateComplete`／`finished`／`derivedVisible` 的跨字段一致性；权限按 activity／action 推导，不信任独立权限 bit。`stateComplete` 只表示本业务状态完成，`stateEndConfirmed` 才表示对应 Agent 正常结束；二者分开避免把已消费判断当作已完成状态。
- 恢复中的 affectedFacts 必须符合入口事实与已查集合，derivedScope 由本轮历史事实关联、标记及新增派生重建核对；completedActions 记录已消费任务所属 action，辅助恢复历史范围，不接受仅扩大 scope 集合取得范围外读写权限。finished 只出现在最后的事实描述维护完成，或检索最终回答完成之后；早期阶段结束时记录为未完成。
- journal 持久化后、安装知识前会再次核对 beforeKnowledge；检测到外部改动立即停止，不覆盖该内容。安装前的候选计算或序列化失败会恢复当前提交前的内存状态，避免派生权限提前开放；安装或后置 checkpoint 失败则进入 faulted。此协议不承诺对抗绕过所有合作锁的恶意外部写者实现原子 compare-and-swap。
- 已有 checkpoint 的 workflow 在 failed、incomplete、cancelled 或提交失败时保留 state.json；成功且 checkpoint 的 commit 已验证 committed 后才清理。尚未建立 checkpoint 的早期失败只保留日志，没有 checkpoint 的 chat／ask 按普通运行记录生命周期处理。资源不足时记录错误并停止，后续继续处理须由调用方显式重试。
- 所有纯 checkpoint 写点（`confirmStateEnd`、`advanceState`、`prepareFinalize`、`recordCommit` 及其他元数据变更）只更新 checkpoint，不安装知识；写入失败时恢复该写点之前的 controller／finalize／commit 状态并报错。提交事务的 journal、知识安装和后置 checkpoint 分阶段：journal 失败回滚本次提交；知识安装失败或后置 checkpoint 发布失败进入 faulted，保留现场等待同一请求恢复。`state.json` 以单文件临时文件原子替换发布，发布失败不得先被记为成功。

### 8.5 写入顺序、所有权与异常

同一个 Config 状态路径只允许一个顶层业务运行写入。RunLog 在进入作用域时取得该状态路径对应的独立文件锁，默认锁文件为同目录 `.state.json.lock`；自定义状态文件时，锁名为 `.<状态文件名>.lock`。锁不会绑定到被原子替换的 state.json 本身。竞争者立即抛出 RunAlreadyActive，不覆盖活动快照。锁文件仅作互斥，进程退出自动释放操作系统锁，不因遗留空文件判定仍在运行。

运行锁只在显式建立 RunLog 作用域时取得。config 不开启顶层运行。读取状态也不取写锁。未来若要同时执行多个顶层任务，需重新设计状态聚合，不能让多个进程交替覆盖同一文件。

状态变化由拥有该状态的程序逻辑显式报告，统一写入端用进程内锁串行发布：

1. 取得运行所有权后检查遗留快照；若前次非正常结束，先在新日志中记录旧 runId、日志位置及最后活动。遗留快照属于同一请求时核对 checkpoint 与顶层 digest 后恢复；属于不同请求、截断、非对象、digest 缺失或不符时拒绝覆盖并保留现场。合法但没有 checkpoint 的旧观测快照只作为旧运行信息记录，随后由本次运行覆盖，不当作可恢复业务状态。不能凭普通日志或模型文本续跑。
2. 确认本次真实发生的状态变化，构造完整新快照并分配 revision。
3. 先追加对应日志记录，刷新并同步该必要记录；取得 seq，作为新快照的 lastEventSeq。
4. 在 state 文件同目录写 0600 临时文件，刷新后原子替换 state.json；读者只会得到旧版或完整新版。发布失败时不得将新快照标为已发布。
5. 业务资源在收尾过程中回收完毕后才判定执行结果，收尾过程用 status=finalizing 描述；整轮成功且 JSONL 有变化时先完成一次 Git 提交并核对版本，再发布结束描述、刷新并关闭日志。只有成功且 commit 已验证时才按 8.2 清理 state.json；failed、incomplete、cancelled 和提交失败保留现场。删除前核对仍属于本次 runId，最后释放运行锁。收尾失败不得先发布 succeeded 再靠删除状态掩盖错误。

state.json 的发布是单文件原子替换：先在同目录写临时文件、刷新，再替换目标；只有替换成功后才算新快照已发布。上层不得先把业务结果记为成功，再因同一发布失败而假报失败；发布失败按记录故障停止后续业务动作。所有纯 checkpoint 写点（`confirmStateEnd`、`advanceState`、`prepareFinalize`、`recordCommit` 及其他元数据变更）都不安装知识；其发布失败时恢复到写前内存状态并报错，不保留半成功结果。知识安装只发生在提交事务中：安装前 journal 失败回滚当前提交；安装失败或安装后 checkpoint 发布失败进入 faulted，保留现场等待同一请求恢复。这里不承诺三份 JSONL 与 state.json 的跨文件原子性或恰好一次。

日志追加、状态替换和知识 JSONL 不是一个磁盘事务。崩溃可能出现“日志已有新事件、state 仍是上一版”，或知识只安装了一个文件；用 runId／revision／lastEventSeq 识别日志窗口，用 checkpoint journal 的前后快照识别知识窗口，不声称恰好一次。知识恢复只针对本 workflow 的提交，不声称外部读者获得跨文件一致快照，也不由普通日志驱动重放。

必要日志或状态发布失败时，报告记录故障，停止发起下一业务动作，并走资源回收。不能静默忽略故障后继续宣称状态已可靠记录；已经发生的知识写入不因此被宣称回滚。日志本身不可写时，向 stderr 输出最小诊断并返回非零，不递归调用故障 logger。普通 DEBUG／INFO 诊断写入失败也应显式暴露故障；不由观察回调抛错来间接修改提交协议。

### 8.6 模块接口与接入

`openlibr/logging.py` 的 RunLog 使用标准库 logging 处理等级与模块归属，以运行作用域协调文件、序号与快照。RunLog 由应用层持有，业务下一步选择由 controller 决定。

| 接入位置 | 职责与实现状态 |
| --- | --- |
| 顶层 CLI／Python 业务入口 | `CliApplication` 持有 argv／环境快照并编排命令，输出只经 `TerminalOutlet`；chat 由 `CliApplication` 在 Config.load 后打开并关闭顶层 RunLog，`ChatInvocation` 只在该作用域内发布阶段、调用 Agent，并根据 AgentResult 请求结束、返回相应结果；Python 调用方显式建立作用域。配置加载前的错误输出 stderr |
| 业务控制流 | 已由 `workflows/runner.py` 依据活动图发布 activity、action、当前工作项与进度；在 CLI 请求路径消费任务后实时记录，确认实际应用后才推进，不用读取日志来调度。controller 的 checkpoint 经 `run.setCheckpoint` 写入 state.json |
| 知识库存储与收尾 | `storage/library.py` 用非阻塞仓库内锁串行写入，竞争时立即 LibraryBusyError；取得锁后重新读取再确定基线。阶段 save 只改工作区，未变文件保留原始字节；整轮成功由 `finalizeIteration` 核对基线和自身仓库根后提交一次 Git 版本。失败不提交、不 reset；已有匹配提交时在有限祖先中按 message、parent 和 Git clean／filter blob oid 只验证不重建。工作区外变检测仍比较原始文本；提交验证使用 Git clean／filter 结果，支持 autocrlf 和 gitattributes。Git 尊重用户 hooks／GPG／全局配置，身份只在单次命令参数中提供 |
| Agent | 内部事件尚未接入；接入时只记录调用元数据。workflow 的任务消费由 runner 观察 WorkflowChannel 的提交并写日志 |
| Harness／entry／exec | 内部事件尚未接入；后续使用运行绑定的命名 logger，只记录运行事件，不解释业务活动转换，不读写 state.json |
| core／Config | core 保持无 I/O；Config 只管理资源设置，不因 load／getPath 自动启动日志运行 |

CLI 的接入面限于 `CliApplication`、`CliParser`、私有 `_Parser`、`TerminalOutlet`、`WorkflowClient`、`WorkflowInvocation`、`ChatInvocation`；其中 `_Parser` 是 `CliParser` 使用的 argparse 私有子类型。终端输出仍只由 `TerminalOutlet` 负责，业务判断仍归控制面。

RunLog.open(config, operation, *, checkpointKey=None) 创建上下文管理器，进入时取得运行锁并发布 initializing 执行描述；遗留 checkpoint 的 key 与本次不同或已断损时抛出 RunCheckpointConflict，不覆盖。logger(owner, invocationId=None) 返回运行绑定的 LoggerAdapter；publish(status, *, activity, action, current, progress, reason, trigger) 发布完整快照，其中 trigger 必填，其他关键字参数默认为 None。checkpointKey 返回本次请求标识；setCheckpoint(dict|None) 持久化业务 checkpoint 并立即发布快照；previousCheckpoint／checkpoint 返回独立副本。finish(outcome, reason=None) 请求结束并以 finalizing 描述收尾，退出作用域时才发布结束描述；未请求结果记为 incomplete，KeyboardInterrupt 记为 cancelled，其他异常记为 failed。state 返回最后成功发布快照的独立副本。记录故障抛出 RunLogError，保留诊断快照并释放锁。调用方负责业务条件与资源回收，publish 不执行 graph 操作，Git 收尾也不进入 RunLog。

只读观测接口 `RunLog.readSnapshot(path) -> dict | None` 不创建运行作用域、不取得运行锁，也不创建、改写或删除任何文件或资源；路径不存在返回 None。它只校验观测封套和 checkpointDigest：路径必须是普通 UTF-8 文件，符号链接、非普通文件、不可读文本、截断或非法 JSON、非对象顶层、缺失或不为整数 1 的 `schemaVersion`（bool 也拒绝），以及 checkpoint 非对象或 digest 不符都抛出 RunCheckpointConflict。合法的旧观测状态若缺少 `schemaVersion`，运行恢复入口可继续把它当作旧运行信息处理，但该状态不是当前版本，readSnapshot 不把它当作合法观测快照。该接口不执行 controller.restore，不解释 checkpoint 的业务字段。

`KnowledgeLibrary.compareContents(before, after, *, visible=None) -> list[dict]` 用 `parseContents` 构建两个独立只读图，并复用 `history` 使用的 `_changesBetween` 变更定义；返回与历史同形的 `kind=experience/tag`、`change=created/updated/deleted` 记录，标签记录带 `name`，`visible` 过滤隐藏派生。它是纯函数，不读写文件、不生成 id，也不改变当前 graph 或历史状态。

`RunLog.maintenance(config)` 是与 `RunLog.open` 共用同一 `.<state 文件名>.lock` 的管理互斥上下文：它非阻塞取得真实运行锁，锁内读取状态快照并在发现任何保留 checkpoint（含损坏、不可读或 digest 不符）时拒绝，不创建 runId、日志或 state.json，也不发布状态或写日志；锁文件的创建及状态父目录是可允许的互斥设施。退出只释放锁。管理操作不得改用只读活性采样代替该互斥。实际调用次序为：配置 GET 稳定读取原始字节并绑定 sourceRevision；配置 PUT 匹配 binding／请求 revision、构造并验证候选 Config，再进入 `RunLog.maintenance`，最后调用 `Config.save(expectedRevision=revision)`，配置锁只由 save 自行取得并两次复核；库操作仍在外层 `Config.lockFile` 内重新读取并匹配 revision，再进入 maintenance 调用库方法。

`KnowledgeLibrary.initialize(root)` 只接受不存在或仅含 `.openlibr.lock` 的空目录，建立三份空 JSONL，不初始化 Git、不创建空提交，已有任何知识文件或 `.git` 时拒绝；`reset(root)` 在保留同一 `.openlibr.lock` inode 和库根目录的前提下删除旧三份 JSONL 与库自身 `.git`，再建立新的空库，不归档、不保留历史或身份预留。两者都返回 `{path, status, counts:{facts,derived,tags}, git:false}`，其中状态为 `initialized` 或 `reset`；都通过公开 `KnowledgeLibrary.lockRoot(root)` 取得库锁，实例 `lock()` 复用该实现。管理入口先做专用目录白名单校验（除三份 JSONL、`.git`、`.openlibr.lock` 外不得有其他顶层资源），拒绝危险根路径、符号链接祖先或知识文件、外部 gitdir／common-dir／linked worktree 登记及跟踪非知识文件的仓库；核心承担库范围基本校验，配置、日志、state 和会话的资源重叠由后端结合 Config 继续检查。重置不依赖严格 JSONL 解析，因此损坏库仍可安全重置；删除后初始化失败必须报告实际剩余现场，不伪装回滚成功。这些是库级生命周期操作，不是把初始化／reset 变成普通知识 CRUD。

LibView 的 Web 配置、环境与知识库管理入口使用上述公开能力，契约见 [LibView 设计第 11 节](../libview/DESIGN.md#11-配置环境与知识库管理已实现)。用户已确认重置采用删除旧知识库（含库自身 Git 历史）后重新初始化，不是普通知识 CRUD；配置保存与库操作共用 CLI 的锁和 checkpoint 保护，失败时报告实际现场。界面不能绕开本文件的业务和恢复规则。

run.logger 返回的适配器显式绑定 runId／invocationId，可以传入服务线程使用；普通 logging.getLogger 不会自动写入该运行文件。每次日志与快照发布由进程内锁串行执行，避免全局 logger 状态把不同运行混在一起。记录设施不根据工具文本切换业务活动，也不把文本当作有效回执。

### 8.7 验证与剩余接入

测试已覆盖配置路径与旧配置补默认值、等级过滤及必需记录、工作项替换、运行与结束清理、跨线程连续序号、并发原子读取、跨进程运行锁、崩溃后的遗留快照、checkpoint 继承与失败退出保留、截断或非对象 state 的拒绝、checkpointDigest 缺失或外部编辑的拒绝，以及记录故障的停止与锁释放。入口测试覆盖 AgentResult 到结束描述的映射、运行失败和初始化异常。日志使用 JSON Lines，受控退出清理快照，强制终止和记录故障保留诊断信息。

测试已覆盖五个业务状态、CLI 逐项消费与续任务、taskId 绑定与重放、状态完成核对、阶段权限切换、运行日志中的实时任务消费和跨状态记录。恢复测试覆盖同一请求的 journal 前后快照、仅安装一个 JSONL 的混合状态、checkpoint 写入失败不消费、不同请求拒绝覆盖、完成但未确认结束时只重开收尾、commit 失败只补提交、提交后清理前崩溃不重复造版本、严格字段类型拒绝、运行中外部改 JSONL 不被当作新 before、install／checkpoint 失败后 faulted 阻断 task／seek／replay、跨字段不变量、材料清单变化拒绝、symlink／非普通文件拒绝、锁内 reload、原始 CRLF 保持和 ask 只读。知识库测试覆盖非阻塞库锁、版本核验、自身仓库根、旧库 no-op 不初始化、未跟踪 JSONL 视为变化、只提交三份文件、文档所述 100 个祖先内 clean blob 匹配、autocrlf／gitattributes 过滤、外部 HEAD 移动拒绝，以及尊重用户 Git 配置；还覆盖标签稳定 id、改名保留关联、全局及历史 id 预留、提交 trailer 中未入 JSONL 的删除 id、finalize 预留数组、孤立标签和隐藏派生不泄露。三份 JSONL 仍不是跨文件原子写入；日志保留周期、并行任务聚合和外部并发读取语义后续单独设计。

## 9. 合并对照与背景材料

本次合并以 `eaa756f` 的完整文件为核对源。九份设计原稿原样移入 `others/originals/`，先留底再合并；它们与检查点中的 Git 内容哈希逐项一致。两份背景材料保留在 others/，调整入口链接并标明早期流程的背景地位。表中“替代”表示旧提案不再作为当前流程，不表示丢失原文；原始版本还保存在 Git 检查点。

| 原文件／章节 | 当前去向 |
| --- | --- |
| PRD：定位、R-01—05、角色、用例及交互 | 本文第 2、3、5 节，保留用例图；旧“先查既有结论”的归纳顺序由当前活动图替代 |
| PRD：演化候选、验收与未定问题 | 本文第 6、7 节 |
| DESIGN-PRINCIPLES：解释地位、七步、材料范围、边界 | 本文第 1、3、4 节；下游接入见 WORKFLOW，上游执行边界见 AGENT |
| TAG-EXPERIENCE-NETWORK：对象、多元关系、联系类型、视图 | DATA 第 1、2 节及本文第 1、6 节 |
| TAG-EXPERIENCE-NETWORK：重组、递归、检索、例子 | 本文第 3、5 节 |
| DYNAMIC-WORKFLOWS：七步、队列、更新及访问时序 | 本文第 3—5 节 |
| AGENT-ACTIVITIES：整体入口、职责输入与提交状态 | 本文第 2 节独立用例、第 3 节更新图、第 5 节检索；WORKFLOW 第 1、3、4 节；旧即时重组分支由当前范围发现循环替代 |
| REORGANIZATION-ACTIVITY：候选 B／D 往返、重新检查 | 已被当前活动图替代；终止依据和例子在本文 3.2；不保留为另一种现行算法 |
| CLASS-MODEL：核心类图、字段、补丁、关联变更、经验工厂 | DATA 第 1—4 节 |
| CLASS-MODEL：harness 工厂与执行器 | AGENT 第 2—3 节；不恢复已撤销的抽象工厂 |
| EXPERIENCE-CONTENT：固定事实、引用、desc、补丁、目录、JSONL及初始化 | DATA 第 3—7 节 |
| AGENT 原 1.1 全局配置（原文保存在提交 ecafd2e） | 本文 8.1 保留 Config 接口、完整默认 JSON、路径与环境规则；应用装配、优先级及 CLI 消费说明见 WORKFLOW 第 1—2 节，上游不依赖 Config |
| CONTEXT-ASSEMBLY：阶段可见性、常驻内容、启动消息、引用、预算、装配图、恢复及接入待核验项 | 通用模型见 AGENT 第 3—7 节；业务阶段、提示词、恢复及验收见 WORKFLOW 第 3—6 节；不恢复预算门禁 |
| KNOWLEDGE-ORGANIZATION-NARRATIVE | [背景论述](others/KNOWLEDGE-ORGANIZATION-NARRATIVE.md)，保留原文与引文，不作为操作流程 |
| SEMIOTIC-DESIGN-NOTES | [早期问题备忘](others/SEMIOTIC-DESIGN-NOTES.md)，保留研究线索，当前规则以本文为准 |

研究报告和论文清单继续保存在 research/，其假设、证据范围和历史结论不改造成当前流程。合并只保留一个流程基线，不新增状态机、类型注册或后台审查机制。

### 合并检查记录

- 九份原稿与 `eaa756f` 对应文件的 Git 内容哈希全部一致。
- 原核心类模型和上下文装配图中的 82 处成员／声明逐项在 DATA、AGENT、WORKFLOW 中覆盖，包含字段、操作与枚举声明。
- 原类模型和经验内容文件的 7 处 JSON／JSONL 示例均在 DATA 中覆盖；相同补丁示例合并保留一份。
- 当前四份主文档共 14 个 Mermaid 图；未生成图片或新增渲染检查脚本，环境无现成解析工具时不以渲染结果冒充验证。
- 当前入口及调整过的背景／研究文档本地文件和目录链接核对有效。原稿保留历史路径，不通过重写原文来凑链接检查。
- 人工对照补回了四个用例的输入／结果／例子、容器构造例、cue 例和独有未定问题，并检查了七步顺序与派生可见范围。

以上是内容和文档一致性核对，不是 graph 实现、harness 接入或实验结论的运行验证。

### 执行 package 文档拆分

拆分前 AGENT 原稿完整保存在 [others/originals/AGENT-before-upstream-package.md](others/originals/AGENT-before-upstream-package.md)；上游执行 package 的模型归 AGENT，下游控制面与接入归 WORKFLOW，逐章节去向分别在 AGENT 第 8 节和 WORKFLOW 第 7 节。拆分未改变业务活动、状态、权限或提交格式；上游接口已迁移，Native 最小实现和扩展点以 AGENT 第 7 节为准。
