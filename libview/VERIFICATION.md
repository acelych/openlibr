# 首版验收记录

日期：2026-10-31。本文件是历史验收记录，描述当时实现与当时浏览器断言，不是当前设计约束；现行行为以 [DESIGN.md](DESIGN.md)、[API.md](API.md) 和 [README.md](README.md) 为准。验证范围为已批准的独立只读监控台，不运行根项目全量测试，不以监控夹具冒充真实模型业务验收。

## 已完成验证

| 边界 | 实际验证 |
| --- | --- |
| OpenLibr 公开读接口 | 快照不存在／不创建文件、有效 checkpoint、坏 digest、版本／布尔值、非法文件、严格比较、与 history 同形；首轮相关定向测试分别 22、12、3 项通过 |
| 非有限数字常量 | 后续补充拒绝 NaN／Infinity／-Infinity，包含正常发布快照的定向测试 11 项通过 |
| 观测后端 | 首轮 unit 2 项、integration 18 项通过；随后针对采样一致性、阶段证据、历史／实时隔离、配置切换、checkpoint 归属、关系理由差异和图跨页边的新增／受影响用例分别验证通过；不累加重叠用例为覆盖数量 |
| 前端 | 定向收尾时 6 个文件、29 项通过；随后真实 elapsed 结构、活跃增长／停止冻结、中文进度和关联理由差异的 3 个文件、18 项通过；TypeScript 检查及 Vite 构建通过 |
| 浏览器集成 | 真实 Chromium、生产 FastAPI 服务及前端构建产物：23 项通过，无 JavaScript 异常 |

## 浏览器集成的实际证据

脚本和结果位于本次工作区的 `.agents/libview-acceptance/`（忽略目录，不纳入产品源码）：

- `verify.py`：使用实际 `libview` 命令启动生产服务，通过 Playwright 驱动 Chromium，退出时回收服务和夹具进程。
- `run_fixture.py`：隔离的真实 RunLog／flock／PID／本机 TCP 夹具，无模型调用，不声称是 controller 全业务执行。
- `result.json`：23 项全部通过。
- `verify_reason.py`：最后补充结束原因展示及停止时不继续脉冲后，对最终构建做定向浏览器检查；结束原因与 stopped 活性同时正常显示，未重复整套浏览器验收。
- `overview-desktop.png`、`knowledge-desktop.png`、`git-desktop.png`、`overview-mobile.png`、`failed-checkpoint.png`：界面截图。

只读载入历史真实模型验收库 `.agents/add-live-20261031-glm53/`，核对 3 条事实、2 条派生、3 个标签、8 个图节点、3 个知识库提交及五状态完成记录；资源详情和提交版本图可正常打开。源配置、JSONL、Git 文件与日志在验收前后内容哈希相同。

隔离夹具验证实际锁持有者与 PID 被判为 running；同一进程推进状态后前端更新；三个耗时随真实采样增长；新增事实从 checkpoint 基线显示；本机 ESTABLISHED TCP 归属于夹具进程；失败后释放锁、显示 stopped 并保留 checkpoint。

还验证了 390px 移动端无文档横向溢出、监控服务断连保留旧图并标记过期、配置不存在不创建目录且页面正常呈现。中途发现的验收脚本定位器不匹配／多元素问题已修正；通过结论以最后一次完整结果为准。

## 保留边界

- 浏览器运行中场景使用观测夹具，不额外调用真实模型；真实模型历史数据来自已有验收。
- 当前没有可验证的 provider HTTP 健康埋点，也没有完整的历史运行—提交持久映射。
- 进程／锁／网络能力以本机 Linux 实测为准；权限不足或不可见时降级为未知，不宣称其他平台同等能力。
- 文件变化检测和 checkpoint 读取没有扩大 OpenLibr 的三文件事务保证。

## 启动方式修订

用户确认不需要 LibView 独占虚拟环境后，改为与 OpenLibr 共用当前 Python 环境，使用普通 `libview` 命令。已删除本轮创建的 `libview/backend/.venv`（删除前占用约 188 MB），安装及测试说明同步更新。

