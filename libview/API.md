# LibView v1 HTTP 展示契约

内部前后端共享契约，承接 DESIGN.md。所有返回为 JSON；不改变 OpenLibr CLI 的 YAML 格式。观测查询为只读 GET，不接受任意文件路径；配置与库管理使用显式写入口。时间为 ISO8601，耗时单位秒。错误为 `{ "error": "具体原因" }`；未知字段用 null，不伪装成成功或零。分页使用 `offset`（默认 0）、`limit`（默认 30，最高 100），统一返回 `items, total, offset, limit`。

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

请求 `{tags: [{id, title}], groups: [{tagIds: string[], count: number}]}`，返回 `{positions: [[id, {x, y}], ...]}`。`tags` 是当前展示的标签 id 与标题；`groups` 是超边聚合，`tagIds` 为该超边完整成员 tag id 且非空、组内唯一、必须引用已知 tag，`count` 为累计经验数且为正整数。后端只按 tag 及其聚合超边计算布局，按请求 JSON 的内容哈希缓存结果；标题进入缓存签名，改名会使同一 tag 的旧坐标失效。同一输入在同一服务上返回相同坐标，浏览器不再自行运行 FA2。tag 上限 2000、group 上限 20000，单组 tag 数上限 2000、单组 count 上限 1000000；不按 count 展开经验。格式或引用错误 400、过大 413、运行时缺失 503、计算失败或超时 500／504。该 POST 只做计算，不修改知识库。

超边展示节点的 id 为 `hyperedge:` 加上按 Unicode 码点升序排列的各 tag id，每项编码为 `码点数:tagId`。长度计数不使用 UTF-16 码元数；例如 `😀` 的长度为 1。前后端使用相同排序与计数规则，ASCII id 的既有编码保持不变；该展示标识不改写知识库资源 id。

## GET /api/resources/{id}?snapshot=ID

`{snapshotId, resource: Resource}`。也支持 `version=COMMIT` 直接查历史版本，不混用当前资源。过期 snapshot 返回 409，未知资源 404。

## GET /api/history[?offset=0&limit=30]

`{items: Commit[], total, offset, limit, head: string|null}`。历史列表只读知识库 Git；无库 Git 返回空列表。不读取父目录源码历史。

## GET /api/commits/{hash}

`{commit: Commit, changes: Change[], patch: string}`。严格解析指定提交；根提交以前为空库。changes 遵从 OpenLibr 公开比较接口，字段前后值是 LibView 展示投影。

## GET /api/network

`{observedAt, status: "observed"|"idle"|"unavailable", label: string, liveness: Liveness, processes: [{pid, parentPid: number|null, name, status, startedAt: string|null}], connections: [{pid, process, local, remote, state}], interfaces: [{name, state, rxBytes, txBytes, rxRate: number|null, txRate: number|null}], issues: string[], note: string}`。

连接只来自已确认 OpenLibr 进程及后代；网卡流量是宿主机计数。连接成功不是 HTTP/provider 成功。无权限、命名空间不可见要说明。接口未采足两次时速率 null。

配置不存在时返回 idle 与空进程／连接／接口数组，不当作网络观测错误；前端显示等待配置的正常空状态。

## 管理写入口

所有管理写请求必须使用 `Content-Type: application/json`，body 为 JSON 对象；非 JSON 返回 415，非法 JSON 返回 400。浏览器写入必须同源：跨源 `Origin`，或 `Sec-Fetch-Site` 不是 `same-origin`／`none`，返回 403。服务绑定一个配置，浏览器不能通过请求替换该配置路径。管理写入与 CLI 共用配置、运行状态和库锁；遇运行锁、保留 checkpoint 或无法安全读取的状态返回 409。外部改写导致 `revision` 不符也返回 409。错误正文不包含用户提交值、原生配置或认证材料。

`SettingsView` 为：

