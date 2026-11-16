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

管理实现归属：HTTP 入口仍只有 `AdminService`。`libview.admin` 包内由 `ConfigurationState` 读取绑定配置并失效 monitor 缓存，`SettingsProjector`／`Redaction` 生成设置视图，`ConfigurationEditor` 校验并保存 patch，`HarnessSettings`／`HarnessCatalog` 消费 Harness 契约，`ChecksService`／`VersionProbe`／`PathProbe` 生成静态检查，`LibraryInspector`／`LibraryPathPolicy`／`LibraryLifecycle` 负责库视图、路径保护和生命周期，`PathSafety` 统一路径规则。`HarnessSettings.validateValues` 返回已验证的静态 AgentConfig 供版本／环境检查，不创建 Agent，也不新增协议。这些协作者只消费公开 Config／RunLog／KnowledgeLibrary 入口和已注册 Harness 契约，不按产品名分支；`AdminService` 只编排公开方法。任一已配置 adapter 装配或保护根解析失败时，相关路径保存和库路径校验失败关闭；checks 对当前 `defaultHarness` 的装配、执行策略和保护根解析同样失败关闭。

所有管理写请求必须使用 `Content-Type: application/json`，body 为 JSON 对象；非 JSON 返回 415，非法 JSON 返回 400。浏览器写入必须同源：跨源 `Origin`，或 `Sec-Fetch-Site` 不是 `same-origin`／`none`，返回 403。服务绑定一个配置，浏览器不能通过请求替换该配置路径。管理写入与 CLI 共用配置、运行状态和库锁；遇运行锁、保留 checkpoint 或无法安全读取的状态返回 409。外部改写导致 `revision` 不符也返回 409。错误正文不包含用户提交值、原生配置或认证材料。

`SettingsView` 为：

`{configPath: string, exists: boolean, revision: string|null, values: object, redactedFields: string[], harnesses: [{name: string, description: string}], library: {path: string|null, exists: boolean, counts: {facts, derived, tags}|null, git: boolean, checkpointPresent: boolean, writable: boolean, blockedReason: string|null}, writable: boolean, blockedReason: string|null}`。

`values` 是经 `Config.defaults()` 合并和校验后的配置投影。所有 `environment.*.*` 值、已加载的 `harnesses.<name>.environment.*` 值以及名称含 token、secret、password、credential、api/access/private key、authorization 的字段均返回 null，并在 `redactedFields` 列出点分路径；即使环境变量名本身中性（例如 `CUSTOM_BEARER`）也按环境值脱敏，嵌套 JSON 列表中的 credential-like 字段同样脱敏。不返回原生认证或 provider 配置。`harnesses` 只来自实际注册的 Harness。`library.exists` 表示已有至少一个知识 JSONL 文件或库自身 `.git`，不是“目录存在”：仅含 `.openlibr.lock` 或空目录为 false，可初始化；三份空 JSONL 为 true，不能覆盖；损坏 JSONL 仍为 true 且 `counts=null`，可安全 reset。非目录、含库外条目或 symlink 的非法资源不会被伪装成可初始化的不存在状态，此时 `library.writable=false` 并在 `library.blockedReason` 说明。`library.counts` 使用 OpenLibr 严格解析，库不存在或不可解析时为 null。`git` 表示库自身 Git 是否存在。`checkpointPresent` 表示保留的运行 checkpoint。顶层 `writable`／`blockedReason` 只描述配置文件是否可写及其全局阻止原因（无效运行状态、保留 checkpoint、运行锁、配置目录权限）；`library.writable`／`blockedReason` 描述库操作能力，继承全局阻止并叠加库自身问题，`path=null` 时为 false 并说明需要配置库路径。坏库不会阻止 runtime 配置修复或库路径修复。

### GET /api/admin/settings

返回 `SettingsView`。配置不存在时返回 200、`exists=false`、`revision=null`、默认 values 和 `library` 空状态；不创建配置、目录、库、状态或日志。配置存在但无效时返回 422，`{error}` 只说明具体校验问题，不回传文件内容。

### PUT /api/admin/settings

