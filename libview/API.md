# LibView v1 HTTP 展示契约

内部前后端共享契约，承接 DESIGN.md。所有返回为 JSON；不改变 OpenLibr CLI 的 YAML 格式。观测查询为只读 GET，不接受任意文件路径；配置与库管理使用显式写入口。时间为 ISO8601，耗时单位秒。错误为 `{ "error": "具体原因" }`；未知字段用 null，不伪装成成功或零。分页使用 `offset`（默认 0）、`limit`（默认 30，最高 100），统一返回 `items, total, offset, limit`。

LibView 是本地管理面：`libview` 默认只绑定 `127.0.0.1`，不做远程认证或多用户授权；Provider 的 `api_key` 按当前产品决定以可编辑明文返回。需要跨机器访问时必须由调用方显式改绑地址并自行承担边界保护，不能把默认端口暴露到不可信网络。

## 公共类型

- `Source`: `{config, state, library, logs}` 路径字符串或 null，只返回这些位置，不返回原生配置或认证。
- `Issue`: 普通字符串。
- `Liveness`: `{status: "running"|"stopped"|"unknown", pid: number|null, evidence: string, lockHeld: boolean|null}`。
- `Run`: `{runId: string, operation: string|null, status: string|null, activity: string|null, action: string|null, startedAt: string|null, updatedAt: string|null, endedAt: string|null, reason: object|null, current: object|null, progress: object, checkpointPresent: boolean, historical: boolean}`。current 只包含 itemId、invocationId、processingStage、runtimeStatus、三个 StartedAt/EnteredAt、`elapsed: {state, action, item}`、complete 等观测字段，不含提示词／回执／提交正文。

  更新及补提交恢复的收尾阶段通过既有 `current.processingStage` 返回：`preparing_commit`（准备提交）、`committing_knowledge`（提交或核验已有版本）、`confirming_commit`（登记已核验版本）。实际动作前已发布 `status=finalizing`；activity／action 保留最后业务位置。对应 Event.trigger 使用同名阶段值。失败时保留该阶段，不能只依据最后 activity 把提交错误显示成事实编辑错误。
- `Stage`: `{id, label, description, actions: string[], status: "pending"|"active"|"completed"|"stopped", enteredAt: string|null, endedAt: string|null}`。五个更新状态；ask/chat 或不可判断时数组可为空。完成需日志证据。
- `Event`: `{timestamp, event, trigger: string|null, activity: string|null, action: string|null, itemId: string|null, invocationId: string|null, level, message}`，最近优先。监控接口返回业务工作记录：workflow_work_completed 的 message 是实际应用后的业务结果摘要，workflow_state_completed 表示已经成功确认状态完成；另包含实际收尾、chat 动作及运行结果。后端先筛选再限制为最多最近 200 条，普通状态发布、checkpoint 元数据和调用设施日志不进入工作列表。

  旧日志的 `task_consumed` 在没有同任务实际摘要时作为有限历史说明，其 activity／action 指向消费前的任务阶段，itemId 优先使用已消费对象 `lastItemId`，不把下一对象记为已消费对象。已有业务摘要时不重复返回该技术条目。旧日志缺少判断细节时不补造细节，未知原始英文消息不作为业务结果回显。
- `Resource`: `{id: string, kind: "fact"|"derived"|"tag", title: string, fields: object}`。fields 是对应资源的展示字段；经验至少 title/cue/conclusion/tagAsso，tagAsso 为 `{tag: id, name, relation, reason}[]`，relation 取 `"Primary"` 或 `"Related"`；事实的 environment/background/process/results、派生 desc 通过现有公开属性获取；results 为 `{statement, references}[]`。标签 fields 含 name、members（经验 id 数组）、relations（`{experience, relation, reason}[]`），relation 取 `"Primary"` 或 `"Related"`，保留关联理由变更。
- `Change`: `{id, kind: "fact"|"derived"|"tag", change: "added"|"updated"|"deleted", title, fields: string[], before: Resource|null, after: Resource|null}`。
- `Commit`: `{hash, shortHash, parent: string|null, date, subject, files: string[]}`。

## GET /api/overview

