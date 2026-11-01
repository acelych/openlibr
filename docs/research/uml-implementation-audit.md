# OpenLibr UML 实现逐项对应审计（第 3—5 项）

> **历史审计说明：** 本文针对 `8591c9f` 的 `AGENTS.md`、`docs/DESIGN.md`、`docs/DATA.md`、`docs/AGENT.md` 形成。下文引用的 `AGENT` 章节号、类型位置和“当前”口径均指该基线；后续文档拆分已将上游执行与下游控制面分别归入 `docs/AGENT.md`、`docs/WORKFLOW.md`。本文结论作为历史审计证据保留，不随当前文档重编号，也不构成对当前文档或当前实现的重新验收。

- 审计入口：`8591c9f` 的 `AGENTS.md`、`docs/DESIGN.md`、`docs/DATA.md`、`docs/AGENT.md`，以及 `todo.md` 第 3—5 项。
- 审计方式：只读源码与测试中的架构定义；第 2 轮复核只读最终差异和文档接口表，未重复运行测试，未提交。
- 第 4 项复核：只读第 4 项当前工作区差异，未改源码、测试、todo 或主文档，未提交，未运行测试（复用用户报告的 133 passed）；结论见 G3／G5 与 §9“第 4 项差异复核”。
- 第 5 项复核：只读当前工作区差异并核对 `ContextAssembler`、来源解析与 runner 装配职责；未改源码、测试或 todo，未提交，未运行 pytest。复用用户报告的 agent 17＋新增 12、harness 7＋真沙箱 1、workflow prompts 64＋E2E 70＋CLI 66；结论见 G4 与 §9“第 5 项差异复核”。
- 本次允许的写入：本审计文档；三主文档仅同步当前已实现状态与已授权模型的准确类型，不新增类型、字段或命令。未改源码、测试或 todo。
- 工作区状态：当前未提交修改为 `openlibr/agent/context.py`、`openlibr/agent/executor.py`、`openlibr/workflows/runner.py`、`openlibr/prompts/__init__.py`、`openlibr/cli/main.py` 及四个受影响测试文件，另有新增 `openlibr/prompts/auxiliary/reference-location.md`、`tests/agent/test_context.py`、`tests/agent/test_executor_context.py`。本表按最终工作区差异复核，不重复运行测试；结论以源码与架构定义核对为准。
- 测试架构参考：已阅读 `tests/harness/test_structure.py`（唯一抽象 Runtime、Agent 只导入 HarnessRuntime、exec 不反向依赖、CLI 不直接装配 exec）与 `tests/core/test_structure.py` 的模型断言；这些只作为代码结构的静态旁证，不代替运行验收。
- 源文件行号为本次复核时的工作区行号；复核以符号名为准。
- 本文件只记录实现与文档的对应关系，不新增类型、字段、命令或测试；也不以模块长度、私有函数数量或测试通过数替代逐项验收。

## 0. 判定记号

| 记号 | 含义 |
| --- | --- |
| ✅ 完全对应 | 当前源文件的成员、公开操作、关系与主文档描述一致；仅限本行范围。 |
| 🔵 todo 第 4 项差距 | 提示词唯一归属或 task／always-on 两类投放未完成；G3／G5 已在本轮第 4 项差异复核后关闭，此记号仅保留历史含义。 |
| 🟣 原 todo 第 5 项差距 | 第 5 项复核后 G4 已关闭；此记号仅保留历史含义。 |
| ⚪ 内部实现 | 私有辅助、适配或观察代码，不是新增业务模型；不单独作为验收项。 |
| △ 文档缺项／文字差异 | 实现存在但主文档表未列出，或仅签名表述不同；不是职责冲突，需文档同步。 |

原 🟡 修正项已在代理最终差异上复核并改为 ✅；见 G1／G2。G3／G5 已在第 4 项工作区差异上复核关闭，G4 已在第 5 项工作区差异上复核关闭，G6 已按真实执行点复核。

“完全对应”只说明该类型的模型契约，不宣称整个模块、整个 workflow 或真实模型闭环已验收。

## 1. core：知识模型

| 类型 | 成员组 | 公开操作 | 关系／生命周期 | 文档 | 源文件 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| `Tag` | 冻结的 `id`、`name`；无 definition／boundary／aliases／revision | 构造后只读 | 稳定资源身份；名称唯一、可中文；名称不等于身份 | DATA 1.3、3.5 | `openlibr/core/tag.py` | ✅ |
| `RelationType` | `Dependency`、`Association`、`Aggregation`、`Composition`、`Generalization`、`Realization` | 枚举值 | 由 `TagAssociation` 内嵌引用，不是第三类节点 | DATA 2 | `openlibr/core/tag.py` | ✅ |
| `TagAssociation` | 冻结的 `tag: Tag`、`relation: RelationType`、`reason: str` | 构造后只读 | 经验聚合关联；关联引用 canonical Tag；不保存经验 id、独立证据或额外定义 | DATA 2 | `openlibr/core/tag.py` | ✅ |
| `Experience` | `_id`、`_title`、`_cue`、`_conclusion`、`_tagAssociations`；`_editableFields` | `id`／`title`／`cue`／`conclusion`／`tagAssociations` 只读属性；`toText()`、`updateEditable(patch)`；`editableFields` 为附带的只读集合 | 抽象父类；两个子类继承共有字段；关联列表对外返回副本；无 `furtherThoughts` | DATA 1.1、1.3、3、4.1 | `openlibr/core/experience.py` | ✅；`editableFields` 已补 DATA 4.1 签名，见 §8 |
| `FactualExperience` | 共有字段；固定 `environment`、`background`、`process`、`results` | `toText()`、`updateEditable(patch)`；固定字段只读属性 | 固定事实与内嵌依据不可由补丁修改；不可整体删除；事实与可编辑认识分开 | DATA 3.1—3.3、4.1、5 | `openlibr/core/factual.py` | ✅ |
| `DerivedExperience` | 共有字段；自由文本 `desc` | `toText()`、`updateEditable(patch)`；`desc` 可编辑 | 继承共有字段；`desc` 不拆成固定栏目；可整体删除 | DATA 1.1、3.1、3.4、4.1 | `openlibr/core/derived.py` | ✅ |
| `KnowledgeGraph` | `_tags`、`_experiences`、`_tagToExperiences`、`_resources`、`_tagsByName`、`_reservedIds` | `getAllTags`、`getTag`、`getResource`、`findTag`、`registerTag`、`createTag`、`renameTag`、`nextResourceId`、`isResourceIdTaken`、`reserveResourceId`、`reserveResourceIds`、`reservedResourceIds`、`resolveTagName`、`getExperiences`、`findExperiences`、`getExperience`、`registerExperience`、`removeExperience`、`updateExperience`、`updateTagAssociations`、`createExperienceBuilder` | 组合持有六个容器／索引；标签与经验共享全局 id；事实与派生共用 `exp` 前缀；邻接值仍是 Experience；删除派生时预留 id，事实拒绝删除；不发起质疑递归 | DATA 1.1—1.5、4.2、4.3 | `openlibr/core/graph.py` | ✅ |
| `ExperienceBuilder` | 抽象接口，无 ExperienceKind、无通用分派 | `createFactual(id, facts, desc)`、`createDerived(id, content)` | 固定两类产品；新资源只由工厂按 graph 分配器取 id | DATA 4.4 | `openlibr/core/builder.py` | ✅ |
| `GraphExperienceBuilder` | `_targetGraph` | 同上两个创建操作；`_register` 为内部注册步骤 | 绑定单个 KnowledgeGraph；先校验再注册，失败不发布半成品；工厂不推进业务状态 | DATA 4.4 | `openlibr/core/builder.py` | ✅ |
| 模块函数／别名：`JsonValue`、`JsonObject`、`Reference`、`parseFacts`、`validateReference`、`parseAssociations` | 类型别名与确定性校验函数，不是新领域类 | 解析并校验 facts／依据／关联；名称在 graph 边界解析 | 只做结构校验；不执行 LLM 审查，不改变 graph | DATA 1.3、2、4.5、5 | `openlibr/core/experience.py`、`openlibr/core/factual.py`、`openlibr/core/builder.py` | ✅ |

## 2. storage：三份 JSONL 与 Git

