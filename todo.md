# 待办

## 执行顺序与提交节点

按以下顺序逐项推进，不并行扩散到后续事项；**每完成一项、完成该项必要验收后提交一次**，记录提交哈希、完成范围和剩余问题。用户已授权执行；进度与证据见文末执行记录。

1. [x] **提交当前修改**：检查并提交目前工作区中的修改，形成可追溯基线；提交不代表下列结构问题已经解决，也不代表真实模型闭环已验收。
2. [x] **重新审查四份主设计文档的 UML 并迭代建模**：以 `docs/DESIGN.md`、`docs/DATA.md`、`docs/AGENT.md`、`docs/WORKFLOW.md` 为入口，结合下述结构问题审查类型职责、边界与协作；不能只把当前实现补进文档就视为建模完成。完成后提交。
3. [x] **类型、字段、行为、关系逐项对应 UML**：建立可核对的对应记录，明确所有权和生命周期；区分合理的内部算法分解与未建模的业务职责，修正错位、重复及无依据的成员或调用，不机械拆类、拆文件。提示词与上下文的已映射差距按第 4／5 项逐项落实，不提前标为实现完成。
4. [x] **提示词唯一归属及两类投放边界**：落实下文的详细约定，所有提示词集中于 `openlibr/prompts/`，task 任务说明通过 CLI 呈现，工具使用等辅助内容进入本轮 Agent 的 always-on；两类均自动引用、拼接。完成后提交。
5. [x] **上下文装配职责归位、来源解析**：按确认后的 UML 落实 `ContextAssembler`、来源声明与解析的职责，解决 runner 实际承担装配、相关类型仍有占位及 `ReferenceResolver` 未实现的问题。完成后提交。
6. [x] **测试分类与选择机制整理**：维护单元、集成、端到端测试的明确边界与选择方式，区分替身驱动与真实模型驱动，落实 `AGENTS.md` 的测试纪律并复用已有有效结果。完成后提交。
7. [x] **真实模型完整 `add → ask` 闭环**：从公开入口验证真实 Agent 的状态内 get/set、跨状态推进、阶段权限、知识持久化和最终检索回答，记录实际结果及未完成事项；不以替身测试或通过数量替代实测。完成后提交。

## 已确认的结构问题与未完成事项

- [x] **提示词正文分散与投放重复**：第 4 项已集中迁入 prompts 文本资源，方法与当前边界仅进入 task，always-on 仅保留 system 与状态内稳定工具辅助。
- [x] **上下文装配类型与实际行为错位**：第 5 项已由 assembler 按显式 profile 解析来源、渲染启动模板并生成 plan／manifest，runner 只提供授权来源和结构化数据；占位字段与预算字段已删除。
- [x] **知识文件解析重复且错误处理不一致**：第 3 项已删除 controller 的平行解析，统一使用 KnowledgeLibrary 的严格公开接口；非法及非对象快照均拒绝。
- [x] **控制面的职责需要逐项核对**：第 3 项已建立字段／操作／关系证据表，按职责落实存储解析与纯 checkpoint 回滚；任务正文迁移明确留待第 4 项，不按文件长度机械拆类。
- [x] **测试分类尚未落地整理**：第 6 项完成逐模块／函数显式分类，混合文件按实际边界覆盖，收集阶段拒绝漏分类、重复边界及无驱动端到端标签。
- [x] **完整模型符合性验收未完成**：第 3 项建立逐项证据表，第 4／5 项修正并复核已列差距 G1—G6；结构验收与真实业务实测仍分别记录，不用测试数量替代。
- [x] **真实模型完整业务闭环未验收**：第 7 项已由主代理通过公开 CLI 实测两轮 add／ask，以及真实外层中断后的相同请求恢复；独立核对运行、知识库与原生会话元数据，详见正式证据。

## 已有 review 的结论与边界

以下问题已有修正记录，不重复列为待实现；后续验收复用已有证据，仅在相关代码变化或存在明确未覆盖风险时追加验证：

- 删除 ID 被重新分配、历史资源身份混淆；中文 Git 内容按系统 locale 解码失败；标签可见性变化被误报为创建／删除。
- controller 替经验工厂分配 ID，创建职责不完整。
- 提示词将消费一项任务混同于状态完成；缺失下一阶段提示词时推进不完整回滚；恢复时冻结任务指导与当前提示词版本冲突；finish-only 重发正常任务范围。