`{observedAt, snapshotId: string|null, source: Source, configuration: "missing"|"ready"|"invalid", issues: string[], consistent: boolean, liveness: Liveness, run: Run|null, stages: Stage[], events: Event[], counts: {facts, derived, tags}|null, changes: {added, updated, deleted}|null, git: {available: boolean, head: string|null, branch: string|null, dirty: boolean|null, error: string|null}}`。

首屏无完整图／正文／patch。无配置是正常空状态：返回 200、configuration=missing、issues=[]、consistent=true、资源为 null；不能创建配置或把缺失标为采样故障。配置损坏是 invalid 并保留具体 issues。已配置但知识文件尚不存在时按空库展示。变化期间保留最近确认图并标明 consistent=false。snapshotId 标识同一图／基线／HEAD 来源，不能仅凭 id 把详情换成新一轮对象。

## GET /api/runs；GET /api/runs/{runId}

列表 `{items: Run[], total, offset, limit}`；详情 `{run: Run, stages: Stage[], events: Event[], issues: string[]}`。历史运行元数据缺失时保持 null；不以 activity 猜 operation。不把历史运行当当前活性。

## GET /api/changes?snapshot=ID&basis=iteration|working

`{snapshotId, basis, label: string, available: boolean, reason: string|null, counts: {added, updated, deleted}, items: Change[], total, offset, limit, patch: string}`。

iteration 为 checkpoint.baseKnowledge → checkpoint.knowledge；working 为 HEAD → 稳定工作区快照。无本轮基线时 available=false，不把最近提交冒充本轮。本接口默认 iteration；前端可显式切换 working。可支持 `kind=fact|derived|tag` 过滤。patch 为文本展示（允许按需省略为空字符串），重点是字段差异。

## GET /api/graph?snapshot=ID[&focus=RESOURCE_ID][&offset=0&limit=100]

`{snapshotId, nodes: [{id, kind, title}], links: [{source: experienceId, target: tagId, relation, reason}], memberships: [{experience: {id, kind: "fact"|"derived", title}, associations: [{tag: {id, kind: "tag", title}, relation, reason}]}], total: number, truncated: boolean}`。relation 取 `"Primary"` 或 `"Related"`。nodes 按 offset/limit 分页，标签与经验稳定交错排序；focus 节点置首。links 为至少一端在该页的候选边，每条边归属于其较早端点所在页，仅返回一次，防止跨页关系丢失。前端累计节点和候选边后，只画两个端点均已加载的边。focus 表示所选节点的一跳邻域；total 为候选节点总数，范围截断需标明。可选 `version=COMMIT` 查询历史图，并返回由该版本派生的 snapshotId。

memberships 是展示 DTO：仅在经验节点本身位于当前页时返回一次，associations 来自该经验的完整标签关联，即使标签不在当前页或 focus 邻域内；按 tag id／relation／reason 稳定排序并去重。无标签经验返回空 associations，用于识别未归类经验；标签节点不返回 membership。分页累计时每个经验恰好出现一次，focus 标签或经验时保留各自完整关联，避免窗口截断把经验误并为当前可见标签集合。

## POST /api/layout

请求 `{tags: [{id, title}], groups: [{tagIds: string[], count: number}]}`，返回 `{positions: [[id, {x, y}], ...]}`。`tags` 是当前展示的标签 id 与标题；`groups` 是超边聚合，`tagIds` 为该超边完整成员 tag id 且非空、组内唯一、必须引用已知 tag，`count` 为累计经验数且为正整数。后端只按 tag 及其聚合超边计算布局，按请求 JSON 的内容哈希缓存结果；标题进入缓存签名，改名会使同一 tag 的旧坐标失效。同一输入在同一服务上返回相同坐标，浏览器只渲染后端返回的坐标。tag 上限 2000、group 上限 20000，单组 tag 数上限 2000、单组 count 上限 1000000；不按 count 展开经验。格式或引用错误 400、过大 413、运行时缺失 503、计算失败或超时 500／504。该 POST 只做计算，不修改知识库。

