# 代码未对齐清单

本文件记录当前代码与新文档不一致、尚不可提交的部分。代码对齐后再删除本文件。

## 1. EnvironmentRequirements 仍存在

文档已删除 `EnvironmentRequirements`，但代码仍保留：

- `openlibr/agent/exec/environment.py`
- `openlibr/agent/harness/base.py`
- `openlibr/agent/harness/entry/opencode.py`
- `openlibr/agent/harness/native/runtime.py`
- `openlibr/agent/exec/__init__.py`
- `openlibr/agent/__init__.py`

包括 `requirements()`、`ExecutionEnvironment.requirements`、`RunEnvironment.requirements` 及相关构造参数。

## 2. workspaceScope 仍存在

文档已删除 `workspaceScope`，但代码仍有：

- `openlibr/agent/harness/base.py`
- `openlibr/agent/exec/environment.py`
- `openlibr/agent/agent.py` 的 `copyWorkspace` 依赖

需要由 `AgentConfig` 管理临时 workspace，公开入口只保留 `Agent.copyWorkspace(destination)`。

## 3. AgentConfig JSON 公共方法仍存在

文档要求 JSON 读写只作为 `load`/`saveTo` 内部实现，但代码仍有：

- `AgentConfig.fromDocument`
- `AgentConfig.toDocument`
- `_fromDocument`
- `AgentConfig` 内部 `_adapter_home` 构造后改写

需要删除公共 JSON 方法，并让 `adapter_home` 初始化后不可修改。

## 4. 路径解析仍残留

文档要求路径入口只做 `str | Path → Path`，不展开、不 resolve、不拼 base/configDirectory。代码仍有：

- `openlibr/config.py` 的 `expanduser()` / `resolve()` / 相对配置目录逻辑
- `openlibr/agent/exec/environment.py` 的 `expanduser()` / `resolve()`
- `openlibr/agent/harness/entry/opencode.py` 的 `expanduser()` / `resolve()`
- `openlibr/agent/harness/native/runtime.py` 的 `resolve()`
- `openlibr/assembly/client.py` 的 `resolve()`

## 5. workDirectory 旧命名

文档已统一为 `workspace`，代码仍有：

- `openlibr/config.py` 的 `paths.workDirectory`
- `openlibr/pipeline.py`
- `openlibr/assembly/target.py`
- `openlibr/assembly/workflow.py`
- `openlibr/workflows/runner.py`
- `openlibr/prompts/__init__.py`
- `openlibr/assembly/harness.py`

需要统一改名或删除，不保留 `workDirectory`。

## 6. Config.resolvePath

文档已确认删除，但代码仍有相对配置目录解析和 `expanduser()`/`resolve()`。需要与第 4 项一起清理。

## 7. LibView 旧字段标签

`libview/frontend/src/lib/admin.ts` 仍保留：

- `paths.workspace`
- `paths.workDirectory`
- `exec.mode`
- `exec.workspace_access`
- `exec.network`
- `exec.persist_sessions`

这些是已删除的旧模型字段，代码尚未清理。

## 8. 测试与文档未完全对齐

以下测试仍在旧概念或旧命名上：

- 依赖 `EnvironmentRequirements` 的 harness/exec 测试
- 依赖 `workspaceScope` 的 Agent/Harness 测试
- 依赖 `workDirectory` 的 pipeline/workflow/CLI 测试
- 依赖旧 `Config.resolvePath` 行为的测试
- LibView 旧字段标签测试
- e2e live 测试的 sandbox 资源声明

需要按新文档迁移测试，再执行全量测试。

## 9. 状态

- 文档已提交：`e1957ad docs: align configuration, paths, and isolation model`
- `001d024 refactor(agent): remove AgentConfigCodec` 已撤回；`openlibr/agent/utils/configcodec.py` 当前仍在代码中，待按文档删除。
- 其余代码/测试改动已回退，工作区不再保留未提交实现。