这些 review 主要覆盖局部行为、权限、恢复、幂等和文档一致性，**没有完成严格的 UML 逐项符合性验收**。最后一轮复核被取消，不能声称当前最终工作区已整体通过 review。代码与事后更新文档一致，也不能单独证明遵守了此前确认的模型。

## task 提示词与辅助提示词的职责收拢

### 已确认未完成的问题

- [x] **task 任务描述的职责尚未完全归入 prompt**：第 4 项已迁移 controller 各 action 正文至 tasks 资源，controller 只提供任务数据、JSON 示例与校验。
- [x] **task 说明与 always-on 辅助内容尚未按两类提示词明确分开**：第 4 项已消除重复，instruction 完整精确校验，当前权限随 details 返回。

### 目标与验收边界

- [x] **`openlibr/prompts/` 是所有提示词的唯一归属目录**：task 任务说明、工具使用等辅助内容、权限边界、启动和结束指导均在该目录内集中维护。不得散落在 controller、runner、CLI、其他模块或其他目录中，也不得以程序生成文本为由在这些位置保留提示词正文。调用方只传入当前状态、阶段、权限与任务数据，并引用该目录提供的内容与组合入口。
- [x] 提示词分为两种，并分别维护为英文文本资源；两种都通过程序自动引用、拼接，不硬编码在源码中。
  - **task 的任务说明**：描述当前任务及其操作要求，通过 `task --get`／`task --set` 返回的现有任务／回执实例承载，由命令行工具统一呈现。
  - **工具使用等辅助内容**：直接投入本轮 Agent 的 `AlwaysOnContext`，由程序按当前业务状态、阶段和权限自动选择、引用和拼接。
- [x] 将 controller 等源码中硬编码的任务说明迁入对应提示词资源；源码只负责选择与组合，不持有提示词正文。
- [x] 保持 add 行为的职责：决定当前任务，组织状态、对象、范围等结构化内容，以及提交 JSON 的格式说明和校验；这些不因最终显示为文本就归入提示词。
- [x] 保持输出链路：返回现有 `WorkflowTask`／`SubmissionResult` 等类实例，由 CLI 统一投影并序列化为 YAML 输出到 stdout；提示词资源不负责终端排版。
- [x] 按上述边界核对当前实现与 UML，只记录和修正实际职责差异，不通过新增平行类型、临时字段或通用框架掩盖问题。

验收遵守 `AGENTS.md` 的测试纪律；纯文本调整通过阅读和差异检查验收，不因提示词文案修改运行全量测试。

## 执行记录

### 第 1 项：当前工作区基线

- 完成范围：英文 system／8 个方法、当前 action 提示词组合、任务指导冻结、权限一致性与恢复校验、推进回滚、finish-only 路径，以及相应测试和初版文档；同时保存本待办和测试纪律。
- 验收：主代理检查状态、差异、近期历史；独立子代理只读检查全部差异与新增文件，未发现阻断基线提交的问题或秘密；`git diff --check` 通过。复用此前已有测试记录，本次没有重复运行全量或定向测试，不把此前结果称为当前完整模型验收。
- 剩余问题：保留上文全部未完成项；旧活动 checkpoint 缺少冻结指导会明确失败；状态推进持久化失败与 faulted 的边界需在建模审查中明确，不能擅自宣称任意回调均可安全回滚。
- 提交：`9e897db`。

### 第 2 项：主设计文档 UML 建模审查

- 完成范围：在既有图和接口表中明确提示词双通道、所有正文资源归属、profile 驱动装配、显式启动数据及来源解析；补齐控制面字段／操作／关系表；知识快照严格解析归 KnowledgeLibrary；明确所有纯 checkpoint 写点的回滚与知识安装后 faulted 的区别。
- 模型迭代：独立复核指出并修正了无消费者的 profile method／boundary 字段、启动权限快照与状态内稳定辅助的混淆、资源 id 接口不足以支持 scope 验证、虚构的公开 start／requestKey 成员、CLI 范围字段漂移，以及遗漏的 confirmStateEnd／finalize 元数据写点。没有通过把当前代码照搬到文档来消除差异。
- 验收：主代理逐项核对职责和依赖；现有 Mermaid 解析设施验证当时主设计文档 10 张图（6／1／3），不渲染图片、不新增脚本；纯文档不运行 pytest。代码差距明确标在文档，留待第 3—5 项落实。
- 提交：`8591c9f`。

