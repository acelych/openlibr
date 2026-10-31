# LibView

OpenLibr 的本机只读监控台。前端与观测服务独立运行，Python 后端直接依赖 OpenLibr 的公开图、快照和历史读取能力。

## 功能

- **总览**：五个业务状态、当前 action／经验、三层耗时、进度、事件、历史运行。
- **修改**：本轮已确认修改与未提交工作区差异分开，查看对象和字段前后值。
- **知识网络**：标签—经验二分图、邻域、关系理由、资源正文、历史版本。
- **Git 历史**：知识库自身的提交、父版本、结构化变更与文本 diff。
- **网络与进程**：实际运行所有权、关联进程、TCP/TCP6 连接、宿主机网卡计数及速率。

浅色纸面、深色侧栏的中文界面；支持缩放、移动端、暂停和手动刷新。活跃运行约每 2 秒采样，空闲约每 8 秒采样；切到浏览器后台时暂停轮询。服务断连保留旧数据并明确标记过期。

## 安装与启动

需要 Bash、Python 3.11+、Node.js 20.19+、npm、Git。进程与网络观测优先支持 Linux；其他平台的锁所有权观测可能不可用。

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

打开 **http://127.0.0.1:8765**。默认读取 `~/.config/openlibr/config.json`；目录或配置不存在时显示正常的“暂无 OpenLibr 数据”，不报错、不创建它。配置出现后会在后续采样中自动识别；已配置但尚无知识文件、日志或 state 时也按空库／无记录展示。损坏、不可读或无效的配置仍显示具体问题。

默认监听 `0.0.0.0:8765`（所有 IPv4 网卡）。服务器本机可使用上面的回环地址，其他电脑可通过 `http://服务器IP:8765` 访问，例如 `http://192.168.90.167:8765`；网络需能连通该端口。只允许本机访问时，显式运行 `libview --host 127.0.0.1`。

监控其他配置：

```bash
libview --config /absolute/path/to/config.json --port 8765
```

这里指定的是 **OpenLibr 配置文件**，状态、知识库、日志的位置从其中解析，不要求与源码放在一起。一个 LibView 服务监控一份配置；OpenLibr CLI 可在另一个终端照常运行。

已安装的 `libview` 命令也可在其他目录调用，须让当前 Python 环境的命令目录位于 PATH。前端默认定位到本仓库 `libview/frontend/dist`；移动构建产物或非 editable 安装时显式传 `--frontend-dist /path/to/dist`。`node_modules`、构建产物均不纳入源码。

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

### 刷新频率

浏览器轮询只读 HTTP 接口，不调用模型；切到后台或手动暂停后停止周期请求。各视图的周期为：

| 数据 | 自动刷新 |
| --- | --- |
| 总览、当前阶段与活性 | 执行中约 2 秒；空闲／暂无配置约 8 秒 |
| 网络与进程页 | 约 5 秒；确认无配置后暂停该页采样，等待总览识别配置 |
| 修改页 | 执行中约 10 秒，空闲约 20 秒；snapshotId 变化时另行立即请求 |
| Git 历史页 | 提交列表约 20 秒；选中提交的详情按需读取 |
| 知识网络页 | 当前执行期间约 30 秒；snapshotId 变化或交互时立即查询，历史图不周期刷新 |
| 最近运行列表 | 执行中第一页约 5 秒；其他情况按需读取 |

只有已打开视图请求其详情；顶部总览保持采样。点击“刷新”可立即读取。上述是请求间隔，不是状态变化后的精确实时延迟保证。

### “运行中”与“上次状态”不同

`state.json` 可能是失败或强制停止后保留的恢复现场。LibView 在 Linux 上核对状态锁设备号／inode 的实际持有者、PID、创建时间与进程身份，不试抢 flock。证据不足时显示未知，不凭 `status=running`、PID 存在或文件更新时间猜测。

成功后的 state 可能已经清理，总览从持久日志展示最近运行；入口类型缺失就显示未知。五状态的完成依据明确完成／推进事件，日志缺失时不把前序节点猜成完成。Git finalizing 是独立执行描述，不是第六个业务状态。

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

界面不启动／取消／恢复工作流，不保存 JSONL、不改 Git、不取得 OpenLibr 写锁，也不读取认证和原生会话正文。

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