超边展示节点的 id 为 `hyperedge:` 加上按 Unicode 码点升序排列的各 tag id，每项编码为 `码点数:tagId`。长度计数不使用 UTF-16 码元数；例如 `😀` 的长度为 1。前后端使用相同排序与计数规则，ASCII id 的既有编码保持不变；该展示标识不改写知识库资源 id。

## GET /api/resources/{id}?snapshot=ID

`{snapshotId, resource: Resource}`。也支持 `version=COMMIT` 直接查历史版本，不混用当前资源。过期 snapshot 返回 409，未知资源 404。

## GET /api/history[?offset=0&limit=30]

`{items: Commit[], total, offset, limit, head: string|null}`。历史列表只读知识库 Git；无库 Git 返回空列表。不读取父目录源码历史。

## GET /api/commits/{hash}

`{commit: Commit, changes: Change[], patch: string}`。严格解析指定提交；根提交以前为空库。changes 遵从 OpenLibr 公开比较接口，字段前后值是 LibView 展示投影。

## GET /api/network

`{observedAt, status: "observed"|"idle"|"unavailable", label: string, liveness: Liveness, processes: [{pid, parentPid: number|null, name, status, startedAt: string|null}], connections: [{pid, process, local, remote, state}], interfaces: [{name, state, rxBytes, txBytes, rxRate: number|null, txRate: number|null}], issues: string[], note: string}`。

`connections` 记录已确认的 OpenLibr 进程及其子进程的 TCP 状态；`interfaces` 记录宿主机网卡计数。两次采样后计算速率，此前返回 `null`。权限或命名空间限制写入 `issues`。

配置缺失时返回 `idle`，进程、连接和接口数组为空，前端显示等待配置。

## 管理写入口

管理实现归属分为两个独立面：`OpenLibrAdminService` 负责 OpenLibr 业务配置、检查和知识库生命周期；`AgentSettingsService` 只做 HTTP 参数、错误映射与 DTO 投影，Agent 自有配置、模型缓存、上下文、revision 和校验归 `AgentConfig`，模型缓存状态归 `ModelConfig`，模型发现由 `Harness.listModels()` 负责。两者使用不同端点与不同 patch，不共享混合 settings patch，也不把 Agent 配置写回 OpenLibr `config.json`。`libview.admin` 包内由 `ConfigurationState` 读取绑定配置并失效 monitor 缓存，`SettingsProjector`／`Redaction` 生成 OpenLibr 设置视图，`ConfigurationEditor` 校验并保存 OpenLibr patch，`AgentSettingsService` 直接使用 `AgentConfig` 公开方法读写 Agent 自有 `config.json`／`models.json`、列出 `contexts/` 并消费 Harness 契约，`ChecksService`／`VersionProbe`／`PathProbe` 生成静态检查，`LibraryInspector`／`LibraryPathPolicy`／`LibraryLifecycle` 负责库视图、路径保护和生命周期，`PathSafety` 统一路径规则。`agent.py` 不另设应用聚合 facade；`AgentSettingsService` 持有的实现映射是创建／更新、`products`、`modelLabel` 和模型刷新的唯一来源。Agent checks 返回已验证的静态 AgentConfig 供配置与安装资源检查，不创建 Agent，也不新增协议；模型缓存缺失、损坏或 stale 时失败关闭。这些协作者只消费公开 Config／RunLog／KnowledgeLibrary 入口和 Agent 配置，不按产品名分支；两个服务只编排公开方法。Agent 创建／更新在应用边界额外读取 OpenLibr `Config` 的默认 model，用候选 harness 的 `parseModel` 校验其 provider 是已配置 provider 名之一；该校验以 `validateCandidate` 回调进入 `AgentConfig` 用例，不引入 AgentConfig 对 OpenLibr 的依赖，也不写回 OpenLibr 配置。Agent 配置损坏、adapter 装配或 adapter 静态资源声明解析失败时，Agent 保存、相关路径保存和库路径校验失败关闭；配置缺失只影响需要 Agent 配置的操作，不阻止仅使用 OpenLibr 自身资源的库路径保存。

