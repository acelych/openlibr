# LibView 设计与实现

**状态：业务与 HTTP 边界已实现；前端按用户反馈整体重新排布。** 之前的卡片总览和总览专属主题已被用户否定，不作为已获认可的界面基线。HTTP 展示契约见 [API.md](API.md)，启动与验收见 [README.md](README.md)。文中的展示 DTO 属于 LibView，不是 OpenLibr 的业务提交协议。

## 1. 定位与边界

LibView 是 OpenLibr 的独立运行监控台：观测路径只读，另经显式的设置与管理入口提供配置和知识库管理写入；其应用代码全部放在 `./libview/`。经确认补充的两个 OpenLibr 公开只读接口见 4.1，管理接口见第 11 节。

- **依赖方向：LibView → OpenLibr**。后端直接 import OpenLibr，复用 Config、KnowledgeLibrary、KnowledgeGraph 和经验对象，不复制 JSONL 解析器、资源身份规则或业务控制器。
- **运行独立**：LibView 与 OpenLibr CLI 是不同进程；任一方启动、退出不要求另一方同时运行。OpenLibr 不导入 LibView，也不用为界面常驻一个 Agent。
- 浏览器通过 LibView 后端观察本机资源，默认查看 `~/.config/openlibr/config.json` 指向的库，也可在启动时指定另一个已有配置。
- 本期提供状态、当前任务、变更、知识网络、Git 历史和网络连接视图，并提供设置与管理入口。不从界面启动、提交、取消或恢复工作流。
- `state.json` 是观测及恢复资料，不是 LibView 可写的控制接口；管理写入不修改 state 或 checkpoint。controller 仍是业务状态的唯一所有者。

设计基线：`../docs/DESIGN.md` 3.3、3.5、3.6、8；`../docs/DATA.md` 6–7；`../docs/WORKFLOW.md` 1.1。通用执行 package 的目标边界另见 `../docs/AGENT.md`，不将应用观测反向放入上游。下列五状态直接采用主设计，不重新定义工作流。

## 2. 技术栈

| 层次 | 建议 | 原因 |
| --- | --- | --- |
| 前端 | React + TypeScript + Vite | 适合状态驱动页面、图交互和字段差异；单独安装、构建 |
| 组件与样式 | 普通 CSS / CSS Modules | 实现完整监控台视觉，不额外引入大型 UI 框架 |
| 状态地图、知识图 | 原生按钮／CSS／SVG；Cytoscape.js core | 状态地图采用固定业务拓扑和响应式布局，保留可读节点、方向与转换条件；知识图使用 Canvas 图渲染与原生元素动画支持缩放、平移、快照过渡和邻域浏览 |
| 请求与刷新 | TanStack Query | 周期采样、缓存、暂停、失败保留旧数据；不另设全局状态框架 |
| 后端 | Python 3.11+、FastAPI、Uvicorn | 与 OpenLibr 同语言、直接使用公开对象；HTTP 接口清晰，部署轻量 |
| 领域与存储 | 本地安装的 `openlibr` Python 包 | 复用严格解析、图查询、资源分类和历史查询 |
| 进程与网络 | psutil；Linux 锁信息只读探测 | 观测进程树、启动时间、TCP 连接及宿主机接口计数；权限不足时明确未知 |
| Git | KnowledgeLibrary 公开历史接口；必要的只读 Git 元数据命令 | 不重写领域历史逻辑；补充提交时间、消息和工作区状态 |
| 刷新方式 | HTTP 轮询，默认约 2 秒 | 适合现有文件快照，不要求改造 OpenLibr 为事件服务 |
| 存储与部署 | 不增加数据库；构建后前端由 FastAPI 同源提供 | 数据来自现有文件和 Git；单个 LibView 服务即可使用 |
| 验证 | pytest、Vitest、必要的 Playwright 页面验收 | 分别验证采样与差异、前端状态映射、实际浏览器交互 |

开发时 Vite 代理 `/api`，保留浏览器的 Host 和 Origin，沿用后端同源校验，不改写跨源 Origin；运行时 Uvicorn 同源提供前端构建产物和 API。关系图布局由 Python 后端计算并缓存，不依赖 Node 运行时；Node.js 只用于安装时构建前端。静态 `index.html`（含 SPA fallback）使用 `Cache-Control: no-store`，哈希资源使用一年 `immutable` 缓存；正常刷新必然拿到新入口和对应新资源，不依赖用户清缓存。LibView 自己维护 Python/npm 依赖，不把前端依赖加入 OpenLibr 的 pyproject。开发环境可 editable 安装父目录 OpenLibr；不通过修改 `sys.path` 或复制源码接入。

Python 依赖安装到 OpenLibr 当前使用的环境，不为 LibView 创建额外 `.venv`。独立指包职责和进程生命周期独立，不要求另占一份 Python 环境；日常入口为 `libview`。

服务默认只监听 `127.0.0.1:8765`，定位为本地管理面，不做远程认证或多用户授权；Provider 的 `api_key` 按当前产品决定以可编辑明文返回。`--host`／`--port` 可覆盖默认值；需要其他机器访问时必须显式改绑地址并自行提供网络边界保护。

安装管理统一由仓库 `scripts/setup.sh` 提供英文交互入口，支持 `--component openlibr|libview|all`、显式 `--action` 和无副作用 `--check`。未安装时自动安装；已有安装时比较 checkout 与所选 Python 环境中安装回执的 commit 祖先关系，选择更新、重装或卸载。回执在各组件成功后原子写入该环境 scripts 目录的 `.openlibr-installation.json`，记录源码路径、commit 和工作树修改标记；editable 安装不构成不可变源码快照。内部组件脚本串联环境检查、依赖安装、前端构建和入口验证；单独卸载 LibView 不卸载共享 OpenLibr 或触碰用户数据，完整卸载按依赖逆序。安装器不创建额外 Python 环境。

本期不引入 WebSocket、消息队列、后台任务系统或额外历史数据库。刷新只在 LibView 自身取样；不向模型请求工作进度。

## 3. 部署与依赖图

```mermaid
flowchart LR
    subgraph Browser[浏览器]
        UI[React 监控台]
    end
    subgraph ViewProcess[独立 LibView 服务进程]
        API[FastAPI HTTP API]
        Monitor[观测与展示投影]
        Admin[OpenLibrAdminService／AgentSettingsService 显式管理]
        Reader[OpenLibr 监控只读接口]
        Probe[系统进程与网络探测]
        UI -->|HTTP 周期刷新／详情查询| API
        UI -->|HTTP 显式管理操作| API
        API --> Monitor
        API --> Admin
        Monitor --> Reader
        Monitor --> Probe
    end
    subgraph LibrProcess[独立 OpenLibr CLI 进程]
        Controller[业务控制面]
        Runtime[Agent／Harness]
        Controller --> Runtime
    end
    subgraph Sources[现有本机资源]
        ConfigFile[config.json]
        State[state.json 与状态锁信息]
        Logs[运行日志]
        Library[三份 JSONL 与库自身 Git]
        OS[进程树／TCP 连接／网卡]
    end
    Reader --> ConfigFile
    Monitor -->|只读| State
    Monitor -->|只读| Logs
    Reader -->|import KnowledgeLibrary／KnowledgeGraph| Library
    Admin -->|Config revision／lock／save| ConfigFile
    Admin -->|RunLog.maintenance| State
    Admin -->|KnowledgeLibrary initialize／reset| Library
    Admin -->|失效缓存| Monitor
    Probe --> OS
    Probe -->|核对所有权| State
    Controller -->|写入| State
    Controller -->|记录| Logs
    Controller -->|安装与提交| Library
    Runtime --> OS
```

浏览器不直接读取文件或 import Python。监控边只读；管理边只经 `OpenLibrAdminService`／`AgentSettingsService` 调用公开管理入口，不自行写 JSONL、Git、state 或 Agent JSON 之外的文件。LibView 中的 OpenLibr 对象只表示读取到的快照，不是正在运行的 controller 对象；两个进程之间不共享 Python 内存。

## 4. 后端职责类图