| 类型／符号 | 成员组 | 公开操作 | 关系／生命周期 | 文档 | 源文件 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| `KnowledgeLibrary` 构造与读取 | `root`、`tagFile`、`factFile`、`derivFile`、`graph` | `load(source)`、`reload()`、`contents()`、`parseContents(contents)`、`resourceIds(contents)`、`serialize()` | 打开只读；`reload` 重建 graph 并保留预留；`parseContents`／`resourceIds` 是 controller 共用的严格解析入口；加载从不生成 id | DATA 6 | `openlibr/storage/library.py` | ✅ 最终代码 L130／L142 提供公开入口；L789 `_parseSnapshot` 供 `reload`、历史读取与公开入口共用同一严格解析 |
| `KnowledgeLibrary` 写入与锁 | 私有 `_lockName`、Git 辅助状态 | `install(contents)`、`save()`、`lock()` | `install`／`save` 只写工作区三文件；`lock` 非阻塞，占用立即抛 `LibraryBusyError`；未变文件可保留原文 | DATA 6、7；DESIGN 8.6 | `openlibr/storage/library.py` | ✅ |
| `KnowledgeLibrary` Git 与历史 | `_historyLimit`、Git 私有辅助 | `version()`、`assertIterationStart()`、`finalizeIteration(finalize)`、`resolveCommit(hash)`、`readVersion(commit)`、`history(target, limit, startCommit, visible)` | 只提交三份 JSONL；无变化不提交；已有匹配提交只确认；历史图只读、不改当前 graph／checkpoint；历史结果仍需按阶段过滤 | DATA 6；DESIGN 5.5、8.6 | `openlibr/storage/library.py` | ✅；历史权限过滤依赖调用方，见 §7 |
| `LibraryGitError`、`LibraryBusyError` | 错误类型，`LibraryBusyError` 继承 `LibraryGitError` | 由 storage 抛出 | 库锁竞争、仓库根、外部移动、Git 验证失败等执行错误 | DESIGN 8.6；DATA 6 | `openlibr/storage/library.py` | ✅ |
| JSONL codecs：`encodeTag`／`decodeTag`、`encodeFactual`／`decodeFactual`、`encodeDerived`／`decodeDerived` | 每类一对一编码／解码函数 | 记录键作为 Tag／Experience id；关联持久化写标签 id；严格检查记录字段 | 三份文件分别负责标签、事实、派生；事实依据内嵌；派生 desc 与共有字段同记录 | DATA 3.2—3.5、6 | `openlibr/storage/tag.py`、`openlibr/storage/factual.py`、`openlibr/storage/derived.py` | ✅ |
| 私有严格解析：`_parseSnapshot`／`_buildGraph`／`_records` | 读取、逐行 JSON、记录形状、标签解析、经验注册 | 仅供 `reload`、`parseContents`、历史读取复用 | 非法记录、未知标签 id、跨文件重复 id 必须报错；不静默跳过 | DATA 6 | `openlibr/storage/library.py` | ⚪ 内部算法分解；已保持单一严格实现 |

## 3. workflows：控制面与运行编排

### 3.1 数据结构类型

| 类型 | 成员组 | 公开操作 | 关系／生命周期 | 文档 | 源文件 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| `WorkflowRequest` | 不可变 `operation`、`text`、`materials`、`mergeIds`、`question` | `__post_init__` 校验；`toDict()`；模块函数 `requestKey(request)`（内部 `_materialManifest`） | 一次 add／merge／ask 请求；controller 持有；材料清单 path／size／sha256 参与 key | DESIGN 3.7；DATA 6 | `openlibr/workflows/controller.py` L149、L82—L146 | ✅ |
| `WorkflowTask` | 冻结 `taskId`、`activity`、`action`、`itemId`、`instruction`、`example`、`details: tuple[str, ...]` | `toDict()`、`fromDict()` | controller 创建并冻结当前任务；`nextTask`／`task --get` 返回同一快照；`instruction` 只由 prompts 组合的任务说明、method 与 boundary 组成；details 由 CLI 以“范围”列出并含当前权限行 | DESIGN 3.7；AGENT 4.6 | `openlibr/workflows/controller.py` L179 | ✅ 字段与操作；`instruction` 正文来源已在第 4 项归位，见 G3 |
| `SubmissionResult` | 冻结 `text`、`stateComplete`、`finished`、`nextTask`；派生 `nextTaskId` | `toDict()`、`fromDict()` | 表示一次已消费提交；`stateComplete` 只指本业务状态，不自动等于跨状态完成；缓存重放保留原回执 | DESIGN 3.7；AGENT 4.5—4.6 | `openlibr/workflows/controller.py` L204 | ✅ |
| `WorkflowResult` | 冻结 `status`、`activity`、`action`、`answer`、`counts`、`reason` | 无持久化操作，由 runner 返回 | 只汇总实际运行结果；不写 graph／checkpoint；不替代 AgentResult | DESIGN 3.7；AGENT 4.1 | `openlibr/workflows/runner.py` L34 | ✅ |
| `WorkflowError` | `problem`，可选 `stage`／`command` | 抛出／捕获 | 查询链段定位与业务拒绝；不改变业务状态 | DESIGN 3.7；AGENT 4.7 | `openlibr/workflows/controller.py` L59 | ✅ |

### 3.2 WorkflowController

| 成员组 | 公开操作 | 关系／生命周期 | 文档 | 源文件 | 结论 |
| --- | --- | --- | --- | --- | --- |
| `library`、`request`、`_task`、`_completed`／`_completedPayloads`／`_completedActions`、`_entryQueue`／`_entryIds`、`_pending`／`_pendingMembers`、`_checked`、`_marked`／`_markedSet`／`_markedReasons`、`_affectedFacts`、`_derivedScope`、`_currentItem`、`_derivedVisible`、`_answer`、`_activity`／`_action`、`_counter`、`_baseVersion`、`_knownKnowledge`、`_baseKnowledge`、`_materialManifest`、`_key`、`_commit`、`_finalize`、`_faulted` | `activity`、`action`、`stateComplete`、`stateEndConfirmed`、`faulted`、`finished`、`derivedVisible`、`answer`、`baseVersion`、`checkpointKey`、`counts()` | 唯一业务状态持有者；只经 storage 公开接口读写；队列、权限、消费与回执在 controller；不打印终端文本 | DESIGN 3.7、3.4、8.4；AGENT 4.6 | `openlibr/workflows/controller.py` L243 起 | ✅ 字段组与职责 |
| 构造与入口 | 构造时调用私有 `_start()`；无公开 `start`；`task()`、`submit(payload, taskId)` | add／merge 进入 initialize；ask 直接 `answer_question`；任务由 controller 选择，CLI 不推进 | DESIGN 3.7；AGENT 4.6 | `openlibr/workflows/controller.py` L243、L342、L961、L968 | ✅ |
| 状态内消费与队列 | `_apply` 分派 `prepare_input`、`tag_fact`、`judge_current`、`reorganize_tags`、`edit_derived`、`tag_derived`、`tag_facts`、`edit_description`、`compose_answer`；`_beginQuestion`／`_judge`／`_tagFact`／`_reorganize`／`_editDerived`／`_tagChanges`／`_editDescriptions`／`_compose` 为内部 handler | 先校验再应用；`judge_current` 即时记已查、求标记、去重入队并返回下一条或完成；旧 taskId 缓存重放 | DESIGN 3.2、3.3、3.7；AGENT 3.6、4.6 | `openlibr/workflows/controller.py` L1186 起 | ✅ |
| checkpoint 与恢复 | `checkpoint()`、`recover(...)`、`prepareFinalize(result)`、`recordCommit(marker)`、`confirmStateEnd()`、`advanceState()`；内部 `_checkpointData`／`_persistCheckpoint`／`_restoreController`／`_transaction` | 纯 checkpoint 写点不安装知识；写失败恢复内存；journal 先于知识安装；安装或后置 checkpoint 失败进入 faulted；跨状态要求 `stateComplete` 与 `stateEndConfirmed` | DESIGN 3.5、3.7、8.4；AGENT 4.6 | `openlibr/workflows/controller.py` L393、L423、L798、L926、L949、L1088、L1105 | ✅ 最终代码中 `confirmStateEnd`、`advanceState`、`prepareFinalize`、`recordCommit` 均有写前状态回滚；仅知识安装／安装后发布失败进入 faulted |
| 查询与阶段权限 | `query(steps)`、`validateStagePermissions(activity, action, derivedVisible)`、`validateTaskPrompt(task)` | 查询链一次锁内执行，末段返回对象给 channel；阶段权限由 controller 唯一决定；禁读阶段过滤派生；历史读取沿用当前阶段权限；活动任务按当前资源精确校验 instruction | DESIGN 3.7、5.3、5.5；AGENT 3.6、4.7 | `openlibr/workflows/controller.py` L1600、L1903、L1915、L1959 | ✅ |
| 知识快照解析 | 最终代码已无私有 `_parseKnowledge`；`_validateScopes` 调用 `library.parseContents`；`_reserveKnowledgeIds` 调用 `library.resourceIds` | controller 的 scope 校验、恢复、预留、基线核对使用 KnowledgeLibrary 的同一严格解析；异常转为 `WorkflowError`，不跳过非法行 | DESIGN 3.7；DATA 6、7；AGENT 4.6 | `openlibr/workflows/controller.py` L598、L776；`openlibr/storage/library.py` L130、L142 | ✅ 基础提交重复解析差距已关闭；最终代码无平行 parser |
| 任务文案与 details | `_newTask` 调用 `prompts.taskInstruction` 组合 `tasks/<action>.md`、`methods/<file>.md` 与 `boundaries/<action>.md`；`_permissionDetail` 生成当前权限行；`_scopeDetails` 生成 scope 行 | 任务说明、method、boundary 全部来自 `prompts/`，源码只传状态、阶段、权限与示例数据；权限行加入现有 `details` tuple；AlwaysOnContext 不重复 method／boundary | DESIGN 3.6、3.7；AGENT 3.4—3.6；todo 第 4 项 | `openlibr/workflows/controller.py` L1934、L1959、L1967；`openlibr/prompts/__init__.py` L135、L158 | ✅ 已关闭，见 G3／G5 |
| `_mutate` | 直接调用回调 | 仅为提交应用接缝 | — | `openlibr/workflows/controller.py` L1899 | ⚪ 内部实现，不是新业务角色 |

