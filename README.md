# OpenLibr

## 项目定位

OpenLibr 是一个本地优先的经验知识库管理器，由软件与内部图书管理员 Agent 共同构成。它主要服务外部工作 Agent，也支持人工使用，用于把观察、条件、过程、结果和解释整理为可检索、可追溯的经验知识。

## 主要能力

- **记录经验**：保存事实经验及其条件、过程、结果与依据，也保存对事实关系和原因的解释。
- **整理知识**：通过受控工作流完成事实标注、范围确认、标签重组和解释维护，而不是由自由对话直接写回知识库。
- **检索知识**：按标签、关系和问题范围检索相关经验，并沿事实与关系回溯当前认识的形成过程。
- **追溯版本**：知识以可读的 JSONL 文件保存，并由 Git 管理；可查询提交历史并回溯旧版本。
- **扩展使用**：提供命令行入口、可选的 LibView 可视化界面，以及面向 OpenCode 与 Native harness 的 Agent 执行能力。

## 设计特点

- **两类经验分离**：事实经验与派生经验分别保存。派生经验是事后解释，可以修订或删除，但不反向裁定事实应如何划分。
- **标签网络组织**：标签与经验构成同一张图；标签具有稳定身份，经验通过标签关联被发现和组织，而不是依赖固定目录树。
- **流程受控**：知识整理由明确的状态、任务队列、提交协议和 checkpoint 推进；模型负责语义判断，程序负责阶段顺序、读取范围和实际写入。
- **本地可读**：知识保存在 `tag.jsonl`、`fact.jsonl` 与 `deriv.jsonl`，可直接阅读、审计和版本化，不依赖专用数据库。
- **人机共用**：人类可以通过 CLI 或 LibView 使用，外部 Agent 可以通过 harness 接入同一套知识设施。

工作流与数据设计从 [docs/DESIGN.md](docs/DESIGN.md) 开始阅读；上游执行包与工作流接入分别见 [docs/AGENT.md](docs/AGENT.md)、[docs/WORKFLOW.md](docs/WORKFLOW.md)。

## 安装管理

在仓库根目录执行：

```bash
./scripts/setup.sh
```

安装管理器使用当前 Python 环境（要求 Python 3.11 及以上），不创建新的虚拟环境。默认同时管理 OpenLibr 与 LibView，并显示两者的安装状态。若两者均未安装，管理器会自动安装；若已有安装，则显示当前检出提交、最近一次成功安装的提交及其关系，并提供更新、重装、重装并删除配置、卸载和退出等操作。

可通过 `--component` 选择范围：

```bash
./scripts/setup.sh --component all
./scripts/setup.sh --component openlibr
./scripts/setup.sh --component libview
```

LibView 安装时会同时安装 OpenLibr。卸载两者时先卸载 LibView；LibView 仍在使用时，不允许单独卸载 OpenLibr。安装 LibView 需要 Node.js 20.19 及以上版本和 npm；仅安装 OpenLibr 不需要 Node.js。

### 版本与操作

安装管理器依据 Git 祖先关系判断当前检出相对已安装提交是更新、回退还是分叉；提交哈希不按数值或时间排序。更新操作只安装当前本地检出，不执行 fetch 或 pull。更新仅接受与已安装提交相同或为其后代的提交；回退、分叉以及来源不明的安装需要显式选择重装。

存在标签时，当前提交与最近安装提交还会显示 `git describe --tags` 标签，例如 `v0.1.0` 或 `v0.1.0-3-gabcdef0`。标签仅用于辅助比较，不改变基于祖先关系的更新判断，也不改变安装回执格式。

`--action install` 在组件已安装时等同于显式重装。`--action reinstall-reset` 或菜单中的“重装并删除配置”会删除 OpenLibr 与 Agent 的 `config.json` 及其锁文件；知识库、上下文、日志与 Git 历史保持不变。

安装采用 editable 模式，源码修改会立即生效。安装回执记录最近一次成功安装时的提交与工作区修改标记，不代表应用的不可变副本；未提交修改会单独报告，不能由提交哈希表示。由其他方式完成的安装，在通过本管理器成功重装前，其已安装提交视为未知。

安装回执保存在所选 Python 环境 scripts 目录下的 `.openlibr-installation.json`。每个组件仅在安装、构建和入口校验均成功后更新回执；操作失败不会推进回执。跨组件操作不承诺事务性。

非交互环境应显式指定操作。已安装应用在缺少交互输入时直接失败，不会自行选择操作：

```bash
./scripts/setup.sh --action status
./scripts/setup.sh --action install
./scripts/setup.sh --action update
./scripts/setup.sh --action reinstall
./scripts/setup.sh --action reinstall-reset
./scripts/setup.sh --component all --action uninstall
```

仅检查依赖与安装条件，不修改软件包、配置、shell 文件或安装回执：

```bash
./scripts/setup.sh --check
./scripts/setup.sh --component all --check
./scripts/setup.sh --action uninstall --check
```

可通过 `--python /path/to/python`、`--python=/path/to/python` 或环境变量 `PYTHON` 指定已有 Python 环境，卸载时同样适用。脚本支持从任意目录以绝对路径调用，不使用 sudo，不创建额外 Python 环境，也不修改 Git 配置。包管理器失败时，安装立即终止并报告错误。

### 配置与 Agent 就绪

OpenLibr 安装会检查 Python、pip 与 Git，探测 OpenCode 与 bwrap，以 editable 模式安装软件包，通过 `Config.load()` 初始化配置，并校验命令行入口。已有配置会被保留并校验；配置无效时安装失败，不执行替换或迁移。

