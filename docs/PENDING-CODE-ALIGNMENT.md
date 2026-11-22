# Agent 设计与代码的差距

本轮基线：`876da16`，当前工作树包含未提交实现。以下标有提交号的观察保留其当时的代码基线，不代表当前缺陷仍然存在。运行记录、工作区与显式导出的当前约定见 [AGENT](AGENT.md)，业务接入与隔离见 [WORKFLOW](WORKFLOW.md) 和 [DESIGN](DESIGN.md)。

## 当前状态

### 本轮交付状态与验证边界

当前工作树已落地静态管理 Builder、Agent 执行 cfg、模型历史缓存与实际 Harness 发现、一次性公开业务入口、受限 model／harness 修复及错误层次。最终主仓库全量测试 1043 项通过；LibView 后端上一轮全量测试 236 项通过、1 项既有警告，此后新增并从主仓库移入的最终恢复专项 3 项通过，未另跑后端全量。前端 TypeScript 检查及 25 项 settings 定向测试通过，真实 Chromium 使用模拟 HTTP API 验证界面；相关浏览器与前端记录见 [LibView 验证记录](../libview/VERIFICATION.md)。真实 sandbox 和本地替身验证执行设施与受控协作；未测试在线真实模型。受限修复测试中，原请求恢复到原任务并返回 `incomplete`，仍有工作未完成，不能作为端到端模型任务成功的证据。

`_RestoredState` 结构重构及 finalize／commit 完整性已定向验证，覆盖合法结构与伪造结构的拒绝。真实 Git 收尾专项已验证 marker 指向退回提交时拒绝，且 HEAD、index 字节和 Git 对象集不变；存在 marker 时仅经 `KnowledgeLibrary.verifyCommittedIteration` 只读核验，合法祖先和无变化情形已测，只有无 marker 时才允许创建提交。

两位独立 reviewer 均已同意交付：设计审查 `ses_dfbb7ec4cffe77XJilVAFVMcMG`，符合性审查 `ses_dfbb7ec81ffe5oqRpBxumLVcTE`。审查结论与上述测试分别记录，均以其实际范围为限。

### 恢复管理终审返工（`8b73573` 时的观察与验收目标）

该基线下 `ConfigurationEditor.update` 对所有设置 PUT 使用严格 `RunLog.maintenance(config)`，它拒绝任何保留 checkpoint；因此 Agent 配置或模型导致 add 失败后，即使运行已退出，LibView 也不能修复 OpenLibr model／harness。当时 `WorkflowInvocation` 已自持 RunLog，但 `_request_key` 与 `_seed` 可在同一实例再次调用时被复用。当前实现已改为受限修复和一次性入口，checkpoint 结构专项验证仍见上节。