### 3.3 WorkflowRunner、WorkflowChannel 与观察适配

| 类型 | 成员组 | 公开操作 | 关系／生命周期 | 文档 | 源文件 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| `WorkflowRunner` | `controller`、`taskDirectory`、`materialsFile`、`materialDirectories`、`workDirectory`、`pythonPath` | `run(executor, run)`；`_invoke` 为内部调用 | 每个业务状态启动一个 Agent 与一个 WorkflowChannel；只在 Runtime status succeeded、`stateComplete`、`stateEndConfirmed` 同时成立时跨状态；不拥有知识存储 | DESIGN 3.3、3.5、3.7；AGENT 3.6、4.6 | `openlibr/workflows/runner.py` L48—L140 | ✅ 运行与跨状态职责 |
| `WorkflowRunner` 的上下文选择 | `_profile()`、`_startupData()`、`_directoryData()` | runner 只选择 system／auxiliary／startup（或 finish）的 `ContextSource` 构造 `ContextProfile`，并把 `_startupData` 的结构化数据交给 `AgentInvocation`；不创建 `ContextBlock`／`ContextManifest`／`ContextPlan` | 装配职责由 `ContextAssembler` 承担；finish-only 只切换 finish 模板并拒绝仍存在的 task；启动数据仍由 runner 提供 | AGENT 3.4—3.6；DESIGN 3.4 | `openlibr/workflows/runner.py` L154—L215 | ✅ 装配职责已归位，见 G4 |
| `WorkflowChannel` | `invocationId`、`controller`、`cancellation`；私有 `_token`、`_lock`、`_fatalReason`、`_taskFile`、server／thread；只读属性 `taskFile`、`fatalReason` | `environment()`、GET／POST `/workflow/task`、POST `/workflow/query`、`__enter__`／`__exit__`、`_noteFatal` | 单次 invocation 的本机回环路由；转发 controller 并只编码 HTTP JSON；不持有业务状态、不写 checkpoint；token 私有 | DESIGN 3.7、3.4；AGENT 4.3、4.6 | `openlibr/workflows/channel.py` L101—L286 | ✅ |
| `_ObservedController`、`_RunObserver` | 代理 controller、记录 invocation／activity／action／item 时钟与消费事件 | 只在 `run` 被传入 RunLog 时启用；`__getattr__` 委托 controller | 把 CLI 请求路径内的任务消费写入 RunLog；不改变 controller 业务字段；`stateAdvanced` 时 invocationId 置空 | DESIGN 8.4、8.6；AGENT 1.1 | `openlibr/workflows/runner.py` L242—L385 | ⚪ 观察适配，不是新业务模型 |

## 4. agent：调用、上下文与提交

| 类型 | 成员组 | 公开操作 | 关系／生命周期 | 文档 | 源文件 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| `AgentInvocation` | `id`、`contextPlan: ContextPlan \| None`、`profile`、`startupData: Mapping[str, JsonValue]`、`sessionID`、`requiredCapabilities`、`requireSubmission`、`validateSubmission`、`cancellation`、`environment` | `__post_init__` 校验 id／plan／profile／startupData JSON 值；`contextPlan` 与 `profile` 至少一个 | 一次 Agent 调用的输入；AgentExecutor 的 run 参数；`startupData` 只承载结构化启动数据；不接收 `timeout`，无总运行时长 | AGENT 2.1、2.5 | `openlibr/agent/executor.py` L18 | ✅ 已移除 timeout 字段与校验（本轮无总超时） |
| `AgentResult` | `invocationId`、`status`、`text`、`sessionID`、`error`、`stderr`、`returncode`、`artifacts`、`submission`、`requireSubmission` | `submitted`、`complete` 只读属性；不持有 Runtime／RunEnvironment | Runtime 普通值快照 + 本次 SubmissionReceipt；complete 语义见 AGENT 4.5 | AGENT 2.4、2.5、4.5 | `openlibr/agent/executor.py` L90 | ✅ |
| `AgentExecutor` | `assembler`、私有 `_buildRuntime` | `run(invocation, onEvent=None)` | 通过 `assembler.assemble(invocation, invocation.profile)` 取得 plan；每次调用通过普通构造入口创建新 Runtime；reference-only block 交由 `prompts.referenceLocation` 渲染定位；管理可选 SubmissionChannel；不管理 RunEnvironment | AGENT 2.2、2.6、4.3 | `openlibr/agent/executor.py` L121—L153 | ✅ 调用生命周期与定位交付；见 G4 |
| `SubmissionChannel` | `invocationId`、`validator`；私有 `_receipt`、`_token`、`_lock` | `receipt` 属性、`accept(invocationId, payload)`、`environment()`、`__enter__`／`__exit__` | 本次调用临时回环服务；保存最新有效回执；不建立提交日志或业务队列 | AGENT 2.5、4.4 | `openlibr/agent/submission.py` L30 | ✅ |
| `SubmissionReceipt` | 冻结 `invocationId`、`receiptId`、`payload` | `toDict()` | 只在 agent 提交协议内使用；随 AgentResult 保留 | AGENT 2.5、4.4 | `openlibr/agent/submission.py` L21 | ✅ |
| `ContextSource` | 冻结 `reference: str`、`purpose: str`、`loadMode: full \| reference \| ("excerpt", start, end)`、`required: bool`、`revisionHint: str \| None` | 构造时校验 | 显式来源声明；只声明用途，不授予权限 | AGENT 3.5 | `openlibr/agent/context.py` L20 | ✅ 类型与校验；见 G4 |
| `ContextProfile` | 冻结 `role: str`、`systemPromptReference: ContextSource \| None`、`projectBackgroundReferences: tuple[ContextSource, ...]`、`alwaysOnSources: tuple[ContextSource, ...]` | 构造时校验并转为 tuple | 显式职责与状态来源声明；无 method／boundary 占位 | AGENT 3.5 | `openlibr/agent/context.py` L51 | ✅ |
| `ContextBlock` | 冻结 `sourceReference: str`、`resolvedRevision: str`、`contentKind: Literal["text"]`、`loadedRange: full \| none \| tuple[int, int]`、`content: str` | 构造 | 来源、实际修订、装载范围随内容；`reference` 模式 content 为空 | AGENT 3.5 | `openlibr/agent/context.py` L81 | ✅ 字段类型；通用 chat 已按传入文本计算 sha256 |
| `AlwaysOnContext` | 冻结 `blocks: tuple[ContextBlock, ...]` | 构造时转为 tuple | 只固定 system 与状态内稳定 auxiliary／工具文本；不重复 method／boundary；startup 模板不进入此区 | AGENT 3.1、3.5 | `openlibr/agent/context.py` L90 | ✅ 由装配器生成 |
| `StartupMessage` | `content: str`、`role="user"`（init=False） | 构造 | 由 profile 的 startup 模板经 `prompts.composeStartup` 用 startupData 渲染 | AGENT 3.1、3.5 | `openlibr/agent/context.py` L100 | ✅ |
| `ContextManifest` | 冻结 `sourceStates: tuple[Mapping[str, str], ...]`、`loadDecisions: tuple[Mapping[str, str], ...]`、`unresolvedReferences: tuple[str, ...]` | 构造时转为 tuple | 逐来源记录实际状态；startup 模板也记入 sourceStates／loadDecisions；可选缺失只记 unresolved／skip | AGENT 3.1、3.5 | `openlibr/agent/context.py` L106 | ✅ 由装配器生成；见 G4 |
| `ContextPlan` | 冻结 `id: str`、`assemblyStatus: Literal["ready", "failed"]`、`alwaysOnContext`、`startupMessage`、`manifest` | 构造 | 不包含 `budgetAssessment`；不实现预算门禁 | AGENT 3.5 | `openlibr/agent/context.py` L118 | ✅ 已无预算字段 |
| `ContextAssembler` | 无第二份知识库；不依赖 harness 类型；不持久注入 resolver，装配过程内创建局部 `ReferenceResolver` | `assemble(invocation, profile=None)`；内部 `_assembleProfile`／`_validatePlan`／`_validateManifest` | profile 存在时按来源逐项解析并生成 plan／manifest；显式 plan 作为候选复核；显式 profile 与 invocation.profile 冲突拒绝；profile 为 None 时只校验显式 ready plan；manifest 校验可选 unresolved／skip 一致性 | AGENT 3.5；todo 第 5 项 | `openlibr/agent/context.py` L127—L325 | ✅ 见 G4 |
| `ReferenceResolver` | 无 | `resolve(source: ContextSource) -> ContextBlock` | 只读取显式来源的 UTF-8 普通文件；支持 full／reference／excerpt；拒绝 symlink、非普通文件、非法 UTF-8、revision 不符和摘录越界；可选来源仅在文件不存在时由装配器记 unresolved／skip | AGENT 3.5 | `openlibr/agent/context.py` L328—L405 | ✅ 见 G4 |
| `agent/access.py` | 仅模块说明，无公开类型或函数；docstring 指向现有执行点 | — | 阶段读边界由 bootstrap 的资源预检、exec 的 protectedRoots／`_bind` 和 controller 的查询过滤共同落实；该文件不新增类型 | AGENT 3.2、4.7；DESIGN 4 | `openlibr/agent/access.py`；机制见 §G6 | ✅ 遗留说明已更新为指向现有实现，不是独立安全边界 |