默认配置位于 `~/.config/openlibr/config.json`，权限为 0600；知识库默认位于 `~/.config/openlibr/library`。知识库、会话、日志和运行状态按需创建，不产生空 Git 提交。若 `openlibr` 不在 PATH 中，安装会在 `~/.local/bin` 创建受管理的启动器，并配置 Bash、Zsh 或 POSIX shell 的启动文件。安装完成后应重新打开终端，或加载输出提示中的启动文件；子进程无法改变父终端的运行环境。

执行 `openlibr` 可初始化或读取配置，并显示命令帮助及其配置位置。`openlibr --help` 在不加载配置的情况下列出命令与示例；`openlibr add --help` 显示命令详情。帮助文本为纯文本，`openlibr config` 以 YAML 输出配置位置。

`openlibr add --help` 包含保留条件、观察与证据的说明；`openlibr ask --help` 说明如何从尚不明确的情境出发，并使用有条件结论。这两份说明是 `openlibr/prompts/caller-*.md` 下的英文提示资源，会追加到对应命令的帮助中。

`ask` 与 `add` 接受相同的材料参数：在问题或文本之后给出已存在的绝对文件路径或目录路径。命令行会识别每个路径的类型，并在本次调用中只读挂载该路径。单文件不会暴露其父目录。相对路径、缺失路径、符号链接及不支持的文件类型均会被拒绝。`ask` 不会将这些材料写入知识库。

```bash
openlibr ask "查找与当前观察相关的经验" /absolute/path/report.txt /absolute/path/project
openlibr add "记录该观察及其条件" /absolute/path/report.txt /absolute/path/project
```

直接执行 `openlibr` 时，程序先显示 `pyfiglet` 生成的 ASCII 标题，随后显示版本号。源码检出会读取自身 Git 发布标签，例如 `v0.1.0`，并附带提交距离、哈希或 `-dirty` 标记；无标签检出显示 `unreleased`。软件包版本由 `setuptools-scm` 根据 Git 标签生成，因此 wheel 安装无需 Git 也能保留构建版本。显式帮助和所有子命令输出均不显示标题。

**应用安装与 Agent 就绪状态分别报告。** 确定性命令行操作不需要模型。Agent 工作流使用 OpenLibr 配置 `~/.config/openlibr/config.json` 中单一 `harness` 值所选定的执行实现，并要求已验证的 OpenCode 1.19.4、Linux 上的 bwrap，以及显式的 OpenLibr 默认 `model` 或可读的原生 OpenCode 配置，才能完成 sandbox 装配。

OpenLibr 业务配置保存 `harness`、`model`、`paths` 与 `logging`；Agent 自有配置 `~/.agents/adapter/config.json` 只保存 `provider_config` 与 `revision`。Agent 配置文档不保存 harness、`schemaVersion`、路径、环境、执行策略、`config_file`、`executable`、`options`、`headers` 或 `api_key_env`；harness 在 OpenLibr 配置中选择，并在加载时注入内存中的 `AgentConfig`。Provider 条目包含 `gateway`、`api_key` 与 `models`；每个模型必须提供 `name`，可选提供 `reasoning`、`context_window` 与 `max_tokens`。`models.json` 是模型发现缓存，记录模型列表、发现时间、失效标记和来源 harness，不保存凭据，也不属于运行配置。

OpenCode 可以使用原生 provider 与认证，也可以使用 Agent 的 provider 条目；经授权的原生配置、认证与插件必须能在 sandbox 内访问。另有一个可选的 `native` harness，用于 OpenAI 兼容的非流式接口；它要求显式模型、provider 名为 `native`、gateway URL 与工具授权，API key 从 Agent provider 条目读取，sandbox 模式还要求 bwrap。该实现仅使用进程内会话。旧版 `defaultHarness`、`harnesses`、环境与执行策略键会被明确拒绝，不执行迁移。LibView 的 Agent 页面只编辑 provider 与模型条目；harness 与默认模型选择位于 OpenLibr 设置页。工作流与应用集成见 [docs/WORKFLOW.md](docs/WORKFLOW.md)，上游执行包模型见 [docs/AGENT.md](docs/AGENT.md)。

### 卸载

先停止相关进程，再使用同一安装管理器：

```bash
./scripts/setup.sh
# 选择“卸载”，或执行：
./scripts/setup.sh --action uninstall
# 在已卸载 LibView 后，仅卸载 OpenLibr：
./scripts/setup.sh --component openlibr --action uninstall
```

卸载会移除所选 Python 环境中的软件包及其受管理的启动器，同时保留配置、知识库、Git 历史、日志、检查点、源码和共享 Python 依赖。仅当其他用户命令仍存在时，共享 PATH 设置会保留。卸载不会搜索其他 Python 环境。卸载 LibView 时还会删除当前检出中由其生成的前端构建目录。

## LibView

可选的独立可视化监控台位于 [libview/](libview/README.md)：

```bash
./scripts/setup.sh --component all
libview
```

本机访问 `http://127.0.0.1:8765`，其他计算机访问 `http://服务器IP:8765`。LibView 依赖 OpenLibr，但运行进程独立；完整卸载使用：

```bash
./scripts/setup.sh --component all --action uninstall
```

## 脚本验证

```bash
python -m pytest -q tests/test_installation.py
```

这些集成测试在隔离的 HOME 目录中执行真实 Bash、配置初始化与 shell PATH 接入，并使用替身 pip，不安装或卸载宿主机软件。测试覆盖检查模式无副作用、已有配置保留、含空格路径、重复安装、Bash／Zsh 接入、错误中止及卸载数据保留；不运行真实模型或全量业务测试。