body `{revision: string, patch: object}`，返回重新读取的 `SettingsView`。`revision` 必须绑定服务实际解析的那一份原始配置字节。只允许更新 `defaultHarness`、已注册 harness 的 `harnesses.<name>` 设置、`paths.library`、各 adapter 通过 `pathSettings()` 声明的 `paths.*`、`logging`、`environment`、`executionEnvironment`；其他 `paths.*`、未知字段和未注册 harness 返回 400。patch 与现有配置深度合并，未提交字段保留。脱敏字段必须省略而不是回传 null 或 `***` 占位。校验复用现有 `Config`、Harness 的 `configSchema`、`requiredSettings`、`validateInstallation(cfg)`（统一静态校验，内部按 cfg.harness.impl 分派 validateConfig、受保护 `_validateFixedConfig`、config_file／executable／执行策略检查）、`HarnessConfig` 固定字段（含 `gateway`）和 `EnvironmentPolicy`；所有已注册 adapter 走同一通用入口，不按产品名分支。保存时把已计算的 `EnvironmentPolicy` 写入候选 AgentConfig，再对当前 `defaultHarness` 及被修改 harness 调用同一 `validateInstallation(cfg)`，与 checks 使用同一契约；路径越界（未知／未授权 `paths.*`、与配置／state／日志／临时／产物或保护根重叠等）先按 400 拒绝，通过路径检查后，显式 `config_file` 非普通文件、显式 `executable` 不存在等安装缺失按 422 返回。`harnesses.<name>` 接受该 harness 已注册的 transport 选项和固定字段 `executable`／`model`／`gateway`／`config_file`；旧 `baseUrl`／`apiKeyEnv` 不是可写设置，提交即返回 400，已加载配置中的同类字段也按不支持字段处理，不做静默迁移。`config_file` 是 `HarnessConfig` 固定字段；`Harness.validateInstallation(cfg)` 统一校验该文件，内部按 `cfg.harness.impl` 分派 adapter 的 `validateConfigFile`，按配置目录锚定、读取和合并安装文件，缺文件、目录、非 UTF-8、非 JSON object 或非法选项返回 422，具体格式由 adapter 定义。`executable` 保存时由同一 `validateInstallation(cfg)` 校验，不启动模型请求。`database`／`alwaysOnFile`／`workDirectory`／`environment` 不通过 harness 设置写入，未注册选项一律返回 400；已加载的 `environment`／`workDirectory` 不属于 harness 设置，使用专用 mappings。错误给出字段位置，不回显用户值。`defaultHarness` 必须指向已注册且已配置的 harness。请求 `revision` 与当前绑定不一致时直接 409，不会用旧内容生成新 revision 的表单。保存后配置影响后续 CLI／Agent 调用，不改变已运行进程的环境。

仅当 patch 触及 `paths.library` 或任一 adapter 声明的 `paths.*` 时才校验库／配置路径的互斥与路径变更；未配置库（`paths.library=null`）时仍允许保存 harness model、`logging`、`environment` 等通用设置且不创建库。显式把已有库改为 null 返回 422；库已为 null 时只改 adapter 路径映射可以保存。修复库路径只要求新目标安全且新旧路径不重叠，不要求旧库是专用目录或非 symlink，也不修改、清理或访问旧库原件；但修改 `paths.library` 原文时即使别名解析到同一库，也按新目标重新校验 symlink／专用目录，仅修改 adapter 配置路径不触发该库路径校验。库初始化／重置等库操作仍严格要求已配置且安全的库。

配置归属：`defaultHarness` 只表示产品选择；`harnesses.<name>` 是该产品为所选 adapter 私有的设置；`executionEnvironment` 与 `environment.common`／`environment.<harness>` 属于可复用的执行系统；`logging`、库路径（`paths.library`）和运行状态属于 OpenLibr 自身业务设置。`agent`／`promptMode`／`permissions` 是底层 adapter 接线与权限，不是应用角色选择；普通设置表单不再提交这些字段，但保存其他字段时已有值必须保留。adapter 声明的 `paths` 映射只适用于声明它的 adapter；LibView 从 `pathSettings()`／`configPathSettings()` 取得可编辑项和配置路径，不硬编码产品或映射名。