所有管理写请求必须使用 `Content-Type: application/json`，body 为 JSON 对象；非 JSON 返回 415，非法 JSON 返回 400。浏览器写入必须同源：跨源 `Origin`，或 `Sec-Fetch-Site` 不是 `same-origin`／`none`，返回 403。服务绑定一个配置，浏览器不能通过请求替换该配置路径。管理写入与 CLI 共用配置、运行状态和库锁；遇运行锁、保留 checkpoint 或无法安全读取的状态返回 409。外部改写导致 `revision` 不符也返回 409。错误正文不包含用户提交值、原生配置或认证材料。

`SettingsView` 为：

`{configPath: string, exists: boolean, revision: string|null, values: object, redactedFields: string[], library: {path: string|null, exists: boolean, counts: {facts, derived, tags}|null, git: boolean, checkpointPresent: boolean, writable: boolean, blockedReason: string|null}, writable: boolean, blockedReason: string|null}`。

`values` 是经 `Config.defaults()` 合并和校验后的 OpenLibr 业务配置投影，只含 `harness`、`model`、业务 `paths` 和 `logging`。名称含 token、secret、password、credential、api/access/private key、authorization 的字段均返回 null，并在 `redactedFields` 列出点分路径；嵌套 JSON 列表中的 credential-like 字段同样脱敏。`values` 不内嵌 Agent 配置；Agent `provider_config`、模型缓存和上下文由独立端点返回。`library.exists` 表示已有至少一个知识 JSONL 文件或库自身 `.git`，不是“目录存在”：仅含 `.openlibr.lock` 或空目录为 false，可初始化；三份空 JSONL 为 true，不能覆盖；损坏 JSONL 仍为 true 且 `counts=null`，可安全 reset。非目录、含库外条目或 symlink 的非法资源不会被伪装成可初始化的不存在状态，此时 `library.writable=false` 并在 `library.blockedReason` 说明。`library.counts` 使用 OpenLibr 严格解析，库不存在或不可解析时为 null。`git` 表示库自身 Git 是否存在。`checkpointPresent` 表示保留的运行 checkpoint。顶层 `writable`／`blockedReason` 只描述配置文件是否可写及其全局阻止原因（无效运行状态、保留 checkpoint、运行锁、配置目录权限）；`library.writable`／`blockedReason` 描述库操作能力，继承全局阻止并叠加库自身问题，`path=null` 时为 false 并说明需要配置库路径。坏库不会阻止 runtime 配置修复或库路径修复。

### GET /api/admin/settings

返回 `SettingsView`。配置不存在时返回 200、`exists=false`、`revision=null`、默认 values 和 `library` 空状态；不创建配置、目录、库、状态或日志。配置存在但无效时返回 422，`{error}` 只说明具体校验问题，不回传文件内容。

### PUT /api/admin/settings

body `{revision: string, patch: object}`，返回重新读取的 `SettingsView`。`revision` 必须绑定服务实际解析的那一份原始配置字节。只允许更新 OpenLibr 业务 `harness`、`model`、`paths.*` 和 `logging`；`harness` 必须是已注册的 adapter 产品名。旧的 `defaultHarness`／`harnesses`／`environment`／`executionEnvironment` 以及 adapter 专属路径提交返回 400。patch 与现有配置深度合并，未提交字段保留。只有补丁实际改变 `model`（候选值与当前值不同）时才加载并统一校验 Agent `config.json`（`AgentConfigBuilder.build()`／`Harness.validate`），再经所选 harness impl 的 `parseModel` 解析，并要求提交值等于 Agent 自有 `models.json` 新鲜缓存中同 provider/name 条目的 `modelSelector()`；display label 不被保存。Agent 配置存在 ProviderConfig 时，解析出的 model provider 必须是其中一个已配置 provider 名；Native 的 provider id 由 Agent 配置静态校验固定为 `native`，OpenCode 未配置 Provider 时按原生配置语义处理。Agent 配置缺失或无效、provider/model 不一致、模型缓存缺失／stale／损坏、缓存属于其他 harness 或 model 不在缓存中时返回 422，不静默保存。未修改 `model` 的 `harness`／`logging`／`paths` 保存不读取模型缓存，缓存 stale 或损坏不阻断这些无关保存。请求 `revision` 与当前绑定不一致时直接 409，不会用旧内容生成新 revision 的表单。保存后配置影响后续 CLI／Agent 调用，不改变已运行进程的环境；Agent 配置与模型缓存由独立的后端入口管理。

