# OpenLibr

事实优先的经验知识库，通过 CLI 提交、整理和检索知识。工作流与数据设计从 [docs/DESIGN.md](docs/DESIGN.md) 开始阅读；上游执行 package 与 workflow 接入分别见 [docs/AGENT.md](docs/AGENT.md)、[docs/WORKFLOW.md](docs/WORKFLOW.md)。

## Installation manager

Run from the repository root:

```bash
./scripts/setup.sh
```

The English-language manager uses the current Python environment (Python 3.11+), without creating a virtual environment. By default it manages **both OpenLibr and LibView** and displays the installation status of each. If neither is installed, it installs both automatically. If either is already installed, it displays the checkout commit, the last successfully installed commits and their relationships, then offers **update, reinstall, reinstall and delete configuration, uninstall or exit**. Missing components are installed when update or reinstall is selected.

Select the scope with `--component all` (default), `--component openlibr`, or `--component libview`. LibView setup also installs OpenLibr if missing; uninstalling both removes LibView first. OpenLibr-only uninstallation is rejected while LibView is installed. Managing LibView requires Node.js 20.19+ and npm for installation/build; OpenLibr-only setup does not require them.

### Versions and actions

Git ancestry determines whether the checkout is newer, older or diverged; commit hashes are not ordered numerically or by date. **Update installs the current local checkout; it does not fetch or pull.** It accepts the same commit or a descendant of the installed commit. Downgrades, diverged histories and unknown installations require an explicit reinstall selection.

When tags are available, current and last-installed commits from this checkout also show `git describe --tags` labels, such as `v0.1.0` or `v0.1.0-3-gabcdef0`, alongside their full hashes. Missing tags or unavailable history fall back to hashes. Tags aid comparison; they do not change ancestry-based update decisions or the installation receipt format.

`--action install` also acts as an explicit reinstall when the selected component is already installed. `--action reinstall-reset` or menu option 3 reinstalls and deletes the OpenLibr and Agent `config.json` files (and their lock files); knowledge, contexts, logs and Git history are preserved.

Installation is editable: source edits take effect immediately. The receipt records the commit and working-tree modified flag at the last successful setup, not an immutable copy of the application. Modified files are reported separately and are not represented by the commit hash. Installations made outside this manager have an unknown installed commit until successfully reinstalled here.

Receipts are stored in `.openlibr-installation.json` in the selected Python environment's scripts directory. Each component is recorded after successful installation/build/entry validation; a failed operation does not advance its receipt. Operations across components are not transactional.

For unattended use, select an action explicitly. An installed application with no interactive input fails rather than choosing an action:

```bash
./scripts/setup.sh --action status
./scripts/setup.sh --action install
./scripts/setup.sh --action update
./scripts/setup.sh --action reinstall
./scripts/setup.sh --action reinstall-reset
./scripts/setup.sh --component all --action uninstall
```

Check requirements without changing packages, configuration, shell files or receipts:

```bash
./scripts/setup.sh --check
./scripts/setup.sh --component all --check
./scripts/setup.sh --action uninstall --check
```

Use `--python /path/to/python` (or `--python=/path/to/python`) or `PYTHON` to select an existing environment, including when uninstalling. The script supports absolute invocation paths from any directory. It does not use sudo, create another Python environment or change Git configuration. A package-manager failure stops setup with its error.

### Configuration and Agent readiness

OpenLibr setup checks Python, pip and Git, probes OpenCode/bwrap, installs the package in editable mode, initializes configuration through `Config.load()` and validates the command. Existing configuration is preserved and validated; invalid configuration fails without replacement or migration.

The default configuration is `~/.config/openlibr/config.json` (0600); knowledge defaults to `~/.config/openlibr/library`. Knowledge, sessions, logs and state are created on demand, without an empty Git commit. If `openlibr` is missing from PATH, setup creates an owned launcher in `~/.local/bin` and configures Bash/Zsh/POSIX shell startup. Open a new terminal or source the printed startup file; a child script cannot change the parent terminal environment.

Run `openlibr` to initialize/read configuration and display command help with the configuration location. `openlibr --help` lists commands and examples without loading configuration; use `openlibr add --help` for command details. Help is plain text. `openlibr config` prints configuration locations as YAML.

