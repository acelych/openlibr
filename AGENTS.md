# OpenLibr 项目设计基线

开展设计或修改文档前，先阅读 [主设计](docs/DESIGN.md)。数据与文件约定见 [DATA](docs/DATA.md)，纯上游执行 package 的 agent／harness／exec 建模见 [AGENT](docs/AGENT.md)，OpenLibr 业务控制面和下游 Agent 接入见 [WORKFLOW](docs/WORKFLOW.md)。DESIGN 统一业务原则与活动／状态基线，DATA、AGENT、WORKFLOW 分别负责知识模型、通用执行和业务编排；CLI 是 workflow 的交互载体，不另立 CLI 设计文档。

## 必须保持的原则

- 派生经验是事后解释，由事实与关系事后归纳形成。回答应回溯事实与关系的形成过程，不能用旧派生模型反过来裁定本轮事实划分。
- 贴标签、质疑、扩展问题范围和标签重组阶段，管理员只能读取事实经验；派生经验的正文、标题、cue、摘要和转述均不进入这些阶段的模型材料。
- 控制流以 DESIGN.md 的活动图、状态图和转换条件为准。事实贴标签后进入质疑与范围扩展循环；相关事实去重入队、出队质疑，范围检查完成后才重组 tag；之后加载派生 exp，先改内容再贴标签；事实 exp 先贴新标签再改可编辑内容。
- 一个 Agent 承担一个业务状态：初始化经验、经验质疑、先验知识重组、经验再标签化、事实描述维护。状态内可以包含多个阶段；质疑 Agent 通过 CLI 提交当前判断并取得下一经验，不按每条事实重启。先验知识重组内部仍须先应用标签重组，再开放派生读取。
- 问题范围发现阶段不重组、不改写经验；标记只增加，事实经验去重检查。标记已有标签时只沿 Primary 关联扩展待查事实，Related 关联保留用于组织和查询但不在范围扩展时入队。不能恢复为边检查边重组、候选往返或事后重复检查整个影响范围的旧流程。
- 派生维护、事实维护中的修改不自动倒回本轮问题发现。Experience 共有 id、title、cue、conclusion 和标签关联，不单列扩展思考。事实子类持有固定事实与内嵌依据，派生子类持有自由撰写的 desc；分别存入 fact.jsonl、deriv.jsonl，标签资源存入 tag.jsonl，不建立经验依据文件树。
- Tag 是冻结的 `Tag(id, name)` 资源：id 稳定，默认由 graph 的共享分配器按 name 的 SHA-256 前八位生成 `tag-XXXXXXXX`；name 唯一、可为中文、不得含空白字符且最长 32 个字符。事实和派生共用 `exp-XXXXXXXX` 前缀，原文分别是各自 title；与当前／预留／pending 候选 id 或当前 name／title 冲突时，用原文加纳秒时间戳重新哈希。graph 用统一的 id 资源索引、独立名称查找和 id 邻接；持久化关联只写标签 id，CLI 关联输入仍用名称并在 graph 边界解析。Tag 名称格式及名称／标题与资源 id 的交叉唯一性由 graph 统一校验器负责，创建、加载及改名／改标题共用；改名或改标题保留 id 与关联，不新增 CLI action；当前、删除和历史资源 id 全局不可复用。
- 经验 id 的分配由 graph 和工厂收拢：`ExperienceBuilder.createFactual/createDerived` 的 id 可选，None 时按已校验 title 请求 graph 生成，显式 id 原样保留且无哈希格式限制；`createTag(name, id=None)` 走同一 graph 分配器。controller 不调用 `nextResourceId`、不维护前缀或身份预留集合，只把可选 id 与内容交给现有工厂并使用返回的 `experience.id`；加载从不生成 id。
- workflow 控制面持有业务状态与进度；Agent 只通过 CLI 的 task／seek 获取信息和提交结果，不自行推进状态或保存队列。控制面在请求路径内校验、消费并返回下一任务。
- 上游 package 的依赖为 agent → harness → exec，三者集中在 `openlibr.agent` 子 package（`openlibr.agent` → `openlibr.agent.harness` → `openlibr.agent.exec`）；不要求独立安装或另做发行。上游不得依赖 OpenLibr 的 Config、领域类型、业务 prompts、CLI、环境命名、默认资源目录或源码位置，也不得经初始化、动态导入或隐式挂载反向加载下游。下游负责业务配置转换、任务授权与客户端资源声明；通用生命周期、上下文及执行设施继续复用。源码位于 `openlibr/agent/`；`native` 最小 harness 已注册，独立 Builder 默认选择 `NativeHarness`。Agent 的 provider_config 与 revision 由 Agent 自有目录 `~/.agents/adapter/config.json` 持有；所选 harness 由 OpenLibr 业务配置的 `harness` 单值决定，加载时经 `HarnessProducts` 映射为 `impl` 传入 `AgentConfig`。workspace、paths、env_vals 与 mode 由 AgentConfig 持有的 EnvConfig 提供，但不写入 `config.json`。OpenLibr Config 只保存 `harness`、`model`、`paths` 与 `logging`。
- `adapter_home` 是 `AgentConfig` 的只读身份，默认 `~/.agents/adapter`，在 open／load 初始化时固定；没有构造参数、builder 入口或 setter，`saveTo`、`refreshModels`、`toBuilder` 与 contexts 都不能改写它。`config.json` 不含 `schemaVersion`，只保存 `provider_config` 和 `revision`；harness 由 OpenLibr 业务配置的 `harness` 选中并在加载时作为显式 `impl` 注入，`AgentConfig` 只在内存持有 `harness: HarnessConfig`。`models.json` 是模型发现缓存（`ModelSpec` 列表、发现时间、失效标记和来源 harness，不含凭据），`contexts/` 保存上下文。`AgentConfig` 暴露 `adapter_home`、`harness: HarnessConfig`、`provider_config: ProviderConfig`、`revision` 与构造期模型；`ProviderConfig` 是按 provider 名索引的冻结映射，条目只含 `gateway`、`api_key` 与 `models`。`ModelConfig` 持有缓存状态并负责 `models.json` 的读写、失效与新鲜度。`AgentConfig` 是唯一 Agent 配置管家：`EnvConfig`、`ProviderConfig` 与 `HarnessConfig` 都是它的组合值，`AgentConfigBuilder` 只构造并冻结这些值；它自己管理配置值不变量、目录布局、config.json 的 load/save、revision 冲突、impl 映射、模型缓存入口与 contexts 目录位置；JSON 读写只作为 load／saveTo 内部实现。创建／更新候选校验与保存、模型缓存查询／刷新、`contexts`／`products` 视图数据都由 `AgentConfig` 公开方法承担；模型发现由 `Harness.listModels()` 负责，`AgentConfig.refreshModels` 写回缓存，应用装配层直接调用该入口。LibView `AgentSettingsService` 只做 HTTP 参数、错误映射与 DTO 投影并直接调用 `AgentConfig` 用例，pipeline 公开入口以 OpenLibr `harness` 在显式 `implementations` 映射中选出的 `impl` 读取 `AgentConfig`。`saveTo` 不带 `expectedRevision` 时保留已发布 revision，带 `expectedRevision` 时按目标文件校验并递增；OpenLibr 业务配置位于 `~/.config/openlibr/config.json`，保存 `harness`、library、logging、业务路径和默认 model 选择；`harness` 经 `HarnessProducts` 校验。两套目录独立，pipeline 不从 OpenLibr `configDirectory` 覆盖 adapter_home。Agent 配置缺失时，需要有效配置的操作失败关闭并给出明确错误；`models.json` 只服务 LibView 模型展示／选择与 Agent checks，pipeline 与 Agent 构造不读取，模型在构造时实时发现，缓存损坏由 refresh 修复。workspace、paths、env_vals 与 mode 由 AgentConfig 持有的 EnvConfig 提供：standalone Agent 使用调用方设置，OpenLibr workflow 始终使用自己的 workspace；LibView Agent 视图不显示运行期 workspace、paths、env_vals 或 mode。
- 对外入口为 `from openlibr.agent import Agent`；`Agent` 是真实工作对象，不增加包装执行器或大写工厂。`Agent(AgentConfigBuilder)` 在构造时只调用给定 builder 的 `build()`，得到静态字段已冻结的 `AgentConfig`，并以 `cfg.harness.impl(cfg)` 直接实例化唯一的 harness；`build()` 先调用 builder 的 `validate()`，由 `Harness.validate(cfg)` 完成统一静态校验，Harness 构造自动复用同一入口，并调用 harness 的模型发现；若配置了模型，其值必须与发现结果成员相等，否则构造失败。Agent 构造不调用 `Harness.prepare`。构造成功即 Harness 已打开且模型发现已完成；无网络或网关不可用时构造失败。模型在构造后固定；换模型须用另一个已有配置项构造新 Agent。普通 run 接受 `AgentContext` 与直接消息；同一 Agent 和同一上下文都拒绝重叠运行，运行资源按次创建与回收。直接消息即本次任务输入，常驻内容、资源与轮次规则由上下文提供并参与装配；会话续接由 `AgentContext.productSessionID` 显式定位。
- OpenLibr 业务任务只通过 workflow 的 `OPENLIBR_SUBMISSION_URL`、`OPENLIBR_SUBMISSION_TOKEN`、`OPENLIBR_INVOCATION_ID` 和 task CLI 提交；上游 Agent 不提供通用提交协议。未指定 workspace 时由执行设施创建 Agent 专属临时工作区，跨 run 保留至 close，产物通过 `Agent.copyWorkspace(destination)` 导出；Python 解释器、库和包资源由下游显式声明，exec 不按源码位置推断或自动投影。
- `native` 是已注册的第二 harness：`NativeHarness` 继承 `Harness`，与 `opencode` 共用内部生命周期、上下文持有和 exec 边界；独立 Builder 默认选择 Native，OpenLibr 从业务配置的 `harness` 读取已选产品，并经 `HarnessProducts` 由应用边界显式映射为具体类。它只实现非流式 OpenAI-compatible chat completions；HTTP worker 与 `run_command` 在 exec 子进程内执行，sandbox 落实隔离，host 仅用于显式可信开发且不提供隔离；`requestTimeout`／`allowedTools` 从 `HarnessConfig.options` 读取，未配置时默认 60 秒单次 HTTP 与空工具授权，`requestTimeout` 只约束单次 HTTP。provider 是静态固定字段；模型是构造期固定值：`AgentConfig.model()` 只读返回 `ModelSpec(provider, name, reasoning)`。Agent 构造时调用 harness 的模型发现来验证配置值；provider/name 必须出现在发现结果中；reasoning 是执行参数，不参与发现成员校验，未配置模型允许（OpenCode 使用原生默认；Native 运行前仍失败）。Native 的配置值直接作为 model id（provider 为 native），不按任意 name 回退。可用模型由 harness 实例在构造时发现，不支持时明确报错并导致构造失败。Native 从 `provider_config` 读取 `gateway` 与 `api_key` 并自行组织请求头，reasoning 映射为 `reasoning_effort`；解释器使用当前 Python，资源清单由当前进程 sysconfig 推导。适配在 Native 实现内完成。模型私有 JSON 与工具私有 JSON 留在实现内，公共根不导出具体 provider。
- Native 的模型历史由 `AgentContext` 持有，harness 不写宿主文件，也不增加持久化、LRU 或 budget 机制；Native 不声明 `sessionResume`，显式续接请求会被拒绝。API key 只从 `provider_config` 的 `api_key` 读取，不读取 OpenCode 配置或宿主外部 auth。
- 提示词与自动组合：`openlibr/prompts/` 是 OpenLibr 业务提示词英文正文和组合入口的唯一归属；上游通用系统／工具提示词由上游 package 自有资源提供，不读取下游目录。业务正文以 `prompts/tasks/<action>.md`、`prompts/methods/<file>.md`、`prompts/boundaries/<action>.md`、`prompts/auxiliary/<file>.md`、`startup.md`／`finish.md` 等资源文件提供，不得在 prompts Python 或 controller、runner、CLI 中硬编码正文，也不新增任务类或权限类。业务 system、方法、boundary、startup、finish、任务说明和辅助文本均由该目录提供，controller／runner 只传状态、阶段、权限和任务数据。任务说明、当前 action 的 method 与 boundary 通过 CLI `task --get` 的 WorkflowTask.instruction 呈现；AgentContext 的 always-on 条目只放 system 与状态内稳定的辅助／工具文本，不重复 method／boundary。当前权限值随 WorkflowTask.details 或 backend 结构化任务数据返回，辅助文本不冻结旧权限；details 是现有字符串元组，CLI 以“范围”键列出，权限行与 scope 行共用同一元组，不另造详情协议。JSON 示例和提交校验仍由 controller／CLI 持有。调用方原文、证据和标签名保留原语言（可含中文）。controller 是 activity／action 与派生可见性的唯一授权来源，提示词模块不得反向依赖 controller／storage／harness，也不授予权限。
- 阶段推进：同一 Agent 换阶段由提交响应返回新 WorkflowTask，其 instruction 携带该 action 已授权的完整 method 与 boundary；`nextTask` 与随后的 `task --get` 显示同一快照，旧回执作为不可变 checkpoint 保留原文。缺失必需来源、无效阶段或权限不一致时在消费和启动前失败关闭，不裁剪或回退。
- 上下文：`AgentContext` 统一提供常驻内容、资源与轮次规则；`setAlwaysOn`／`setAlwaysOnText` 维护常驻条目，`injectEachTurn`／`injectEachTurnText` 注入每轮条目，`turns`／`onEachTurn` 管理轮次选择与每轮规则，`Entry` 与资源由上下文统一管理。普通 run 接受直接消息；文件来源接受 `str`、`Path` 或它们的序列，字面文本使用 `*Text` 入口。文件来源接受普通文件，文本资源须为 UTF-8；symlink、非普通文件、祖先中的 symlink 以及 digest／size 不符直接拒绝。常驻内容、资源、轮次与消息均通过 `AgentContext` 表达，不设平行协议。
- 上下文归属：`AgentContext` 是调用方持有的独立内存对象，与 Agent 是依赖关系，不是组合或从属。`AgentContext` 不设 base，资源入口直接接收 `str | Path` 并转为 Path；只有 `saveContext` 才写入 adapter 的 `contexts/`。`Agent.close` 不删除、不失效 `AgentContext`，也不删除 contexts 文件。
- Agent 生命周期：`AgentResult` 记录本次运行发生的事。调用方通过 `Agent.copyWorkspace(destination)` 显式导出临时工作区。`Agent.close` 幂等，运行中拒绝；关闭时释放自有临时工作区及执行句柄，保留调用方工作区、上下文、配置、知识库、日志和模型缓存。正常路径显式 close，GC／finally 兜底。
- 路径入口：所有公共路径入口接受 `str | Path`，用 `isinstance(value, (str, Path))` 校验并转为 Path 后使用。软件不做 `expanduser`、`resolve`、`abspath`、base 拼接，也不判断相对／绝对；路径形态由调用方负责。
- 配置归属：每个 Agent 的运行时配置和资源统一由其 `AgentConfig` 管理。各类配置按职责组成 `AgentConfig`；Harness 和 exec 通过同一份 `cfg` 取得配置与资源。`EnvConfig` 不写入 `config.json`。
- 执行隔离：运行可见范围只由 `EnvConfig.workspace` 与 `EnvConfig.paths` 决定；sandbox 校验白名单，host 不执行白名单校验并由 harness 负责；工作目录只来自 `EnvConfig.workspace`。`library`、`config`、`state`、`logs` 不加入 `paths`，因此不可见。LibView 的库路径静态保护直接使用 `AgentConfig.adapterDirectory`，不要求加载 Agent 配置；只用于静态检查，不构成运行隔离。
- 知识文件解析：KnowledgeLibrary 拥有三份 JSONL 快照的严格解析、图构建和资源 id 提取；`parseContents(contents)` 返回 KnowledgeGraph，`resourceIds`、`reload`、历史读取共用同一严格解析。controller 的 scope 校验、恢复、预留和基线核对只调用这些公开接口及图的公开方法，不自行解析 JSONL，也不保留会跳过非法记录的平行实现。
- 所有命令行打印由一个统一终端出口负责。handler 只返回现有的 WorkflowTask／SubmissionResult／WorkflowResult／AgentResult／Config 等实例，不自行 print、safe_dump 或拼排版；`@` 把实例传给下游，没有下游时才由终端出口统一 safe_dump 到 stdout。单命令也按长度 1 的执行链处理。中途错误统一写 stderr 并以非零退出，标明命令段索引、命令和具体问题，stdout 不得留下部分成功输出。
- 结果格式由提交 CLI 即时检查并向当前 Agent 报错。状态内的提交可以即时消费并返回后续工作；会话结束只核对执行结果和状态工作完成记录，不追加 LLM 自检。会话后续失败不抹掉已消费的判断，不把未完成项计为已查。
- 资源不足直接报错停止并记录 failed 或错误，不设预算门禁、不阻塞等待补充，也不静默裁剪输入。workflow 一旦建立 checkpoint，失败、未完成和取消都保留现场；成功只有在 Git 版本确认后才清理运行检查点。
- Agent 调用不设总运行时长或状态墙钟 deadline，也不保留 `timeout` 兼容参数、能力或 Agent 端 `timed_out` 状态。单次版本探测、HTTP 请求、环境探测和进程回收等确定性有界操作仍可使用底层操作超时；`ProcessRunner` 的可选 `timeout=None` 只服务这些 bounded operations，实际 harness 会话按退出、显式取消或故障结束。版本探测超时映射 Harness failed 的具体错误，不跨成 Agent 的 timed_out；ProcessExecution 的进程本地 timed_out 保留给有界命令，不改变 checkpoint 停止恢复协议。旧 `timeout` 配置键和 CLI 参数明确拒绝，不静默忽略，不新增后台 job 框架，也不默认自动重试。
- 请求身份包含材料清单的相对 path、size 和 sha256；同路径内容变化的重试也会被拒绝。素材目录、祖先或文件中的 symlink 及非普通文件直接报错，不静默跳过。
- 知识库默认位于用户 Config 目录下的 `library`（默认 `~/.config/openlibr/library`）。Git 仓库只管理 `tag.jsonl`、`fact.jsonl` 和 `deriv.jsonl`，不纳入配置、日志、认证或会话数据，也不自动提交源码仓库；整轮完整更新成功且 JSONL 有变化时提交一次，无变化不空提交。
- `state.json` 同时是运行观测快照和完整 workflow checkpoint：同一请求的重试恢复 activity、action、当前任务、队列、已查与标记理由、阶段权限和回执；checkpoint 的 knowledge 是最近确认持久化的三份原始 JSONL，controller.reservedResourceIds 保存完整非 live 预留集合（历史已记录及本轮未提交删除），运行中外部改写不能成为新基线。顶层 checkpointDigest 检测断损或外部编辑；不同请求、材料内容变化或外部修改的 checkpoint 不覆盖、不自动抹掉。安装失败或安装后的 checkpoint 发布失败后本进程 faulted，只有重试恢复才继续；安装前 journal 失败回滚当前提交。
- 所有纯 checkpoint 写点（confirmStateEnd、advanceState、prepareFinalize、recordCommit 及其他元数据变更）只写 checkpoint，不安装知识；持久化失败恢复到写前内存状态并报错，不保留半成功结果。只有知识安装失败或安装后的 checkpoint 发布失败才进入 faulted。checkpoint 写入以同目录临时文件原子替换 state.json，只有替换成功后才算发布成功，不得先报成功再以发布失败假报；该原子性只承诺单个 state.json，不扩大到三 JSONL 跨文件事务或恰好一次。