`.agents/libview-acceptance/verify_shared.py` 已用共享环境中的真实 CLI 启动服务，核对历史库计数、五阶段完成记录、Git 历史和前端静态页均正常。原浏览器验收记录保持其历史事实，不要求为日常运行安装 Playwright。

## 安装／卸载脚本

- `bash -n libview/install.sh libview/uninstall.sh` 通过；两个脚本的真实 `--check` 均通过。
- `tests/test_installation.py` 的 11 项 integration 定向测试通过：从含空格路径及其他工作目录调用、检查模式不安装／不删除、缺少构建工具、旧运行时、包管理器失败、安装参数与构建产物、无 Node/npm 的卸载、重复卸载和共享数据保留。测试实际执行 Bash，包管理器使用隔离替身，不卸载宿主机应用。
- 实际执行 `./libview/install.sh` 完整通过环境检查、共享 Python 环境安装、锁文件依赖安装和生产构建，并验证安装后的 CLI。未对当前使用中的应用执行真实卸载；删除范围已由隔离夹具验证。

## 缺失数据的正常空状态

按用户要求，缺失配置／目录不再产生观测错误或采样过渡提示；新增 `configuration` 展示状态区分 missing、ready、invalid。后端 4 项定向 integration 测试通过，覆盖缺失不创建、空目录、配置稍后出现的自动识别、空知识库及损坏配置仍报错；前端 2 项定向组件测试通过，验证正常空状态无警告与 invalid 诊断保留。TypeScript 与生产构建通过。运行频率经前端实际查询配置核对并写入 README。

## 配置、环境与知识库管理验收（2026-11-01 补充）

本节记录新增“设置与管理”页面的验收，不修改首版只读监控台的历史结论。证据使用临时目录、合成记录和原生工具替身，不修改用户配置或知识库，也不属于真实模型验收。

主代理浏览器验收脚本为 `/tmp/opencode/openlibr-admin-acceptance.mjs`，结果文件为 `/tmp/opencode/openlibr-admin-browser-o5IOLU/result.json`。该脚本使用真实 Chromium、生产 FastAPI 服务、当前前端构建产物及隔离临时 fixture（含 OpenCode `models`／`--version` 替身）执行了以下流程：

1. `GET /api/admin/settings` 返回缺失配置状态，且不创建配置文件。
2. 浏览器显式创建默认配置，磁盘文件权限为 `0600`。
3. 通过原生模型列表替身选择模型，修改 logging 并新增含点环境变量 `fixture.SECRET`；保存后磁盘保留完整键名和值，后续 `GET` 响应不再包含该敏感值。
4. 静态检查与模型枚举使用 fixture 可执行文件，不调用模型；检查通过仅表示程序／版本／资源可见。
5. 外部进程用 `Config.save()` 修改配置后，浏览器使用旧 revision 保存得到冲突；浏览器草稿保持 `ERROR`，磁盘保持外部写入的 `WARNING`，未自动覆盖。
6. 初始化空库生成三份空 JSONL，未创建 Git 提交。
7. 输入完整库路径确认重置，删除真实临时 Git 历史（提交 `581d6204`）和旧知识内容，保留 config 与 logs，并重新建立空库。

同一脚本的最后一项 390px 移动端检查当时失败：64 字符 revision 未换行导致 `document.scrollWidth > window.innerWidth`，证据截图在 `/tmp/opencode/openlibr-admin-browser-o5IOLU/settings-mobile.png`。`result.json` 因此记录 `success:false`，其中已通过项为 7 项；不能把该次运行写成整套全部通过。

修复长 revision／长值换行后，使用同一临时 fixture 及长 model、含点长变量名、含点长 scope 的临时副本做定向移动端复检，未重复上述 7 项业务操作：

- 检查脚本：`/tmp/opencode/openlibr-admin-mobile-check.mjs`
- 截图：`/tmp/opencode/openlibr-admin-mobile-fixed.png`、`/tmp/opencode/openlibr-admin-mobile-long.png`
- 结果：`window.innerWidth = 390`，`document.documentElement.scrollWidth = 390`，`document.body.scrollWidth = 390`，`pageerror = []`
- 检测到的视口外元素仅为横向可滚动侧栏内的 nav 项，不扩大 document 宽度。