仅当 patch 触及 `paths.library` 时才校验库路径的互斥与路径变更；未配置库（`paths.library=null`）时仍允许保存 `model`、`logging` 等通用设置且不创建库。显式把已有库改为 null 返回 422。修复库路径只要求新目标安全且新旧路径不重叠，不要求旧库是专用目录或非 symlink，也不修改、清理或访问旧库原件；但修改 `paths.library` 原文时即使别名指向同一库，也按新目标重新校验 symlink／专用目录。库初始化／重置等库操作仍严格要求已配置且安全的库。

配置归属：Agent `~/.agents/adapter/config.json` 只保存 `provider_config`（`gateway`、`api_key`、`models`）与 `revision`，`models.json` 保存模型发现缓存（含来源 harness），`contexts/` 保存上下文；OpenLibr `~/.config/openlibr/config.json` 保存 `harness`、`model`、业务 `paths` 与 `logging`。Agent 文档不保存 harness、`schemaVersion`、workspace、paths、env_vals、mode、config_file、executable、options、headers 或 api_key_env，harness 由 OpenLibr 配置选中并在加载时注入。`agent`／`promptMode`／`permissions` 是底层 adapter 接线与权限，属于显式调用或产品运行输入，不写回 OpenLibr。PUT `/api/admin/settings` 只接受 OpenLibr 业务字段；Agent 配置改动走独立 `PUT /api/admin/agent`。前端导航按同一所有权分为 Agent 区与 OpenLibr 区。

库或配置路径变化时拒绝 symlink（包括已存在目录的 symlink 祖先）、非专用目录、与旧库重叠，以及与配置、state、logs、临时／产物目录和各 adapter `protectedPaths(cfg, *, environment)` 静态声明的 config／database／auth 资源的路径重叠；这些声明只用于静态检查，不构成运行隔离；`environment` 是本次应用装配时的完整装配环境，不是 Agent 文档字段，任一已配置 adapter 无法装配时保存失败关闭。配置路径不能落在库内，库也不能落在配置路径内。保存成功后 monitor 立即切换到新配置和新库，并清除所有旧 snapshot、图、HEAD 和历史缓存；旧 snapshot id 返回 409，不能继续取用旧库正文。

### POST /api/admin/config

body `{revision: null}`；仅当配置不存在时按 `Config.defaults()` 显式创建，返回 `SettingsView`。配置已存在返回 409；无效配置不会被覆盖。省略 `revision` 等同 null；其他值返回 400。

### GET /api/admin/checks

`{checks: [{name: string, status: "ready"|"missing"|"unsupported"|"unavailable", detail: string}]}`。只返回 OpenLibr 应用检查：Python、Git、配置／库／state／logs／临时／产物路径；不构建或启动 Agent，不发送模型请求，也不读取 Agent 配置、执行环境或模型缓存。Agent 自有检查使用独立 `GET /api/admin/agent/checks`。

### GET /api/admin/models?refresh=false

`{harness: string|null, available: boolean, stale: boolean, discoveredAt: string|null, models: string[], entries: [{selector: string, label: string, provider: string, name: string, reasoning: string|null, contextWindow: number|null}], reason: string|null}`。默认返回 Agent 自有 `models.json` 缓存；缓存缺失、损坏或 stale 时失败关闭（422／409），不静默使用旧结果。`refresh=true` 或 `POST /api/admin/agent/models/refresh` 调用上游 `Harness.listModels()` 并把模型列表、reasoning、发现时间和 harness 写回缓存；损坏缓存由该刷新原子修复。`models` 是向后兼容的 display label 列表；`entries` 同时提供 `selector`、`label`、provider／name／reasoning。`selector` 由所选 Harness 的 `modelSelector()` 给出，是 OpenLibr 默认 `model` 保存和校验使用的稳定值，默认 `provider/name`；`label` 由 `formatModel()` 给出，只用于展示。模型来源只有 Harness 发现，页面不能手工添加模型。`reasoning` 是展示与执行参数，不参与 OpenLibr 默认 `model` 选择。`contextWindow` 当前恒为 null，页面不展示。pipeline 与 Agent 构造不读取此缓存，模型在构造时由 Harness 实时发现。缓存不含凭据；发现失败只返回脱敏后的异常类别。OpenLibr 的默认 `model` 选择保存业务配置，下拉选项仅来自此缓存并提交 `selector`。`model=null` 表示使用原生默认模型；沙箱模式下仍需显式模型或可读的原生配置文件，由 Agent checks 报告。

