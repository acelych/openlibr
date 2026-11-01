# 首版验收记录

日期：2026-10-31。验证范围为已批准的独立只读监控台，不运行根项目全量测试，不以监控夹具冒充真实模型业务验收。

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