目标是 [WORKFLOW 1.1](WORKFLOW.md#11-全局设施的使用边界) 和 [LibView API](../libview/API.md#put-apiadminsettings)：`RunLog.maintenance(config)` 始终严格拒绝 checkpoint；现有 `ConfigurationEditor.update` 自行持有与运行相同的 state 锁，按原始 patch 的非空 model／harness 顶层键白名单执行完整受控保存，并在锁内严格只读检查真实 checkpoint、状态与库归属；拒绝混入 paths、logging 或其他字段、活跃运行、损坏和状态不明。共用低层锁及不足的状态读取／校验可由 RunLog／workflow 私有实现提供，不公开可绕过保护的上下文，不执行恢复或改写 checkpoint。保存继续使用 `Config.save(expectedRevision=revision)` 自取配置锁、两次复核 revision，候选经静态校验；锁竞争失败不等待。`SettingsView` 新增 `editableFields`，前端按字段控制并保留被阻止草稿。修复后原请求使用新实例重新预检与恢复。`WorkflowInvocation` 增加一次性消费状态，首个入口调用无论结果均消费实例，所有再次调用明确失败。

验收须覆盖：活动锁下所有业务配置更新拒绝；有效非活动 checkpoint 下纯 model、纯 harness 和组合保存成功、混合 patch 连同无变化字段全部拒绝，revision 竞争不覆盖；GET 不写也不释放锁、观测不明禁用而 PUT 锁内复核；损坏 digest／封套／恢复结构、库身份不符均拒绝，合法 pending journal 不被误判，checkpoint 字节及库、路径、请求和材料不变；初始化、重置、配置创建和普通路径／日志修改仍拒绝；前端显示受限字段、可实际提交修复、冲突保留草稿；修复后新 invocation 用原请求恢复，变更材料或外部知识仍被拒绝。另验证同一实例成功、失败、错误操作或预检失败后再次调用均立即拒绝，新实例重新计算材料身份及加载 Agent 种子。仅剩 Git 收尾和 finish-only 维持原区别。这是验收依据，不逐项冒充本轮实测；最终 Git 专项与审查结果见上节。

`add`／`ask` 的预检、按状态创建 Agent 和业务收尾位于 `openlibr/workflows/invocation.py`。代码入口和对象关系见 [WORKFLOW 2.1](WORKFLOW.md#21-构造入口与所有权)。

### 业务入口终审决策（基线 `6ac81d7` 时的历史观察）

终审认可上游配置方向，同时发现当时业务入口的生命周期仍由调用方拼装：`WorkflowInvocation(config, request, run=None)` 可不带 RunLog 执行 add，controller 的持久化因此可为空；CLI 另算 requestKey、打开 RunLog、bind 并 finish。当时的 `prepare()` 还可能在没有 state 文件时提前检查 Agent，导致首次安装／配置／工具失败发生在业务状态建立之前。当前入口已按下述决策实现，历史观察保留供追溯。

决定复用 `WorkflowInvocation` 承担公开整轮：`WorkflowInvocation(config, request).runAdd()`／`.runAsk()` 内部依次做无库副作用的请求／材料／受保护路径预检和身份计算、打开运行锁及恢复作用域、校验库基线、建立或恢复 controller，再按剩余业务工作准备 Agent 并执行，最后按结果 finish 和释放作用域。新 add 必须在 Agent 检查或知识写入前发布初始业务 checkpoint；已知 Agent 安装、配置、必需工具和构造失败带当前 activity／action 返回 failed 并保留 checkpoint。只有纯 Git 收尾无需 Agent；finish-only 需要 Agent。只读 ask 保留既有业务状态与日志，不增加写知识 checkpoint 的承诺。公开入口不保留可选 run／手动 bind 的绕过；受控内部内存 controller／runner 不作为生产入口。锁、checkpoint 发布或基线自身失败按现有错误规则处理，不虚报可恢复现场。

代码交接验收：直接 Python 入口和 CLI 分别验证首次 add 的 Agent 安装、配置及必需工具失败均带初始阶段并保留可恢复 checkpoint；修复后同请求恢复，材料改变、不同请求及损坏 checkpoint 被拒绝；预检失败不创建或修改库；在纯 Git 收尾移除 Agent 配置仍可完成，finish-only 则实际检查并构造 Agent；ask 不写知识、不覆盖遗留 add checkpoint；记录／初始 checkpoint 发布失败不能继续写知识或报告成功。验证 CLI 不再持有 requestKey／RunLog／bind／finish，公开入口不能以空 run 绕过；保留受控内部测试边界。当前交付证据见上节。

`AgentConfig` 统一管理运行资源，sandbox 按 `(Path, bool)` 在原位置授权。`AgentResult` 记录运行事实；导出临时工作区由调用方显式发起。默认模型留空时的发现行为另议。

### 历史未通过：静态配置的读写依赖动态 cfg（`f165504`）

撤回配置职责已对齐的判断。按 [Agent API 设计哲学](AGENT.md#250-api-设计哲学)，Builder 表达静态资源配置，`build()` 产生一个 Agent 的动态资源配置 `cfg`，由 Harness 和 exec 共用。静态配置文件只记录构建输入中约定持久化的部分；读取、修改或保存这份文件，应当能在没有任何 Agent、也不构造 `cfg` 的情况下完成。文件 revision 用来判断能否覆盖某次发布，和某个 Agent 实际使用哪些资源是两个问题。

该基线的实现将这条依赖倒置，影响的是整条配置链：

- `openlibr/agent/utils/config.py`：`AgentConfig._decode` 从文件产生 `cfg`，`_encode` 又从 `cfg` 取值写回文件。创建、修改和发布静态设置都经过这个类型。删掉 `open()` 或把调用改成 `loadFrom()` 不改变归属。
- `openlibr/agent/utils/configbuilder.py`：Builder 缺少 provider 输入时，`_providerConfigFromStore()` 先加载一个 `AgentConfig`，只取其中的 provider 配置，随后 `_compose()` 再构建真正要用的 `cfg`。
- `openlibr/pipeline.py`、`openlibr/workflows/invocation.py`：新请求还没有 Agent，就先读出 `cfg` 再 `toBuilder()`。一次请求固定一份输入、按业务状态分别构建 Agent 的需求成立；这个需求本身不要求反向构造 Builder。
- `libview/backend/libview/admin/agent.py` 和 `scripts/install-openlibr.sh`：查看或更新设置、检查安装后的配置文件，也依赖运行时配置类型。设置页、安装脚本和使用它们的测试都是公开契约的消费者，不能只修改 workflow 调用点。

当时的设计文本也有冲突：AGENT 的对象生命周期既把 `cfg` 定义为每个 Agent 唯一的运行时配置，又将配置文件的发布归给它；WORKFLOW 的应用装配及当时的 UML 记录了这条调用链。图和代码相符只能证明描述了当时现状，不能证明这个分工成立。现行职责见 [AGENT 对象生命周期](AGENT.md#251-对象语义和生命周期)及 [应用装配](WORKFLOW.md#21-构造入口与所有权)。

修复的判据是依赖方向：静态配置在 Builder 一侧完成读写和版本冲突检查；创建 Agent 时从静态输入构建它的 `cfg`；修改共享配置不会追改已构建的 Agent，关闭一个 Agent 也不会发布配置。文件格式、严格校验和原子发布仍须成立。模型发现、发现结果缓存、上下文保存各有各的生命周期，不能因为也涉及文件，就随配置 JSON 一并搬到 Builder。本轮实现与验证范围见交付状态，历史未通过结论不作为当前状态。

### 配置问题为什么通过了此前的审查

**文档写错了职责。** Builder 描述静态资源配置，`cfg` 是为一个 Agent 构建的动态资源配置；这条分界适用于所有 `XxxConfig`。但 `AGENT.md` 的对象生命周期表又把静态配置持久化交给 `AgentConfig`，`DESIGN.md` 的应用装配说明甚至点名调用 `AgentConfig.open(impl=...)`。不能把这项具体规定当成设计哲学的佐证；它本身就和原则冲突。

**执行照着错误的细则做了。** 新请求还没有 Agent，却先得到 `cfg`，随即调用 `toBuilder()` 才拿到真正需要的构建输入。实现走到这一步时，就该报告文档冲突。已有 Agent 派生新 Builder 是合理用法，首次加载静态设置却需要同样的往返，是两件不同的事。

**审查把主代理自检当成了设计判断。** UML、实现和测试都沿用了同一个错误前提，它们互相匹配不是三份独立证据。按已有的[审查者提示词](../AGENTS.md#审查者提示词)，即使没有用户点名某个方法或目录，审查也应从下游的目的出发，判断整条调用链的职责和生命周期是否讲得通。此次独立判断本应是：用户只想读取构建输入，却必须先拿到构建结果；因此结构不通过。用户指出的例子解释了问题，不能据此把审查范围缩到这个例子。

### 独立设计审查记录与待决问题（代码 `f165504`）

第三轮独立盲审会话为 `ses_dfbf19222ffePHtf5qTGpBVa4O`，审查角色提示词单独提交于 `8b42b31`。本节按用户提供的审查要点记录并结合仓库调用链定位；当前未取得该会话原文，不能作为逐字引述或补充归因。前两轮的相关观点与已有记录合并在对应问题中。下节主代理探针是另行取得的实测证据，不能反过来充当盲审输入或盲审实测。

生产调用方的目的只是提交一次 `add`，让程序按业务状态完成工作。`WorkflowInvocation._settingsForRequest` 先以 `config.harnessImplementation(implementations)` 选出 `impl`，再以 `AgentConfig.open(impl=impl)` 读取 `settings`；`_seedFor` 调用 `settings.toBuilder()` 得到种子，补 sandbox、环境、模型及业务工具授权；每个状态从种子准备自己的 builder，`Agent(builder)` 再调用 `build()` 得到该 Agent 的 `cfg`。证据见 `openlibr/workflows/invocation.py`、`openlibr/agent/agent.py`。从存储设置构造 cfg 再还原 builder 的往返没有新增业务信息，新增的信息是之后的模型、授权与运行资源；静态 JSON／revision 的读写和每个 Agent 生效快照／资源的生命周期应分开。静态设置修改不能追改已启动的 Agent。

盲审提出过 `store.load → with_execution → Agent(execution)` 作为说明职责分离的可选写法，这是审查建议，不是已批准接口；用户明确的构造方向仍是 **Builder → cfg**。同一进程嵌入不同配置来源时也需要能分别指定来源，不能靠全局 `OPENLIBR_AGENT_DIR` 切换；当前上游读取该环境变量见 `openlibr/agent/utils/config.py`。来源身份、revision 与生效资源怎样表达须在设计中解决，不能仅改名或增加隐式全局状态。

每个业务状态新建 Agent，而 [AGENT](AGENT.md#250-api-设计哲学) 及构造契约要求每次构造实时发现模型、发现失败即构造失败。由此静态推断，模型目录暂时不可用会阻断后续状态，即使所选模型先前已通过发现；状态数也会放大对目录服务可用性的依赖。这是设计权衡，不是本轮在线故障实测。留空模型的发现策略此前已搁置；是否复用经过约束的发现结果或调整发现时机属于审查建议，尚未批准，也不能把当前明确的构造契约描述成已经改变。

业务要求 Agent 能调用 task／seek CLI 并只访问授权材料，授权语义由 OpenLibr 决定，产品适配负责表达所需工具和运行资源。`_seedFor` 对 Native 精确类型设置 `run_command`，`ClientResources.runtimePaths` 对 OpenCode 精确类型添加产品路径：源码表明继承实现不会命中相应分支，下节 Native 子类探针另有实测；OpenCode 子类受影响是代码推断。一般 adapter 的能力／资源声明如何与应用授权组合仍待设计；未知 adapter 或无法落实所需能力时应明确失败、说明缺失，不能静默扩大权限或宣称可执行。通用 `provider_config` 的 gateway、api_key、models 形状适合现有约束下的接入，不能据此认定它可表达所有产品的认证、凭据来源和传输方式；扩展前应确定适用边界及敏感信息归属。

值得保留的设计是：controller 持有业务进度，提交即时校验和消费，跨状态另行确认；失败时保留真实轮次；工作区由 Agent 管理而 context 由调用方持有。这些边界让使用者区分提交、会话结束和业务完成。checkpoint 恢复的是已提交的业务现场、任务与回执，不保证重放 Agent 本地中间产物或产品会话；因此恢复后仍需依据已保存的业务状态继续，而不能假定此前临时文件和上下文历史存在。

`stateComplete` 已成立但 `stateEndConfirmed` 未成立时，finish-only 以精简上下文完成会话结束确认，避免重新提交已消费工作；它仍需执行 Agent，因而依赖配置、产品和模型发现。已进入 finalizing、只剩知识 Git 提交或版本确认的恢复则是程序收尾，不应为此构造 Agent；二者不能混为一谈。见 [WORKFLOW 4](WORKFLOW.md#4-运行期间的任务协议与-cli-交互) 及下节 Git 收尾探针。

可观察的验收依据包括：公开 Builder 读取同次 provider／revision 与目录，候选不 build、不重读；全部发布入口在共享目录锁下递增已有 revision，包括显式覆盖；历史候选按来源 revision 与 harness 匹配，失效失败及旧发现迟到均不能冒充新快照，旧格式提示刷新；相同 revision 与 harness 的不同 OpenCode 原生来源或独立改写不能被宣称为已验证，手工输入在无缓存时可离线静态保存，实际 Agent 构造仍实时发现并在模型缺失时失败；刷新、静态查看、检查与错误均说明历史候选的局限且不泄露凭据；两文件并发修改时只承诺本文件，运行／刷新复核组合；两个来源在同进程互不串扰，已创建 Agent 不受后续编辑影响；逐状态记录模型发现次数与失败位置；兼容 adapter 获得经业务授权的工具与资源，未知或不支持的 adapter 明确拒绝；中断恢复保留已消费结果，分别验证 finish-only 和纯 Git 收尾。该清单不逐项代表在线实测结果。

### 已复核的交付问题（`f165504` 工作树）

以下结论针对该提交交付的系统，不等同于这些缺陷均由该提交引入。复核沿独立包、配置编辑、请求装配、Agent 运行及 checkpoint 收尾检查公开调用和结果；未使用在线模型。这不是对仓库其余代码的无缺陷保证。

| 影响 | 证据与可观察结果 | 应由哪条契约处理 |
| --- | --- | --- |
| LibView 可接受过期编辑，覆盖另一位编辑者的设置 | `libview/backend/libview/admin/agent.py` 的 `view()` 分别调用 `load()` 和 `revision()`。在两次读取间发布 revision 2，实际得到 revision 1 的 provider 内容和 revision 2 的版本号；按该表单保存被接受，产生 revision 3。前端保留并提交 GET 返回的 revision，不能识别错配。双读在 `35c72a8` 已存在。 | 编辑基线与 revision 必须取自同一份已读取的配置。写入时仍要检查版本冲突。 |
| 知识库只剩 Git 收尾时，恢复依赖无关的 Agent 安装和配置 | `openlibr/cli/main.py` 的 `_add()` 在 `RunLog.open()` 之前执行 `prepare()`；`WorkflowInvocation` 在看见 `finalize` checkpoint 之前就要求有效的 Agent 配置。以替身完成业务、模拟提交失败后，临时移走 Agent 配置，重试报 `FileNotFoundError`；还原配置后重试成功，Agent 构造次数为 0。现场未丢，但恢复被错误阻断。 | 先校验请求身份、材料和 checkpoint，再依实际剩余活动决定是否需要 Agent。纯 Git 收尾仍须检查知识基线和提交身份。 |
| 正常的构造失败可能没有业务执行结果 | `openlibr/agent/agent.py` 在所选模型未被发现时抛 `ValueError`，`openlibr/workflows/runner.py` 的 `_createAgent()` 只将 `RuntimeError` 与 `EnvironmentUnavailable` 转成失败结果。用真正的 `Agent(builder)` 和离线 harness 选择一个未列出的模型，`prepare_input` 时异常直接从 `WorkflowRunner.run()` 逸出。已有构造失败测试主要由工厂主动抛出另一种异常。 | 已知构造失败应保留当前活动、阶段和失败原因；不能由异常类型偶然决定调用方拿到结果还是异常。 |
| 兼容 harness 继承了实现，却得不到业务执行必需的资源 | `openlibr/workflows/invocation.py` 用 `impl is NativeHarness` 设置 `run_command`，`openlibr/workflows/client.py` 用 `impl is OpenCodeHarness` 选择产品路径。在真实 sandbox 设施下，经 `createWorkflowAgent` 构造仅替换模型发现的 Native 子类，构造成功，`allowedTools` 却为空，没有执行 task CLI 所需的命令工具。 | OpenLibr 拥有业务授权，adapter 解释产品选项。支持替换应体现在业务请求的能力、资源和明确失败上，不应取决于具体类对象是否相同。 |
| 资源释放结果和对象状态不一致 | `openlibr/agent/agent.py` 的 `close()` 先置 `_closed`，后释放资源。让第一次删除自有工作区暂时失败，再次 `close()` 正常返回，目录仍在且 `owns_workspace` 为真。这一关闭顺序见 `f165504`。另有 `openlibr/agent/harness/base.py` 的上下文借用问题：用离线适配器执行一次失败的 run，调用方释放 context 后弱引用仍然存活，下一次改用新 context 后才消失。对上一次 context 的强引用早于本次提交。 | 停止接受新工作和完成资源回收是不同的事实；调用一次结束也应结束对调用方 context 的借用，包括失败路径。 |

目录方面，`openlibr/assembly/harness.py` 只再导出 `HarnessProducts`，仓内 Python 无调用，构建的 wheel 仍携带该文件；它现在是旧导入路径，不是一个装配层。独立从 wheel 导入 `Agent` 未反向加载业务配置、workflow、storage 或 CLI；但上游 `AgentConfig` 仍直接解释下游命名的 `OPENLIBR_AGENT_DIR`。包导入独立，不等于运行配置也与下游无关。

验收顺序：先防止设置被过期编辑覆盖，允许已完成业务的 checkpoint 完成收尾；配置读写随 Builder／cfg 职责纠正。再分别验证构造失败、产品替换、调用结束和关闭失败时各自的公开契约。旧导入路径是否迁移是独立的兼容性决定；删除目录不能修复上述行为。

## 原始核对（`05b335f`）

下表保留当时的代码证据与验收目标，不是当前实现状态。

| 归属 | 当前代码证据 | 对齐后的可观察行为 |
| --- | --- | --- |
| Builder、AgentConfig 与 Agent | `openlibr/agent/utils/configbuilder.py` 分别产生 config 与 `AgentRuntime`；`agent.py` 调用 `impl(cfg, runtime)`，`cfg` 属性深拷贝配置，`Agent.toBuilder()` 手工补回运行字段。 | Builder 可以自由复制，`build()` 全面校验静态字段。一个 Agent 持有一份实际 `cfg`；Harness、exec 经同一配置取得环境。`toBuilder()` 还原独立的静态构建输入，保留显式实现、模型、选项与环境期望，不复制实际资源。 |
| 工作区与关闭 | `openlibr/agent/exec/environment.py` 以单次 run 建立临时根；当前 `Agent` 没有目标 `copyWorkspace()`、`close()`，也没有旧清单所说的 `workspaceScope`。`workflows/runner.py` 在状态切换时丢弃 Agent 引用。 | 未指定 workspace 时，A 的两次 run 使用同一目录，可在关闭前导出。由 A 的 Builder 种子构建 B，B 使用自己的临时目录；显式 workspace 则沿用原路径。正常或异常收尾只释放该 Agent 自有资源，不删除调用方目录、context 或已消费的业务判断。 |
| 文件可见范围 | `agent/exec/environment.py` 合并 policy、bindings 与 `EnvironmentRequirements`；`agent/harness/base.py` 和两个产品仍有 `requirements()`。 | sandbox 中 workspace 自带读写权限；`cfg.env.paths` 按原位置为额外文件或目录授予只读或读写权限。host 使用宿主访问权限。 |
| 产品选项与静态校验 | `agent/utils/config.py` 的 `HarnessConfig` 只有 `impl`；`Harness.validate()` 没有 `_validateOptions` 步骤；`harness/native/runtime.py` 固定 60 秒和空工具集。 | Builder 修改 options 不影响已构建配置；`build()` 按所选实现拒绝未知键。Native 使用配置的 `requestTimeout` 和 `allowedTools`；缺省时保持原默认值。模型发现仍在 Agent 构造时进行。 |
| adapter 目录身份与 JSON | `agent/utils/config.py` 的 `saveTo`、`refreshModels` 等可分别接收 root；公共 `fromDocument`／`toDocument` 委托 `configcodec.py`。此版本没有旧清单所说的 `_fromDocument` 或 `_adapter_home` 构造后赋值。 | open／load 固定只读目录身份；配置、模型缓存、已保存 contexts 始终定位到同一 adapter。JSON 读写收回 load／saveTo 内部，保留严格解析、revision 冲突与原子发布。 |
| Context 独立性 | `agent/agent.py` 的 `newContext(base)` 默认取 runtime workspace；`agent/utils/context.py` 持久化 `base`。 | context 不设 base；调用方可跨 Agent 使用同一实例。关闭 Agent 不删除 context。迁移时明确旧保存项的读取或拒绝行为，不默默改变资源指向。 |
| 路径入口与下游装配 | `openlibr/config.py` 有 `resolvePath` 和按配置目录解析；exec、产品与 `assembly/client.py` 仍有路径改写。pipeline、assembly、workflow、prompts 仍使用 `workDirectory`。 | 公共入口接受 `str` 或 `Path`，不隐式展开或拼接。保留 workflow 的越界、重叠、symlink 检查。OpenLibr `paths.workspace` 是应用输入，workflow 使用自己的 workspace；删除旧 `workDirectory` 入口。 |
| LibView 字段归属 | `libview/frontend/src/lib/admin.ts` 同时含 `paths.workspace`、`paths.workDirectory` 和旧 `exec.*` 标签。 | Agent 管理页不展示运行期环境字段；OpenLibr 设置仍可展示合法的业务 `paths.workspace`。按页面和配置所有者验收，不按字符串全局删除。 |

## 后续验证

单元测试覆盖 Builder 派生、固定身份、选项校验和 context 保存；集成测试覆盖临时工作区跨 run、单文件隔离、可写目录和状态退出后的清理。保留旧路径测试中的越界与冲突断言，迁移 pipeline、workflow、CLI、LibView 和 live 用例的资源设置。真实 sandbox 与真实模型分别报告，不以 host 或替身结果代替。

历史说明：旧清单记录过文档提交 `e1957ad` 及已撤回的 codec 修改 `001d024`。这些历史记录不能当作当前实现证据。