定向端到端补充命令及结果：

```text
python -m pytest -q tests/workflows/test_end_to_end.py -m "e2e and fake_model"
7 passed, 1 skipped, 61 deselected
```

跳过项为 `test_real_sandbox_cli_completes_ask_over_loopback`，当前环境没有 `bwrap`。该命令使用 fake model，不是真实模型实测，也不扩大为全量回归。

交接记录中已有的后端首轮 43 项、管理 22 项加新增 2 项、读取 6／3 项、前端 30 项及单节点修复结果均为各自范围的定向结果；本次不重复执行，也不相加以声称独立总覆盖。管理页浏览器流程使用合成 fixture 和原生工具替身，未执行真实模型请求；用户配置、知识库和认证资源未被本次验收修改。

## 设置页所有权分区与结构化表单重构（2026-11-01 补充）

本节是当时实现和验收的历史记录；其中关于 `AgentConfig` 管理配置、目录或缓存的旧表述不作为现行设计。当前实现与验证范围见 [PENDING](../docs/PENDING-CODE-ALIGNMENT.md)，现行契约见 [DESIGN.md](DESIGN.md) 和 [API.md](API.md)。

本轮最终范围同时包含 LibView 前端设置页和 LibView 管理后端；不改变三份 JSONL 约定。**下列“后端能力调整”和浏览器断言记录的是当时实现。后续配置所有权调整已把 harness 移到 OpenLibr 配置，并移除 Agent 文档中的 harness、`schemaVersion`、paths、environment、exec、config_file、executable 与 options；这些历史断言不再表示现行行为。**

现行配置所有权：

- OpenLibr `~/.config/openlibr/config.json` 保存 `harness`、`model`、`paths`、`logging`；`harness` 是 adapter 产品名。
- Agent `~/.agents/adapter/config.json` 只保存 `provider_config` 与 `revision`；不保存 harness、`schemaVersion`、paths、environment、exec、config_file、executable、options、headers 或 api_key_env。
- `AgentConfig` 仍在内存持有 harness，由 OpenLibr 选中的 `impl` 注入；`HarnessProducts` 位于 `openlibr.agent.harness`，`openlibr.assembly.harness` 只再导出。
- Agent 页编辑 provider/model；OpenLibr 设置页选择 harness 与默认 model；Agent create/update 请求不接受 harness。
- `models.json` 是模型发现缓存，包含来源 harness 和已发布配置 `sourceRevision`；当前证据与运行环境限制见 [PENDING](../docs/PENDING-CODE-ALIGNMENT.md)。

后端能力调整（当时）：

- `SettingsView.library` 增加 `writable: boolean` 和 `blockedReason: string|null`。顶层 `settings.writable`／`blockedReason` 只描述配置文件可写性与运行锁、未处理 checkpoint、配置目录权限等全局阻止；`library.writable`／`blockedReason` 描述知识库操作能力。坏库、库外条目、symlink 或未配置库路径不再阻止模型、业务路径和无关应用设置的保存。
- 当时 harness 写入校验按选中 Harness 子类的 `configSchema` 可编辑选项过滤，`agent`／`promptMode`／`permissions` 作为已有底层值保留但普通表单不再提交。该 harness 写入路径已随后续所有权调整移除，现行 OpenLibr 设置只接受单值 `harness`、`model`、业务 `paths` 与 `logging`。
- 当时仅当 patch 触及 `paths.library` 或 `paths.opencodeConfig` 时执行库路径校验，`paths.library=null` 时仍可保存 harness model、logging、environment 等通用设置。现行 OpenLibr 设置只保留业务 `paths`，`paths.opencodeConfig` 已移除；显式删除已有库路径仍返回 422，修复库路径不要求旧库是专用目录或非 symlink，库初始化／重置仍严格校验。

