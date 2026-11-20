# 可运行接入示例

示例使用本地 `dummy_harness.py` 实现 Harness 契约，分别展示连续调用 Agent 和跨状态运行 workflow 的过程。

从项目根目录运行：

```bash
python -m examples.config_to_agent
python -m examples.workflow_states
```

## `config_to_agent.py`

通过 `Config → createAgent` 创建 Agent，连续使用同一上下文。首次运行模拟失败，随后用原 Agent 重试。输出列出每次运行的 `status`、`error`、`turns` 和上下文总轮数，可以看到失败前追加的轮次仍然保留。

## `workflow_states.py`

`WorkflowRunner` 调用 `createWorkflowAgent`，为每个业务状态创建 Agent 和真实 `WorkflowChannel`。Agent 从 `context.environment()` 取得通道信息，使用任务 CLI 的 `taskGet`／`taskSet` 客户端领取和提交任务；示例 controller 管理队列与 taskId。

工厂仍在每个业务状态边界调用 `createWorkflowAgent`（dummy harness）；同一状态内的全部任务由同一个 Agent 处理，状态推进后为下一状态创建新的 Agent。示例首个子任务会故意提交不匹配的答案，展示通道拒绝、任务不被消费、同一 taskId 下重试成功；随后继续读取下一任务和最终 `WorkflowResult`。输出会列出每个状态创建的 Agent 及其处理过的 action。

运行此示例需要 Linux 命名空间和 `bwrap`。