`openlibr add --help` includes guidance on preserving conditions, observations and evidence; `openlibr ask --help` explains how to start from an unclear situation and use conditional findings. Both guides are English prompt resources under `openlibr/prompts/caller-*.md`, appended to the corresponding command's help.

`ask` and `add` accept the same material arguments: put existing absolute file or directory paths after the question/text. The CLI detects each path's type and mounts it read-only for that invocation. A single file does not expose its parent directory. Relative paths, missing paths, symlinks and unsupported file types are rejected. `ask` does not ingest these materials into the library.

```bash
openlibr ask "Find experiences relevant to this observation" /absolute/path/report.txt /absolute/path/project
openlibr add "Record this observation and its conditions" /absolute/path/report.txt /absolute/path/project
```

The bare `openlibr` command starts with a `pyfiglet` ASCII title, followed by the version and tagline “Facts first. Knowledge that evolves.” on one line. Source checkouts read their own Git release tags (`v0.1.0`, with commit distance/hash or `-dirty` when applicable); an untagged checkout shows `unreleased`. Package versions are generated from Git tags by `setuptools-scm`, so wheel installations retain their build version without requiring Git. Banners are omitted from explicit help and all subcommand output.

**Application installation and Agent readiness are reported separately.** Deterministic CLI commands do not need a model. Agent workflows use the harness selected by the single `harness` value in OpenLibr's `~/.config/openlibr/config.json` and require the verified OpenCode 1.19.4 and bwrap on Linux, plus an explicit OpenLibr default `model` or readable native OpenCode configuration for sandbox assembly. OpenLibr business configuration stores `harness`, `model`, `paths` and `logging`; the Agent-owned `~/.agents/adapter/config.json` stores only `provider_config` and `revision`. The Agent document does not contain a harness, `schemaVersion`, paths, environment, exec, `config_file`, `executable`, `options`, `headers` or `api_key_env`; the harness is selected in OpenLibr configuration and injected into `AgentConfig` in memory. Provider entries contain a `gateway`, `api_key` and `models`; each model requires `name`, with optional `reasoning`, `context_window` and `max_tokens`. `models.json` is a discovery cache (model list, discovery time, stale flag and source harness), not credentials or runtime configuration. OpenCode can use its native provider and authentication, or the Agent provider entries; authorized native configuration, authentication and plugins must be available inside the sandbox. An optional `native` harness is also registered for OpenAI-compatible, non-streaming endpoints; it requires an explicit model, provider id `native`, a gateway URL and tool authorization, with the API key read from its Agent provider entry, and sandbox mode requires bwrap. It uses process-local sessions only. Legacy `defaultHarness`, `harnesses`, environment and execution-policy keys are rejected rather than migrated. LibView's Agent page edits only provider and model entries; harness and default-model selection live in OpenLibr settings. See [workflow and application integration](docs/WORKFLOW.md) and the [upstream execution package model](docs/AGENT.md).

### Uninstall

Stop related processes, then use the same manager:

```bash
./scripts/setup.sh
# Select Uninstall, or use:
./scripts/setup.sh --action uninstall
# To uninstall only OpenLibr (after removing LibView):
./scripts/setup.sh --component openlibr --action uninstall
```

Uninstallation removes the selected environment's package and its owned launcher, preserving configuration, knowledge, Git history, logs, checkpoints, source and shared Python dependencies. Shared PATH settings remain while other user commands exist. It does not search other Python environments. LibView uninstallation also removes its generated frontend/build directories in this checkout.

## LibView

可选的独立可视化监控台位于 [libview/](libview/README.md)：

```bash
./scripts/setup.sh --component all
libview
```

本机打开 http://127.0.0.1:8765，其他电脑打开 `http://服务器IP:8765`（默认监听所有 IPv4 网卡）。LibView 依赖 OpenLibr，但运行进程独立；完整卸载使用 `./scripts/setup.sh --component all --action uninstall`。

## 脚本验证

```bash
python -m pytest -q tests/test_installation.py
```

这些 integration 测试在隔离 HOME 中执行真实 Bash、配置初始化和 shell PATH 接入，使用替身 pip，不安装／卸载宿主机的软件。覆盖检查模式无副作用、已有配置保留、含空格路径、重复安装、Bash／Zsh 接入、错误中止及卸载数据保留；不运行真实模型或全量业务测试。
