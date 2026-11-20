# Agent 设计与代码的差距

核对基线：`8313950`。运行记录、工作区与显式导出的当前约定见 [AGENT](AGENT.md)，业务接入与隔离见 [WORKFLOW](WORKFLOW.md) 和 [DESIGN](DESIGN.md)。

## 当前工作树仍需对齐

**运行时资源归属。** Harness 和产品实现通过 `runEnvironment`／`modelEnvironment()` 取得句柄，并传给 `ProcessRunner.run`。应改为统一从 `AgentConfig` 取得配置与资源，单次临时资源随执行结束释放。

**运行记录与文件寿命。** `RunEnvironment.finish` 自动复制文件到产物目录。应由 `AgentResult` 记录运行情况，由调用方显式调用 `copyWorkspace()` 导出文件。live 测试在自身配置的数据库路径核验写入。

**沙箱路径。** `ExecutionEnvironment.resources()` 和 `RunEnvironment._bindings` 分别记录源、目标与权限。应按 workspace 和 `(Path, bool)` 在原位置落实访问范围，保留对素材和状态文件的保护。

**调用接口。** 待核对实现：`Harness.executable`、workflow 的 `clientPaths`／`harnessOptions`、内置产品默认工具授权和 PATH 回退。基线约定由产品确定命令名、调用方通过 `PATH` 选择安装；预检和执行使用同一份显式环境。默认模型为空时的发现行为另议。

## 原始核对（`05b335f`）

下表保留当时的代码证据与验收目标，不是当前实现状态。

| 归属 | 当前代码证据 | 对齐后的可观察行为 |
| --- | --- | --- |
| Builder、AgentConfig 与 Agent | `openlibr/agent/utils/configbuilder.py` 分别产生 config 与 `AgentRuntime`；`agent.py` 调用 `impl(cfg, runtime)`，`cfg` 属性深拷贝配置，`Agent.toBuilder()` 手工补回运行字段。 | Builder 可以自由复制，`build()` 全面校验静态字段。一个 Agent 持有一份实际 `cfg`；Harness、exec 经同一配置取得环境。`toBuilder()` 还原独立的静态构建输入，保留显式实现、模型、选项与环境期望，不复制实际资源。 |
| 工作区与关闭 | `openlibr/agent/exec/environment.py` 以单次 run 建立临时根；当前 `Agent` 没有目标 `copyWorkspace()`、`close()`，也没有旧清单所说的 `workspaceScope`。`workflows/runner.py` 在状态切换时丢弃 Agent 引用。 | 未指定 workspace 时，A 的两次 run 使用同一目录，可在关闭前导出。由 A 的 Builder 种子构建 B，B 使用自己的临时目录；显式 workspace 则沿用原路径。正常或异常收尾只释放该 Agent 自有资源，不删除调用方目录、context 或已消费的业务判断。 |
| 文件可见范围 | `agent/exec/environment.py` 合并 policy、bindings 与 `EnvironmentRequirements`；`agent/harness/base.py` 和两个产品仍有 `requirements()`。 | sandbox 中 workspace 自带读写权限；额外授权只来自 `cfg.env.paths` 的 `(Path, bool)`。单个只读文件不暴露兄弟文件，可写目录允许写入。装配方可直接授权已知的解释器、库、transport 和客户端路径。host 不用白名单隔离。`protectedPaths` 供静态检查，不授予运行权限。 |
| 产品选项与静态校验 | `agent/utils/config.py` 的 `HarnessConfig` 只有 `impl`；`Harness.validate()` 没有 `_validateOptions` 步骤；`harness/native/runtime.py` 固定 60 秒和空工具集。 | Builder 修改 options 不影响已构建配置；`build()` 按所选实现拒绝未知键。Native 使用配置的 `requestTimeout` 和 `allowedTools`；缺省时保持原默认值。模型发现仍在 Agent 构造时进行。 |
| adapter 目录身份与 JSON | `agent/utils/config.py` 的 `saveTo`、`refreshModels` 等可分别接收 root；公共 `fromDocument`／`toDocument` 委托 `configcodec.py`。此版本没有旧清单所说的 `_fromDocument` 或 `_adapter_home` 构造后赋值。 | open／load 固定只读目录身份；配置、模型缓存、已保存 contexts 始终定位到同一 adapter。JSON 读写收回 load／saveTo 内部，保留严格解析、revision 冲突与原子发布。 |
| Context 独立性 | `agent/agent.py` 的 `newContext(base)` 默认取 runtime workspace；`agent/utils/context.py` 持久化 `base`。 | context 不设 base；调用方可跨 Agent 使用同一实例。关闭 Agent 不删除 context。迁移时明确旧保存项的读取或拒绝行为，不默默改变资源指向。 |
| 路径入口与下游装配 | `openlibr/config.py` 有 `resolvePath` 和按配置目录解析；exec、产品与 `assembly/client.py` 仍有路径改写。pipeline、assembly、workflow、prompts 仍使用 `workDirectory`。 | 公共入口接受 `str` 或 `Path`，不隐式展开或拼接。保留 workflow 的越界、重叠、symlink 检查。OpenLibr `paths.workspace` 是应用输入，workflow 使用自己的 workspace；删除旧 `workDirectory` 入口。 |
| LibView 字段归属 | `libview/frontend/src/lib/admin.ts` 同时含 `paths.workspace`、`paths.workDirectory` 和旧 `exec.*` 标签。 | Agent 管理页不展示运行期环境字段；OpenLibr 设置仍可展示合法的业务 `paths.workspace`。按页面和配置所有者验收，不按字符串全局删除。 |

## 后续验证

单元测试覆盖 Builder 派生、固定身份、选项校验和 context 保存；集成测试覆盖临时工作区跨 run、单文件隔离、可写目录和状态退出后的清理。保留旧路径测试中的越界与冲突断言，迁移 pipeline、workflow、CLI、LibView 和 live 用例的资源设置。真实 sandbox 与真实模型分别报告，不以 host 或替身结果代替。

历史说明：旧清单记录过文档提交 `e1957ad` 及已撤回的 codec 修改 `001d024`。这些历史记录不能当作当前实现证据。