`{configPath: string, exists: boolean, revision: string|null, values: object, redactedFields: string[], harnesses: [{name: string, description: string}], library: {path: string|null, exists: boolean, counts: {facts, derived, tags}|null, git: boolean, checkpointPresent: boolean, writable: boolean, blockedReason: string|null}, writable: boolean, blockedReason: string|null}`。

`values` 是经 `Config.defaults()` 合并和校验后的配置投影。所有 `environment.*.*` 值、已加载的 `harnesses.<name>.environment.*` 值以及名称含 token、secret、password、credential、api/access/private key、authorization 的字段均返回 null，并在 `redactedFields` 列出点分路径；即使环境变量名本身中性（例如 `CUSTOM_BEARER`）也按环境值脱敏，嵌套 JSON 列表中的 credential-like 字段同样脱敏。不返回原生认证或 provider 配置。`harnesses` 只来自实际注册的 Harness。`library.exists` 表示已有至少一个知识 JSONL 文件或库自身 `.git`，不是“目录存在”：仅含 `.openlibr.lock` 或空目录为 false，可初始化；三份空 JSONL 为 true，不能覆盖；损坏 JSONL 仍为 true 且 `counts=null`，可安全 reset。非目录、含库外条目或 symlink 的非法资源不会被伪装成可初始化的不存在状态，此时 `library.writable=false` 并在 `library.blockedReason` 说明。`library.counts` 使用 OpenLibr 严格解析，库不存在或不可解析时为 null。`git` 表示库自身 Git 是否存在。`checkpointPresent` 表示保留的运行 checkpoint。顶层 `writable`／`blockedReason` 只描述配置文件是否可写及其全局阻止原因（无效运行状态、保留 checkpoint、运行锁、配置目录权限）；`library.writable`／`blockedReason` 描述库操作能力，继承全局阻止并叠加库自身问题，`path=null` 时为 false 并说明需要配置库路径。坏库不会阻止 runtime 配置修复或库路径修复。

### GET /api/admin/settings

返回 `SettingsView`。配置不存在时返回 200、`exists=false`、`revision=null`、默认 values 和 `library` 空状态；不创建配置、目录、库、状态或日志。配置存在但无效时返回 422，`{error}` 只说明具体校验问题，不回传文件内容。

### PUT /api/admin/settings

body `{revision: string, patch: object}`，返回重新读取的 `SettingsView`。`revision` 必须绑定服务实际解析的那一份原始配置字节。只允许更新 `defaultHarness`、已注册 harness 的 `harnesses.<name>` 设置、`paths.library`、`paths.opencodeConfig`、`logging`、`environment`、`executionEnvironment`；其他 `paths.*`、未知字段和未注册 harness 返回 400。patch 与现有配置深度合并，未提交字段保留。脱敏字段必须省略而不是回传 null 或 `***` 占位。校验复用现有 `Config`、Harness 的 `configSchema`／`validateConfig`、`HarnessConfig` 固定字段（含 `gateway`）和 `EnvironmentPolicy`；native 的 `model` 与 `gateway` 均必需，并拒绝非法 gateway URL／未知键、非正有限 `requestTimeout`、未知工具名等语义错误，不启动 Runtime、进程或 HTTP 探测。`harnesses.<name>` 接受该 harness 已注册的 transport 选项和固定字段 `executable`／`model`／`gateway`；旧 `baseUrl`／`apiKeyEnv` 不是可写设置，提交即返回 400，已加载配置中的同类字段也按不支持字段处理，不做静默迁移。`config_file` 仅 Native 作为固定字段通过 `harnesses.native` 写入；OpenCode 使用 `paths.opencodeConfig`。Native 保存时按配置目录锚定相对 `config_file`，读取 JSON object 并与 `harnesses.native` 的 transport 选项合并后调用同一个 `NativeHarness.validateConfig`；文件缺失、目录、非 UTF-8、非 JSON object、非法 `requestTimeout`／`allowedTools`／未知键返回 422。`executable` 保存时复用 Native 的存在性与可执行位解析，不启动进程。`database`／`alwaysOnFile`／`workDirectory`／`environment` 不通过 harness 设置写入，未注册选项一律返回 400；已加载的 native `environment`／`workDirectory` 不属于 harness 设置，使用专用 mappings。错误给出字段位置，不回显用户值。`defaultHarness` 必须指向已注册且已配置的 harness。请求 `revision` 与当前绑定不一致时直接 409，不会用旧内容生成新 revision 的表单。保存后配置影响后续 CLI／Agent 调用，不改变已运行进程的环境。