## 5. harness：抽象基类、OpenCode 与执行设施

| 类型 | 成员组 | 公开操作 | 关系／生命周期 | 文档 | 源文件 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| `HarnessRuntime` | 只读 `invocationId`、`status`、`succeeded`、`text`、`sessionID`、`error`、`stderr`、`returncode`、`artifacts`；受保护 `_environment`、`_runEnvironment` | `run(...)`、`cancel()`、`supports(feature)`；唯一抽象 `_executeNative()` | 唯一通信类型；每次调用一个实例；公共 run 管理能力校验、环境打开／回收与结束状态；子类不得重写 run；`run` 不接收 timeout／无状态墙钟 deadline，能力集不含 timeout，结束状态不含 timed_out | AGENT 2.1、2.2、2.4 | `openlibr/harness/runtime.py` | ✅ 无总超时（本轮已移除） |
| `OpenCodeRuntime` | `_config`、`_runner` | 继承公共 run；实现 `_executeNative`；不重写 run | 具体产品子类；借用基类打开的 RunEnvironment；不跨 Agent 边界暴露原生配置 | AGENT 2.6、6.1 | `openlibr/harness/entry/opencode.py` | ✅ |
| `OpenCodeConfig` | `model`、`executable`、`configFile`、`workDirectory`、`database`、`permissions`、`agent`、`promptMode`、`alwaysOnFile`、`environment` | `__post_init__` 校验；`fromFile(path, **settings)` | 原生传输设置；不替代 opencode.json／jsonc；认证、provider 等由 OpenCode 负责；不含 timeout | AGENT 2.3、6.1 | `openlibr/harness/entry/opencode.py` L17 | ✅ 已无 timeout 字段 |
| `HarnessRegistry`、`HarnessDescriptor`、`HarnessOption` | Registry 私有 `_descriptors`；Descriptor 的 `name`、`build`、`options`、`description`；Option 的 `name`、`description`、`kind`、`nullable`、`choices` | `register`、`get`、`descriptors`；`validateOptions`；`validate` | 普通构造入口选择；build 返回新的 HarnessRuntime；不提升为第四个核心分区 | AGENT 2.3 | `openlibr/harness/registry.py` | ✅ |
| `EnvironmentPolicy` | `mode`、`backendExecutable`、`tempRoot`、`artifactDirectory`、`workspaceAccess`、`inheritEnvironment`、`readOnlyPaths`、`writablePaths`、`bindings`、`protectedRoots`、`runtimePaths`、`network`、`persistSessions`、`retainOnFailure` | `fromConfig(config)` | 构建时绑定的运行边界；`protectedRoots` 由装配方注入，不从用户配置读取 | AGENT 2.7；DESIGN 8.1 | `openlibr/harness/exec/environment.py` L36—L99 | ✅ |
| `EnvironmentRequirements` | `workDirectory`、`executable`、`readOnlyPaths`、`statePaths`、`environment` | 构造 | runtime 声明的原生资源，不由 vendor config 猜测 | AGENT 2.7 | `openlibr/harness/exec/environment.py` L25 | ✅ |
| `PathBinding` | `source`、`target`、`writable` | 构造 | 资源投影声明；可写绑定由调用方明确声明 | AGENT 2.7 | `openlibr/harness/exec/environment.py` L18 | ✅ |
| `ExecutionEnvironment` | `policy`、`requirements`；私有 backend／executable | `open(invocationId) -> RunEnvironment`；构造时检查资源、后端与 namespace | 构建时绑定；不依赖 agent／harness 业务类型 | AGENT 2.7 | `openlibr/harness/exec/environment.py` L102 | ✅ |
| `RunEnvironment` | `owner`、`policy`、`requirements`、`invocationId`、`root`、`home`、`tmp`、`contextDirectory`、`workDirectory`、私有 bindings／states | `environment(overrides)`、`statePath(name)`、`contextPath(filename)`、`launch(command, cwd, environment)`、`finish(artifacts, *, success)` | 每次 run 独立作用域；基类打开和关闭；检查 protected roots；退出后不保留可用句柄 | AGENT 2.7 | `openlibr/harness/exec/environment.py` L150—L425 | ✅ keyword-only 签名已同步 |
| `ProcessRunner` | 可复用子进程组件 | `run(command, *, cwd, environment, input, timeout: float \| None = None, cancellation, onLine, runEnvironment)` | 处理进程组终止、取消、输出收集；`timeout=None` 仅表示无有界超时，实际 harness 会话不传 timeout，版本探测等 bounded operations 传具体值；不反向依赖 Runtime／agent | AGENT 2.5、2.7 | `openlibr/harness/exec/process.py` L26 | ✅ 可选 timeout 仅服务有界操作（本轮已同步） |
| `ProcessExecution` | 冻结 `status`、`returncode`、`stdout`、`stderr`、`error` | 构造 | 进程本地结果，仅 harness 内部使用；不返回给 Agent；`timed_out` 只属于该有界命令自身，不是 Agent／Runtime 结束状态 | AGENT 2.5、2.7 | `openlibr/harness/exec/process.py` L18 | ✅ timed_out 限定进程本地的有界命令 |
| `EnvironmentUnavailable` | 异常类型 | 由 exec 抛出 | 宿主机缺少 namespace／后端时启动前失败，不静默降级 | AGENT 2.7 | `openlibr/harness/exec/environment.py` L14 | ✅ |