前端页面（当时）把“Agent 执行系统”和“OpenLibr 应用”分成两个始终挂载、以 `hidden` 切换的 `tabpanel`，保留跨 tab 未提交输入；显式重读或保存成功后通过 epoch 重置局部表单状态。静态检查复用同一次 `checksQuery`：`path.library`／`path.logs`／`path.state` 归入应用区“应用资源检查”，执行系统区保留 Python、Git、harness、沙箱、原生配置和通用运行资源。后续所有权调整把 harness 选择移到 OpenLibr 设置页，Agent 区只维护 provider/model。

主代理真实 Chromium 验收使用隔离 config、fake native version／models CLI、真实生产 FastAPI 和当前 `dist` 构建产物，不调用模型，不修改用户配置、知识库或认证数据：

- 脚本：`/tmp/opencode/openlibr-settings-ownership.mjs`
- 结果：`/tmp/opencode/openlibr-settings-ownership-bn3c6U/result.json`
- 截图：同目录 `execution-mobile.png`、`application-mobile.png`

以下 7 项为当时浏览器验收记录；其中 harness 在执行系统页、环境变量与 `agent`／`promptMode`／`permissions` 的断言已被后续所有权调整取代，只作为历史证据。实际通过的 7 项：

1. 当时 harness 是执行系统第一个选项，OpenCode 字段随选中项渲染；应用区的日志／库字段不在执行页显示；页面无 JSON 编辑器和 native 内部字段编辑。
2. 当时库路径为 `null` 时仍可保存模型修改，并保留已有 `agent`／`promptMode`／`permissions` 值；这些 Agent 侧字段已随后续所有权调整退出普通表单。
3. 当时跨 tab 后未点击“添加”的环境变量输入仍保留；无库时库初始化和重置按钮保持禁用。环境字段已随后续所有权调整移除。
4. 当时结构化只读路径、路径绑定和继承变量 `TERM` 可保存；未知绑定目标被前端拦截。现行 Agent 文档不包含这些环境字段。
5. 应用区保存日志等级和库路径不会改动 runtime 配置。
6. 执行页和应用页在 390px 视口下均为 `scrollWidth = 390`，无文档横向溢出。
7. 页面运行期间 JavaScript 异常为空（`[]`）。

此前前端定向单测与构建结果保留在各自验证范围；本节不把 7 项浏览器结果与单测数量相加，也不重复计算。静态检查归属调整后，仅新增 1 项定向组件断言并单独运行通过，随后执行一次生产构建通过；未重跑上述 7 项浏览器流程，主代理复用先前浏览器结果，仅核对分区 DOM。

## 状态地图与监控主屏收敛（2026-11-02 补充）

本轮仅调整 LibView 前端和当前展示文档。五个业务状态、状态内活动及完成依据仍以主设计为准；观测 API、控制面和设置页写入行为未变。

- 状态地图的定向组件测试：最终 `npm test -- src/components/StageGraph.test.tsx`，13 项通过；验证当前位置、内部循环、方向与转换条件、手动查看和键盘选择、冻结位置、终点完成证据。
- 总览的定向组件测试：主改动 `npx vitest run src/pages/OverviewPage.test.tsx`，15 项通过；随后恢复运行列表分页，新增分页断言及受影响的历史选择断言分别单独通过。未把重叠执行累加为总覆盖。
- 顶栏的定向组件测试：`npx vitest run src/components/Layout.test.tsx --reporter=verbose`，7 项通过；移动诊断浮层定位修复为 CSS 变化，由浏览器定向复检。
- 最终 `npm run build` 通过 TypeScript 检查和 Vite 生产构建。构建仍有大于 500 kB 的分块体积提示，本轮未额外扩展为构建拆包改造。

主代理使用真实 Chromium、生产 `dist` 资源和合成只读 API 响应进行浏览器验收；这验证浏览器中的展示与交互，不冒充后端业务或真实模型实测。脚本为 `/tmp/opencode/libview-map-acceptance.py`，证据目录为 `/tmp/opencode/libview-map-acceptance/`。