### 第 3 项：逐项模型映射与已知职责错位修正

- 对应记录：[UML 实现逐项对应审计](docs/research/uml-implementation-audit.md)，覆盖 core／storage／workflow／agent／harness／exec／bootstrap／CLI／Config／RunLog 的成员、公开操作、关系与生命周期；明确第 4／5 项尚未通过的差距，不将映射完成冒充所有实现完成。
- 完成范围：KnowledgeLibrary 提供统一严格 `parseContents`／`resourceIds`，加载与历史复用解析；controller 删除平行 JSONL 解析，经 graph 公共方法检查范围；confirmStateEnd、prepareFinalize、recordCommit 与 advanceState 的纯 checkpoint 写失败回滚，不重装知识、不误设 faulted。复核访问边界由 bootstrap／exec／controller 联合执行，修正遗留 access 模块的占位说明。
- 验收：子代理定向测试 storage library 25 passed、Git／history 60 passed、controller／recovery 55 passed。主代理发现预留函数仍宽松跳过非对象快照，已删除并补三种边界测试，单条参数化测试 3 passed。主代理阅读最终差异与故障分支，独立映射代理复核 G1／G2／G6；未重复运行上述测试、未运行全量。
- 剩余问题：审计 G3／G5（正文资源、两类投放、当前权限行）进入第 4 项，G4（装配与解析）进入第 5 项；测试分层与真实模型闭环仍待第 6／7 项。
- 提交：`b13fe05`。

### 第 4 项：提示词资源唯一归属与双通道投放

- 完成范围：tasks、boundaries、startup／finish、工具／材料辅助和组合模板全部迁入 `openlibr/prompts/` 文本资源；prompts Python 仅映射、读取与组合。controller 不再持有 instruction 正文，当前权限行放入原 details 元组；JSON 示例、校验、scope 数据仍由 controller 提供。runner 的 AO 只装 system＋tools；CLI chat 的附加提交指导也已资源化。更新包资源清单。
- 验收：实现代理运行提示词、controller／recovery、CLI 输出与受影响 startup／阶段权限用例，共 133 passed；主代理检查最终代码和包资源清单，独立 reviewer 未发现本项阻断问题并更新审计 G3／G5。未重复运行已有测试、未运行全量。
- 剩余问题：runner 暂仍创建 plan／blocks／manifest，按第 5 项归位；当前任务边界的修订标识按渲染文本计算，来源模板与实际渲染内容区别在来源解析阶段统一核对。真实模型闭环仍未验收。
- 提交：`c679eef`。

### 第 5 项：装配归位与来源解析

- 完成范围：类型化既有 Context 声明，删除预算及无消费者字段；AgentInvocation 可不带 plan，传入显式 profile 与 JSON startupData；assembler 经局部 resolver 取得 system／tools／startup 模板并生成真实 manifest，runner 不再创建 plan。实现全文／闭区间摘录／仅引用、原始字节 sha256、可选缺失 skip，拒绝非法来源和冲突 profile；引用模式通过 prompts 定位模板实际交付模型。
- 验收：子代理定向测试 agent 17 passed、补充拒绝边界与引用交付 12 passed、harness 定向 7 passed＋真实沙箱 1 passed、workflow prompts 64 passed、替身端到端 70 passed、CLI 66 passed。主代理发现并修正仅引用不交付定位、未解析显式计划放行、非目录祖先被误判缺失、必需辅助空文、startupData 非 JSON，以及未建模持久 resolver 字段；独立 reviewer 已核对并关闭 G4。
- 边界：显式 caller plan 的通用 chat 路径继续可用；workflow 始终走 profile，不能借 caller plan 绕开授权来源。真实模型闭环仍待第 7 项。
- 主代理结构检查：`python -m pytest tests/harness/test_structure.py tests/core/test_structure.py -q`，33 passed。
- 提交：`c174be2`。

### 第 6 项：测试分类与选择机制