仅当 patch 触及 `paths.library` 或 `paths.opencodeConfig` 时才校验库／原生配置的路径互斥与路径变更；未配置库（`paths.library=null`）时仍允许保存 harness model、`logging`、`environment` 等通用设置且不创建库。显式把已有库改为 null 返回 422；库已为 null 时只改 `paths.opencodeConfig` 可以保存。修复库路径只要求新目标安全且新旧路径不重叠，不要求旧库是专用目录或非 symlink，也不修改、清理或访问旧库原件；但修改 `paths.library` 原文时即使别名解析到同一库，也按新目标重新校验 symlink／专用目录，仅修改 nativeConfig 不触发该库路径校验。库初始化／重置等库操作仍严格要求已配置且安全的库。

配置归属：`defaultHarness` 只表示产品选择；`harnesses.<name>` 是该产品为所选 adapter 私有的设置；`executionEnvironment` 与 `environment.common`／`environment.<harness>` 属于可复用的执行系统；`logging`、库路径（`paths.library`）和运行状态属于 OpenLibr 自身业务设置。`agent`／`promptMode`／`permissions` 是底层 native 接线与权限，不是应用角色选择；普通设置表单不再提交这些字段，但保存其他字段时已有值必须保留。`paths.opencodeConfig` 仅是 OpenCode 的原生配置映射，其他 harness 没有对应映射，不能套用到其他 adapter。

库或原生配置路径变化时拒绝 symlink（包括已存在目录的 symlink 祖先）、非专用目录、与旧库重叠，以及与配置、state、logs、临时／产物目录、OpenCode 数据库、原生配置或认证资源的路径重叠。原生配置不能落在库内，库也不能落在原生配置路径内。保存成功后 monitor 立即切换到新配置和新库，并清除所有旧 snapshot、图、HEAD 和历史缓存；旧 snapshot id 返回 409，不能继续取用旧库正文。

### POST /api/admin/config

body `{revision: null}`；仅当配置不存在时按 `Config.defaults()` 显式创建，返回 `SettingsView`。配置已存在返回 409；无效配置不会被覆盖。省略 `revision` 等同 null；其他值返回 400。

### GET /api/admin/checks

`{checks: [{name: string, status: "ready"|"missing"|"unsupported"|"unavailable", detail: string}]}`。运行时／harness 检查只针对当前 `defaultHarness`：始终保留 Python、Git、bwrap、执行环境、沙箱路径和配置／库／state／logs／临时／产物路径等通用检查；不构建或启动 Agent，不发送模型请求。所选 harness 未注册时返回 `harness.<name>` unavailable 并说明未注册，不静默探测其他 harness。选中 opencode 时使用其真实可执行文件版本探测，版本必须匹配 Harness 声明的受支持版本，其他版本返回 unsupported，ready 时 detail 明确说明未做模型请求；同时保留 `sandbox.nativeConfig`／`sandbox.model` 的 OpenCode 语义。选中 native 时不探测 OpenCode 可执行文件，也不产生 `harness.opencode`、`sandbox.nativeConfig` 或 `sandbox.model`；native 不使用名为 `native` 的二进制探测，而是检查真实 Python／HTTP worker 资源、`HarnessConfig` 固定字段（`model` 与 `gateway` 均必需，以及 `requestTimeout`、`allowedTools` 等）和 `gateway.api_key_env` 的有效非空环境值。native 的 `config_file` 与保存共用同一读取／合并／`NativeHarness.validateConfig` 入口；配置的 interpreter 复用构造期的存在性、可执行位和资源探测，解析或探测失败返回 unavailable。环境值按 runtime 顺序计算最终结果：host 仅继承 `inheritEnvironment` 白名单，随后 harness 设置环境，再由 `environment.common`／`environment.<harness>` 覆盖；空值不会回退到更低层或 host，只检查最终值是否存在且非空，不返回或记录凭据内容。native 缺少必需设置或有效 key 环境值返回 missing，设置无效或 worker 资源缺失返回 unavailable，全部满足才返回 ready。缺失程序的静态就绪不代表模型可用。

