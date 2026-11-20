# LibView

OpenLibr 的本机监控与管理应用。观测页面保持只读；设置区按所有权拆成 Agent 配置与 OpenLibr 配置两个独立页面，通过显式写接口分别管理 Agent 自有配置、模型缓存、上下文目录和 OpenLibr 业务配置／知识库生命周期。前端与后端独立运行，Python 后端直接依赖 OpenLibr 的公开配置、图、快照和历史能力。

## 功能

- **运行现场**：统一只读位置图覆盖更新／整理、检索和通用调用；图下展示当前动作、实际对象、已知耗时和运行记录。历史运行使用独立页内视图。
- **修改**：本轮已确认修改与未提交工作区差异分开，查看对象和字段前后值。
- **资源浏览**：默认资源列表，可切换标签—经验二分图；支持邻域、关系理由、资源阅读和历史版本。阅读后可返回原列表或关系图。
- **版本历史**：知识库自身的提交列表、父版本、结构化变更与文本 diff；明确打开某个提交后进入阅读视图。
- **网络与进程**：实际运行所有权、关联进程、TCP/TCP6 连接、宿主机网卡计数及速率。
- **Agent 配置**：编辑 Agent 自有 `provider_config`（gateway、api_key、models）与模型发现，展示并刷新 `models.json` 缓存和上下文目录，并显示 Agent 独立静态检查；harness 由 OpenLibr 配置选择，Agent 页不切换 harness。
- **OpenLibr 配置**：编辑 `harness`、业务路径、日志和默认 model，harness 选项来自已注册 adapter，模型选项来自 Agent 缓存；静态应用检查；初始化空库或按完整路径确认后删除旧库并重新初始化。

中文界面，全站共用顶栏、视觉规则和两级横向导航，按“运行／知识库／设置”组织工作区。知识关系图支持缩放，窄屏位置图支持局部横向平移及自动定位。支持暂停和手动刷新。活跃运行约每 2 秒采样，空闲约每 8 秒采样；切到浏览器后台时暂停轮询。服务断连保留旧数据并明确标记过期。管理页不轮询覆盖正在编辑的草稿。

## 安装与启动

需要 Bash、Python 3.11+、Node.js 18／20／22+、npm、Git。Node.js 只用于安装和构建，不参与服务运行；浏览器运行支持当前 Firefox ESR 与稳定版。进程与网络观测优先支持 Linux；其他平台的锁所有权观测可能不可用。

LibView 与 OpenLibr 共用当前 Python 环境，不另建项目虚拟环境。以下命令从 **OpenLibr 仓库根目录** 执行：

```bash
./scripts/setup.sh --component all
libview
```

安装脚本先检查 Python 版本和 pip、Node.js 版本、npm、Git、项目文件，然后安装 Python 依赖、按锁文件安装前端依赖并构建，最后验证启动命令。任何步骤失败会以非零状态退出，不启动服务；安装完成后日常只需要执行 `libview`。

仅检查环境、不安装：

```bash
./scripts/setup.sh --component all --check
```

