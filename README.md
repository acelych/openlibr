# OpenLibr

事实优先的经验知识库，通过 CLI 提交、整理和检索知识。工作流与数据设计从 [docs/DESIGN.md](docs/DESIGN.md) 开始阅读。

## 安装

在仓库根目录执行：

```bash
./install.sh
```

脚本使用当前 Python 环境，不创建额外虚拟环境：

1. 检查 Python 3.11+、pip、Git；探测 OpenCode 及 bwrap 的版本。
2. 从本仓库 editable 安装 `openlibr` 及 Python 依赖。
3. 通过现有 `Config.load()` 初始化 `~/.config/openlibr/config.json`。已有文件只读取、校验，保留原文；无效配置明确报错，不自动覆盖或迁移。
4. 验证 `openlibr` 命令。PATH 已就绪时不改 shell；否则生成 `~/.local/bin/openlibr` 入口，按 Bash／Zsh／POSIX 登录 shell 接入对应启动文件。

路径未就绪时，脚本会打印当前终端需加载的文件，例如 `. ~/.bashrc`；也可以打开新终端。安装脚本不能直接修改父终端的环境。不支持自动接入的 shell 会显示实际入口位置及需要加入 PATH 的目录。

然后直接使用：

```bash
openlibr --help
openlibr config
```

仅检查环境：

```bash
./install.sh --check
```

选择一个已有 Python 环境：

```bash
./install.sh --python /path/to/python
```

也可设置 `PYTHON`。脚本支持从任意工作目录通过绝对路径执行；不自动使用 sudo，不复制一份 Python 环境。安装到受系统管理而禁止 pip 写入的环境时，会保留 pip 的具体错误并停止，需要使用允许安装的现有环境。

### 配置与 Agent 就绪状态

首次安装只创建基础配置，权限为 0600；知识库、会话、日志和 state 按实际操作创建，不初始化空 Git 提交。默认知识库位置为 `~/.config/openlibr/library`。

**程序安装成功与 Agent 环境就绪分开报告。** 确定性 CLI 不要求运行模型；Agent 工作流目前要求已验证的 OpenCode 1.19.4，以及 Linux 沙箱所需的 bwrap。缺少这些设施时脚本仍可安装程序，但会明确报告 Agent 环境未就绪。

模型的 provider、网关和认证由 OpenCode 管理。OpenLibr 的沙箱仍须能读取获授权的原生配置、认证及插件；仅创建基础配置不会完成这些投影。当前沙箱装配至少要求显式 `harnesses.opencode.model` 或 `paths.opencodeConfig`，不能把两者均为空当成完整可运行的 Agent 配置。安装器会提示此项，不硬编码某个模型，不改写原生认证。具体执行边界见 [docs/AGENT.md](docs/AGENT.md)。

## 卸载

结束运行中的相关进程后，在仓库根目录执行：

```bash
./uninstall.sh
```

脚本卸载所选 Python 环境中的 `openlibr` 包，并移除属于该环境、由本安装器生成的用户入口。保留配置、知识库、Git 历史、日志、checkpoint、源码与共享 Python 依赖。用户目录仍有其他命令时保留共享 PATH；否则只移除安装器标记的准确 PATH 片段，不删除其他 shell 设置。

```bash
./uninstall.sh --check
./uninstall.sh --python /path/to/python
```

卸载应选择安装时使用的解释器。它不搜索／卸载其他环境，也不删除其他环境对应的用户入口。已有配置和知识库保留，因此以后重新安装可继续使用。

## LibView

可选的独立可视化监控台位于 [libview/](libview/README.md)：

```bash
./libview/install.sh
libview
```

本机打开 http://127.0.0.1:8765，其他电脑打开 `http://服务器IP:8765`（默认监听所有 IPv4 网卡）。LibView 依赖 OpenLibr，但运行进程独立；完整卸载两者时先执行 `./libview/uninstall.sh`，再执行根目录的 `./uninstall.sh`。

## 脚本验证

```bash
python -m pytest -q tests/test_installation.py
```

这些 integration 测试在隔离 HOME 中执行真实 Bash、配置初始化和 shell PATH 接入，使用替身 pip，不安装／卸载宿主机的软件。覆盖检查模式无副作用、已有配置保留、含空格路径、重复安装、Bash／Zsh 接入、错误中止及卸载数据保留；不运行真实模型或全量业务测试。