```mermaid
classDiagram
    class MonitorService {
        +observe() MonitorSnapshot
        +readRun(runId) RunView
        +readChanges(basis) ChangeView
    }
    class RunReader {
        +readState(binding) StateObservation
        +events(binding, run) EventView[]
        +listRuns(binding, state) RunSummary[]
    }
    class LibraryReader {
        +readDisk(binding) DiskState
        +graphForContents(contents) KnowledgeGraph
        +changes(before, after) ChangeView
        +commitDetail(binding, value)
    }
    class ConfigBinding {
        <<value>>
        +path : Path
        +config : Optional~Config~
        +error : Optional~String~
        +sourceRevision : Optional~String~
        +statePath : Optional~Path~
        +libraryPath : Optional~Path~
    }
    class GitMetadata {
        <<git view>>
        +ownRoot() bool
        +head() Optional~String~
        +dirty() Optional~bool~
        +info() dict
    }
    class SystemProbe {
        +observeOwner(statePath, pid) LivenessView
        +observeConnections(owner) NetworkView
    }
    class OpenLibrAdminService {
        +settings() SettingsView
        +updateSettings(request) SettingsView
        +createConfig(request) SettingsView
        +checks() ChecksView
        +initializeLibrary(request) LibraryAdminResult
        +resetLibrary(request) LibraryAdminResult
    }
    class ConfigurationState {
        +binding() ConfigBinding
        +readBinding() ConfigBinding
        +safeConfig(binding) Config
        +invalidate()
    }
    class Redaction {
        +apply(values) tuple
        +rejectPlaceholders(environment, prefix)
    }
    class MessageSanitizer {
        +sanitize(error, limit) String
    }
    class RunStateFacts {
        +observe(binding) StateFacts
    }
    class SettingsProjector {
        +view() SettingsView
    }
    class ConfigurationEditor {
        +update(body)
        +create(body)
    }
    class AgentSettingsService {
        <<HTTP adapter>>
        -openLibrConfigPath : Path|None
        +load() AgentConfig
        +view() AgentView
        +create(request) AgentView
        +update(request) AgentView
        +models(refresh) ModelsView
        +refreshModels() ModelsView
        +cachedModels() Optional~ModelConfig~
        +requireFreshModels() ModelConfig
        +products() Product[]
        +contexts() String[]
        +protectedResources(config) Optional~Path~[]
    }
    class ChecksService {
        +view() ChecksView
    }
    class AgentChecksService {
        +view() ChecksView
    }
    class LibraryInspector {
        +view(binding, config)
    }
    class LibraryPathPolicy {
        +assertOverlap(config, path)
        +validateChange(current, candidate)
    }
    class LibraryLifecycle {
        +initialize(body)
        +reset(body)
    }
    class PathSafety {
        +overlaps(first, second)
        +assertNoSymlink(path)
        +assertDedicatedLibrary(path)
    }
    class VersionProbe {
        +check(name, executable, supported)
    }
    class PathProbe {
        +check(name, path, kind)
    }
    class SettingsView {
        <<HTTP DTO>>
        +configPath : String
        +exists : Boolean
        +revision : String
        +values : JsonObject
        +redactedFields : String[]
        +library : JsonObject
        +writable : Boolean
        +blockedReason : String
    }
    class ChecksView {
        <<HTTP DTO>>
        +checks : JsonObject[]
    }
    class ModelsView {
        <<HTTP DTO>>
        +harness : String
        +available : Boolean
        +stale : Boolean
        +discoveredAt : String
        +models : String[]
        +entries : JsonObject[]
        +reason : String
    }
    class AgentView {
        <<HTTP DTO>>
        +configPath : String
        +contextsPath : String
        +exists : Boolean
        +revision : String
        +writable : Boolean
        +blockedReason : String
        +values : JsonObject
        +redactedFields : String[]
        +harness : JsonObject
        +models : ModelsView
        +contexts : String[]
        +products : Product[]
        +fieldNotes : JsonObject
        +problem : String
    }
    class Product {
        <<HTTP DTO>>
        +name : String
        +description : String
        +providerRequired : Boolean
        +providerId : String
    }
    class LibraryAdminResult {
        <<HTTP DTO>>
        +path : String
        +status : String
        +counts : JsonObject
        +git : Boolean
        +settings : SettingsView
    }
    class Config {
        <<OpenLibr existing>>
        +getPath(name)
        +revision(configFile)
        +lockFile(configFile)
        +save(expectedRevision)
    }
    class AgentConfig {
        <<Agent-owned>>
        +adapter_home : Path
        +harness : Optional~HarnessConfig~
        +provider_config : ProviderConfig
        +revision : int
        +env : EnvConfig
        +model() Optional~ModelSpec~
        +configPath()
        +modelsPath()
        +contextDirectory()
        +contexts()
        +products(implementations)
        +modelSelector(harness, model, implementations)
        +modelLabel(harness, model, implementations)
        +createFrom(sections, impl, validateCandidate, environment)
        +updateFrom(patch, expectedRevision, impl, validateCandidate, environment)
        +withSections(sections, impl, requireHarness, environment)
        +protectedPaths(environment)
        +models() ModelConfig
        +refreshModels(env) ModelConfig
        +open(impl)
        +loadFrom(impl)
        +saveTo(expectedRevision)
        +revisionOf()
        +loadModels()
        +saveModels(specs, harness)
        +invalidateModels(harness)
        +requireFreshModels()
    }
    class HarnessConfig {
        <<Agent config value>>
        +impl : Optional~type~
        +options : Mapping~String,Object~
    }
    class Harness {
        <<Agent contract>>
        +name : String
        +supportedVersion : Optional~String~
        +providerRequired : bool
        +providerId : Optional~String~
        +validate(cfg)
        +parseModel(value) ModelSpec
        +modelSelector(model) String
        +formatModel(model) String
        +protectedPaths(cfg, environment) Path[]
        +prerequisitePaths(cfg)
        +listModels()
    }
    class ProviderConfig {
        <<Agent config value>>
        +providers : Mapping~String,ProviderEntry~
    }
    class ProviderEntry {
        +gateway : String
        +api_key : String
        +models : Tuple~ModelEntry~
    }
    class ModelEntry {
        +name : String
        +reasoning : Optional~String~
        +context_window : Optional~int~
        +max_tokens : Optional~int~
    }
    class EnvConfig {
        <<runtime input>>
        +workspace : Optional~Path~
        +paths : List~Tuple~
        +env_vals : Mapping~String,String~
        +mode : String
    }
    class ModelConfig {
        <<model cache>>
        +specs : Tuple~ModelSpec~
        +discoveredAt : Optional~String~
        +stale : bool
        +harness : Optional~String~
        +load(path)
        +save(path)
        +invalidate(path, harness)
        +requireFresh(path)
    }
    class ModelSpec {
        <<model identity>>
        +provider : String
        +name : String
        +reasoning : Optional~String~
    }
    class KnowledgeLibrary {
        <<OpenLibr existing>>
        +load(source)
        +contents()
        +parseContents(contents)
        +compareContents(before, after, visible)
        +readVersion(commit)
        +history(target, limit, startCommit, visible)
        +resolveCommit(hash)
        +lockRoot(root)
        +initialize(root)
        +reset(root)
    }
    class KnowledgeGraph {
        <<OpenLibr existing>>
        +getAllTags()
        +getExperiences()
        +getResource(id)
    }
    class RunLog {
        <<OpenLibr existing>>
        +readSnapshot(path)
        +maintenance(config)
    }
    MonitorService --> RunReader
    MonitorService --> LibraryReader
    MonitorService --> SystemProbe
    MonitorService --> ConfigBinding : binding()
    ConfigBinding --> Config : 已加载配置
    OpenLibrAdminService --> SettingsProjector
    OpenLibrAdminService --> ConfigurationEditor
    OpenLibrAdminService --> ChecksService
    OpenLibrAdminService --> AgentSettingsService : model validation／adapter static resources
    OpenLibrAdminService --> LibraryLifecycle
    OpenLibrAdminService ..> LibraryAdminResult : initializeLibrary／resetLibrary
    ConfigurationState --> MonitorService : binding／invalidate
    SettingsProjector --> ConfigurationState
    SettingsProjector --> Redaction
    SettingsProjector --> RunStateFacts
    SettingsProjector --> LibraryInspector
    SettingsProjector ..> SettingsView : 投影
    ConfigurationEditor --> ConfigurationState
    ConfigurationEditor --> AgentSettingsService : model validation
    ConfigurationEditor --> LibraryPathPolicy
    ConfigurationEditor --> Config : revision／lock／save
    ConfigurationEditor --> RunLog : maintenance lock
    ConfigurationEditor ..> MessageSanitizer : 错误脱敏
    ChecksService --> ConfigurationState
    ChecksService --> VersionProbe
    ChecksService --> PathProbe
    ChecksService ..> ChecksView : 投影
    AgentChecksService --> AgentSettingsService : configuration／model cache
    AgentChecksService --> VersionProbe
    AgentChecksService ..> Harness : validate／prerequisitePaths
    AgentChecksService ..> ChecksView : 投影
    AgentSettingsService ..> AgentConfig : 目录／config／revision／缓存入口
    AgentSettingsService ..> Harness : impl 元数据／parseModel
    Harness ..> ModelSpec : parseModel／发现
    AgentSettingsService ..> ModelConfig : 模型缓存视图
    AgentSettingsService ..> EnvConfig : refreshModels 运行输入
    AgentSettingsService ..> MessageSanitizer : 错误脱敏
    AgentSettingsService ..> AgentView : 投影
    AgentSettingsService ..> ModelsView : models()
    AgentSettingsService ..> Product : products()
    AgentView *-- ModelsView : models
    AgentView o-- "0..*" Product : products
    AgentConfig *-- "0..1" HarnessConfig : harness
    AgentConfig *-- ProviderConfig : provider_config
    AgentConfig *-- EnvConfig : env
    ProviderConfig *-- "0..*" ProviderEntry : entries
    ProviderEntry *-- "0..*" ModelEntry : models
    AgentConfig o-- "0..1" ModelSpec : model
    AgentConfig ..> Harness : validate(cfg)／impl 契约
    AgentConfig ..> ModelConfig : 模型缓存
    ModelConfig *-- "0..*" ModelSpec : specs
    LibraryInspector --> MonitorService : library counts
    LibraryInspector --> PathSafety
    LibraryInspector --> GitMetadata : 只读 Git 元数据
    LibraryInspector ..> Config : 配置路径
    LibraryPathPolicy --> AgentSettingsService : adapter static paths
    LibraryPathPolicy --> PathSafety
    LibraryPathPolicy ..> Config : 候选路径
    LibraryLifecycle --> ConfigurationState
    LibraryLifecycle --> LibraryPathPolicy
    LibraryLifecycle --> PathSafety
    LibraryLifecycle --> KnowledgeLibrary : initialize／reset
    LibraryLifecycle --> RunLog : maintenance lock
    RunStateFacts --> SystemProbe : 锁／进程探测
    RunStateFacts ..> RunLog : readSnapshot
    RunReader ..> ConfigBinding : state／logs 路径
    RunReader --> RunLog : public snapshot reader
    LibraryReader ..> ConfigBinding : library 路径
    LibraryReader --> GitMetadata : 只读 Git 元数据
    LibraryReader --> KnowledgeLibrary : public read methods
    KnowledgeLibrary --> KnowledgeGraph : parses snapshot
    LibraryReader --> KnowledgeGraph : public queries
```