### GET /api/admin/models?harness=opencode

`{harness: string, available: boolean, models: string[], reason: string|null}`。模型查询统一经由上游 `Harness.listModels()`，与 Agent 构造使用同一套模型发现，不保留 LibView 自己的命令执行或输出过滤。所有已注册 harness 都适用：OpenCode 和一般 harness 的模型字符串为 `provider/name`，Native 因 provider 固定为 `native` 而直接返回配置的模型 id（`name`）。使用当前配置的 environment overrides、原生配置定位和已配置模型（OpenCode gateway overlay 需要 config 模型），但不读取认证正文。查询结果为空时 `available=false`；发现失败时 `available=false`，`reason` 只给脱敏后的异常类别，不返回 harness stderr。OpenCode 对非法输出 fail-closed（不会静默过滤 malformed 行）。不硬编码 provider／模型清单。`model=null` 表示使用原生默认模型；沙箱模式下仍需显式模型或可读 `paths.opencodeConfig`，由 checks 报告。手工填写原生模型标识不受本接口结果限制。

### POST /api/admin/library/initialize

body `{revision: string}`，返回核心初始化结果 `{path, status: "initialized", counts: {facts: 0, derived: 0, tags: 0}, git: false}` 并附加 `settings: SettingsView`。在配置锁下重新读取并匹配 revision，再取得运行状态维护锁，再调用 OpenLibr `KnowledgeLibrary.initialize`。拒绝任意 `path` 字段和未知字段。已有库、非专用目录、运行锁或 checkpoint 返回 409；不创建 Git 提交，不启动 Agent。

### POST /api/admin/library/reset

body `{revision: string, confirmation: string}`，返回 `{path, status: "reset", counts, git: false, settings: SettingsView}`。`confirmation` 必须等于绑定配置解析后的当前库完整路径，否则返回 400；拒绝任意 `path` 字段和未知字段。在配置锁下匹配 revision，取得运行状态维护锁，再调用 OpenLibr `KnowledgeLibrary.reset`。重置删除旧三份 JSONL 和库自身 Git 历史后重建空库，不删除配置、state、logs、会话或认证资源；失败如实返回实际错误与现场，不宣称已恢复旧库。

## 生命周期与实现约定

- snapshot 必须是服务内有界缓存中的同一来源；服务重启／过期返回 409，前端刷新 overview 后再请求。
- 数据首次加载、无记录、错误、过期、暂停均需显式呈现。轮询只针对可见页面，未变化来源复用缓存。
- 同步 Python API 可被 FastAPI 线程池调用，缓存需锁保护。
- 后端默认监听 0.0.0.0:8765，本机通过 127.0.0.1:8765、其他电脑通过服务器 IP:8765 访问。开发前端为 127.0.0.1:5173；Vite 将 /api 代理至本机后端。
- 运行命令为 `libview --config /path/config.json --port 8765`；可通过 `--host 127.0.0.1` 仅监听回环地址。生产静态文件默认定位 `libview/frontend/dist`，允许启动参数 --frontend-dist。
- OpenLibr 新接口：`RunLog.readSnapshot(path) -> dict | None`（不存在返回 None，坏文件／digest／版本错误抛 RunCheckpointConflict，不创建文件）；`KnowledgeLibrary.compareContents(before, after, *, visible=None) -> list[dict]`（复用历史变更，kind=experience/tag，change=created/updated/deleted）。后端负责映射为展示 Change。