## API 设计哲学

调用方持有任务目标和上下文，Agent 负责执行，Harness 适配具体产品，exec 落实运行环境与权限。接口应使使用者能够判断一次调用实际完成了什么、哪些状态可以延续，以及所选产品支持哪些能力。设计依据见 [AGENT 2.5.0](docs/AGENT.md#250-api-设计哲学)。

`Agent` 组合持有 `AgentConfig`；各类配置对象按职责组成 `AgentConfig`。以工作区为例，Builder 的 workspace 是期望，`cfg.env.workspace` 是该 Agent 的实际资源。`toBuilder()` 还原构建输入：显式路径原样保留，自动工作区仍为未指定；不复制实际目录或句柄。同一 Agent 跨 run 使用同一工作区，关闭时仅释放自有临时目录。sandbox 中 workspace 天然可读写；`paths` 的 `(Path, bool)` 只授予额外文件或目录的访问权。

## Agent 接口约定

### 构建与派生

- 根 `AgentConfigBuilder` 只展开 `env`、`harness`、`model()` 与 `validate()`／`build()`，字段只属于所属对象；`workspace` 是 `env.workspace`，环境变量是 `env.env_vals`，`env.paths` 是 sandbox 额外可见路径白名单（普通文件或目录，每项为 `(Path, bool)`），`harness(impl)` 选择执行实现类。
- builder 链式末梢方法名与最终值对象字段同名；单字词字段用原词，多词字段用 snake_case，偏正／动宾及双字词动作用小驼峰方法。
- `AgentConfigBuilder(source)` 接受 Builder 或 AgentConfig 并复制静态构建输入；显式 impl 原样复制，未绑定纯值仍无绑定；派生 builder 可覆盖任意对象／字段，高级对象的显式值覆盖低级默认与来源。
- HarnessConfig 只保存 `impl` 与自由 JSON `options`；`impl` 是未解释的类值。AgentConfig 保存静态字段快照并管理 adapter_home、config.json、revision 与模型缓存持久化；HarnessConfig 公共层只校验 `options` 的 JSON 形状、冻结并深拷贝，具体键由所选 harness 在 build 阶段校验，未知键报错。两者都不导入或认知 Harness 执行类，不查注册表也不调用产品方法。Builder 位于 `openlibr/agent/utils/configbuilder.py` 构造层，配置值与 AgentConfig 持久化边界位于 `openlibr/agent/utils/config.py`；provider 配置只从 JSON 文档构造，不提供 provider builder 或 `add()`。
- 切换 harness、workspace 或 provider 时，派生独立 Builder 并重新构建。`build()` 校验并冻结静态字段；`Agent(builder)` 构造成功表示 Harness 已打开且模型发现已完成。`harness(impl)` 选择显式类型，无参 `harness()` 选择 Native，两者均返回根 Builder；`harness.impl()` 读取类型，`harness.default()` 调用 `impl.default(rootBuilder)` 并返回根 Builder。`toBuilder()` 委托 `AgentConfigBuilder(source)` 还原构建输入；复制已选实现不会触发默认 Native 的惰性加载，复制未绑定的配置值也不会为其选择实现。
- 静态字段是自由输入，builder／`AgentConfig` 在 build／构造时统一校验、核实并失败关闭；未通过核实的静态值不进入运行。builder 只管理 build 前的 setup，`AgentConfig` 保存静态字段快照；构造成功后 Harness 已打开且模型发现已完成，公共调用方无需再手动发现或初始化。
### 模型与会话

- 模型在 Agent 构造时从已有配置项选定并固定；切换模型使用另一个已有配置项构造新 Agent。`AgentContext` 由调用方持有，每次 run 装载传入实例；`loadContext` 只从 adapter 仓库读取已保存实例。
- 模型：模型是构造期固定值，由 `AgentConfig.model()` 只读返回 `ModelSpec(provider, name, reasoning)`；`Agent.model()` 返回同一值。builder 根级 `model(value)` 接受 `ModelSpec | None`，只做类型／形状校验，并随 `AgentConfigBuilder(source)` 和 `toBuilder()` 复制。Agent 构造时由 Harness 发现模型并验证 provider/name 属于发现结果，否则失败。模型不写入持久化 document；切换模型是用另一个已有配置项构造新 Agent。
- 上下文：`newContext` 新建，`loadContext(id)` 从 adapter 仓库读取已保存实例，`listContexts` 列出可读取的保存项；每次 run 直接传入调用方实例，Harness 在本次运行期间使用该实例；run 结束清空本次运行时输入，取消只经 `AgentContext.cancellation`。
- `saveContext` 与 `tokenUsage` 在 Agent 运行中拒绝（均使用 Agent 空闲锁）；`saveContext` 由调用方显式写入 adapter。同一 adapter 被多个 Agent 共享时，并发保存仍可能竞争同一文件。revision 冲突检查与同目录原子替换能拒绝已发现的旧 revision，但不能消除跨 Agent 同时读改写的时间窗；调用方须自行串行化共享 adapter 的保存，不能视为已完全解决。
- 三类输入分离：静态字段在 build／构造时校验；模型在构造时固定；单次 run 输入由 `AgentContext` 的运行时字段（environment／cancellation／observer／requiredCapabilities）承载，只作用于本次调用，不改变静态配置，也不写入 `saveContext` 文档。`Agent.run(context, message)` 只接收 context 与 message；失败、取消或 unsupported 都不删除、不回滚本次追加的轮次，`AgentResult.turns` 表示本次运行新增且运行结束后仍保留的轮数。运行结束后清空这些运行时输入。
### 产品接入与配置持久化

- 校验分层：`AgentConfigBuilder.validate()` 组合配置并调用 `Harness.validate(cfg)`，`build()` 先调用 `self.validate()`，再返回构建的 AgentConfig；`Harness.validate` 集中负责安装、provider 契约与产品固定字段校验。Agent 构造只执行 `builder.build()`，再以 `cfg.harness.impl(cfg)` 实例化；Harness 构造自动复用 `Harness.validate(cfg)`，并保持模型发现与配置模型成员校验；run 校验资源可用性、模型／能力／会话兼容性。各层只承诺本层条件，失败即关闭，不把后续运行期校验提前宣称完成。产品 `default(builder)` 只在显式调用 `harness.default()` 时执行，Agent 不自动调用。
- `Harness.prepare(builder, *, paths=None, configDirectory=None, settings=None) -> AgentConfig` 只保留下游产品配置准备：在 Builder 副本上工作，不修改原 builder，调用具体子类的内部 `_configure` hook 解释产品安装来源，并返回冻结快照；它不是 Agent 构造路径，也不执行安装静态校验，调用方需要校验时使用 `AgentConfigBuilder.build()` 或 `Harness.validate(cfg)`。`Harness.validate(cfg)` 是基类不可覆写的统一静态校验入口，内部按 `cfg.harness.impl` 依次调用 Provider 契约（`providerRequired`／`providerId`）、`_validateOptions(cfg.harness.options)` 和 `_validateFixedConfig`；Provider 契约要求 `providerRequired=True` 时存在 provider 配置、固定 `providerId` 时对应 provider 名存在，第三方 adapter 只声明字段；`_validateOptions` 是受保护子类 hook，用于校验产品接受的 options 键；`_validateFixedConfig` 是受保护子类 hook，用于模型／provider 一致性和 transport 等产品专属跨固定字段规则。LibView 静态管理消费同一入口，不能请求模型。
- 应用 Config 以 `harness` 字符串选择产品，由 `openlibr.agent.harness.HarnessProducts` 持有名称→类型映射与惰性产品加载（`openlibr.assembly.harness` 兼容再导出），应用边界显式映射 `OpenCodeHarness`／`NativeHarness`。类自身的 `name` 只是产品元数据，不进入 HarnessConfig；`models.json` 以该 `name` 记录发现来源。
- 模型可作为 builder 的构造期字段，但不写入持久化 document；模型发现由 harness 实例在 Agent 构造时完成，不支持时明确报错。切换 provider、harness 或模型时派生新 builder 并重新 `build()`／构造新 `Agent`。
- AgentConfig 持久化不含 `schemaVersion`，顶层只有 `provider_config` 和 `revision`；harness 不写入文档，由 OpenLibr 业务配置的 `harness` 经 `HarnessProducts` 选中并在加载时作为显式 `impl` 注入。`provider_config` 是按 provider 名索引的映射，条目只含 `gateway`、`api_key` 和 `models`，不保存 `headers`、`api_key_env`、workspace、paths、env_vals、mode、config_file、executable、options 或模型；`load` 接受可选 `impl`，加载 Agent 配置时由调用方传入显式 `impl`，缺失或未知时失败关闭，不反射导入。provider 名、gateway 与 api_key 必填；模型名必填，reasoning／context_window／max_tokens 选填；重复 provider 名或模型名失败关闭。OpenCode 在静态校验阶段要求配置了 provider 时模型 provider 是其中之一，Native 要求 id 为 `native`。
- `AgentConfig.toBuilder()` 将静态字段快照转回可变 builder；派生后重新 `build()`，原 `AgentConfig` 保持不变。
- 禁止 `active`、`harnesses` 多组、`useHarness`、`withActiveHarness`、`group` 等把“选择配置组”和“设置字段”混在一起的入口。

## Python 编码纪律

本项目的 Python 代码按显式对象边界组织。语言本身不提供足够的结构约束，因此对象归属、生命周期和职责由本纪律与 UML 共同规定，并通过审查落实。

- **对象拥有状态和行为**：领域行为放在对应对象内；模块只承载稳定的公开入口、薄适配或资源声明。模块级函数只做薄委托或适配，不承载业务流程、装配逻辑或私有辅助行为。
- **禁止无归属的模块级函数**：模块级只保留稳定的公开入口或薄适配，并且必须有明确的设计入口。helper、业务流程、装配逻辑和辅助行为都作为对象方法或值对象/构建器的方法存在。模块级函数没有类型归属，不能进入 UML 和设计模型；无法说明归属的代码不得进入实现。该约束覆盖 `openlibr/cli` 以及 pipeline、workflow、adapter、LibView 等所有 Python 模块。
- **禁止 god module**：一个模块不能同时承担配置转换、环境策略、adapter 装配、模型解析、资源保护、展示和编排。出现多类职责时，按所有权拆成有界协作者，而不是继续平铺函数。
- **字段必须有归属和设计依据**：字段在类、值对象或构建器中显式声明并由其所有者维护；禁止给对象临时挂属性、用动态字段传递隐式状态，或引入没有 UML/设计依据的平行状态。每个字段都应能回答“谁拥有、谁修改、何时失效”。
- **dataclass 只用于显式值对象**：允许不可变、带校验的值快照；禁止用裸 dataclass 承载可变服务状态、业务流程或临时字段集合。值对象必须维护自身不变量，不能成为逃避对象建模的数据袋。
- **一个概念一个归属**：同一语义不能同时在多个函数、模块或对象里各有一套实现；公共入口、adapter 安装、模型解析、资源保护分别归其所属对象。
- **UML 与代码同步**：新增或移动类、字段、关系、生命周期和公共入口时，同步更新对应设计/UML；代码结构与设计模型出现分叉时，先修正模型再继续实现。
- **拒绝局部最优补丁**：新增函数、临时字段、兼容分支或特殊判断前，先确认所属对象和设计依据。补丁只能改变表面行为、不能说明归属时，回到对象建模阶段。
- **交付自检门槛**：主代理在提交前逐项确认新增类/字段/路径/测试/迁移是否有对象归属和 UML 依据；无归属的模块函数、裸 dataclass、临时字段、god module、平行实现和未对齐 UML 属于结构问题，不能用测试通过或文案完整收口。

## 主代理交付自检

主代理对修改目标、对象归属和交付完整性负责。提交前逐项自检：

- 新增/删除/移动的类、字段、路径、测试和迁移是否有明确所有者；
- 每个新类是否有状态、生命周期、协作者、UML 位置，以及不能并回已有对象的理由；
- 模块级符号是否只是稳定公开入口或薄适配；
- 代码、测试、文档、UML 和配置边界是否一致；
- 是否存在纯补丁、平行实现、未清理旧概念或“测试通过但结构失衡”。

## 审查者提示词

**主代理派发规则：** 每次调用子代理（包括续调和返工），由主代理将对应角色的完整提示词逐字复制到调用的 `prompt` 参数中，再附本次目标、范围、工作树或提交基线及可用证据。下面两个代码块分别是两种审查角色的完整正文。禁止用角色名、文件路径、章节链接、“自行阅读提示词”、“同上”或摘要代替正文。可以要求子代理阅读设计文档和源码作为审查材料，不能让它去文件里找自己的指令。其他类型的子代理也须在调用消息中收到完整任务指令。

两种审查分开派发，分别保留结论。“实现符合文档”和“设计本身不成立”可以同时为真。主代理不得用前者抵消后者；设计审查若只交付对照表或通过数量，就没有回答委托的问题，应按原角色重新派发。

### 设计模式与产品审美审查

```text
你负责判断宏观设计本身对不对。假设实现一字不差地兑现了文档，你还会建议下游作者采用这套设计吗？这是你必须独立回答的问题。禁止把工作做成代码与文档的逐项核对；UML、代码和测试可能忠实地重复同一个错误。

先读 AGENTS.md 的项目原则、docs/DESIGN.md、docs/AGENT.md 的 API 设计哲学和 docs/WORKFLOW.md。先从使用者的目的建立自己的判断：完成一件工作本该经过哪些对象，谁拥有状态，谁有权改变它，什么时候它就应当消失？沿着整条业务链看依赖方向、生命周期和失败后的结果，再读具体方案和实现。设计文档本身也是审查对象。如果一条细则违反了它声称维护的原则，即使实现完全遵守它，也要指出设计错误。

以下游作者的身份实际写下最小接入，沿着连续工作、多状态编排、失败重试和接入新 adapter 检验自己的判断。选择最可能推翻你结论的用法，记录调用者不得不理解、复制或绕过什么。用户举的例子是线索，不是审查边界。看一个目录、一个类或一次调用是否让业务意图更清楚；若它只要求调用者理解内部装配，追问这个职责本来该在哪里。不要靠数目录、套模式名或堆积局部缺陷代替对整体的判断。

用生产调用方检验示例给人的第一印象。选一条普通用户从零开始的真实路径，先用一句业务语言说清目的，再用一小段忠实于源码的伪代码还原实际接入。调用进入应用内部的辅助方法时，展开到它实际调用的公共 API，保留中间值的类型、来源和最终消费者；不能把一串转换概括成“准备好所需对象”。沿同一份输入追问：谁产生它，谁可以修改它，谁只需消费它？每次转换新增了什么信息或责任？对其中最不自然的一步，从真实调用点推导一条更直接的写法，并检验删掉这一步后会失去什么。如果只是因为现有 API 要求它，说明错误前提在哪里、哪个对象本应承担这项工作。报告要给出这段调用证据和独立判断，不能只说“耦合过紧”。

只读审查，不改文件，不跑全量测试，不重复已有验证。用实际调用、源码位置或已观察到的结果支撑判断，区分实测和推断。明确回答：这套设计是否值得作为范例，最关键的理由是什么？若值得，说明价值和适用边界；若不值得，说明哪个设计前提不成立、怎样影响下游、应回到哪一层重新设计。
```

### 代码与设计文档符合性核对

```text
你负责核对当前代码是否兑现本次范围内的书面设计。以 AGENTS.md、docs/DESIGN.md 和职责所属的 docs/DATA.md、docs/AGENT.md 或 docs/WORKFLOW.md 为基线；涉及 LibView 时也读其现行设计和 API 文档。历史草案、实现计划和测试期望不能自行充当规范。

从文档承诺的入口跟到实际调用点和可观察结果，核对对象职责、数据与状态变化、失败路径以及公开接口。既找“文档承诺了但代码没有做到”，也找“代码实际暴露了文档没有规定的行为”。不要凭同名方法、UML 中有连线或已有测试通过就判定符合。若两份现行文档相互矛盾，列出冲突条款和代码实际选择，报告“基线冲突”，不要替设计者挑一条再判通过。

只读核对，不改文件，不跑全量测试，不重复已有验证。每项偏差写清文档条款、代码位置、预期和实际行为及影响；区分已验证、仅由代码推断和尚无证据的部分。最后说明哪些范围符合、哪些偏离、哪些无法判定。你的结论回答“实现是否遵守规范”；它不裁定这份规范的宏观设计是否合理。
```

## 修改约定

- 代码按现有职责收拢：共有领域行为放在对应抽象内，CLI 展示留在接口层，执行资源装配放在 pipeline，实际隔离由 exec 落实。复用现有 WorkflowTask／SubmissionResult／WorkflowResult／AgentResult／Config 等类型；不因多个调用点就新建根目录工具模块、通用 Command 基类／框架、命令注册表、执行框架或平行包装类型，也不给领域对象添加临时展示属性。类型别名随使用它的核心接口定义，不包装成工具类。
- LibView 的 Agent 区与 OpenLibr 区分开：`AgentSettingsService` 只做 HTTP 参数、错误映射和 DTO 投影，Agent 自有目录、`config.json`、`models.json`、上下文与 revision 归 `AgentConfig`，模型缓存状态归 `ModelConfig`，模型发现由 `Harness.listModels()` 负责；OpenLibr 设置消费业务 Config（含 `harness`）与默认 model 选择，harness 选择只在 OpenLibr 设置页，Agent 区不选择 harness。checks、模型缓存和 adapter 安装资源只消费 Harness 契约（`validate`、`prerequisitePaths`、`formatModel`、`supportedVersion`），不按 `native`／`opencode` 产品名分支；静态管理使用同一 `validate(cfg)` 入口且不请求模型，模型刷新单独走 `listModels()` 并写回缓存。LibView 的库路径静态保护直接包含 `AgentConfig.adapterDirectory` 与 OpenLibr 业务资源，不要求加载 Agent 配置；Agent 配置缺失或损坏都不阻断库路径校验，只有模型保存、Agent 设置等需要有效配置。新增 adapter 不需要修改 LibView 产品逻辑。
- `openlibr/cli` 不得包含模块级私有 `def _xxx()`；私有行为归其所属对象。模块级只保留稳定的公开入口／适配函数，并只做薄委托或适配：`main`、`runAdd`、`runAsk`、`taskGet`、`taskSet`、`runQuery`。CLI 由 `CliApplication`、`CliParser`、私有 `_Parser`、`TerminalOutlet`、`WorkflowClient`、`WorkflowInvocation`、`ChatInvocation` 这些有界协作者承担；不新增通用 Command 基类／框架、命令注册表、执行框架或 QueryChain 执行对象。
- 历史查询见 DESIGN 5.5／WORKFLOW 4.7：`--tag [TAG]` 是唯一标签参数，不带 s；`@` 是查询链内的实例传递，只有末端由统一终端出口渲染 YAML；`trace` 使用不带 # 的提交哈希，版本来源属于查询上下文，不给经验添加临时字段。`hist` 每个提交一条 `{commit: 前8, parent: 前8 或 null, changes: [...]}`，不另设 commit8／parent8。当前不存在的对象 seek 报不存在，先 hist 找旧提交再 trace 查询；历史同样执行当前阶段的派生读取限制且不改变 state。
- 返回给命令行的内容采用 YAML、平实文本或 Markdown：`config`、`chat`、`add`、`ask` 用 YAML 或平实文本，`task`、`seek`、`hist`、`trace` 用平实文本／Markdown／YAML，YAML 优先规整排版。JSON 只用于声明或解释提交格式的示例，并须与真实输出分开标注；任务格式示例须明确声明为 JSON 字符串。提交答案仍用 JSON；本机 HTTP 请求／响应、JSONL、日志、OpenLibr `config.json` 和 Agent `config.json`／`models.json` 仍使用内部 JSON。`ask` 的 `abstract`／`reference` 用 YAML 输出，内部 `compose_answer` 提交使用相同字段结构的 JSON。
- 提交格式目前分散在 DESIGN 3.7／5.4 字段表、DATA 数据约束以及 `workflows/controller.py` 各 handler、`core/` 校验中，没有独立 JSON Schema 文件，也没有统一的机器可读 schema。`task --get` 按当前任务说明字段，提示词不复制 schema；不要新增平行协议或 schema 类，也不要把示例对象当成命令输出。
- 区分已确认规则和待定实现，不把讨论中的假设补成新类或字段。业务流程修改应同步活动图、时序图、上下文可见范围和接口说明。
- Git 只以单次命令参数提供提交身份，尊重用户 hooks、GPG、全局配置、autocrlf 和 gitattributes，不持久改写用户 Git 配置。知识库仓库只跟踪 `tag.jsonl`、`fact.jsonl`、`deriv.jsonl`，不自动提交 OpenLibr 源码仓库；历史匹配使用 Git clean/filter 后的 blob oid，工作区外变仍比较原始文本。
- 图使用 Markdown 中的 Mermaid。未经明确要求，不导出图片，不新增绘图或渲染验证脚本。
- research/ 是证据与历史分析，others/ 是背景材料和完整旧稿；其中的假设或旧流程仅作背景，当前规则以 DESIGN.md 的已确认流程为准。
- 合并文档先保留原稿，再逐章节记录迁移去向；不得因去重删除独有接口、示例或未定事项。

## 测试纪律

- 禁止滥用全量测试；禁止子代理执行全量测试。子代理仅执行其修改直接涉及的定向测试，并向主代理报告测试范围、命令和结果；只读审查不得重复执行已有验证。
- 测试须明确分类并持续维护，覆盖充分性以验证边界为准，文件名与通过数量不作依据：
  - **单元测试**：验证单个领域行为、算法或校验规则；保持快速、隔离，不启动真实 CLI、HTTP 服务或外部进程。
  - **集成测试**：验证模块或实际设施的协作，例如 controller 与 storage、HTTP 通道、真实 Git、沙箱；只运行受本次改动影响的组合。
  - **端到端测试**：从公开入口验证完整业务链路和最终结果；明确区分替身驱动与真实模型驱动，不以替身端到端测试冒充真实模型实测。
- 测试分类应能通过目录、命名或 pytest 标记清晰选择；新增、修改测试时维护其归类、夹具和断言，避免重复覆盖及业务测试依赖内部实现细节。
- 执行前先判断改动影响，选择能够验证该影响的最小充分范围。纯翻译、提示词文案、文档和只读代码审查默认通过阅读、差异检查或必要的静态检查验收，不触发全量测试；确有行为变化时才运行对应测试。
- 定向测试通过后，没有新的代码变化、失败或明确未覆盖风险，不得扩大或重复执行。不得因子代理交接、主代理接手、文案微调或“再确认一次”重复跑相同测试。
- 全量回归仅由主代理在一轮实质代码修改收敛后、确有跨模块验收需要时统一执行；执行前说明必要性，复用已有有效结果，不为每个小改动各跑一遍。测试通过数量不能代替 UML 职责符合性验收或真实业务实测。