首轮 `result.json` 记录了已通过的地图定位、手动查看时状态推进、恢复跟随、同状态动作／对象更新、暂停、历史隔离、停止原因，以及 1440px、1024px、390px 展示检查。桌面地图宽 1086px，390px 节点宽 298px；默认页面无文档横向溢出，无 JavaScript 页面异常。该轮在随后展开移动端全局诊断时发现浮层横向溢出，不能记作整套通过。

修复浮层定位并恢复历史列表翻页后，重建生产资源，使用同脚本的 `--finish-only` 定向补验；`result-finish.json` 记录移动诊断位于 `x=12`、宽 `366`（视口 390px）、键盘选择及回到当前位置、ask 简洁调用展示、无 JavaScript 页面异常。未重复已经有效的地图定位检查。

截图包括 `desktop.png`、`width-1024.png`、`width-390.png`、`mobile-diagnostics-fixed.png` 和 `ask.png`。本次未修改用户配置、知识库、checkpoint 或既有验收证据，未调用模型，也未执行根项目或前端全量测试。

### 默认未运行场景修正

用户指出上一轮正常空闲场景仍隐藏地图并堆叠未知占位后，改为观测与地图拓扑分离：参考地图始终显示，只有正常观测确认无运行时才把“未运行”标为起点当前位置。

最终定向结果分别为 StageGraph 23 项、OverviewPage 24 项、Layout 12 项通过；均为对应组件文件的测试，不与前轮结果累加。随后生产构建及 TypeScript 检查通过。

主代理以 `/tmp/opencode/libview-idle-acceptance.py` 对生产资源执行真实 Chromium 验收，使用合成只读 HTTP 响应。`result-idle.json` 记录缺配置、已有配置无运行、390px 空闲页面三项通过：五个业务节点均可见，起点显示“未运行”，没有未知入口／位置和空卡片，移动端无横向溢出。脚本随后因移动端按钮隐藏文字而定位不到“刷新”中断；这是验收定位器问题，未记作完整流程通过。

调整定位器后用 `--finish-only` 补验其余场景，`result-idle-finish.json` 记录观测失败仍保留地图且不标未运行、阶段记录为空但有实际 activity 时正确定位、手动查看与返回当前位置三项通过，JavaScript 页面异常为空。截图为同证据目录的 `idle-desktop.png`、`idle-mobile.png`；本次未修改真实用户数据或部署远端服务。

### 统一分支状态图与实际事件工作台

用户进一步指出卡片式布局、固定方法说明与仅覆盖更新流程的问题后，主屏重建为连续 SVG 图及相连事件观察栏，包含 add／merge、ask、chat 三条路线。内部步骤、动作列表与守卫说明不再作为画布正文；正常观察栏仅显示该位置的实际记录。

本轮定向结果：图组件整体首次 14 项通过；后续类型／滚动修复后的整体 15 项通过，新增尺寸变化与几何逻辑再分别运行受影响断言通过。总览与事件辅助函数在最终逻辑调整时 26 项通过；随后针对 ask／chat 计数隔离及跟随的 2 项断言通过。顶栏 17 项通过。后端 `tests/test_runs.py` 9 项通过，包含消费事件的原阶段／原对象归属和旧日志兼容。以上范围存在重叠，不合计为独立覆盖总数。最终生产构建及 TypeScript 检查通过。

主代理浏览器证据位于 `/tmp/opencode/libview-unified-map/`，使用生产资源和合成只读 API 响应：

- `/tmp/opencode/libview-unified-map-acceptance.py`：`result.json` 记录空闲统一拓扑及无固定说明；修正刷新按钮定位器后，`result-running.json` 记录当前对象和同时间不同对象事件保留、节点事件隔离、手动查看及恢复跟随、merge 初始贴标签、ask 实际定位。该轮随后发现手机尺寸切换后未重新居中，未记作完整通过。
- `/tmp/opencode/libview-map-final.py`：补充尺寸监听后，`result-final.json` 记录全视口画布、ask 不显示更新计数、手机检索与会话定位、收尾／成功区别、失败位置及原因等已完成检查。该轮末尾的读取错误断言曾使用不匹配的提示标题；调整定位器后单独用 `--error-only` 验证，`result-error.json` 确认初次观测失败仍保留全部路线且不误标空闲。
- `--geometry-only`：`result-geometry.json` 记录响应式逻辑高度、桌面实际对象／事件展示和手机会话定位。随后仅收敛窄屏高度，`--mobile-only` 的 `result-mobile.json` 确认 390px 使用紧凑场景、当前位置在视口内且无文档横向溢出。