统一英文交互入口见 [安装管理说明](../README.md#installation-manager)，直接运行默认管理 OpenLibr 和 LibView 两者。默认使用当前 PATH 中的 `python`（找不到时使用 `python3`），可传 `--python /path/to/python` 或设置 `PYTHON`。两者均未安装时自动安装，已有安装时显示当前与上次安装的 commit 关系，选择更新、重装或卸载，并在更新／重装时补装缺失的组件。已有 OpenLibr 时可用 `--component libview` 只管理 LibView；缺少 OpenLibr 时会先安装它。脚本不创建虚拟环境，不自动使用 sudo；OpenLibr 按需接入 shell PATH，LibView 命令不在 PATH 时打印实际启动路径。

打开 **http://127.0.0.1:8765**。默认读取 `~/.config/openlibr/config.json`；目录或配置不存在时显示正常的“暂无 OpenLibr 数据”，不报错、不自动创建它。可在“设置与管理”页显式创建默认配置。配置出现后会在后续采样中自动识别；已配置但尚无知识文件、日志或 state 时也按空库／无记录展示。损坏、不可读或无效的配置仍显示具体问题。

默认只监听 `127.0.0.1:8765`，作为本地管理面使用，不做远程认证或多用户授权；Provider 的 `api_key` 按当前产品决定以可编辑明文返回。需要其他机器访问时必须显式传 `--host`（例如 `libview --host 0.0.0.0`）并自行提供网络边界保护，不能把默认端口直接暴露到不可信网络。

监控其他配置：

```bash
libview --config /absolute/path/to/config.json --port 8765
```

这里指定的是 **OpenLibr 配置文件**，状态、知识库、日志的位置读取自其中的路径值，不要求与源码放在一起。一个 LibView 服务监控一份配置；OpenLibr CLI 可在另一个终端照常运行。

已安装的 `libview` 命令也可在其他目录调用，须让当前 Python 环境的命令目录位于 PATH。关系图布局由 Python 后端计算并缓存；Node.js 只在安装时构建前端，不参与运行时。前端默认定位到本仓库 `libview/frontend/dist`；移动构建产物或非 editable 安装时显式传 `--frontend-dist /path/to/dist`。`node_modules`、构建产物均不纳入源码。

### 卸载

先结束运行中的 LibView（前台服务用 Ctrl+C），再执行：

```bash
./scripts/setup.sh --component libview --action uninstall
```

卸载当前 Python 环境中的 `libview` 包，清理本项目的前端依赖、构建／覆盖率／Vite 目录和后端打包元数据。保留 OpenLibr、共享 Python 依赖、源码、配置、知识库、日志和 checkpoint。无需 Node.js 或 npm 也可卸载；重复卸载可安全清理残留输出。

加上 `--check` 只检查并列出卸载范围。完整卸载两者使用 `./scripts/setup.sh --component all --action uninstall`。若安装时指定了 Python，卸载也用同一 `--python /path/to/python`；脚本只处理所选环境，不搜索其他环境中的安装。统一入口可从其他工作目录通过绝对路径执行。

### 前端开发

后端照常启动，另一个终端执行：

```bash
npm --prefix libview/frontend run dev -- --host 127.0.0.1
```

打开 **http://127.0.0.1:5173**；Vite 将 `/api` 转发到 `127.0.0.1:8765`。开发入口不会直接访问配置文件或 Python 对象。

## 如何理解界面

### 状态地图

一张图包含三条路线：`add`／`merge` 的五状态更新流程、`ask` 的回溯检索、`chat` 的会话执行。图始终跟随所查看运行的真实位置，节点只表达位置，不作为详情按钮。当前工作在图下固定区域展示，记录区通过明确的下拉筛选切换状态范围。图没有节点选择侧栏，也不通过点击节点重排页面。

没有运行时，地图仍然可见，起点高亮为“未运行”；页面只显示参考地图与“未运行”起点，不填充未知入口、未知位置或空卡片。加载或读取失败时保留参考地图并显示相应情况，不把观测失败说成未运行。未取得运行观测的业务节点只作路线参考，不显示虚构的执行状态或进入时间。

停止、历史、活性未知、暂停或旧数据保持静态位置与最后确认耗时。实际 finalizing 定位到“收尾中”，只有 succeeded 才显示“已完成”；失败与取消留在原位置。ask 定位回溯检索、chat 定位会话执行，均不借用更新流程的位置或质疑计数。

更新收尾的运行边界按实际 processingStage 显示“准备提交／提交中／确认版本”，失败时留在相应收尾位置。补提交重试直接显示提交和确认阶段。状态行与运行记录显示同一真实阶段。

运行已建立但尚未进入业务 activity 时，起点显示“启动中”或最后确认的“启动位置”；该阶段失败则保留起点并标明结果。chat 支持装配上下文、执行中、已收到结果三个实际动作。没有实际当前对象时不展示对象字段或对象耗时。

图与当前工作之后按状态展示实际工作：创建了哪些经验、应用了哪些标签、质疑判断与新增待查事实、内容修改及收尾结果。无净变化明确写“未修改”，不把原始发布日志当作工作。默认查看全部已有状态，也可筛选单个状态；没有记录时不显示空工作块。“已完成”来自程序确认，而非模型自行声称。工作列表最多显示最近 200 条业务记录，日志中的技术发布不会挤掉业务条目。页面不提供原始诊断或顶栏诊断入口。

“运行历史”页内视图提供分页列表，查看历史后可明确返回当前。知识库导航提供资源浏览、修改与版本历史。

### 刷新频率

浏览器轮询只读 HTTP 接口，不调用模型；切到后台或手动暂停后停止周期请求。各视图的周期为：

| 数据 | 自动刷新 |
| --- | --- |
| 总览、当前阶段与活性 | 执行中约 2 秒；空闲／暂无配置约 8 秒 |
| 网络与进程页 | 约 5 秒；确认无配置后暂停该页采样，等待总览识别配置 |
| 修改页 | 执行中约 10 秒，空闲约 20 秒；snapshotId 变化时另行立即请求 |
| Git 历史页 | 提交列表约 20 秒；选中提交的详情按需读取 |
| 知识网络页 | 当前执行期间约 30 秒；snapshotId 变化或交互时立即查询，历史图不周期刷新 |
| 最近运行列表 | 进入运行现场读取最近 30 条，在运行历史视图翻页；翻页、窗口重新聚焦或手动刷新时重读 |
| 设置与管理页 | 不周期刷新；进入、手动重读以及保存／创建／库操作后刷新配置和受影响的监控查询 |

只有已打开视图请求其详情；顶部总览保持采样。点击“刷新”可立即读取。上述是请求间隔，不是状态变化后的精确实时延迟保证。

### 设置与管理

设置导航分成两个独立页面，使用不同后端服务和不同配置文件：

- **Agent 配置**（`#/agent`）：读写 Agent 自有 `~/.agents/adapter/config.json`，文档只有 `provider_config`（`gateway`、`api_key`、`models`）和 `revision`，不含 harness、`schemaVersion`、paths、environment、exec、config_file、executable 或 options；页面从顶层 Agent 视图（或 OpenLibr 设置）读取当前 harness。Provider 是否必填、是否固定 Provider ID 由 OpenLibr 所选 Harness 经 `products` DTO 声明，前端不按产品名分支；Provider 名、gateway 与 api_key 必填，model name 必填，reasoning／context_window／max_tokens 选填。展示 `models.json` 的模型列表、reasoning、发现时间和失效状态，说明模型来源只来自 Harness 发现、页面不能手工添加，reasoning 仅展示/执行参数，不参与默认 model 选择，context window 暂不提供，可显式刷新模型发现；Agent 页持续提供前往 OpenLibr 配置页选择默认模型的入口；高级配置展示 `contexts/` 目录位置。保存先写 Agent 配置文件，成功后再 best-effort 把模型缓存标记为失效；保存前若 OpenLibr 已有默认 model，则用 OpenLibr 所选 harness 解析该选择并校验 model provider 是已配置 provider 名之一，不一致返回 422 且不写 Agent 配置；配置写失败不改变缓存，缓存失效失败不回滚已发布配置，也不修改 OpenLibr 业务配置。首次 Agent 配置通过页面或 `POST /api/admin/agent` 显式创建：只提交 `provider_config`，Harness 由 OpenLibr 配置选择；后端先在文件系统之外校验候选配置并执行 `Harness.validate`、`protectedPaths(cfg, *, environment)`（环境由 LibView 显式传入），再以 0700 创建 Agent 目录并在配置锁内写入 `config.json`；未选择已注册 harness、所选 adapter 需要 Provider 却缺失、默认 model／Provider 不一致或 adapter 静态资源声明解析失败不会留下配置文件、目录或锁文件。模型缓存缺失、损坏或 stale 时 Agent 区失败关闭，显式刷新会重新发现并原子修复。配置锁被其他写入者占用时返回 409。读取端点不自动创建配置。
- **OpenLibr 配置**（`#/settings`）：读写 `~/.config/openlibr/config.json`，编辑 `harness`、业务 `paths`、`logging` 和默认 `model`；管理知识库初始化和重置。harness 下拉选项来自 Agent adapter 的 `products`，Agent 页展示的 harness 同样来自顶层 Agent 视图／OpenLibr 设置；模型下拉选项只来自 Agent 模型发现缓存，每个条目同时返回 `selector` 和展示 `label`，选择结果只保存 Harness `modelSelector()` 给出的 `selector`（默认 provider/name）到 OpenLibr 业务配置。只有补丁实际改变默认 `model` 时，后端才再次校验 Agent 配置与新鲜缓存；Agent 配置存在 ProviderConfig 时，model provider 必须是其中一个已配置 provider 名（Native 由 Agent 配置固定为 `native`，OpenCode 未配置 Provider 时使用原生配置语义），未出现在缓存中的 provider/name 或 provider/model 不一致返回 422，不会保存；只修改 `harness`、`logging` 或 `paths` 的保存不读取模型缓存，但 `harness` 必须是已注册 adapter。Agent 配置缺失、模型缓存 stale 或损坏时，页面提示前往 Agent 配置区刷新，不伪造模型选项；损坏缓存不阻止无关业务配置保存。
- **脱敏与安全**：OpenLibr `SettingsView.values` 只投影 `harness`、`model`、`paths`、`logging`，对名称含 token、secret、password、credential、api/access/private key、authorization 的字段返回 null 并在 `redactedFields` 标明；Agent 文档只有 `provider_config` 与 `revision`，其 `api_key` 是可直接编辑的 Provider 字段。两个页面的保存都只提交用户改动字段，外部 revision 变化返回 409 并保留本地草稿。
- **写入状态分区**：`settings.writable`／`blockedReason` 只表示 OpenLibr 配置文件可写性，仍受运行锁和未处理 checkpoint 限制；`library.writable`／`blockedReason` 只表示知识库操作可用性。坏库、外来条目或未配置库路径不会阻止模型、业务路径或无关应用设置的保存；知识库初始化／重置仍按库自身条件严格校验。Agent 配置保存另有自己的 `agent.writable`／`blockedReason`，不与 OpenLibr 可写性共用。
- **静态检查**：OpenLibr 区经 `/api/admin/checks` 完整显示服务端返回的 Python、Git、配置／知识库／state／日志／临时／产物路径检查；Agent 区经独立的 `/api/admin/agent/checks` 显示 Agent 配置、harness 安装资源、adapter 静态资源声明和模型缓存检查；这些声明只用于静态检查，不构成运行隔离。两者互不重复返回对方内容，也不调用模型或把 TCP 连接当作模型成功。
- **知识库**：展示实际路径、事实／派生／标签计数、Git 和 checkpoint 状态。`library.exists` 以知识文件或库自身 Git 历史为准；仅有锁文件的空目录仍按未初始化展示并允许显式初始化。未配置库路径时初始化／重置保持禁用。初始化不创建空 Git 提交。危险重置会展示目标完整路径并说明会删除三份 JSONL 和知识库 Git 历史；必须逐字输入该完整路径后按钮才可用，旧库不归档。
- 运行中、存在未处理 checkpoint、配置不可写或检测到外部 revision 冲突时，管理写入保持阻止或由后端返回 409；库自身不可操作只阻止库操作，不阻止配置保存。危险操作不自动重试。保存或库操作成功后刷新监控、图、运行和历史缓存；保存新的库路径后监控来源切换到该库。

设置页不启动／取消／恢复工作流，也不提供普通知识 CRUD 或认证配置；Provider 与 gateway 只在 Agent 配置区维护。

### “运行中”与“上次状态”不同

`state.json` 可能是失败或强制停止后保留的恢复现场。LibView 在 Linux 上核对状态锁设备号／inode 的实际持有者、PID、创建时间与进程身份，不试抢 flock。证据不足时显示未知，不凭 `status=running`、PID 存在或文件更新时间猜测。

成功后的 state 可能已经清理，总览从持久日志展示最近运行；入口类型缺失就显示未知。五状态的完成依据明确完成／推进事件，日志缺失时不把前序节点猜成完成。finalizing 是程序收尾执行描述，不是第六个业务状态；准备、提交及确认由业务入口在实际动作前发布。字段映射见 [收尾阶段与状态映射](DESIGN.md#61-收尾阶段与状态映射)。

### 图和修改来自哪份快照

- 有有效 checkpoint：图采用 `checkpoint.knowledge`；本轮修改比较 `baseKnowledge → knowledge`。
- 无 checkpoint：采集稳定的三份 JSONL，交 `KnowledgeLibrary.parseContents()` 严格解析。
- 工作区差异比较 Git HEAD 与该次观测的磁盘快照，不自动算作工作流成果。
- 有 pending 安装、采样时文件发生变化或磁盘与确认快照不同，会显示相应提示。跨文件读取检查不等于跨文件事务。
- 详情携带 snapshotId；旧快照过期返回 409，前端取得新快照后再查询。历史提交图与实时图不会混用。
- 大图按窗口加载，跨页候选边随节点累积后显示；可聚焦一个资源的一跳邻域。

### 当前可观测边界

现有日志没有可靠的“历史 runId → Git commit”映射；因此 Git 提交与运行历史分别可查，最近提交不会冒充某次运行成果。没有本轮基线时显示不可比较。

TCP 已连接不等于模型 API 请求成功；没有请求级埋点时不显示虚构的 API 健康率或延迟。网卡速率是宿主机指标，不是 OpenLibr 独占流量。权限或命名空间导致不可见时明确说明。

界面不启动／取消／恢复工作流，不读取认证和原生会话正文。观测视图不会保存 JSONL、不改 Git、不取得 OpenLibr 写锁；只有“设置与管理”页的显式配置保存和知识库初始化／重置会通过后端管理接口写入，并在运行锁、checkpoint 或外部改写冲突时拒绝操作。

## 定向验证

后端测试独立选择，不依赖全量 OpenLibr 测试。需要测试时才安装测试依赖；后端命令在 `libview/backend` 目录执行：

```bash
cd libview/backend
python -m pip install -e '.[test]'
python -m pytest -q -m unit
python -m pytest -q -m integration
```

前端命令在仓库根目录执行：

```bash
npm --prefix libview/frontend test
npm --prefix libview/frontend run build
```

测试使用临时库及隔离夹具，不调用真实模型。首版另完成真实 Chromium + 构建产物 + 生产后端的浏览器验收，见 [VERIFICATION.md](VERIFICATION.md)；它与真实模型工作流验收分开记述。

设计和接口：[DESIGN.md](DESIGN.md)、[API.md](API.md)。