### GET /api/admin/agent

返回 `{configPath, contextsPath, exists, revision: string|null, writable: boolean, blockedReason: string|null, values: object|null, redactedFields: string[], harness: {name: string}|null, models: ModelsView, contexts: string[], products: [{name, description, providerRequired: boolean, providerId: string|null}], fieldNotes: object, problem?: string}`。`values` 是 AgentConfig 文档投影，只含 `provider_config` 与 `revision`；`provider_config` 按 provider 名保存 `gateway`、`api_key` 和 `models`，model 的 `name` 必填，`reasoning`／`context_window`／`max_tokens` 选填。`redactedFields` 是契约保留字段，Agent 文档没有环境变量段，Provider 的 `api_key` 作为可编辑字段返回。`harness` 只返回 OpenLibr 当前选中的 adapter 名称，Agent 文档不保存它；Agent 页只从该顶层字段（或 OpenLibr 设置）读取 harness，不从 `values` 推断。`revision` 是 `AgentConfig` 已发布整数 revision 的十进制文本（不是文件字节摘要）。`fieldNotes` 说明 `provider_config` 及其 `gateway`／`api_key`／`models[].name` 字段；Provider 是否必填／是否固定 ID 由所选 Harness 的 `providerRequired`／`providerId` 声明，前端只消费这两个产品字段，不按产品名分支。读取不创建文件；缺失的 Agent 配置通过 `POST /api/admin/agent` 显式创建，损坏配置不会被读取端点覆盖。无效 Agent 文档返回 200 并在 `problem` 说明；读取配置或 revision 时的 I/O／服务端失败返回 5xx，不降级为 200。`GET /api/admin/agent/contexts` 只列出 `contexts/` 中的上下文标识。

### POST /api/admin/agent

body 只允许可选的 `{provider_config?}`，返回创建后的 Agent 视图。仅当 Agent `config.json` 不存在时创建；已存在返回 409，不覆盖外部文件。harness 不在请求中，来自 OpenLibr `config.json` 的 `harness`；所选 adapter 若声明 `providerRequired`，缺少 Provider 会失败，Native 还要求 provider 名为 `native`。创建候选、AgentConfig JSON 内部读取、`AgentConfigBuilder.build()`／`Harness.validate`、`protectedPaths(cfg, *, environment)`、可选的 OpenLibr 默认 model 与候选 Provider 一致性校验，以及 `saveTo(expectedRevision=None)` 全部由 `AgentConfig.createFrom`（跨配置校验经 `validateCandidate` 注入）承担；LibView 显式传入应用装配环境，adapter 不回退到宿主进程环境；未选择已注册 harness、缺少 Provider、adapter 静态资源声明解析失败、默认 model 与 Provider 不一致等无效输入返回 422 且不留下 `config.json`。锁被另一写入者占用时返回 409，与 OpenLibr PUT 一致。创建成功与 `PUT /api/admin/agent` 一样把 `models.json` 标记为 stale，需显式刷新模型缓存。

### PUT /api/admin/agent