最终截图为 `idle-current.png`、`events-current.png`、`chat-mobile-compact.png`。浏览器记录均无 JavaScript 页面异常；不将这些合成运行截图称为真实模型验收，不重复既有完整业务验收，不修改用户数据或部署远端服务。

### 全站重新排布（取代上述界面布局）

用户否定前述版本的整体视觉及交互后，重新制定 DESIGN 第 8 节，统一实施全站信息架构。上述“统一地图与相连观察栏”保留为历史实施记录，不表示用户认可，也不作为当前界面说明。

本轮整体调整：左侧装饰导航与总览专属主题被统一顶栏和“运行／知识库／设置”两级横向导航替代；六页共用中性视觉和控件。运行位置图变为只读，不因点节点打开侧栏或改变记录范围；当前工作与记录按纵向阅读顺序排列。资源默认列表，资源及提交进入明确的阅读视图，并提供返回；来源、浏览模式、筛选与列表位置按上下文保留。设置页继续使用原有保存／冲突／管理逻辑，移除无修改时的大块空变更预览。

定向验证按实际改动分开执行，存在迭代重叠，不相加为覆盖总数：

- 共享外壳 `Layout.test.tsx`：19 项通过，检查跨路由导航分组及统一 chrome；路由滚动 `App.test.tsx`：1 项通过。
- 第一轮运行页与图 `OverviewPage.test.tsx`、`StageGraph.test.tsx`：25 项通过。后续历史读取失败和完成态记录范围调整后，运行页 15 项通过；最终空内容与筛选调整仅运行受影响 5 项通过，未重复运行图测试。
- 知识库交互 `LibraryPages.test.tsx`：首轮 6 项通过；后续阅读滚动新增 2 项、链接文案涉及的 1 项分别通过。共享表单仅展示调整，不重复整套配置业务测试。
- 生产构建包含 TypeScript 检查，通过；Vite 大 chunk 提示仍为警告。无本轮后端业务修改，不重复此前后端验证。

主代理使用真实 Chromium、生产构建资源与合成只读 API 验收，脚本 `/tmp/opencode/libview-rebuild-acceptance.py`，证据目录 `/tmp/opencode/libview-unified-map/`：

- `result-rebuild.json`：六项跨页检查通过，覆盖图不弹栏、显式记录筛选、运行历史返回、资源列表搜索与阅读返回、关系图阅读返回、字段差异、提交阅读及版本来源、六页共享 chrome、390px 跨页导航；无页面 JavaScript 异常。
- `result-rebuild-followups.json`：长列表阅读回顶／返回恢复滚动、跨页回顶及版本入口文案通过；随后脚本在空检查文本定位时匹配到两个页内分区而中断，未记整轮通过。改用可见分区定位后，`--followups --settings-onward` 的 `result-rebuild-followups-finish.json` 记录其余三项通过：全宽共享控件、完成后保留记录、clean 设置无空预览；手机紧凑导航；初次空闲与初次读取失败的区别。页面 JavaScript 异常为空。

所有请求均为合成 GET，不触及用户配置、知识库或 checkpoint；以上是浏览器界面与交互验收，不是真实模型工作流实测。最终截图及最后一轮空内容验收另见同证据目录的 `rebuild-*-final.png` 与 `result-rebuild-polish.json`。

### 状态图对齐与 state.json 契约核对

用户认可整体布局后，进一步指出图的偏左及状态契约覆盖问题。本轮保留页面组织，只修正布局和已确认的映射缺口：