- 完成范围：注册 unit／integration／e2e 与 fake_model／real_model；同质模块声明默认标记，混合模块逐函数标明边界；收集时解析成唯一有效分类，并拒绝未分类、多边界、端到端无驱动或非端到端带驱动。维护说明见 [tests/README.md](tests/README.md)。
- 收集验收：528 项中 unit 158、integration 362、e2e＋fake_model 8、real_model 0；子代理仅执行 collect-only 与非法分类探针，未运行全量测试。
- 主代理验收：检查标记解析与选择逻辑，在第 3—5 项跨模块修改收敛后执行本轮唯一一次全量回归 `python -m pytest -q`，528 passed，110.48 秒，无 skip。该结果不代表真实模型实测。
- 剩余问题：第 7 项真实模型 `add → ask` 尚未执行。
- 提交：`620c60f`。

### 第 7 项：真实模型两轮闭环与中断恢复

- 正式证据：[两轮真实模型验收](docs/research/real-model-acceptance-20261030.md)。主代理使用 OpenCode 1.19.4／cannbot GLM-5.3-Flash，在真实 bubblewrap 沙箱通过公开 CLI 完成第一轮 add→ask、第二轮 add→ask；13 个原生会话，无模型替身。输入为明确标注的合成记录，验收的是执行链路，不是真实性能基准。
- 第一轮：五个更新状态完成，事实质疑 1 项；形成事实和派生，检索精确引用两者。知识库提交 `4bf13e0`。
- 第二轮：新增延迟记录，质疑同一 invocation 内处理 2 条事实并标记 1 个标签；重组后维护派生。外层 600000 ms 超时在再标签化阶段中断，保留 checkpoint。确认无残留进程后以相同请求恢复，未重复消费前序判断，完成后只产生知识库提交 `8bca734`。
- 最终检索：引用两条事实与两条派生，包含总时间 40／25 ms、p95 20／80 ms，区分固定记录、来源主张和后置解释，并说明不同 workload 的条件与缺口。成功后 state 清理，库内仅三份 JSONL tracked，工作区 clean；第一轮固定事实跨轮哈希不变。
- 独立审计：只读检查 5 份运行日志、三份 JSONL、两次 Git 提交及原生会话元数据，99 项核对通过，无新增业务代码或测试运行。主代理对照实际终端输出修正了证据中的 ask 命令，不用准备命令冒充执行命令。
- 提交：本节与正式验收证据随第 7 项提交；该提交为本轮最终 `test(acceptance)` 提交，准确哈希由最终交付回复及 Git 历史记录。

## 本轮结论

七项已按顺序完成、逐项提交。模型逐项对照、528 项回归与真实模型闭环分别有证据；本轮待办无未完成项。真实验收保留了外层超时及恢复事实，不以“最终成功”抹去中断过程；不将此次隔离实测扩大为尚未建模功能、其他 harness 或真实性能基准的承诺。

## 后续待办：彻底移除 Agent 总运行时长（模型与文档先行）

本节是新的独立一轮；上文第 1—7 项及“本轮结论”只记录历史完成情况，不因本轮回退为未完成。用户已授权实际移除总时限；先修订模型，再实现和定向验收后提交。

- [x] **模型与主文档**：在 `AGENTS.md`、`docs/DESIGN.md`、`docs/AGENT.md` 约定彻底移除 Agent 总运行时长／状态墙钟 deadline，不以改大数字或 `timeout=None` 兼容。删除 `AgentInvocation.timeout`、`HarnessRuntime.run` 的 timeout 控制参数与 `supports(timeout)` 能力、`OpenCodeConfig`／harness settings 的 `timeout`、`chat --timeout` 和 `--harness-option timeout`；Agent 端不再有 `timed_out`。版本探测、HTTP 请求、环境探测和进程回收等确定性有界操作仍可使用底层超时；`ProcessRunner` 的 `timeout` 可选且只用于这些 bounded operations，实际 `opencode run` 不传 timeout，按退出、显式取消或故障结束；版本探测固定 10 秒，失败映射 Runtime failed 的具体错误；`ProcessExecution` 进程本地 `timed_out` 保留，不改 checkpoint 停止恢复协议。旧 timeout 键与参数明确拒绝，不保留别名、不新增后台 job 框架、不默认自动重试，也不改 provider 自身网络超时。默认 config JSON 示例已删除 timeout。
- [x] **代码实现（主代理并行派两组）**：
  - Agent／Harness 组：移除 `AgentInvocation.timeout`、Runtime.run 的 timeout 参数、timeout 能力、OpenCodeConfig／harness settings 的 timeout 和 Agent 端 `timed_out`；`ProcessRunner` 仅在有界操作接收可选 timeout；版本探测 10 秒失败写 Runtime failed 具体错误；`opencode run` 不传 timeout；不改 provider 自身网络超时。
  - CLI／Config 组：删除 `chat --timeout` 与 `--harness-option timeout` 的注册和帮助；旧 `harnesses.opencode.timeout` 配置键及旧 CLI 参数按未知项具体报错，不静默忽略、不保留无意义别名。