库或配置路径变化时拒绝 symlink（包括已存在目录的 symlink 祖先）、非专用目录、与旧库重叠，以及与配置、state、logs、临时／产物目录和各 adapter `protectedPaths(cfg, *, environment)` 声明的 config／database／auth 资源的路径重叠；`environment` 为 root common 与所选 harness 环境合并后的完整装配环境，任一已配置 adapter 无法装配时保存失败关闭。配置路径不能落在库内，库也不能落在配置路径内。保存成功后 monitor 立即切换到新配置和新库，并清除所有旧 snapshot、图、HEAD 和历史缓存；旧 snapshot id 返回 409，不能继续取用旧库正文。

### POST /api/admin/config

body `{revision: null}`；仅当配置不存在时按 `Config.defaults()` 显式创建，返回 `SettingsView`。配置已存在返回 409；无效配置不会被覆盖。省略 `revision` 等同 null；其他值返回 400。

### GET /api/admin/checks

`{checks: [{name: string, status: "ready"|"missing"|"unsupported"|"unavailable", detail: string}]}`。运行时／harness 检查只针对当前 `defaultHarness`：始终保留 Python、Git、bwrap、执行环境、沙箱路径和配置／库／state／logs／临时／产物路径等通用检查；不构建或启动 Agent，不发送模型请求。所选 harness 未注册时返回 `harness.<name>` unavailable 并说明未注册，不静默探测其他 harness。所有已注册 adapter 使用同一组通用检查：`requiredSettings()` 缺少必需设置返回 missing；`validateInstallation(cfg)` 统一静态校验失败返回 unavailable；`Harness.prepare` 或 adapter `_configure` 失败返回 unavailable；`protectedPaths(cfg, *, environment)` 解析失败返回 unavailable，checks 与保存、库路径保护共用同一保护根契约，不把未解析成功的 adapter 报 ready；`prerequisitePaths()` 声明的命名安装资源缺失返回 unavailable；`gateway` 要求显式 model，声明 `api_key_env` 时按运行时环境顺序检查最终非空值，缺失返回 missing。仅当配置了 `executable` 时才做可执行文件版本探测，版本来源为 adapter 的 `supportedVersion`（`None` 表示不约束，不从 docstring 猜测）；探测使用同一 root+harness PATH 环境，不回退宿主 PATH；ready 时 detail 明确说明未做模型请求。涉及库／配置路径的保存也会在任一已配置 adapter 无法装配时失败关闭。`harness.<name>.configFile` 通用报告该 adapter 装配出的配置文件的 unsupported／missing／unavailable／ready 状态，并通过 `configPathSettings()` 识别原始配置路径的 symlink。`sandbox.model` 仅在 sandbox 模式出现：显式 model 为 ready；adapter 将 model 列为必需设置时为 missing；可读的配置文件可提供默认模型时为 ready；否则为 unsupported／unavailable。环境值按 runtime 顺序计算最终结果：host 仅继承 `inheritEnvironment` 白名单，随后 harness 设置环境，再由 `environment.common`／`environment.<harness>` 覆盖；空值不会回退到更低层或 host，只检查最终值是否存在且非空，不返回或记录凭据内容。缺失程序的静态就绪不代表模型可用。

### GET /api/admin/models?harness=opencode

`{harness: string, available: boolean, models: string[], reason: string|null}`。模型查询统一经由上游 `Harness.listModels()`，与 Agent 构造使用同一套模型发现，不保留 LibView 自己的命令执行或输出过滤。所有已注册 harness 都适用：展示字符串由各 adapter 的 `formatModel()` 决定，默认 `provider/name`；Native 因 provider 固定为 `native` 而由自己的适配器返回模型 id。使用当前配置的 environment overrides、原生配置定位和已配置模型，但不读取认证正文。查询结果为空时 `available=false`；发现失败时 `available=false`，`reason` 只给脱敏后的异常类别，不返回 harness stderr。adapter 对非法输出 fail-closed（不会静默过滤 malformed 行）。不硬编码 provider／模型清单。`model=null` 表示使用原生默认模型；沙箱模式下仍需显式模型或可读的原生配置文件，由 checks 报告。手工填写原生模型标识不受本接口结果限制。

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