`OpenLibrAdminService` 只保留 `settings`／`updateSettings`／`createConfig`／`checks`／`initializeLibrary`／`resetLibrary` 的薄编排和公开入口；`AgentSettingsService` 只提供 HTTP 参数、错误映射与 DTO 投影，直接使用 `AgentConfig` 公开方法。创建／更新候选、`protectedPaths`、模型缓存查询／刷新与 `contexts`／`products` 视图数据都归 `AgentConfig` 的 `createFrom`／`updateFrom`／`withSections`／`protectedPaths`／`models`／`refreshModels`／`contexts`／`products`／`modelSelector`／`modelLabel`；`AgentConfig` 聚合只读 `adapter_home`、`config.json`、`models.json` 缓存入口、`contexts/` location、revision、impl 映射、单个 `HarnessConfig` 与 `provider_config`；`adapter_home` 在 open／load 初始化时固定，没有构造参数、builder 入口或 setter，`saveTo`、`refreshModels`、`toBuilder` 与 contexts 都不能改写它；`EnvConfig`、`ProviderConfig` 与 `HarnessConfig` 都是它的组合值，`AgentConfigBuilder` 只构造并冻结这些值。`HarnessConfig` 只保存 `impl` 类型值与自由 JSON `options`；公共层只校验 options 的 JSON 形状、冻结并深拷贝，具体键由所选 harness 在 build 阶段校验，未知键报错；`ProviderConfig` 按 provider 名组合 `ProviderEntry`，`ProviderEntry` 再组合 `ModelEntry`。`AgentConfig` 的 JSON 读写只作为 load／saveTo 内部实现，同级 `ModelConfig` 持有模型缓存状态与 `models.json` 读写，`ModelSpec` 表示模型标识并作为缓存 `specs` 的组合值；`AgentConfig` 只在构造期内存持有固定 `ModelSpec`，不写入文档。模型发现由 `Harness.listModels()` 负责，`AgentConfig.refreshModels` 写回；`AgentConfig` 持有 `EnvConfig`（包含 `workspace`、`paths`、`env_vals` 与 `mode`），但不把该运行输入写入 Agent 配置；`AgentSettingsService` 只构造刷新所需的 `EnvConfig`。`AgentSettingsService` 持有注入的唯一实现映射并把它交给 `AgentConfig` 用例。两个管理面不共享混合 patch，也不互相写回配置文件。`products` DTO 投影 adapter 声明的 `providerRequired`／`providerId`，前端只消费该 DTO，不按产品名维护 Provider 规则。Agent 创建／更新在应用边界读取 OpenLibr `Config`，候选 harness 由其中的 `harness` 经注入映射选出；若已有默认 model，则用该 harness 的 `parseModel` 解析并与候选 Provider 比对，不一致返回 422 且不发布 Agent 配置；该校验以通用 `validateCandidate` 回调注入 `AgentConfig.createFrom`／`updateFrom`，AgentConfig 不依赖 OpenLibr Config，跨配置校验也不写回 OpenLibr 配置。设置投影与脱敏归 `SettingsProjector`／`Redaction`，OpenLibr 配置 patch 与保存归 `ConfigurationEditor`，应用静态检查归 `ChecksService`，Agent 静态检查归 `AgentChecksService`，库视图与生命周期归 `LibraryInspector`／`LibraryPathPolicy`／`LibraryLifecycle`，路径规则归 `PathSafety`。两个检查入口分别对应 `/api/admin/checks` 与 `/api/admin/agent/checks`。Agent 区与 OpenLibr 区使用独立数据源：前者读写 `~/.agents/adapter`，后者读写 `~/.config/openlibr`；前端导航与设置页也按同一所有权拆成 Agent 区和 OpenLibr 区。模块级不保留无归属 helper；失败关闭语义、错误码、脱敏和 Harness 契约不因拆分改变。

`MonitorSnapshot`、`SettingsView`、`ChecksView`、`ModelsView`、`AgentView`、`Product`、`LibraryAdminResult` 等返回值是 LibView HTTP 展示 DTO，不是新的 OpenLibr 领域对象或公开 Python 实体，也不是 checkpoint schema 或状态机。监控路径不继承 controller，不调用业务推进、恢复、保存、加写锁或 finalize 接口；管理路径只经第 11 节公开入口保存配置、初始化和重置库，不推进 controller 业务状态。

配置读取必须避免 `Config.load()` 在配置缺失时创建文件的副作用：读取已有配置后使用公开构造及校验；不存在时显示“尚未配置”，不初始化 OpenLibr。同样不为监控而创建库、状态文件或锁文件。

### 4.1 已补充的公开只读接口

代码核对发现的两处公开能力缺口已按评审方案补齐：

| 缺口 | 实现 |
| --- | --- |
| state/checkpoint digest 校验原本在 logging 的私有实现中 | `RunLog.readSnapshot(path)` 复用封套／版本／digest 校验，返回观测资料或具体错误；不创建 RunLog 运行、不取得写锁，不执行 controller 恢复校验 |
| 任意两快照的领域变更汇总原本只有 KnowledgeLibrary 私有实现 | `KnowledgeLibrary.compareContents(before, after, *, visible=None)` 复用严格解析及现有变更定义；LibView 再补字段前后值展示，不复制“对象是否发生更新”的领域规则 |

两项都是公开读接口，不新增领域对象或控制协议。readSnapshot 不存在时返回 None；只接受普通 UTF-8 文件及整数 schemaVersion=1，拒绝非法 JSON、非有限数字常量和失配 digest。运行恢复共用读取实现，并保留旧观测状态缺省版本字段的兼容路径。

监控采样路径仍不调用写接口。第 11 节的管理写入口使用独立公开契约：`Config.revision`／`lockFile`／`save(expectedRevision)`、`RunLog.maintenance` 与 `KnowledgeLibrary.lockRoot`／`initialize`／`reset`；这些不属于监控采样，第 1—10 节的观测读取仍保持只读。

另一个实际成本是 `KnowledgeLibrary.load()` 会加载并预留全历史资源 id：因此当前采样不反复调用 load。有 checkpoint 时直接 `parseContents()`；无 checkpoint 时在 LibView 做三份普通 UTF-8 文件的稳定字节采集，**仍只交给 OpenLibr 解析**，不自行逐行解析 JSONL。历史页面按需创建并缓存 KnowledgeLibrary 实例，历史读取失败只影响历史区，不阻断当前状态与已取得的图。

## 5. 状态图与页面语义

### 5.1 统一运行地图

总览使用一张连续 SVG 有向图覆盖已接入的运行入口，而非只展示 add 的流程卡片：

```mermaid
flowchart LR
    START([未运行／起点]) --> INIT[初始化经验]
    INIT --> QUESTION[经验质疑]
    QUESTION --> REORGANIZE[先验知识重组]
    REORGANIZE --> RETAG[经验再标签化]
    RETAG --> EDIT[事实描述维护]
    EDIT --> END([收尾／结束])
    START --> ASK[回溯检索]
    ASK --> END
    START --> CHAT[会话执行]
    CHAT --> END
```

上支对应 `add`／`merge`，中支对应 `ask` 的 `answer_question`，下支对应 `chat` 的实际调用活动。merge 在初始化状态直接从已有事实贴标签开始；检索的选择入口和探索方法不另画成已观测状态。起点及结束点表示运行边界，不新增业务控制面状态；收尾中与已完成由实际执行描述区分，失败／取消保留原业务位置和原因。

#### 更新／整理的业务转换基线

```mermaid
stateDiagram-v2
    [*] --> initialize_experience
    state "初始化经验" as initialize_experience
    state "经验质疑" as question_experiences
    state "先验知识重组" as reorganize_prior
    state "经验再标签化" as retag_experiences
    state "事实描述维护" as edit_facts
    initialize_experience : prepare_input → tag_fact
    question_experiences : judge_current；同一 Agent 内部循环
    reorganize_prior : reorganize_tags → edit_derived
    retag_experiences : tag_derived → tag_facts
    edit_facts : edit_description
    initialize_experience --> question_experiences : 工作完成且 Agent 正常结束
    question_experiences --> reorganize_prior : 队列清空、工作完成且 Agent 正常结束
    reorganize_prior --> retag_experiences : 重组及内容维护完成且 Agent 正常结束
    retag_experiences --> edit_facts : 两类关联应用且 Agent 正常结束
    edit_facts --> [*] : 描述维护完成且 Agent 正常结束
```

最后一条边表示业务状态工作结束，不表示整轮已经成功。更新与补提交恢复在实际收尾动作前发布 finalizing 及 processingStage，运行边界据此显示准备提交／提交中／确认版本，不增加业务节点；只有 Git 版本确认或确认无变化后才显示整轮 succeeded。业务失败保留最后业务节点，已知提交／确认阶段失败则保留运行边界及实际失败标签，不画一条虚构的后续成功路径。

状态图负责位置识别。三条分支在同一画布连接起点和结束点，节点仅保留名称与实际位置标记。图使用确定的对齐、分叉、汇合及连接端点，不按空余视口高度拉伸节点间距。窄屏保留可读字号，通过图内横向平移查看路线，并将当前位置移入视野。

地图拓扑独立于运行记录，缺少配置、尚未运行或阶段观测为空时仍显示全部已知路线。正常观测确认没有运行记录时，起点以“未运行”标明当前位置。读取中或观测失败保留地图与实际错误；ask／chat 按各自真实 activity 定位，不高亮更新路线。

图中的强调只表示实际运行位置，节点不是打开详情的按钮，不提供第二套“选中位置”语义。停止位置带实际执行结果标记，其他参考节点保持中性。停止、历史、活性未知和旧快照不显示为实时推进。实际 finalizing 定位到运行边界，已知 processingStage 显示对应收尾阶段，其余显示“收尾中”；只有实际 succeeded 才显示“已完成”。不根据节点顺序或最后一个业务节点的位置猜测整轮成功。

质疑循环不画退出并重新进入业务状态的自环；同状态换 action 或处理下一经验时就地更新。画布上不常驻内部步骤、方法顺序、转换条件或验收口径说明。这些业务规则继续由主设计与控制面落实，界面空间用于实际运行观测。