body `{revision: string, patch: object}`，返回重新读取的 Agent 视图。`revision` 必须匹配当前 `AgentConfig` 已发布整数 revision 的十进制文本；不符返回 409。patch 只允许 `provider_config`，其值按提交内容整体替换 Provider 映射；`gateway`／`api_key`／`models` 字段集合由 `AgentConfig`／`ProviderConfig` 契约校验，不在 LibView 维护第二套键白名单。候选 AgentConfig 使用注入的实现映射（默认来自应用边界 `HarnessProducts`）恢复 OpenLibr 所选 harness 的 impl，并经 Harness `validate` 与 `protectedPaths(cfg, *, environment)` 校验（环境由 LibView 显式传入），失败返回 422；配置锁被其他写入者占用时返回 409。保存前 LibView 在应用边界读取 OpenLibr `config.json`：若已有默认 model，则用候选 harness 的 `parseModel` 解析，并检查其 provider 是已配置 provider 名之一；不一致返回 422 且不写 Agent 配置。该跨配置校验以通用 `validateCandidate` 回调交给 `AgentConfig.updateFrom`，AgentConfig 不依赖也不写回 OpenLibr 配置。`AgentConfig.updateFrom` 以当前 revision 校验并保存，成功后再 best-effort 把 `models.json` 标记为 stale；不带 `expectedRevision` 的 `saveTo` 保留当前 revision。配置写失败不改变缓存，缓存失效失败不回滚已发布配置。该端点读取但不修改 OpenLibr `config.json`；Agent 配置缺失时返回 409。

### GET /api/admin/agent/checks

`{checks: [{name, status, detail}]}`，与 `GET /api/admin/checks` 同形但只返回 Agent 自有静态检查：Agent 配置是否存在／可解析、所选 Harness 的 `validate(cfg)`、`protectedPaths(cfg, *, environment)`、`prerequisitePaths(cfg)` 声明的安装资源以及模型缓存。实现映射来自 `AgentSettingsService` 注入的实现映射，自定义 adapter 不需要出现在全局产品表中。检查不创建或启动 Agent，不发送模型请求；模型缓存缺失或 stale 返回 missing／unavailable，不静默回退旧缓存。`protectedPaths(cfg, *, environment)` 解析失败返回 unavailable，与保存、库路径检查共用同一 adapter 静态声明契约；这些声明不参与运行隔离；ready 时 detail 明确说明未做模型请求。检查不读取或记录凭据内容。

### POST /api/admin/library/initialize

body `{revision: string}`，返回核心初始化结果 `{path, status: "initialized", counts: {facts: 0, derived: 0, tags: 0}, git: false}` 并附加 `settings: SettingsView`。在配置锁下重新读取并匹配 revision，再取得运行状态维护锁，再调用 OpenLibr `KnowledgeLibrary.initialize`。拒绝任意 `path` 字段和未知字段。已有库、非专用目录、运行锁或 checkpoint 返回 409；不创建 Git 提交，不启动 Agent。

### POST /api/admin/library/reset

body `{revision: string, confirmation: string}`，返回 `{path, status: "reset", counts, git: false, settings: SettingsView}`。`confirmation` 必须等于绑定配置解析后的当前库完整路径，否则返回 400；拒绝任意 `path` 字段和未知字段。在配置锁下匹配 revision，取得运行状态维护锁，再调用 OpenLibr `KnowledgeLibrary.reset`。重置删除旧三份 JSONL 和库自身 Git 历史后重建空库，不删除配置、state、logs、会话或认证资源；失败如实返回实际错误与现场，不宣称已恢复旧库。

## 生命周期与实现约定

- snapshot 必须是服务内有界缓存中的同一来源；服务重启／过期返回 409，前端刷新 overview 后再请求。
- 数据首次加载、无记录、错误、过期、暂停均需显式呈现。轮询只针对可见页面，未变化来源复用缓存。
- 同步 Python API 可被 FastAPI 线程池调用，缓存需锁保护。
- 后端默认只监听 `127.0.0.1:8765`，本机通过该地址访问；需要其他机器访问时必须显式传 `--host`，并自行提供网络边界保护。开发前端为 127.0.0.1:5173；Vite 将 /api 代理至本机后端。
- 运行命令为 `libview --config /path/config.json --port 8765`；默认回环，可用 `--host 0.0.0.0` 或具体地址显式改绑。生产静态文件默认定位 `libview/frontend/dist`，允许启动参数 --frontend-dist。
- OpenLibr 新接口：`RunLog.readSnapshot(path) -> dict | None`（不存在返回 None，坏文件／digest／版本错误抛 RunCheckpointConflict，不创建文件）；`KnowledgeLibrary.compareContents(before, after, *, visible=None) -> list[dict]`（复用历史变更，kind=experience/tag，change=created/updated/deleted）。后端负责映射为展示 Change。