- [x] **定向验收与提交**：按本次代码影响执行单元／集成测试，覆盖旧配置键和 CLI 参数拒绝、版本探测超时映射 failed、有界 `ProcessRunner` 超时、`opencode run` 无总超时、Agent 无 `timed_out` 及既有 checkpoint 停止恢复语义不变；主代理复核最终差异后提交，不重复已有有效测试或扩大为无必要全量回归。
- 历史证据：`docs/research/real-model-acceptance-20261030.md` 等 research／others 中的 420 秒单次调用上限和 600000 ms 外层中断记录保持原样，不按新契约改写历史事实。

### 本项执行与验收记录

- 实现：彻底删除 AgentInvocation／Runtime／OpenCodeConfig／默认配置／CLI 的总 timeout、deadline 和 Agent 端 timed_out；旧配置键明确报错要求移除。实际 OpenCode 会话不传超时参数；版本探测保留 10 秒上限并映射 failed。ProcessRunner 无 deadline 时仍处理退出、显式取消、观察回调和读取故障，故障回收进程组。
- 主代理验收发现：读取线程的 UTF-8／I/O 异常原先可能只终止线程，失去总 deadline 后会留下无限等待；现通过既有 queue 交还主循环立即失败，并在退出竞态后补查读取错误。非 None 的底层有界 timeout 在启动子进程前校验，避免非法参数启动后泄漏。
- 子代理定向验证：Runtime／entry／process 37 passed；配置／CLI／Agent 75 passed；CLI 65 passed；runner 状态 3 passed；读取故障补修后 process 11 passed。部分命令范围相交，不将这些数字相加声称独立覆盖数。
- 主代理验证：无 deadline 的真实进程取消、channel 致命故障、faulted 日志与 checkpoint 队列恢复、状态完成门禁及架构约束，定向 10 passed；独立 reviewer 核对模型与最终差异，无阻断项。未运行全量回归，未重复两轮真实模型实测；此前 528 passed 与历史闭环证据不冒充本次结果。
- 当前测试收集分类：534 项，其中 unit 160、integration 366、e2e＋fake_model 8；不将收集数称为执行通过数。
- 提交：包含此执行记录的 `refactor(runtime)` 提交，精确哈希见最终回复及 Git 历史。

## 独立审查阻断项修复：Provider 元数据与跨配置 model 校验

- [x] **Harness Provider 契约**：基类新增 `providerRequired`／`providerId`，OpenCode 声明可选／不固定，Native 声明必填／固定 `native`；`AgentConfig.products` 投影两项元数据。
- [x] **LibView 前端去产品名分支**：`AgentSettingsPage` 只消费 `products` DTO 的 Provider 元数据，字段标签、创建文案和固定 ID 提示均由 DTO 驱动。
- [x] **Agent 更新跨配置校验**：LibView 应用边界只读 OpenLibr `Config`；存在默认 model 时用候选 harness 的 `parseModel` 解析并校验 provider 与候选 Provider 一致，不一致 422 且不写 Agent 配置。校验以通用 `validateCandidate` 回调注入 `AgentConfig.createFrom`／`updateFrom`，AgentConfig 不依赖 OpenLibr。
- [x] **定向验收**：LibView 后端 `test_agent_settings.py`／`test_admin.py`／`test_api.py` 85 passed；Agent／pipeline 定向（`test_harness_base.py`／`test_store.py`／`test_utils_configuration.py`／`harness entry configuration`／`native settings`／`harness structure`／`test_pipeline.py`）299 passed；前端 `AgentSettingsPage.test.tsx` 10 passed 且 `tsc --noEmit` 通过。未运行全量／e2e／真实模型。
- [x] **独立审查**：通过；未发现阻断项。