状态图始终跟随所查看运行的实际位置。运行选择是显式操作，当前与历史具有明确标识及返回入口；历史详情不借用当前知识库计数充当该轮成果。事件范围通过记录区的明确筛选控件选择，不通过点击地图隐式改变整个页面。

当前工作与“各状态的工作”在图下方按阅读顺序展示，不新增右侧弹出观察栏。质疑计数仅属于当前质疑位置。工作记录按状态分组，直接说明实际创建的经验、应用的标签、质疑判断、范围扩展和内容修改；无变化如实写明。默认展示全部已有工作，可显式筛选状态，不显示未来状态空块。时间是次要信息，不重复堆列 activity、action、对象 id 和技术事件名。原始诊断及顶栏诊断入口不属于本产品工作任务，均不提供。

记录内容来自真实 `workflow_work_completed` 业务摘要，状态“已完成”只来自成功确认后的 `workflow_state_completed`。模型退出、状态快照发布及 checkpoint 写入不作为工作条目。后端先筛选业务事件，再返回最多最近 200 条；同一任务有实际摘要时只展示该摘要，不重复旧 task_consumed 的有限说明。旧记录不补造当时未保存的判断细节，未知技术事件不回退成原始英文正文。收尾阶段与实际结果归到收尾组，chat 的装配、执行与收到结果按实际触发点记录，收到结果不等于整轮成功。

### 5.2 必须分开的三个维度

| 维度 | 数据及显示 |
| --- | --- |
| 当前是否仍在执行 | `running / stopped / unknown`；结合状态锁实际持有者、进程身份与启动时间核对，展示判定依据 |
| 业务走到哪里 | `activity + action + current`；定位状态图，展示实际动作、对象、耗时及该处最近事件 |
| 本轮如何结束 | 原始 `status`：initializing、running、finalizing、succeeded、incomplete、failed、cancelled；与活性判断并列 |

残留的 `status=running`、文件存在、修改时间新或 PID 存在都不能独立证明仍在执行。无法核对锁持有者、PID 复用或权限不足时显示“未知／无法确认”；确认停止且 checkpoint 尚在时显示“已停止，保留恢复现场”，不自动恢复。

Linux 下只读 `/proc/locks`，按锁文件设备号／inode 核对持有 PID，再结合 psutil 的进程身份、创建时间及配置匹配取样；**不以试抢 flock 的方式探测**。锁与 state 的发布不是原子操作，取样期间不匹配时只能报告过渡／未知。其他平台或命名空间不可见时明确降低观测能力，不承诺跨平台同等强度的活性结论。

成功后 `state.json` 会清除：当前活性与最后一次运行分开显示，从持久日志恢复最后结果。现有日志不保存所有入口元数据，例如 operation；历史资料缺失时明确未知，不从 activity 推断 add 或 ask。目录／配置缺失是正常的“暂无 OpenLibr 数据”，不进入 issues 或采样过渡；配置出现后自动识别。没有状态且没有日志时显示空闲／暂无运行记录，不报错；损坏或不可读的来源仍报出具体问题。可确认是 `ask` 时展示其 `compose_answer`，`chat` 展示调用执行信息，不强行套五状态。

## 6. 一次刷新时序与一致性

```mermaid
sequenceDiagram
    participant B as 浏览器
    participant M as MonitorService
    participant R as RunReader
    participant L as LibraryReader
    participant O as OpenLibr 公共接口
    participant S as SystemProbe
    B->>M: GET 当前观测快照
    M->>R: 读取 state 与增量日志
    R-->>M: 快照、revision、runId、checkpoint 校验结果
    M->>S: 核对实际运行所有权及关联连接
    S-->>M: 活性证据、网络采样或未知原因
    M->>L: 取得同一观测来源的知识图
    L->>O: parseContents / contents / readVersion
    O-->>L: KnowledgeGraph
    L-->>M: 计数、图索引、变更摘要
    M->>R: 再核对 state revision／runId
    R-->>M: 一致或采样期间发生变化
    M-->>B: 带来源、时间、一致性及局部错误的展示快照
    opt 用户选择资源或历史提交
        B->>M: 请求详情
        M->>L: 查询对应快照／提交的对象与差异
        L->>O: getResource / history / readVersion
        O-->>L: 公开领域对象
        L-->>M: 详情展示投影
        M-->>B: 详情与版本来源
    end
```

- 有有效 checkpoint 时，以 `checkpoint.knowledge` 为最近确认持久化的知识快照，交 `KnowledgeLibrary.parseContents()` 构图；`baseKnowledge` 为本轮前基线。经公开读接口校验 digest、版本，并核对 checkpoint.libraryRoot 与配置库位置一致；LibView 只核验观测来源，不执行恢复。无法校验则不采用该来源展示已确认知识，仍可展示独立日志与系统观测。
- `checkpoint.pending` 非空时标注“提交安装／确认中”（不是寻找另一个 journal 文件）；不把 pending 候选当已完成修改。磁盘与确认快照不一致时同时说明差异，不以磁盘覆盖 checkpoint。
- 无 checkpoint 时，通过 KnowledgeLibrary 读取三文件并严格解析；检查读取前后的文件身份／元数据与 HEAD，检测到变化则该采样不宣称一致。此检查不等于跨文件事务保证。
- state revision／runId 在取样时变化则本次标注过渡，保留上次有效数据，等待下一次轮询；不阻塞 OpenLibr，不循环抢锁。
- 缓存按来源版本、文件身份／变化及 Git HEAD 失效；日志增量读取并处理文件替换。文件未变化时复用已解析 state，不每两秒解码包含完整知识文本的大 checkpoint；发生变化时才重新读取及验证。避免每 2 秒重新 load 整个历史、重建全图或扫描全部提交。
- 首屏只取图计数、当前项及变更摘要；知识图、资源正文、完整 diff 和历史按需加载并分页。展示范围必须标明，不能把窗口内数量当全库数量。

当前处理对象绑定实际发布的 `current.itemId`，状态／阶段／对象计时绑定 `stateEnteredAt`、`actionStartedAt`、`itemStartedAt`；不照搬旧示例的 `factId`。LibView 不重算 controller 的 `stateComplete`／`stateEndConfirmed`，只展示已发布的完成、消费与推进事件。

### 6.1 收尾阶段与状态映射

位置图是 `state.json` 观测字段的投影，不是 checkpoint 恢复结构的逐字段可视化：

| 来源 | 展示 |
| --- | --- |
| 五个更新 activity，或 `answer_question`／`chat` | 同名业务节点；`action` 在图下显示，状态内换动作或对象不新建节点 |
| `initializing` 且 `activity=null` | 现有起点的“启动中”；活性未确认或已停止时标“启动位置”，不冒充未运行 |
| `failed`／`cancelled`／`incomplete` 且 `activity=null` | 起点显示启动失败／取消／未完成；已有 activity 则保留对应业务位置 |
| `finalizing + preparing_commit` | 运行边界显示准备提交；实际 prepareFinalize 尚未执行 |
| `finalizing + committing_knowledge` | 运行边界显示提交中，状态行显示提交知识库；初次提交和补提交恢复使用同一阶段 |
| `finalizing + confirming_commit` | 运行边界及状态行显示确认版本；在登记已核验版本前发布 |
| 其他实际 `finalizing`／`succeeded` | 运行边界的收尾中／已完成；两者不合并为成功 |
| 已知收尾 processingStage 的失败／取消／未完成 | 保留运行边界，显示准备失败／提交失败／确认失败或对应停止结果；原始 activity／action 仍保留 |
| 没有运行且观测正常 | 未运行；没有运行但观测 issues 非空时不高亮空闲 |
| `current.itemId=null` | 不展示经验对象及对象耗时；`elapsed.item` 此时仅是无当前对象区间，不能称为某条经验处理耗时 |

`chat` 的实际动作是 `assembling → executing → result_received`。节点、分叉、汇合及端点使用同一中轴与等间距三行；三行路线标题本身也以该中轴居中，不保留旧的分叉坐标。

三个收尾阶段由 OpenLibr 的 `cli/workflows.py` 写入 state 和持久日志；LibView 的既有 current 投影保留 processingStage，既有 Event.trigger 携带阶段事件，前端不合成阶段。界面不依据 checkpoint 内容、时间接近或操作名称补造实时位置。未知 activity 不猜测定位，checkpoint 的 journal、恢复队列、权限及提交凭据不作为新业务状态，也不通过监控界面执行恢复。

## 7. 变更、Git 与两种“网络”

### 7.1 变更的比较基线

| 视图 | 比较对象 | 页面标签 |
| --- | --- | --- |
| 当前工作流修改 | checkpoint.baseKnowledge → checkpoint.knowledge | 本轮已确认修改，尚未必提交 Git |
| 库工作区修改 | Git HEAD → 当前稳定读取快照 | 未提交工作区差异，不自动归因于本轮 |
| 已完成运行 | 若本次在线观测确已取得对应提交凭据，则比较该提交及父提交；否则不可确定 | 有凭据才显示本轮提交，否则显示关联未知 |
| 历史提交 | 所选 commit 的父提交 → commit | 该提交变更 |

没有可核实的运行—提交对应关系时，单独显示“最近提交”，不称为本轮成果。无 Git 的首次库也可依 checkpoint 基线比较；基线不可读则显示不可比较，不把所有现有资源算新增。

**现有持久日志没有 runId → Git commit 的可靠映射。** LibView 关闭期间已经完成的运行，通常不能事后精确关联到某提交；时间接近不算证明。本期接受此限制，不为此新增数据库或承诺完整运行变更归档。在线采集的映射也只在能读到并核对 commit marker 时成立，不能保证赶在 checkpoint 删除前观测到。

以稳定资源 id 匹配前后对象，显示新增／更新／删除；区分事实、派生、标签。更新细分共有描述、派生正文、标签名称、关联新增／解除／关系或理由变化；同 id 改名仍是更新。可展开前后内容。初期只报告确定的字段变更，不调用模型生成“修改总结”。