## 6. bootstrap、CLI、Config 与 RunLog

| 类型／函数组 | 成员组 | 公开操作 | 关系／生命周期 | 文档 | 源文件 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| bootstrap 普通装配 | 无新类；模块函数 | `createExecutor(...)`、`createWorkflowExecutor(...)`、`validateWorkflowResources(...)` | composition root；选择 entry、绑定 ContextAssembler／EnvironmentPolicy；不调用模型、不读写知识、不持有业务状态 | AGENT 2.3；DESIGN 8.1 | `openlibr/bootstrap.py` L15、L33、L45 | ✅ |
| CLI 入口与统一终端出口 | 无公开领域类；内部 `_CliError`／`_UsageError`／`_HelpRequested`／`_Parser` | `main(argv)`、`_dispatch`、`_taskCommand`、`_add`、`_ask`、`_chat`；`_writeTerminal`、`_writeError`、`_terminalDocument` | handler 返回 Config／WorkflowTask／SubmissionResult／WorkflowResult／AgentResult／SubmissionReceipt；终端出口统一 YAML；stdout 无部分成功，错误走 stderr；命令行业务输出不 JSON；chat 附加提交指导来自 `auxiliary/chat-submission.md` | DESIGN 3.7、5.5；AGENT 4.1、4.7 | `openlibr/cli/main.py` L305—L586、L616 | ✅ 输出与职责；task 正文与 chat 指导均为资源组合 |
| CLI 客户端函数 | `WorkflowClientError` | `taskGet(environment)`、`taskSet(environment, payload)`、`runQuery(environment, chain)` | 薄客户端；发送 invocationId／taskId／payload／chain；不保存队列、不推进业务状态 | DESIGN 3.7；AGENT 4.6、4.7 | `openlibr/cli/knowledge.py` L14—L166 | ✅ |
| `runAdd`／`runAsk` | 模块函数 | `runAdd(config, request, run)`、`runAsk(config, request, run)` | 装配 storage、锁、controller、runner 与 finalize；只负责入口编排 | DESIGN 3.4、8.6；AGENT 4.6 | `openlibr/cli/workflows.py` L16—L156 | ✅ |
| `Config` | 私有 `_configFile`、`_values` | `load(configFile=None)`、`configFile`、`configDirectory`、`defaultHarness`、`getPath`、`resolvePath`、`ensureDirectory`、`getEnvironment`、`getHarnessSettings`、`getExecutionEnvironment`、`getLoggingSettings`、`toDict`、`update`、`save`；`defaults()` 为附带的默认值工厂 | 项目资源管家；load 只建配置文件和父目录；路径按配置目录解析；保存原子、0600；不启动 harness／日志 | DESIGN 8.1 | `openlibr/config.py` | ✅；`getExecutionEnvironment` 已补 8.1 表；`defaults()` 保留为实现辅助，见 §8 |
| `RunLog` | 私有目录／日志／state／checkpoint／seq／锁状态；`runId`、`logFile`、`stateFile`、`checkpointKey` | `open(config, operation, *, checkpointKey=None)`、`logger(owner, *, invocationId=None)`、`publish(...)`、`setCheckpoint(...)`、`finish(outcome, reason=None)`；`state`、`previousCheckpoint`、`checkpoint` 独立副本 | 单次顶层运行作用域；取得 state 文件锁；日志 JSONL；快照原子替换；checkpoint 按 key 继承；成功且 commit 已验证才清理 state | DESIGN 8.2—8.6；AGENT 1.1 | `openlibr/logging.py` | ✅；`publish` 的内部 checkpoint 参数为 setCheckpoint 接缝，见 §8 |
| `RunLogError`、`RunAlreadyActive`、`RunCheckpointConflict` | 异常类型 | 由 RunLog 抛出 | 记录故障、运行锁竞争、不同请求／断损 checkpoint 冲突 | DESIGN 8.4—8.6 | `openlibr/logging.py` | ✅ |
| `_RunHandler`、`_RunAdapter` | 标准 logging Handler／LoggerAdapter | `emit`／`process` | 把运行绑定 logger 写入本次日志；不安装全局 handler；不解释业务 | DESIGN 8.6 | `openlibr/logging.py` | ⚪ 内部实现 |

## 7. 已关闭项、计划差距与实际阻断

以下各项均有源码证据。G1／G2／G6 已在代理最终差异和工作区执行点上复核关闭；G3／G5 已在第 4 项工作区差异上复核关闭；G4 已在第 5 项工作区差异上复核关闭。

### G1 KnowledgeLibrary 公开严格解析入口（已关闭）

- 文档要求：`parseContents(contents) -> KnowledgeGraph`、`resourceIds(contents) -> set[str]` 是 controller scope 校验、恢复、预留和基线核对的公开入口；三份 JSONL 的严格解析、图构建和 id 提取只有 `KnowledgeLibrary` 一个所有者（DATA 6；DESIGN 3.7；AGENT 4.6）。
- 最终证据：`openlibr/storage/library.py` L130 `parseContents`、L142 `resourceIds` 已存在；二者经 L789 `_parseSnapshot` 与 L797 `_snapshotText` 校验三文件快照，`reload`（L65）和 `_graphAt`（L604）复用同一 `_parseSnapshot`；`install` 也走 `_snapshotText`。未发现旁路解析。
- 结论：✅ 基础提交缺口已关闭；主代理已读代码确认无重复 parser。定向测试由主代理执行通过，本审计未重复运行。

### G2 controller 私有解析 JSONL（已关闭）

- 文档要求：controller 的 scope 校验、恢复、journal／base 快照预留只调用 `KnowledgeLibrary.parseContents`／`resourceIds` 与图公开方法，不保留私有 `_parseKnowledge` 或跳过非法行的平行实现（DATA 6；DESIGN 3.7；AGENT 4.6；todo“知识文件解析重复且错误处理不一致”）。
- 最终证据：`grep -n "_parseKnowledge" openlibr/workflows/controller.py` 无结果；`_validateScopes`（L598）在 L623—L624 调用 `self.library.parseContents(base)`／`(snapshot)`，再用 `getExperiences()`／`getAllTags()` 与经验关联构造派生集合；`_reserveKnowledgeIds`（L776）调用 `library.resourceIds(snapshot)`，异常转为 `WorkflowError`，无 `except ValueError: continue`。`recover` 的 base／current／journal 预留同样走该入口。
- 结论：✅ 基础提交差距已关闭；主代理已读代码确认无并行 parser、错误处理一致。

### G3 提示词唯一归属与两类投放（第 4 项，已关闭）

