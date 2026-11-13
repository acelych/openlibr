# 可运行接入示例

这些示例只使用公开入口（`openlibr.Config`、`openlibr.pipeline.createAgent`／`createWorkflowAgent`、`openlibr.agent.Agent`／`AgentContext`／`AgentResult`、`openlibr.workflows.runner.WorkflowRunner`、`openlibr.workflows.channel.WorkflowChannel`），不需要真实模型或网络。`dummy_harness.py` 是一个只实现 Harness 契约的最短 adapter，用于证明新增 adapter 不需要修改 pipeline、LibView 或 workflow 的产品分支。

从项目根目录运行：

```bash
python -m examples.config_to_agent
python -m examples.workflow_states
```

## `config_to_agent.py`

展示应用级 `Config → createAgent`：在临时 Config 中选择 dummy adapter，创建 Agent 与一个调用方持有的 AgentContext，多轮复用该 context，在首次合成失败后自行重试，并打印每次运行的 `AgentResult.status`、`error`、`turns` 与 context 的轮次数量。失败不会删除已追加轮次，重试不需要重新构造 Agent。

## `workflow_states.py`

展示应用级 `createWorkflowAgent` 工厂、`WorkflowRunner` 与真实 `WorkflowChannel`：最小 controller 只提供状态、任务队列和 taskId 绑定，不启动知识库或真实模型；`WorkflowRunner` 为每个业务状态建立真实通道，Agent 从 `context.environment()` 取得本次调用信息，并用与 `openlibr task --get`／`task --set` 相同的 `taskGet`／`taskSet` 客户端提交，不绕过通道直接调用 controller。

工厂仍在每个业务状态边界调用 `createWorkflowAgent`（dummy harness）；同一状态内的全部任务由同一个 Agent 处理，状态推进后为下一状态创建新的 Agent。示例首个子任务会故意提交不匹配的答案，展示通道拒绝、任务不被消费、同一 taskId 下重试成功；随后继续读取下一任务和最终 `WorkflowResult`。输出会列出每个状态创建的 Agent 及其处理过的 action。

`createWorkflowAgent` 要求 sandbox，因此第二个示例需要本机可用的 Linux 命名空间与 `bwrap`；它仍然不会启动真实模型。
