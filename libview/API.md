# LibView v1 HTTP 展示契约

内部前后端共享契约，承接 DESIGN.md。所有返回为 JSON；不改变 OpenLibr CLI 的 YAML 格式。观测查询为只读 GET，不接受任意文件路径；配置与库管理使用显式写入口。时间为 ISO8601，耗时单位秒。错误为 `{ "error": "具体原因" }`；未知字段用 null，不伪装成成功或零。分页使用 `offset`（默认 0）、`limit`（默认 30，最高 100），统一返回 `items, total, offset, limit`。

## 公共类型

- `Source`: `{config, state, library, logs}` 路径字符串或 null，只返回这些位置，不返回原生配置或认证。
- `Issue`: 普通字符串。
- `Liveness`: `{status: "running"|"stopped"|"unknown", pid: number|null, evidence: string, lockHeld: boolean|null}`。
- `Run`: `{runId: string, operation: string|null, status: string|null, activity: string|null, action: string|null, startedAt: string|null, updatedAt: string|null, endedAt: string|null, reason: object|null, current: object|null, progress: object, checkpointPresent: boolean, historical: boolean}`。current 只包含 itemId、invocationId、processingStage、runtimeStatus、三个 StartedAt/EnteredAt、`elapsed: {state, action, item}`、complete 等观测字段，不含提示词／回执／提交正文。
- `Stage`: `{id, label, description, actions: string[], status: "pending"|"active"|"completed"|"stopped", enteredAt: string|null, endedAt: string|null}`。五个更新状态；ask/chat 或不可判断时数组可为空。完成需日志证据。
- `Event`: `{timestamp, event, trigger: string|null, activity: string|null, action: string|null, itemId: string|null, invocationId: string|null, level, message}`，最近优先。
- `Resource`: `{id: string, kind: "fact"|"derived"|"tag", title: string, fields: object}`。fields 是对应资源的展示字段；经验至少 title/cue/conclusion/tagAsso，tagAsso 为 `{tag: id, name, relation, reason}[]`；事实的 environment/background/process/results、派生 desc 通过现有公开属性获取；results 为 `{statement, references}[]`。标签 fields 含 name、members（经验 id 数组）、relations（`{experience, relation, reason}[]`），保留关联理由变更。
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

`{snapshotId, nodes: [{id, kind, title}], links: [{source: experienceId, target: tagId, relation, reason}], total: number, truncated: boolean}`。nodes 按 offset/limit 分页，标签与经验稳定交错排序；focus 节点置首。links 为至少一端在该页的候选边，每条边归属于其较早端点所在页，仅返回一次，防止跨页关系丢失。前端累计节点和候选边后，只画两个端点均已加载的边。focus 表示所选节点的一跳邻域；total 为候选节点总数，范围截断需标明。可选 `version=COMMIT` 查询历史图，并返回由该版本派生的 snapshotId。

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

`{configPath: string, exists: boolean, revision: string|null, values: object, redactedFields: string[], harnesses: [{name: string, description: string}], library: {path: string|null, exists: boolean, counts: {facts, derived, tags}|null, git: boolean, checkpointPresent: boolean}, writable: boolean, blockedReason: string|null}`。

`values` 是经 `Config.defaults()` 合并和校验后的配置投影。所有 `environment.*.*` 值以及名称含 token、secret、password、credential、api/access/private key、authorization 的字段均返回 null，并在 `redactedFields` 列出点分路径；不返回原生认证或 provider 配置。`harnesses` 只来自实际注册的 descriptor。`library.exists` 表示已有至少一个知识 JSONL 文件或库自身 `.git`，不是“目录存在”：仅含 `.openlibr.lock` 或空目录为 false，可初始化；三份空 JSONL 为 true，不能覆盖；损坏 JSONL 仍为 true 且 `counts=null`，可安全 reset。非目录、含库外条目或 symlink 的非法资源不会被伪装成可初始化的不存在状态，此时 `writable=false` 并在 `blockedReason` 说明。`library.counts` 使用 OpenLibr 严格解析，库不存在或不可解析时为 null。`git` 表示库自身 Git 是否存在。`checkpointPresent` 表示保留的运行 checkpoint。`writable=false` 时 `blockedReason` 说明运行锁、checkpoint、无效状态、路径或目录权限原因。