- 文档要求：`openlibr/prompts/` 是所有英文正文与组合入口的唯一归属；任务说明在 `prompts/tasks/<action>.md`，方法在 `prompts/methods/`，边界在 `prompts/boundaries/<action>.md`，辅助／工具文本在 `prompts/auxiliary/`，startup／finish 在 `prompts/startup.md`／`finish.md`；prompts Python 只读取、映射、组合，不硬编码正文；task instruction 呈现任务说明、当前 method 与 boundary，AlwaysOnContext 只放 system 与状态内稳定辅助／工具文本，不重复 method／boundary（DESIGN 3.6、3.7；AGENT 3.4—3.6；todo 第 4 项）。
- 最终证据（工作区差异，未提交）：
  - 资源文件齐全：`openlibr/prompts/` 现有 `system.md`、`startup.md`、`finish.md`、`task-instruction.md`，`tasks/` 9 个 action 文件，`methods/` 8 个文件，`boundaries/` 9 个 action 文件加 `finish.md`，`auxiliary/` 含 `tools.md`、`chat-submission.md` 及材料渲染模板。
  - `openlibr/prompts/__init__.py` 只做读取、映射和组合：`_METHOD_BY_ACTION`（L22）、`_readSource`（L47，拒绝 symlink／非普通文件／缺失／空文件／非 UTF-8）、`renderStartup`（L83，按占位符字面替换，值不二次渲染）、`stageBoundary`（L119，渲染 `boundaries/<action>.md` 或 `boundaries/finish.md`）、`taskGuidance`／`taskInstruction`（L135／L158，组合 tasks＋method＋boundary＋`task-instruction.md`）、`alwaysOnSources`（L161，只返回 `auxiliary/tools.md`）、`_materialSections`／`composeStartup`（L171／L225）、`chatSubmission`（L239）。模块内不再保留任务说明、boundary、method 或 startup 的重要正文常量。
  - controller 不再接收或拼接正文：`_newTask`（L1959）只调用 `taskInstruction`；`validateTaskPrompt`（L1915）按完整 instruction 精确比对；`_start`、`advanceState`、`_beginQuestion`、`_setNextTagFact`、`_reorganize`、`_editDerived`、`_tagChanges` 等调用点已删除硬编码任务描述。提交 JSON 示例仍由 controller 的 `example` 字段提供，handler 继续承担格式校验。
  - runner 只投放两类：`_context`（L162）把 `systemSource()` 与 `alwaysOnSources()`（system＋tools）放入 AlwaysOnContext；活动任务用 `validateTaskPrompt` 校验；startup／finish 由 `composeStartup` 用 `_startupData`（L213）渲染；方法／boundary 不再进入常驻区，也不再在 runner 中写正文。
  - CLI：`_chat`（L616）用 `chatSubmission` 资源追加提交指导；`_taskDocument`（L462）仍只把 `details` 放在“范围”、把 `example` 作为明确 JSON 字符串示例，未迁走校验或示例。
  - 调用方材料：`_materialSections` 先把 `text`／`question`／`mergeIds`／目录索引作为替换值写入模板，`renderStartup` 的替换函数不递归扫描替换值，因此原文语言与 `{{...}}` 字样保持不变；测试 `test_render_startup_keeps_caller_text_verbatim` 覆盖。
  - 资源打包：`pyproject.toml` 的 `package-data` 覆盖 `prompts/*.md`、`methods/*.md`、`tasks/*.md`、`boundaries/*.md`、`auxiliary/*.md`，与磁盘资源集合一致。
  - 测试：`tests/workflows/test_prompts.py` 已改为检查全部 `.md`、任务 instruction 来源、chat 资源、startup／finish 资源、symlink 失败、材料原样和 AlwaysOn 只含 system＋tools；用户报告定向测试 133 passed，本审计未重跑。
- 非阻断观察（不作为本项通过条件）：
  - `stageBoundary` 返回的 revision 是“渲染后 boundary 内容”的 sha256，而 reference 指向 boundary 模板文件；与 tasks／methods 的“源文件字节哈希”语义不一致，但不影响冻结校验与授权。
  - `boundaries/finish.md` 已无生产调用点（finish 模板承担完成说明），仅测试仍验证其渲染；属于死资源，不是业务缺口。
  - `renderStartup` 对模板中未匹配的 `{{name}}` 保持原样而不报错；当前全部模板键均有数据，未触发。
- 状态：✅ 第 4 项的两类投放与正文归位已关闭；上述三点为后续清理项，不改变本项结论。

### G4 上下文装配职责与来源解析（第 5 项，已关闭）

- 文档要求：`AgentInvocation.contextPlan` 可为 None；此时 profile 必须有效，由 `ContextAssembler` 经 `ReferenceResolver` 生成 ContextPlan 与 manifest；runner 只选择已授权来源与 `startupData`，不创建 blocks／manifest；`ContextProfile` 不得保留无消费者的 method／boundary 占位；`ContextPlan` 不设 `budgetAssessment`；来源只接受显式授权的 UTF-8 普通文件（AGENT 3.4—3.5；todo 第 5 项）。
- 当前证据（第 5 项工作区差异）：
  - `openlibr/agent/context.py`：`ContextSource`、`ContextProfile`、`ContextBlock`、`AlwaysOnContext`、`StartupMessage`、`ContextManifest`、`ContextPlan` 均为具体字段类型；`ContextProfile` 已删除 `methodReferences`／`boundaryReferences`，`ContextPlan` 已删除 `budgetAssessment`（L118—L124）。
  - `ContextAssembler.assemble`（L130）区分显式 profile 与已解析候选 plan：profile 存在时先复核候选，再由 `_assembleProfile`（L156）生成新 plan；profile 为 None 时只调用 `_validatePlan`；显式 profile 与 `invocation.profile` 都存在且不相等时抛 `ValueError`，不会有任一 profile 被静默忽略。
  - `_assembleProfile` 在装配过程内创建局部 `ReferenceResolver()`（L162），未给 assembler 增加持久 resolver 注入字段；按 system → project background → alwaysOn 顺序解析；`purpose="startup"` 的来源只取模板、不进入 blocks；用 `composeStartup` 与 `invocation.startupData` 渲染 `StartupMessage`；实际解析的 startup 模板同样写入 manifest 的 `sourceStates`／`loadDecisions`。
  - `_validatePlan`（L245）核对 plan 类型、id、ready 状态、`alwaysOnContext`／`startupMessage`／`manifest` 类型、用户消息、block 类型与文本，并调用 `_validateManifest`（L273）。显式 ready plan 的 unresolved 只有在 sourceState 记录 `state="unresolved"`／`required="false"` 且 loadDecision 为 `skip` 时才允许；其余未解析（含必需来源）拒绝。manifest 的 sourceState／loadDecision 条目必须是带非空 `source` 的 Mapping。
  - `ReferenceResolver.resolve`（L331）只读取显式来源：路径组件含 symlink、非普通文件、非法 UTF-8、revisionHint 不符、摘录越界均拒绝；optional 仅 `FileNotFoundError` 由装配器记 unresolved／skip，祖先不是目录转 `ValueError`，不当作缺失。
  - `AgentInvocation`（`openlibr/agent/executor.py` L18）的 `contextPlan` 可为 None，新增 `startupData: Mapping[str, JsonValue]`；`__post_init__` 递归拒绝非 JSON 值、非字符串键、NaN／Infinity 与循环引用。
  - `AgentExecutor._blockText`（executor.py L84）对 `loadedRange="none"` 的 block 调用 `prompts.referenceLocation` 渲染定位模板，正文不进入 always-on 文本；新增 `test_executor_context.py` 验证参考来源正文被排除。
  - `WorkflowRunner._profile`（`openlibr/workflows/runner.py` L154）只构造 system、auxiliary/tools、startup（或 finish）的 `ContextSource` 并交给 `AgentInvocation`；`_startupData`（L190）提供 activity／action／readAccess／finishOnly 和材料数据；runner 不再导入或创建 `ContextBlock`／`ContextManifest`／`ContextPlan`。
- 非阻断观察：
  - 通用 chat 的显式 plan 原以 `resolvedRevision=None` 构造 `ContextBlock`，已在 `c174be2` 按传入文本计算 sha256 修正；`_validatePlan` 未逐项强制 `sourceReference`／`resolvedRevision`／`contentKind`／`loadedRange` 的值类型，该显式 caller plan 路径不属于 workflow 的 profile 装配。
  - `_validateManifest` 强制 `sourceStates`／`loadDecisions` 条目为 Mapping 且 `source` 为非空文本，并校验 unresolved／skip 一致性；但未逐项强制其余值为 `str`（`ContextManifest` 注解为 `Mapping[str, str]`）。装配器自己生成的 manifest 全部使用文本值；显式 plan 由调用方构造，属门禁宽度而非 workflow 解析错误。
  - AGENT 3.5 的 ContextAssembler 行仍写“核对 `prompts/` 来源”；当前显式 plan 校验核对 id、类型、消息与 manifest，不检查 `sourceReference` 是否位于 `prompts/`。通用 chat 的 always-on 来源本来可以是显式文件，这是目标表与实现的措辞差异，不作为本项阻断。
- 状态：✅ 第 5 项装配职责与来源解析已落实；manifest 值类型的严格门禁和非 profile 显式 plan 的来源检查列为后续可选加固，不宣称真实模型闭环或全部上下文上限能力已验收。

### G5 task details 的当前权限行（第 4 项相关，已关闭）