- 画布中心统一为 `(550,160)`；五态节点同宽、横向步长 152，三行纵向步长 88。起止节点、分叉／汇合和两条单状态支线均关于同一中轴对称，修正了原来各自不同的中心。
- 对照 `RunLog`、workflow runner、controller 和 CLI 发布代码，补齐 `initializing + activity=null` 及进入业务前的三类失败／取消／未完成边界；不增业务节点、不按 operation 猜位置。
- 补齐 chat 的 assembling 动作；将 finalizing 的通用文案改为收尾中。无运行但 HTTP 200 的观测内容含 issues 时不再高亮空闲；无实际 itemId 时不显示对象处理耗时。
- 主设计示例同步 `itemId` 及 scopeIteration 与 checkedFactCount 相等的现有约定。Git 提交、补提交重试的顶层阶段粒度不足如实记录在 DESIGN 6.1，未改写核心业务流程或猜测其内部进度。

定向验证：图组件几何调整后的 13 项通过；随后映射与状态文案运行 17 项、跳过 10 项几何等无关用例；最后运行页耗时与观测错误相关 7 项通过、跳过 11 项。范围有重叠，不合计覆盖数量。生产构建与 TypeScript 检查通过。

主代理另执行 `/tmp/opencode/libview-state-contract-acceptance.py`：临时目录中由真实 `RunLog` 写入状态／日志，经 `RunReader.readState` 与 `latestRun` 投影，向生产前端提供受控 HTTP／活性数据；不执行 Agent 或模型。`/tmp/opencode/libview-unified-map/result-state-contract.json` 记录 18 个写入／投影场景和 3 个界面检查通过：涵盖启动、全部已接入业务 action、程序收尾、清理 state 后从日志读成功、业务前终态、ask 和 chat；1440／1280px 三路及起止居中、390px 当前项定位；HTTP 200 携带状态损坏问题不误标空闲。无页面 JavaScript 异常。

最新截图为 `state-aligned-desktop.png`、`state-aligned-mobile.png`。该验收验证真实记录设施和读取投影的协作及浏览器展示，活性为受控测试值，不作为真实运行所有权探测或完整业务链实测。

### 路线标题与实际提交／恢复状态发布

上一轮几何验收只覆盖节点和整体边界，漏检路线标题仍引用旧分叉坐标；同时只记录了收尾状态发布不足，未完成代码接入。本轮已同时修改实际发布路径与显示路径，前节记录的 Git 观测限制不再是当前行为。

- `openlibr/cli/workflows.py` 在正常收尾动作前依次发布 finalizing 与 preparing_commit／committing_knowledge／confirming_commit；恢复路径从实际 finalize.result 取得最后业务位置与计数，发布提交和确认阶段后才执行对应动作。
- `openlibr/logging.py` 允许 finalizing 内更新阶段元数据，仍拒绝回到 running。发布失败阻止下一个动作，业务状态、checkpoint 及版本确认规则保持原职责。
- LibView 状态行、图中运行边界与事件文本显示真实 processingStage；已知提交阶段失败留在边界，不退回事实编辑。三行标题的实际文本框现在共用画布中轴，新增标题本身的位置断言。

定向结果：RunLog 相关 47 项通过；收尾发布／发布失败／提交失败恢复／提交后确认失败恢复相关 4 项通过；成功只提交一次及无变化不空提交 2 项通过。前端直接涉及图、状态文案、事件与运行页的 4 个文件共 56 项通过。生产构建含 TypeScript 检查通过；不重复全站或全量 Python 测试。

主代理执行 `/tmp/opencode/libview-real-finalization-browser.py`，使用临时知识库、实际 CLI 入口与 loopback task 命令、真实 controller／state.json／Git，以及真正的 FastAPI 和生产前端；浏览器未替换 HTTP 响应，也未手工构造 state 或 API 数据。模型判断使用固定答案，不调用真实模型。