### GET /api/admin/settings

返回 `SettingsView`。配置不存在时返回 200、`exists=false`、`revision=null`、默认 values 和 `library` 空状态；不创建配置、目录、库、状态或日志。配置存在但无效时返回 422，`{error}` 只说明具体校验问题，不回传文件内容。

### PUT /api/admin/settings

body `{revision: string, patch: object}`，返回重新读取的 `SettingsView`。`revision` 必须绑定服务实际解析的那一份原始配置字节。只允许更新 `defaultHarness`、已注册 harness 的 `harnesses.<name>` 设置、`paths.library`、`paths.opencodeConfig`、`logging`、`environment`、`executionEnvironment`；其他 `paths.*`、未知字段和未注册 harness 返回 400。patch 与现有配置深度合并，未提交字段保留。脱敏字段必须省略而不是回传 null 或 `***` 占位。校验复用现有 `Config`、harness descriptor、`OpenCodeConfig` 和 `EnvironmentPolicy`；错误给出字段位置，不回显用户值。`defaultHarness` 必须指向已注册且已配置的 harness。请求 `revision` 与当前绑定不一致时直接 409，不会用旧内容生成新 revision 的表单。保存后配置影响后续 CLI／Agent 调用，不改变已运行进程的环境。

库或原生配置路径变化时拒绝 symlink（包括已存在目录的 symlink 祖先）、非专用目录、与旧库重叠，以及与配置、state、logs、临时／产物目录、OpenCode 数据库、原生配置或认证资源的路径重叠。原生配置不能落在库内，库也不能落在原生配置路径内。保存成功后 monitor 立即切换到新配置和新库，并清除所有旧 snapshot、图、HEAD 和历史缓存；旧 snapshot id 返回 409，不能继续取用旧库正文。

### POST /api/admin/config

body `{revision: null}`；仅当配置不存在时按 `Config.defaults()` 显式创建，返回 `SettingsView`。配置已存在返回 409；无效配置不会被覆盖。省略 `revision` 等同 null；其他值返回 400。

### GET /api/admin/checks

`{checks: [{name: string, status: "ready"|"missing"|"unsupported"|"unavailable", detail: string}]}`。静态检查当前 Python、Git、已注册 harness 可执行文件版本、bwrap、执行环境配置、原生 OpenCode 配置资源、沙箱模型绑定和配置／库／state／logs／临时／产物路径；不构建或启动 Agent，不发送模型请求。harness 版本必须匹配 descriptor 声明的受支持版本，其他版本返回 unsupported；版本为 ready 时 detail 明确说明未做模型请求。`sandbox.nativeConfig` 对 `paths.opencodeConfig` 检查缺失、symlink、非普通文件和不可读权限；`sandbox.model` 在沙箱且 model 为 null 且没有可读原生配置时返回 unsupported／unavailable。缺失程序的静态就绪不代表模型可用。

### GET /api/admin/models?harness=opencode

`{harness: string, available: boolean, models: string[], reason: string|null}`。对具备原生查询的 harness 用固定命令 `opencode models` 有界执行；使用当前配置的 environment overrides 与 `OPENCODE_CONFIG` 原生配置定位，但不读取认证正文。stdout 只提取合法 `provider/model` 标识，stderr 不原样返回。失败、超时、程序缺失或不支持原生查询时 `available=false`，`reason` 为具体非敏感原因。不硬编码 provider／模型清单。`model=null` 表示使用原生默认模型；沙箱模式下仍需显式模型或可读 `paths.opencodeConfig`，由 checks 报告。手工填写原生模型标识不受本接口结果限制。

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