- 文档要求：`WorkflowTask.details` 仍是 `tuple[str, ...]`，CLI 以“范围”键列出；目标中的派生读取／修改权限行也放入同一元组，不新增详情对象或平行协议（DESIGN 3.7、3.6；AGENT 3.6；DATA 4.5）。
- 最终证据：`openlibr/workflows/controller.py` L1934 `_permissionDetail` 生成 `Stage permissions: activity=…, action=…, item=…, derivedRead=…`；`_newTask`（L1959）以 `(self._permissionDetail(action, itemId), *details)` 把它放进现有 `WorkflowTask.details`，`_scopeDetails`（L1942）继续提供 Marked／Checked／Affected 等 scope 行。`openlibr/cli/main.py` `_taskDocument`（L462）仍只按现有 tuple 输出“范围”，JSON 示例继续由 `example` 单独呈现。`tests/workflows/test_prompts.py` 的 `test_all_nine_stage_tasks_have_english_instructions_details_and_examples` 断言 `details[0]` 以 `Stage permissions:` 开头且 action 正确，派生阶段断言 `derivedRead=denied`／`allowed`；AlwaysOnContext 的 `auxiliary/tools.md` 不含当前权限，故权限只随最新 task 返回。
- 状态：✅ 已关闭；details 未新增类型或平行协议。

### G6 阶段读边界执行点（已按真实机制复核）

- 文档要求：过滤覆盖上下文、查询、按 id 读取、全文／向量召回、文件索引及会话恢复；不能只靠提示词，也不能只过滤 CLI 列表（DESIGN 4；AGENT 3.2、4.7）。
- 已落实机制：
  - **资源预检**：`bootstrap.validateWorkflowResources`（L33）与 `createWorkflowExecutor`（L45）在打开 RunLog／加载库／创建临时目录前调用 `_workflowPolicy`（L64）；`_protectedResources`（L81）把知识库根、config 文件、state、logs、opencode 会话数据库和原生配置加入 `protectedRoots`；`_assertWorkflowIsolation`（L107）拒绝 workflow 非 sandbox、素材／可写路径／绑定／workspace／task 元数据与受保护资源重叠。
  - **执行隔离**：`EnvironmentPolicy.protectedRoots`（`openlibr/harness/exec/environment.py` L47）由 bootstrap 注入；`RunEnvironment` L159 保存 protected roots；`_bind`（L251）同时检查 source 与 target；`_assertOutsideProtected`（L268）拒绝与 protected root 重叠或互为祖先的直接/子路径；`_assertDeclaredResource`（L289）只允许原生 session／config 文件在精确声明路径授权；`_assertStateParentSafe`（L299）拒绝 state 父目录中的未声明文件、子目录和 symlink，只允许声明的 state 文件及 `-wal`／`-shm`／`-journal` 旁文件。因此知识库、配置、日志、会话数据库不会被普通素材／workspace／binding 投影，文件工具和 shell 读不到库内容。
  - **查询与历史**：`WorkflowController.query`（L1601）在锁内执行整条链；`_experienceVisible`（L1826）对派生按当前阶段和 REORGANIZE 的 `_derivedScope` 过滤；`hist` 通过 `_historyRecords`（L1799）把同一 `visible` 回调传给 storage 历史读取，历史结果不绕过当前阶段权限。`trace` 只构造历史图供后续查询，不写 graph／checkpoint。
  - **会话**：`OpenCodeConfig.database` 由 `EnvironmentRequirements.statePaths` 传入；`RunEnvironment` 按 `persistSessions` 绑定声明 state 父目录，`_assertStateParentSafe` 限制旁文件与未知条目；不是把整个配置／日志／会话目录挂入。
  - **遗留说明**：`openlibr/agent/access.py` 只是文档指针；其 docstring 已更新为指向上述 bootstrap／exec／controller 执行点，不新增类型，也不表示缺少独立安全边界。
- 结论：✅ 阶段读边界已有真实执行点；不需要 `agent/access.py` 作为独立业务类型。

## 8. 文档签名同步（不是模型变更）

以下都是已建模行为的公开签名补充或内部接缝说明；没有新增类型、字段、命令或业务规则。

| 项 | 证据 | 处理结果 |
| --- | --- | --- |
| `Config.getExecutionEnvironment()` 未列入 DESIGN 8.1 的 Config 表 | `openlibr/config.py` L123；`EnvironmentPolicy.fromConfig` 使用它读取 `executionEnvironment` | 已补 DESIGN 8.1 Config 表，标注为返回独立副本的 dict；不是新模型 |
| `Experience.editableFields` 未列入 DATA 4.1 接口表 | `openlibr/core/experience.py` L62 | 已补 DATA 4.1 一行，明确为 `updateEditable` 接受字段的只读集合；不是新业务字段 |
| `RunEnvironment.finish(artifacts, *, success)` 与 `ProcessRunner.run(command, *, cwd, ...)` 的 keyword-only 签名 | `openlibr/harness/exec/environment.py` L379；`openlibr/harness/exec/process.py` L26 | 已补 AGENT 2.7 与 AGENT 2.5 现有接口表；行为与调用点一致 |
| `Config.defaults()` 未列入 8.1 表 | `openlibr/config.py` L21 | 保留为默认配置构造辅助，不扩成新的查询接口条目；本次不改变行为 |
| `RunLog.publish` 内部还有 `checkpoint` 关键字 | `openlibr/logging.py` L240 | 是 `setCheckpoint` 的内部接缝，不是新的公开 checkpoint 参数；不新增文档字段 |
| `WorkflowController._mutate` 只是直接调用回调 | `openlibr/workflows/controller.py` L1899 | 属于提交应用接缝，不是业务模型；无需文档新增 |

## 9. 最终复核记录（不重复运行测试）

复核对象为 storage／controller 代理完成后的工作区最终差异；按用户要求未提交、未重复运行测试。主代理报告 storage 25、Git/history 60、controller/recovery 55 通过，本审计只复用结果，不作为 UML 逐项验收的替代。

| 核对项 | 只读命令／符号 | 结果 |
| --- | --- | --- |
| 差异范围 | `git status --short`；`git diff --stat` | `openlibr/storage/library.py`、`openlibr/workflows/controller.py` 及三个定向测试文件仍为未提交修改；另有本审计文档、三主文档签名同步和 `openlibr/agent/access.py` docstring 修改 |
| storage 公开入口 | `parseContents`（L130）、`resourceIds`（L142）、`_parseSnapshot`（L789）、`_snapshotText`（L797） | 三文件快照校验与严格图构建共用；`reload`、`_graphAt`、`install` 复用；未发现旁路解析 |
| controller 私有解析 | `grep "_parseKnowledge"`；`_validateScopes`（L598）、`_reserveKnowledgeIds`（L776） | 无 `_parseKnowledge`；scope 与预留均走 `library.parseContents`／`resourceIds`；异常转为 `WorkflowError`，无静默跳过 |
| checkpoint 回滚 | `confirmStateEnd`（L1088）、`advanceState`（L1105）、`prepareFinalize`（L926）、`recordCommit`（L949） | 四个纯 checkpoint 写点均保存写前值并在持久化失败时回滚；知识安装／安装后发布失败才 faulted |
| 阶段读边界 | `bootstrap.validateWorkflowResources`／`createWorkflowExecutor`；`EnvironmentPolicy.protectedRoots`；`RunEnvironment._bind`；`WorkflowController.query`／`_experienceVisible` | 受保护资源预检、sandbox source／target 投影检查、state 父目录旁文件限制、当前／历史查询过滤和会话 state 绑定均有实际执行点；`agent/access.py` 已改为指向这些实现 |
| 公开签名同步 | DESIGN 8.1、DATA 4.1、AGENT 2.5／2.7 | 只补 `getExecutionEnvironment()`、`editableFields` 和 keyword-only 签名；未改变模型 |
| 新增模型检查 | 比较 diff | 除既有公开方法补齐与文档签名同步外，未新增公开业务类型、字段、CLI action 或平行 schema |

### 第 4 项差异复核（提示词与 details，2026-10-30）

复核对象为第 4 项当前工作区差异（`openlibr/cli/main.py`、`openlibr/prompts/__init__.py`、`openlibr/workflows/controller.py`、`openlibr/workflows/runner.py`、`pyproject.toml`、`tests/workflows/test_prompts.py` 及新增 `openlibr/prompts/{tasks,boundaries,auxiliary,startup.md,finish.md,task-instruction.md}`）。按用户要求只读源码与差异，未改源码／测试／todo／主文档，未提交，未运行测试；复用用户报告的 133 passed。