临时库先建立独立基线版本；第一轮完成五个业务状态后，由临时库自己的 pre-commit 测试钩子真实拒绝 Git 提交。页面从磁盘读取的阶段依次为准备提交、提交中、提交失败，失败现场保留 checkpoint。移除测试钩子后，同一请求重试只执行补提交，页面显示提交中、确认版本、已完成；Agent 调用总数仍为 5，基线之后只增加一个提交，确认后 state 才清理。读取 API 的 processingStage 与同步读取磁盘 state 的值一致。

`/tmp/opencode/libview-unified-map/result-real-finalization.json` 记录 7 项检查及两次运行的阶段观测，无页面 JavaScript 异常。最新真实后端截图为 `real-preparing_commit.png`、`real-committing_knowledge.png`、`real-commit-failed.png`、`real-retry-committing_knowledge.png`、`real-retry-confirming_commit.png`、`real-finalization-succeeded.png`。主代理实际检查了路线标题文本框的水平中心，而非仅检查 SVG 或节点中心。

首次手工浏览器验收的准备方式曾因无 checkpoint 的未提交初始文件而被程序拒绝；空库无变化也不会自动创建 Git。改为通过公开存储接口建立含实际记录的基线版本后，上述完整场景通过；准备失败不记为业务链通过。临时目录之外的用户配置、知识库、源码仓库 Git 与历史验收证据未修改。

### 按状态展示实际工作，移除诊断界面

用户指出运行记录直接堆积中英文技术事件、原始诊断无需求依据。本轮重新以实际业务工作为记录内容，前述诊断入口与原始事件布局不再作为当前设计：

- controller 的既有 SubmissionResult.text 说明实际创建、标签应用、质疑及新增待查、派生和事实修改；名称优先，原语言保留，无净变化不冒称修改。没有复制完整提交、正文、证据或答案。
- runner 在首次实际消费后记录 workflow_work_completed，绑定原任务；confirmStateEnd 成功发布后才记录 workflow_state_completed。必要业务事件在 ERROR 日志等级下仍保留，重复回执不重复记录；写失败继续停止，不能假报成功。
- 后端先筛选工作事件再取最近 200 条；技术状态发布、checkpoint 写入和调用设施事件不占工作列表。同任务有业务摘要时不重复旧 task_consumed 条目；chat 的实际装配、执行、收到结果与终态使用中文说明。
- 页面按状态分组呈现业务实句，默认全部已有工作、可显式筛选单个状态。完成标记只取真实确认事件，时间为次要信息，不再重复技术列。顶栏诊断、原始诊断、完整技术事件组件及其无用样式已移除。

定向验证分阶段复用，不累加重叠范围：上游首次工作记录与生命周期用例 7 项通过；后续必要事件、无净变化及失败边界相关 11 项，既有日志等级及写失败 2 项通过。后端工作筛选与两个监控接口相关 21 项，随后 chat／终态细节新增 3 项通过。前端工作分组、页面、顶栏 45 项，随后同毫秒顺序、chat 和实际终态新增 4 项及涉及的运行页 1 项通过。名称优先的纯文案调整只作静态差异检查，复用行为验证。最终生产构建含 TypeScript 检查通过。

主代理执行 `/tmp/opencode/libview-real-finalization-browser.py --work-records`，临时配置设为 ERROR 日志等级，通过实际 CLI、loopback task、controller、RunLog、Git、FastAPI 和生产前端验收。模型判断使用固定答案，未替换 HTTP 或手工构造工作记录。

`/tmp/opencode/libview-unified-map/result-real-work-records.json` 记录三组检查通过：准备提交前从真实日志读取 8 项已消费业务工作及 5 个已确认状态，API 无重复技术消费条目；页面能读到实际经验名称、质疑判断、派生新建和未修改结果，且可筛选经验质疑，两个诊断入口均不存在；成功清理 state 后，日志仍提供工作及完成结果，390px 下无文档横向溢出。无页面 JavaScript 异常。本次是正常提交，不包含前节的提交拒绝／重试场景。

最新截图为 `real-work-by-state.png`、`real-work-question.png`、`real-work-complete.png`、`real-work-mobile.png`。主代理实际阅读了全部分组及单状态截图；用户库、配置、历史验收目录均未改动，源码未提交或部署远端。