Git 历史复用 `history()` 与 `readVersion()`；提交消息、时间、分支、dirty 等缺少公开方法的元数据，在 LibraryReader 内执行固定参数的只读 Git 命令补齐，不调用私有 `_git`。只查看该知识库的 Git，先核实仓库根，不误读父目录的源码历史。指定提交用 `resolveCommit()` 校验；历史图不 checkout。

### 7.2 知识网络

直接从 `KnowledgeGraph.getAllTags()`、`getExperiences()`、`getResource()` 与经验的公开 `tagAssociations` 构造展示数据。领域数据仍是标签与经验的二分关联；`/api/graph` 的分页节点和边保持这一结构，并随经验页项返回完整 association membership 展示快照。membership 即使在 tag 不属于当前分页或 focus 一跳资源集合时也保留完整 tag 集合，前端不解析 JSONL、不复制领域关联校验规则，也不根据截断边猜测经验的标签集合。

**超边展示与预算窗口。** 图模式以 tag 为主要节点；一条经验及其完整 tag 集合构成一条超边。完整 tag id 集合相同的事实和派生合并为同一个超边节点，事实／派生身份、标题、relation 和 reason 仍在检查器中逐条保留。tag 保持椭圆胶囊视觉，只显示名称；颜色按投影图的贪心模块度社区确定性分配，以页面主色相为起点在色相环上按社区数等分取色，保持低饱和度，社区数增大时仍能分到稳定颜色。标签的外接圆用于布局占位和间距，连线方向按径向计算并落在可见椭圆边界；不能把节点直接画成圆，也不以椭圆包围盒的四侧端口作为连线核心。tag 布局完成后用统一因子整体缩放：位置项取所有 tag 对的椭圆所需间距与实际距离之比的最坏值，拓扑项取最密连通分量的“不同超边数／tag 数”密度，最终取两者较大者并设 2 倍上限。该统一缩放同时作用于 tag 和超边初始锚点，只改变世界坐标尺度，不改变 tag 的相对方向与拓扑；后续超边局部调整不再反馈 tag。超边渲染为灰色小圆点，中心只显示累计经验数，不额外写“经验组”等类型词。无标签经验不形成可视超边，仍可在资源列表读取。资源达到上千时不得一次绘制全部带文字节点，也不以缩放到不可读冒充全图。默认窗口最多显示 400 个“tag + 聚合超边”节点；一个超边及其全部成员 tag 是不可拆单元，放不下时整体留在窗口外，不能裁切 tag 后误并。窗口标明已载入资源、可视 tag、超边和累计经验数量；孤立 tag 最后按稳定 id 纳入。达到可视预算时停止继续展开并提示使用 tag 的一跳聚焦。

**投影 FA2 布局。** 只有 tag 参加 ForceAtlas2。含 `k` 个 tag 的聚合超边以 `count/(k-1)^1.99456114` 向其中每个 tag pair 贡献权重，同一 pair 的贡献先累积；FA2 再以 `0.17076331` 次幂缩放累计边权，节点质量为 `(degree + 1)^0.03458912`。布局使用固定 seed、单套调优参数、强重力和最多 740 次迭代；少于 3 个 tag 时使用小图参数并保持同一迭代上限。连通分量独立布局、按最近邻间距归一化，再用固定候选边距和调优页面比例稳定打包；相同输入和来源得到相同坐标。布局由后端 Python/NumPy 参考实现计算，按请求内容哈希做有界缓存；布局请求只传 tag id／标题和聚合超边的完整 tag id 集合与累计经验数，不传逐条经验或按 count 展开，后端校验 id 唯一、组引用与数量上限。浏览器只取得坐标并渲染，不运行 FA2；布局失败明确报错，不回退到浏览器重新布局。

**超边节点调整。** 多 tag 超边以成员 tag 的几何质心为初始锚点，单 tag 超边以稳定方向偏移为初始锚点。tag 布局和统一密度缩放完成后，后端只对超边节点执行最多 24 步确定性局部排斥：同时分离邻近超边和 tag，并用锚点引力及最大位移约束限制漂移；tag 坐标不可变，超边调整不反向影响 FA2、分量打包或密度缩放。该阶段不执行全局超边两两力计算或 crossing-force，输出仍由相同请求稳定复现。画布为有界响应式视口，内部平移缩放，不随节点数把页面拉成长图。