| 核对项 | 只读命令／符号 | 结果 |
| --- | --- | --- |
| 正文唯一归属 | AST 扫描 `openlibr/**/*.py`（排除 `prompts/`）的长英文字符串；`grep` 旧 boundary／task 文案 | controller／runner／CLI 未残留任务说明、boundary、method、startup 正文；旧 `_ACTION_BOUNDARIES`、`finishSource`、`_startup`／`_finishStartup`／`_inputMaterials` 已删除 |
| 两类投放不重复 | `runner._context` L162；`alwaysOnSources` L161 | AlwaysOnContext 仅 `prompts/system.md`＋`prompts/auxiliary/tools.md`；method／boundary 只在 `WorkflowTask.instruction`，未进入常驻区 |
| controller 唯一授权 | `validateStagePermissions`、`_newTask` L1965、`validateTaskPrompt` L1915 | prompts 无 controller／storage／harness 依赖；阶段与派生可见性仍由 controller 决定，prompts 只按传入布尔值渲染 |
| details 现键范围 | `_permissionDetail` L1934、`_newTask` L1959、CLI `_taskDocument` L462 | 权限行进入原 `tuple[str, ...]`，CLI 仍以“范围”列出；未新增详情对象 |
| JSON 示例与校验 | controller `example` 字段与各 handler；CLI L474 | 示例仍由 controller 提供并由 CLI 标注为 JSON 字符串；提交校验仍在 controller／CLI |
| 旧回执与冻结资源 | `validateTaskPrompt` L1915、`_restoreController`、`_completed` | 任务 instruction 创建时冻结，`nextTask`／`task --get` 同一快照；缓存回执原样返回；恢复时按当前资源精确比对，缺失／不一致失败关闭 |
| AO 权限不冻结 | `auxiliary/tools.md`；`_context` | 常驻辅助文本不含 derivedRead／当前 action 权限；当前权限随 `WorkflowTask.details` 与 instruction 的 boundary 返回 |
| 材料原语言／不二次模板 | `renderStartup` L83、`_materialSections` L171、`composeStartup` L225 | 替换函数只扫描模板，不递归扫描已插入值；调用方 `{{...}}` 原文保留；测试 `test_render_startup_keeps_caller_text_verbatim` 覆盖 |
| 必需读取失败 | `_readSource` L47；`ContextAssembler._assembleProfile` | task／method／boundary 的 `_readSource` 失败转为 `WorkflowError`；上下文来源由 assembler 在启动前以 `FileNotFoundError`／`ValueError` 失败关闭，CLI 统一报错 |
| 资源打包 | `pyproject.toml`、磁盘资源清单 | `prompts/*.md`＋`methods`／`tasks`／`boundaries`／`auxiliary` 的 `*.md` 全部覆盖，无遗漏 |
| 修订语义 | `stageBoundary` L119；`taskGuidance` L135 | tasks／methods revision 为源文件 sha256；boundary revision 为渲染后内容 sha256（非阻断观察，见 G3） |

结论：G3／G5 关闭；未发现本项实质阻断 bug。非阻断观察仅为 boundary 修订语义、`boundaries/finish.md` 无生产调用点、未匹配占位符不报错三点。

### 第 5 项差异复核（上下文装配与来源解析，2026-10-30）

复核对象为第 5 项当前工作区差异（`openlibr/agent/context.py`、`openlibr/agent/executor.py`、`openlibr/workflows/runner.py`、`openlibr/prompts/__init__.py`、`openlibr/cli/main.py`、新增 `openlibr/prompts/auxiliary/reference-location.md`，以及 `tests/agent/test_context.py`、`tests/agent/test_executor_context.py` 和受影响测试）。按用户要求只读源码与差异，未改源码／测试／todo，未提交，未运行 pytest；复用用户报告的 agent 17＋新增 12、harness 7＋真沙箱 1、workflow prompts 64＋E2E 70＋CLI 66。

| 核对项 | 只读命令／符号 | 结果 |
| --- | --- | --- |
| 装配 owner | `ContextAssembler.assemble` L130、`_assembleProfile` L156 | profile 存在时由 assembler 解析来源并生成 plan／manifest；显式 plan 只作为候选复核；profile 为 None 时只校验已解析 plan |
| runner 职责 | `WorkflowRunner._profile` L154、`_startupData` L190；runner 导入 | 只构造 `ContextProfile`＋`ContextSource` 与结构化 startupData；不再导入或创建 `ContextBlock`／`ContextManifest`／`ContextPlan` |
| resolver 归属 | `_assembleProfile` L162 | 装配过程内创建局部 `ReferenceResolver()`；未增加持久 resolver 注入字段；类图仍只表达 assembler 使用 resolver 的依赖 |
| 实际 manifest | `_assembleProfile` resolve 记录；`test_manifest_records_actual_sources_including_startup_template` | system、auxiliary、startup 模板都写入 sourceStates／loadDecisions；startup 模板只进入启动消息，不进入常驻 blocks |
| profile 冲突 | `assemble` L136—L147；`test_profile_drives_assembly_even_when_a_resolved_plan_is_present` | 显式 profile 与 invocation.profile 都存在且不相等时 `ValueError`；profile 存在时不被 contextPlan 取代或静默忽略 |
| 显式 ready plan | `_validatePlan` L245、`_validateManifest` L273；`test_explicit_plan_allows_only_recorded_optional_skip` | 只有 sourceState 为可选 unresolved 且 loadDecision 为 skip 的引用才允许；必需未解析、空清单引用或不一致记录均拒绝 |
| manifest 类型 | `test_ready_plan_rejects_invalid_context_types`；`_validateManifest` L273 | `alwaysOnContext`／`startupMessage`／`manifest`／block 类型错误抛 `TypeError`；manifest 条目必须是 Mapping 且 `source` 为非空文本；其余值类型未逐项强制，见 G4 非阻断观察 |
| 来源拒绝 | `ReferenceResolver.resolve` L331、`_readablePath` L371；`test_reference_resolver_*` | symlink、非普通文件、非法 UTF-8、revision 不符、摘录越界均拒绝；可选缺失只在 `FileNotFoundError` 记 unresolved／skip，祖先非目录不当作缺失 |
| 装载模式 | `ContextSource.loadMode`、`resolve` full／reference／excerpt | full 保留全文，reference 产出空正文与 `loadedRange="none"`，excerpt 记录闭区间并校验范围 |
| 定位模板交付 | `AgentExecutor._blockText` L84、`prompts.referenceLocation`；`test_reference_mode_delivers_location_without_source_body` | reference block 经 executor 交付 `auxiliary/reference-location.md` 渲染的定位；正文未进入 always-on 文本 |
| startupData | `AgentInvocation.__post_init__` L32；`test_invocation_*startup_data` | 顶层 Mapping、字符串键、嵌套 JSON 值；拒绝 tuple／对象／非字符串键／NaN／Infinity／循环 |
| ContextPlan 字段 | `ContextPlan` L118—L124 | 已无 `budgetAssessment`；`assemblyStatus` 限定 ready／failed；不实现预算门禁 |
| 模型类型同步 | `ContextProfile`／`ContextManifest`／`AlwaysOnContext` 与 AGENT 3.5 表 | 表已为 tuple；本轮把 AGENT 类图中的对应 `List` 同步为 `Tuple`，未新增字段 |

结论：G4 关闭；未发现第 5 项范围内的实质阻断 bug。通用 chat 的修订哈希已在提交前修正；显式 caller plan 不限定为 `prompts/` 来源、manifest 其余值类型未逐项强制，均不影响 workflow 的 profile 装配。

## 10. 当前结论摘要（只限本表）

- core 领域模型、storage 的写入／Git／历史、harness 抽象与执行设施、bootstrap／CLI／Config／RunLog 的现有契约总体与主文档一致；逐行结论见上表。
- G1（`parseContents`／`resourceIds`）、G2（controller 无重复 parser）、G3（提示词唯一归属与两类投放）、G4（上下文装配与来源解析）、G5（details 当前权限行）和 G6（阶段读边界真实执行点）均已关闭。
- **第 3／4／5 项实际阻断项：无。** 第 5 项范围内未发现实质阻断 bug；显式 caller plan 不限定为 `prompts/` 来源、manifest 其余值类型未逐项强制，不影响 workflow 的 profile 装配。真实模型闭环另有[实际验收证据](real-model-acceptance-20261030.md)，不由本结构审计代替；上下文上限估算与装配记录持久化不在本轮承诺中。
- 本文件没有把计划项写成“测试通过”或“已验收”，也没有重复运行测试。