超边展示 id 由完整成员 tag id 按 Unicode 码点升序排列后生成，长度前缀同样按码点计数；前后端遵循 [API 编码约定](API.md#post-apilayout)，不使用 JavaScript 的 UTF-16 长度。

**关系线型。** 展示端点方向固定为超边 → tag，不在展示层反转。relation 只有 `Primary` 和 `Related` 两种，映射如下：

| relation | 展示名 | 线型 |
| --- | --- | --- |
| Primary | 主要 | 实线 |
| Related | 相关 | 虚线 |

每个聚合超边到成员 tag 只画一条 spoke。单条经验的 spoke 按上述 relation 使用实线或虚线，不使用箭头、菱形或三角等 UML 符号；累计多条经验的复合 spoke 一律使用实线，不表示具体关系，线宽由重合经验条数单调增加并在 7px 收敛，选中时再加粗。边默认不常驻文字标签，单经验选中时显示中文关系；复合边不显示关系标签。具体 relation／reason 只在检查器逐条列出，不能任选一种冒充整组。线型和图例共用同一 relation 映射。

**渲染与检查器。** 知识图按稳定资源 id 将后端固定坐标交给 Cytoscape.js core 的 Canvas 渲染器；400 个节点和 1600 条 spoke 的展示预算在数据层裁定，平移缩放不触发全图重新布局或数据重取。快照变化使用 Cytoscape 原生元素动画：保留节点从当前视觉位置移动，新增节点和边淡入，删除节点和边完成淡出后才移除；动画中再次切换时停止旧目标并从当前视觉帧重定向，节点移动期间边由同一图引擎同步更新。当前／历史快照切换及自动更新保持当前缩放和平移；首次进入和从列表重新进入时直接重新居中，显式刷新成功后以 Cytoscape 原生 camera 动画重新居中。初始视口以可见 tag 的中位宽度确定缩放，使标签相对屏幕的比例不随网络规模变化；整图在目标缩放下放得下时按图边界正常居中；放不下时先取标签位置的均值，再定位到离该均值最近的 tag 并将其居中，避免打开后停在空白处。右下角提供全局缩略图和当前视口框，缩略图按节点颜色绘制并支持拖动与缩放；布局或视口未就绪时左上角显示旋转加载提示。Canvas 画布不承担可访问语义，节点同时提供稳定的 DOM 按钮镜像供键盘和读屏操作。spoke 端点沿对端方向落在节点可见边界，不能按索引无序分散或在节点边界前制造交叉。点击超边节点只突出该超边、全部成员 tag 和 spoke，不自动缩窄查询范围或打开正文；点击 tag 突出与其直接相连的超边。双击单经验超边可以读取唯一经验，多经验超边必须在检查器明确选择具体经验；tag 仍可阅读或执行一跳聚焦。画布下方检查器逐条保留经验标题、事实／派生类型、relation 和 reason，reason 不以边标签替代。图例只展示实际可视的 tag、超边、relation 和累计线宽语义；窄屏以结构概览和点按选择为主，不把整张图缩成不可读文字。

支持点击当前经验定位其标签邻域，按标签／类型筛选，选择历史版本查看当时图；标题、字段和图数据都带同一快照来源。大图先显示邻域，提供继续展开和范围标记。

### 7.3 运行时网络

- 展示已确认的 OpenLibr 进程及后代的 TCP/TCP6 连接、远端地址、连接状态、观测时间。
- 宿主机网卡是否启用、收发计数／采样速率与进程连接分开展示；宿主机流量不标为 OpenLibr 专属流量。
- 网卡可用、TCP 已连接、模型 API 请求成功是三个不同事实。当前日志没有可靠 HTTP 请求级埋点，本期不伪造模型 API 延迟、成功率、token 吞吐或“网络正常”。
- 不读取凭据或抓取 payload；psutil 权限不足、沙箱网络命名空间不可见或平台不支持时明确“无法观测”，不显示零连接代表健康。

## 8. 页面组织

### 8.1 全站结构

全站采用同一应用顶栏、两级横向导航和内容区域，移除独占宽度的装饰侧栏、总览特供外壳及路由主题覆盖。一级按实际工作分为**运行、知识库、设置**；二级分别为运行现场／进程与连接，以及资源浏览／修改／版本历史。沿用现有 URL 与 API。设置仍保留执行系统／应用的职责分区。

所有页面共用一套中性浅色背景、白色工作面、无衬线字体、细分隔线和克制的青绿色强调。页面标题、工具栏、列表、表单及空状态共用尺寸与间距；不以渐变、衬线大标题、重复卡片及阴影区分页面。全站顶栏的服务状态、暂停和刷新行为一致，切换工作区只改变内容与导航选中项。

### 8.2 工作区与交互

| 工作 | 页面结构与用户操作 |
| --- | --- |
| 确认运行到了哪里、正在做什么 | 运行选择与结果行 → 紧凑连续状态图 → 当前工作行 → 各状态实际工作。地图仅表达位置，不承接详情导航。当前对象、动作与耗时始终在固定阅读区域，不因点节点挤出侧面栏；工作按状态分组，可显式筛选。历史列表是单独页内视图，查看某轮后可返回当前运行 |
| 找到并读懂知识资源 | 搜索与来源／版本选择 → 可切换的资源列表和关系网络 → 关系检查器或资源阅读视图。默认进入关系图，列表作为查找和阅读的辅助视图；图模式以 `view=graph`、列表以 `view=list` 写入路由，刷新、共享链接、切换来源或知识快照更新都不得擅自切换视图。刷新关系图时同时重新取数并把视口恢复到初始居中位置。单击节点只选择并高亮邻域，检查器展示 relation／reason；明确阅读或聚焦后才切换范围。打开资源进入阅读视图并可返回原网络位置。搜索选择不隐式修改邻域，聚焦一跳是独立操作 |
| 核对实际修改 | 比较基线和类型工具栏 → 修改汇总 → 可逐项展开的字段差异。保留本轮与工作区基线区别，避免多层大面板重复展示来源 |
| 查明某个版本的内容 | 提交列表 → 显式打开的提交阅读视图 → 字段差异与补丁，提供返回列表。历史图入口携带真实版本。首项不自动替用户打开详情，不用空详情栏占位 |
| 排查执行设施 | 观测状态与紧凑汇总 → 进程／连接／宿主机接口记录；低频观测依据按需展开，不让指标卡占据首屏 |
| 修改应用配置 | 选择执行系统或应用分区 → 对应表单 → 保存与实际结果。复用现有 revision、未保存编辑、错误及管理确认逻辑。表单和库管理使用同一页面体系 |

空闲保留状态图起点；实际工作、记录和历史按数据出现。初次读取失败显示原因和重试，保留图且不标空闲。服务断连保留旧数据并标记过期。短说明只服务实际内容的理解，不填充预设方法或采样原理。

### 8.3 布局与验收

页面按内容自然排列，不用将流程图拉满视口来消除留白。桌面及窄屏共用阅读顺序，工具栏换行、表格和图局部滚动，不产生整个文档横向溢出。没有依赖悬停才能使用的主要操作。详情阅读、返回、筛选、切换版本和切换工作区都有明确操作语义。

主代理按跨页工作链验收：现场 → 连接 → 资源查找／阅读／返回 → 修改 → 版本列表／阅读／历史资源 → 设置 → 现场。检查统一视觉、浏览位置恢复、旧／空／错误数据及窄屏操作；组件测试通过不能替代整套界面验收。此设计是本次实施约束，不预先宣称用户已认可最终视觉。

LibView 是面向人的本机监控与管理控制台，不是 Agent 的知识入口。人类查看完整知识图或执行管理操作都不会改变 controller 对工作中 Agent 的派生读取授权，也不把可视化内容注入 Agent 上下文。

## 9. 工程结构与 HTTP 边界

```text
libview/
├── DESIGN.md
├── README.md                 # 安装、启动、验收及观测边界
├── API.md                    # 前后端 HTTP 展示契约
├── backend/
│   ├── pyproject.toml        # libview + FastAPI/psutil，依赖 openlibr
│   ├── libview/
│   │   ├── app.py            # HTTP、静态构建产物及启动参数
│   │   ├── monitor.py        # 一次采样、来源一致性与展示投影
│   │   ├── runs.py           # 只读 state／日志
│   │   ├── library.py        # OpenLibr 图、历史和差异读取
│   │   ├── admin/            # 显式管理的有界协作者
│   │   │   ├── __init__.py    # 公开 OpenLibrAdminService／AgentSettingsService
│   │   │   ├── service.py     # OpenLibr 业务管理薄编排
│   │   │   ├── binding.py     # 绑定配置与缓存失效
│   │   │   ├── settings.py    # 脱敏、设置视图与运行状态事实
│   │   │   ├── configuration.py # patch 校验、保存与创建
│   │   │   ├── agent.py       # AgentConfig 的 HTTP／错误／DTO 适配
│   │   │   ├── checks.py      # 静态环境检查
│   │   │   ├── version.py     # 版本与路径探测
│   │   │   ├── library.py     # 库视图、路径保护与生命周期
│   │   │   └── paths.py       # symlink／专用目录／重叠规则
│   │   └── system.py         # 只读进程／锁所有权／网络采样
│   └── tests/
└── frontend/
    ├── package.json
    ├── src/                  # React 页面、图、展示类型与样式
    └── tests/
```

观测 API 只读，管理 API 走显式写入口；两者按读取成本和权限分开，不把全图、正文与历史塞进每次刷新：

| API | 用途 |
| --- | --- |
| `GET /api/overview` | 当前活性、当前／最后运行、状态、进度、变更计数、来源与局部错误 |
| `GET /api/runs`、`/api/runs/{runId}` | 分页运行列表及指定运行的阶段和事件 |
| `GET /api/changes` | 指定本轮／工作区／提交基线的对象差异，分页 |
| `GET /api/graph`、`/api/resources/{id}` | 指定快照或版本的图邻域与资源详情 |
| `GET /api/history`、`/api/commits/{hash}` | 分页提交历史与提交差异 |
| `GET /api/network` | 当前活性证据所关联的进程与网络采样 |
| `GET /api/admin/settings`、`/api/admin/checks`、`/api/admin/models` | 管理表单的当前 OpenLibr 配置、revision、完整应用静态检查及可用 harness model 选项 |
| `GET /api/admin/agent`、`/api/admin/agent/checks`、`/api/admin/agent/contexts` | Agent 自有配置、独立 Agent 静态检查和上下文标识 |
| `POST /api/admin/agent` | 仅当 Agent `config.json` 不存在时显式创建最小配置；校验失败返回 422 且不写文件，已存在返回 409 |
| `PUT /api/admin/settings`、`POST /api/admin/config` | 显式保存配置或创建默认配置；锁竞争、revision 不符和外部改写均返回冲突 |
| `POST /api/admin/library/initialize`、`/api/admin/library/reset` | 显式初始化空库或删库重建；共用库锁并拒绝保留 checkpoint |

观测接口必须显式传递快照／版本来源，版本失效返回 409，不能拿上一轮的 id 偷换成当前正文。管理接口同样绑定服务当前配置，并携带读取时的 revision；浏览器不传任意文件路径。字段及分页格式见 API.md。本期一个服务绑定一个配置；可在设置页修改 `paths.library` 并在保存成功后失效相关缓存、重新绑定读取，也可在启动时指定另一配置。

## 10. 实现后的验收边界

- 静止库、真实运行中、运行成功后 state 清理、强制终止残留 running、失败留 checkpoint、配置不存在／损坏均正确展示。
- 五状态与 action、内部质疑循环、同状态 invocation 保持一致；ask/chat 不虚构更新状态。
- 采样期间 state 变更、pending journal、JSONL 安装中间态、Git HEAD 外移不误报成功或完整快照。
- graph 与计数来自 OpenLibr 严格解析；非法 JSONL 报错，不跳过。改名保留身份；新增、更新、删除与关联差异有针对性断言。
- 图展示验收使用 relation 仅为 `Primary`／`Related` 的隔离夹具；运行中与崩溃场景同样不改历史证据或用户库。
- 网络空闲、权限不足、socket 存在与 provider HTTP 成功明确区分；浏览器断连显示过期。
- 观测前后核对配置、三 JSONL、Git HEAD、index、checkpoint、锁文件未被 LibView 修改。两个进程可分别启动、退出。

已按“Python 依赖 OpenLibr、进程独立、HTTP 向浏览器提供展示投影”的边界实现并完成定向验收；不据此宣称新的跨文件原子性或完整运行归档能力。

## 11. 配置与知识库管理（已实现）

2026-10-31 用户建议增加 Web GUI，用于选择 harness 和 model、修改 OpenLibr 业务配置、初始化和重置知识库；harness 选择落在 OpenLibr 设置页，Agent 页维护 provider 配置、模型发现与模型缓存。本节保留该提案的定位，并记录已落到 OpenLibr 公开入口的核心契约：观测页面仍是只读，管理操作走显式写入口；配置保存与库初始化／重置由程序级设施承担，不在 Web handler 中重写生命周期。初始化和 reset 是库级生命周期操作，不是普通知识 CRUD。

2026-11-01 按配置责任分区修订：harness 在 OpenLibr 设置页选择，Agent 区只展示 provider 配置、模型缓存与上下文；OpenLibr 应用页内把日志等程序设置与知识库分区显示；普通表单只展示 provider 配置与模型相关字段，不把原生 `agent`／`promptMode`／`permissions` 当作常规字段。底层能力仍保留在 HTTP API 和通用 CLI，Agent 页面不展示这些原生选项、执行环境或 transport／上下文 transport 设置。

### 11.1 页面与能力

“设置与管理”入口按所有权分为两个页内分区，不把产品专属设置混进应用配置或库管理：

1. **Agent 执行系统**：不选择 harness，只维护当前产品的 provider_config、模型发现与模型缓存；OpenLibr 所选 harness 仅作只读提示，不能在此切换，也不显示原生 config／executable／exec／environment、沙箱网络、文件访问、transport 选项或上下文 transport 设置。
2. **OpenLibr 应用**：选择 harness（只列已实现、已注册的产品），管理默认 model、业务 paths 与日志等级，并把程序级设置与知识库分开显示；程序设置不随产品切换而改变。知识库区展示库位置、实际解析位置、资源数量、Git 与 checkpoint 状态，以及显式初始化和重置。

| 分区 | 能力 | 与现有设施的关系 |
| --- | --- | --- |
| Agent 区 | 读取 `~/.agents/adapter/config.json` 的 provider_config；展示 `models.json` 缓存（含来源 harness）、发现时间、失效状态和 `contexts/`；刷新模型发现；展示 Agent 静态检查；不选择 harness | 使用 `AgentSettingsService` 并直接消费 `AgentConfig` 公开方法；实现映射由服务注入（默认由 `openlibr.agent.harness.HarnessProducts` 提供），当前 harness 由 OpenLibr 配置选中；LibView 只做 HTTP／错误／DTO 适配，不复制默认值、provider 校验规则或运行期输入。Agent 区与 OpenLibr 区不共享一个混合服务或 checks 端点。视图不显示原生 config／executable、运行期 workspace／paths／env_vals／mode、transport 选项或上下文 transport 设置 |
| OpenLibr 应用 · 程序设置 | 查看并设置日志等级；展示 state／日志等程序级资源位置 | 只修改 Config 中的应用设置；不把日志区嵌进 harness，也不因通用 Agent 调用自动创建运行资源 |
| OpenLibr 应用 · 知识库 | 查看解析后的实际位置、资源数量、Git 和 checkpoint 状态；显式初始化空库；提供语义清晰的重置操作 | 管理行为归 OpenLibr 的公开设施：`KnowledgeLibrary.initialize`／`reset` 负责 JSONL／Git 生命周期，LibView 只负责表单、展示和调用 |

普通表单的字段语义如下；底层原生选项保留在 API 和通用 CLI，不因表单收敛而删除：

| 字段 | 所属区 | 语义 |
| --- | --- | --- |
| `model` | OpenLibr 区 | OpenLibr 保存的默认模型选择，可留空使用产品原生默认；下拉选项来自 Agent 模型发现缓存 |
| Agent `config.json` | Agent 区 | 不含 `schemaVersion`，只保存 `provider_config`（provider 名、gateway、api_key、models）与 `revision`；harness 由 OpenLibr 配置的 `harness` 选中并在加载时注入，不写入该文件 |
| Agent `models.json` | Agent 区 | 模型发现缓存：模型列表、发现时间、失效标记和来源 harness；不含凭据。刷新模型只调用 Harness 模型发现 |
| Agent `contexts/` | Agent 区 | `saveContext` 保存的上下文快照，只经 Agent 公开入口读写 |

HTTP 与通用 CLI 仍接受 `agent`、`promptMode`、`permissions` 等 Agent-side 选项（例如 `chat --harness-option`），但它们属于显式调用或产品运行输入，不写回 OpenLibr `config.json`，也不形成 OpenLibr 的第二套 harness 配置；Agent 页面不展示这些原生选项或上下文 transport 设置。

当前应用边界默认提供 `native` 与 `opencode` 两个 Harness。harness 选择来自 OpenLibr 配置中已实现、可解析的产品，不能只因 config 中存在一个名称就展示为可运行；harness 不持久化到 Agent 文档。`AgentSettingsService` 持有唯一实现映射，按 OpenLibr `harness` 选中实现并在打开时传给 `AgentConfig.open`，创建／更新用例 `createFrom`／`updateFrom`、`products`、`modelLabel` 与 `refreshModels` 都只读取该映射，LibView 只投影结果，不另建 `HarnessProducts` 快照。`products` DTO 同时投影 adapter 声明的 `providerRequired`／`providerId`；前端只消费这两个字段决定 Provider 是否必填、是否固定 ID，不按 `native`／`opencode` 名称分支，新增第三 adapter 不需要修改前端规则。默认映射由应用边界显式构造 `AgentSettingsService` 时传入；测试或下游可注入自定义 adapter，不需要注册表或反射导入。读取只接受当前文档；schemaVersion 1／2／3 明确拒绝。

模型查询统一经由 Harness 的模型发现取得，与 Agent 构造使用同一路径；每个模型条目同时返回稳定 `selector` 与展示 `label`：`selector` 由 adapter 的 `modelSelector()` 决定并用于 OpenLibr 默认 model 保存／校验，`label` 由 `formatModel()` 决定且只用于展示，不硬编码 provider／模型清单。模型选项只来自该发现结果，页面不能手工添加模型。保留“使用原生默认模型”的选择，并说明 sandbox 下 model 为空时仍需显式模型或 adapter 可读的配置文件。`provider_config` 作为 AgentConfig 顶层映射由 Harness 消费，按 provider 名保存必填的 gateway 与 api_key，models 可为空；不保存 header 或 api_key_env。Provider 是否必填与是否固定 ID 由所选 Harness 的 `providerRequired`／`providerId` 声明并在 `products` DTO 中返回：OpenCode 声明可选且不固定，Native 声明必填且固定为 `native`；前端不维护产品名规则。配置 provider 时模型 provider 必须是其中一个 provider 名，Native 的固定规则由 Harness 静态校验落实；裸 URL 字符串不是可写设置；原生认证与插件继续由 harness 管理，不在 LibView 新建一套认证配置。模型缓存展示 label 与 reasoning；reasoning 只是展示与执行参数，不参与 OpenLibr 默认 model 选择，默认选择只承载 provider/name；context window 当前不提供，页面显式说明不展示。Agent 配置页展示 provider 卡片和 OpenLibr 所选 harness（只读，不能在此切换）；不显示原生 config_file／executable／exec／environment、运行期 workspace、transport 选项或上下文 transport 设置。

检查和保存校验统一消费 Harness 契约：基类不可覆写的 `validate(cfg)`（按 cfg.harness.impl 依次分派 Provider 契约、`_validateOptions` 与 `_validateFixedConfig`）、`prerequisitePaths`、`protectedPaths`、`supportedVersion`、`parseModel`／`modelSelector`／`formatModel`。adapter 静态资源声明由 `protectedPaths`／`prerequisitePaths` 承担，只用于 LibView／装配静态检查，不构成运行隔离。OpenLibr 生产路径不调用 `Harness.prepare`；首次 Agent 配置由应用或 LibView 通过 `POST /api/admin/agent` 显式使用 `AgentConfigBuilder` 和 `AgentConfig.saveTo(expectedRevision=None)` 创建，读取端点从不创建文件。创建只写 provider_config 与 revision，harness 由 OpenLibr 配置的 `harness` 选中并复用同一 `Harness.validate` 校验；无效输入不留下 `config.json`，已存在的文件不被覆盖。OpenLibr 保存默认 `model` 时除 `parseModel` 外还必须核对 Agent 自有 `models.json` 的新鲜缓存，并要求提交值等于缓存条目的 `modelSelector()`，不接受 display label；Agent 配置存在 provider_config 时，解析出的 model provider 必须是其中一个 provider 名，Native 的 provider id 由 Agent 配置静态校验固定为 `native`，OpenCode 未配置 Provider 时按原生配置语义处理；模型缓存缺失、stale、损坏、属于其他 harness 或不含所选 provider/name，以及 provider/model 不一致时失败关闭。新增 adapter 不需要在 LibView 增加产品分支；config／database／auth 等 adapter 静态资源由 `protectedPaths` 声明，LibView 只做通用路径重叠检查。`protectedPaths(cfg, *, environment)` 接收 `EnvConfig.env_vals` 与本次显式 override 合并后的完整装配环境；LibView 在应用边界显式传入该环境（`create_app` 省略时取进程环境），不自行推断 adapter 的 XDG 或安装根。版本检查只读取 adapter 的 `supportedVersion`；为 `None` 表示不约束版本，不从 docstring 或产品名推断。环境检查应区分“程序存在”“版本符合”“沙箱资源可访问”和“实际模型请求成功”。静态检查不调用模型，也不能根据 TCP 连接宣称模型可用；是否增加用户主动发起的模型连通测试及其具体请求，另行确定。`AgentSettingsService` 只解析 HTTP 参数并调用 `AgentConfig.createFrom`／`updateFrom`；这两个用例复用 AgentConfig 的 JSON 内部读取、基类 `Harness.validate(cfg)` 与显式环境的 `protectedPaths` 完成创建／更新校验并保存。创建／更新保存前，LibView 应用边界以只读方式打开 OpenLibr `Config`，候选 harness 由其中的 `harness` 选出；若已有默认 model，则用该 harness 的 `parseModel` 解析该选择并检查 provider 与候选 Provider 一致，不一致返回 422 且不写 Agent 配置。该校验通过 `validateCandidate` 回调传入用例，AgentConfig 不依赖 OpenLibr Config，也不写回 OpenLibr 配置。`AgentChecksService` 消费同一 Agent 配置、模型缓存与 Harness 契约做版本／环境检查，不创建 Agent，也不新增协议；模型缓存缺失、损坏或过期时 Agent checks 失败关闭，显式 refresh 重新发现并原子修复。pipeline 与 Agent 构造不读取 `models.json`，Agent 在构造时由 Harness 实时发现模型，因此缓存损坏只影响 LibView 的展示／选择与 checks。应用检查和 Agent 检查是独立入口：`ChecksService` 经 `/api/admin/checks` 只报告 Python、Git 与 OpenLibr 资源路径；`AgentChecksService` 经 `/api/admin/agent/checks` 报告 Agent 配置、安装资源、adapter 静态资源声明和模型缓存，二者都不请求模型。VersionProbe 使用同一 root+harness PATH 环境，不回退宿主 PATH。adapter 装配、统一静态校验或 adapter 静态声明解析失败是 checks 与保存校验的一等错误：checks 返回 unavailable；保存时路径越界先按 400 拒绝，其余安装缺失按 422 返回，静态声明校验失败关闭，不跳过该 adapter。

### 11.2 配置保存与生效

- 页面绑定服务当前监控的配置，不把浏览器传入的任意路径当成已授权管理目标。OpenLibr 区只允许编辑业务 `paths`、`harness`、默认 `model` 与 `logging`；Agent 配置文件与 Agent 资源根由 Agent 自有目录管理。库路径不得与配置、state、日志、临时目录、产物、工作目录，或 Agent adapter 通过 `protectedPaths(cfg, *, environment)` 静态声明的 config／database／auth 资源及 Agent 目录重叠；这些声明只用于静态检查，不构成运行隔离。Agent 配置存在但无效、无法装配或无法给出 adapter 静态资源声明时，涉及路径的保存失败关闭；配置缺失时只使用 OpenLibr 自身资源，不阻止库路径保存。
- 可写性是两个独立结论：顶层 `settings.writable`／`blockedReason` 只表示配置文件是否可写，并仍受运行锁和未处理 checkpoint 的全局保护；`library.writable`／`blockedReason` 只表示知识库初始化／重置等库操作是否可用。两者不互相冒充。
- 库路径为 None、库已损坏、包含外来条目或 symlink 指向，只影响库操作和本次涉及库路径的变更，不阻止模型、日志或其他无关应用设置的保存。知识库初始化／重置仍按库自身条件严格校验。
- 只有本次补丁明确修改 `paths.library` 或任一 adapter 声明的路径映射时才验证对应路径范围；保存模型、日志或其他无关设置时不因当前库不可用而失败，但保存模型仍要求 Agent 模型缓存新鲜且包含所选模型。新的安全库路径可以替换旧的坏库、外来条目或 symlink 指向，旧目录保持原样，不被删除、清理或迁移。
- 用户显式把已配置的库路径改为 null 或空字符串仍拒绝；原本为 null 且本次未编辑库路径时，通用设置保存允许。未配置库只使库操作保持禁用，并提示先在应用分区填写并保存路径。
- OpenLibr 区普通表单提交 OpenLibr 业务设置、`harness`、默认 `model`、业务 `paths`（含库路径）与 `logging`，经 `PUT /api/admin/settings` 保存；Agent 区的 provider_config 由独立 `PUT /api/admin/agent` 保存到 Agent 自有 `config.json`。两个 patch 不共享字段，互不写回对方文件；Agent 保存前读取 OpenLibr 默认 model 做 provider 一致性校验（不一致 422，不写 Agent 配置），该校验通过 `validateCandidate` 注入 `AgentConfig` 用例；Agent 保存先写 `config.json`，成功后再 best-effort 将 `models.json` 标记为 stale，需要显式刷新；配置写失败不改变缓存，缓存失效失败不回滚已发布配置。HTTP API 与通用 CLI 仍接受 adapter 已注册的 transport 选项，其中 OpenCode 的 `agent`、`promptMode`、`permissions` 属于显式调用或产品运行输入；Agent 页面不展示这些选项、原生 config／environment 或上下文 transport 设置。前端导航与设置页已拆成 Agent 区和 OpenLibr 区：Agent 区只展示/编辑 provider_config（harness 仅只读提示）、刷新并显示模型缓存失效状态与 reasoning、列出上下文，并提供前往 OpenLibr 配置页选择 harness、默认模型与业务路径的链接，同时消费 `/api/admin/agent/checks` 展示 Agent 静态检查；OpenLibr 区编辑 OpenLibr 业务配置、`harness`、默认 model、业务 paths 与 logging，模型下拉选项来自 Agent 模型发现缓存，并只消费 `/api/admin/checks` 的应用检查。模型缓存失效或损坏时，Agent 区提示显式刷新，OpenLibr 区提示前往 Agent 配置区；损坏缓存不阻止 OpenLibr 业务配置保存。
- GET 稳定读取原始配置字节并绑定 `sourceRevision`；`SettingsView` 只投影 OpenLibr 业务 `harness`、默认 `model`、业务 `paths` 与 `logging`，不内嵌 Agent 配置，也不携带 Agent 执行环境，因此不产生环境值脱敏；凭据类字段仍按既有设置投影返回 null 并列入脱敏字段。PUT 基于该读取结果构造候选配置，只替换明确提交的字段，未提交字段保留；候选配置仍经 Config 校验、harness 选择检查，以及仅在修改 `model` 时进行的 Agent 模型缓存与 provider 一致性校验。
- 实际保存次序是：PUT 先比较 binding／请求 revision，验证候选 Config，再进入 `RunLog.maintenance` 取得 state 互斥并拒绝保留 checkpoint，最后由 `Config.save(expectedRevision=revision)` 自行取得配置锁并在锁内两次复核 revision。调用方不得在 `save` 外再嵌套 `Config.lockFile`，避免同一 flock 自冲突。
- 配置保存影响后续调用，不在线更换当前 Agent 的 harness、model 或权限。锁竞争、revision 不符或文件被外部改写都明确失败并保留原文件。
- 观测页面仍保持只读；管理操作走显式写入口。同源保存成功后重新读取实际配置、失效相关采样／图／历史缓存并返回最新 `SettingsView`。

### 11.3 初始化与“重置”的语义

初始化只针对尚不存在的库（或仅含共享锁文件的空目录），创建符合既有存储约定的三份空 JSONL，不覆盖已有 JSONL、不启动 Agent，也不创建空 Git 提交。初始化不提前建立 Git 仓库；首次成功更新仍按既有收尾契约决定是否建库。

**重置方向已由用户确认（2026-10-31）：删除旧知识库，重新初始化。** 不实现直接知识 CRUD，也不采用归档旧库或保留原 Git 历史的重置方式。删除范围包括专用知识库目录中的三份 JSONL 和库自身的 Git 历史，然后在原配置位置建立新的空库。实现保留库根目录和原 `.openlibr.lock` inode，防止并发者因换锁分裂；重置不依赖严格 JSONL 解析，因此损坏库也能执行。

这是终止旧库并创建新库的库级生命周期操作，不是绕过固定事实不可整体删除约束的普通 CRUD，也不能以只清空三份 JSONL、留下旧历史和身份预留的方式冒充完成重置。同一知识库内的历史资源 id 不可复用规则保持不变。

执行前应展示目标库及将删除其 Git 历史的结果；只处理经校验的专用知识库目录（顶层只允许三份 JSONL、`.git` 和 `.openlibr.lock`），不能因为配置的路径包含其他资源就一并删除。拒绝危险根路径、符号链接祖先或知识文件、外部 gitdir／common-dir／linked worktree 登记及跟踪非知识文件的仓库。配置、认证、日志、会话与 checkpoint 不因“重置知识库”被顺带删除。删除后初始化失败必须如实报告实际剩余现场，不能宣称已恢复旧库或重置成功；核心不回滚成假成功。

管理写入必须与 CLI 共享 OpenLibr 的运行／库互斥规则；只读活性采样不是写锁。库被占用或存在未处理 checkpoint 时不直接覆写现场。公开入口已经收拢在 OpenLibr：`RunLog.maintenance` 复用 CLI 的 state 锁并拒绝 checkpoint，`KnowledgeLibrary.lockRoot` 复用 CLI 的 `.openlibr.lock`；LibView 不自行取得或替换这些锁。

### 11.4 实施顺序与验证

1. 配置只读检查、harness／model 选项及配置编辑保存（核心 revision 冲突检测与锁已提供）。
2. 显式创建配置和初始化空库，保存后刷新现有监控页面（`KnowledgeLibrary.initialize` 已提供）。
3. 按已确认的“删库并重新初始化”语义实现库管理（`KnowledgeLibrary.reset` 已提供，共用锁与失败现场报告）。

验证按边界选择：配置合并／脱敏／选项映射、revision 与锁冲突、默认 model 的 provider/model 一致性、Provider 按 harness 的可选／必填与部分填写提示、reasoning 不参与默认选择、分区字段投影（Agent 页只出现 provider_config、模型缓存与上下文，`harness`／默认 model／业务 paths／知识库只在 OpenLibr 区，原生 config／environment／transport 选项不出现在 Agent 页）用单元测试；真实配置保存、外部改写冲突、CLI 互斥、checkpoint 保护、库操作可写性分区、坏库／未配置库不阻断无关设置保存、路径变更范围校验及初始化／重置失败保留用隔离目录集成测试；最后通过浏览器验证编辑—保存—重新读取及监控刷新。还要验证 API／CLI 仍能保存底层原生选项，不能因表单收敛而回归成配置删除。模型静态列表与替身连通测试不作为真实模型就绪验收。页面字段分区已收敛并通过前端定向测试、构建及主代理浏览器验收，记录见 [VERIFICATION.md](VERIFICATION.md)。

### 11.5 已实现的公开管理契约

| 入口 | 契约 |
| --- | --- |
| `Config.revision(configFile)` | 返回原始文件字节的 sha256；文件不存在返回 None |
| `Config.lockFile(configFile)` | 在 `.<config 文件名>.lock` 上非阻塞独占；竞争以 `ConfigBusyError` 失败 |
| `Config.save(*, expectedRevision=未传)` | 始终在配置锁内以 0600 原子替换；给定 revision 时在入锁和发布前两次比较原始文件，不符抛 ValueError 并保留原文件；None 使用 createOnly 链接语义要求文件仍不存在 |
| `RunLog.maintenance(config)` | 取得与 CLI 相同的 `.<state 文件名>.lock`，锁内读取快照并拒绝任何保留 checkpoint（损坏也拒绝）；可创建锁文件及父目录作为互斥设施，但不创建运行、日志或 state，退出只释放锁 |
| `KnowledgeLibrary.initialize(root)` | 只接受不存在或仅含锁文件的空目录，创建三份空 JSONL，不建 Git；返回 `{path, status:"initialized", counts:{facts:0,derived:0,tags:0}, git:false}` |
| `KnowledgeLibrary.reset(root)` | 保留库根与 `.openlibr.lock` inode，删除旧三份 JSONL 和库自身 `.git`，建立新空库；返回 `status:"reset"` 的同形结果 |
| `KnowledgeLibrary.lockRoot(root)` | 不加载 graph 的公开库锁；实例 `lock()` 复用同一实现 |

实际调用次序如下。配置 GET 稳定读取原始字节，把 `sourceRevision` 绑定到当前配置；配置 PUT 先匹配 binding／请求 revision，构造并验证候选 Config，再进入 `RunLog.maintenance(config)`，最后调用 `Config.save(expectedRevision=revision)`；配置锁只由 `save` 取得并在锁内两次复核 revision。库操作仍在外层 `Config.lockFile(boundConfigPath)` 内重新读取配置并匹配 revision，随后进入 `RunLog.maintenance(config)`，最后调用 `KnowledgeLibrary.initialize`／`reset`，由库方法取得同一 `.openlibr.lock`。checkpoint 保护和锁竞争都直接失败，不排队、不覆写。无效目标、已有库或不安全目录抛 ValueError（后端映射为拒绝），删除或新库写入失败抛 OSError 并附实际剩余现场。管理与日常 CRUD 分开，初始化／reset 不进入普通经验编辑接口。
