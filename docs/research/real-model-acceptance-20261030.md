# 真实模型验收证据：add → ask 两轮与 10 分钟中断恢复（2026-10-30）

- 验收对象：第 7 项真实运行，主代理已通过公开 CLI 完成。
- 隔离环境：`.agents/workflow-live-20261030`（Git ignored）。
- 证据范围：`logs/*.log`（5 个 JSONL 日志）、`library/tag.jsonl`、`library/fact.jsonl`、`library/deriv.jsonl`、`library/.git`、`sessions/opencode.db` 的会话元数据、`state.json` 是否残留。
- 审计方式：只读核对；未调用模型，未运行 pytest，未改业务源码，未提交，未改 `todo.md`。确定性审计脚本为 `.agents/workflow-live-20261030/audit.py`，输出保存在 `.agents/workflow-live-20261030/audit-output.txt`。
- 审计结果：**99 项检查，99 通过，0 失败，`AUDIT OK`**。
- 材料性质：两轮输入都是明确标注的 synthetic supplied records，不是真实性能实验；本验收只证明真实模型执行链路、工作流状态推进、知识写入和 Git 版本，不宣称任何真实性能基准。

## 1. 环境与模型身份

| 项目 | 值 | 证据 |
| --- | --- | --- |
| 被测源码 | `620c60fd7beb41461fdb7cb7085f151991dab139` | 仓库 `git rev-parse HEAD` |
| 原生 OpenCode | `1.19.4` | `opencode --version`，且 13 个会话的 `session.version` 全为 `1.19.4` |
| 模型 | `cannbot/GLM-5.3-Flash` | `config.json` 的 `harnesses.opencode.model`，且 13 个会话的 `session.model` 全为 `{"id":"GLM-5.3-Flash","providerID":"cannbot","variant":"default"}` |
| Harness | `opencode`，单次调用上限 420 秒 | `config.json` |
| 沙箱 | `sandbox`，后端 `bwrap` | `config.json` 的 `executionEnvironment`；`bwrap --version` 为 `bubblewrap 0.6.1` |
| 工作区 | `read-only` | `config.json` |
| 网络 | 开启 | `config.json` |
| 原生会话数 | 13 | `sessions/opencode.db` 的 `session` 表元数据 |
| 原生配置与凭据 | 未读取、未显示 | 审计只读会话元数据和 workflow 配置，不打开 `opencodeConfig`、`auth.json`、`session.json` 或绑定源 |

会话按验收阶段分布为 `5 / 1 / 4 / 2 / 1`，合计 13，对应第一轮 add、第一轮 ask、第二轮 add 首次中断、第二轮 add 恢复、第二轮 ask。所有会话工作目录都在本隔离环境的 `tmp/workflow-*` 下。未在配置中发现替身 harness；单状态模型调用多为数十秒到两分钟，整轮 add 的 `run_finished` 耗时为 418—422 秒，与原生会话时间戳一致。

## 2. 实际命令摘要

工作目录为仓库根目录，配置为 `.agents/workflow-live-20261030/config.json`。

```bash
CFG=.agents/workflow-live-20261030/config.json

# 1) 第一轮 add：round1 synthetic 记录
python -m openlibr --config "$CFG" add "$(cat .agents/workflow-live-20261030/materials/round1.txt)"

# 2) 第一轮 ask：解释 batch size 1 vs 4 的总耗时差异及适用条件
python -m openlibr --config "$CFG" ask "Using the supplied synthetic observation, explain what is known about total processing time for batch sizes 1 and 4. Distinguish the observed difference from any proposed causal explanation, state its conditions and limitations, and cite the recorded times."

# 3) 第二轮 add：round2 synthetic 补充；外层 bash 600000 ms 超时中断
python -m openlibr --config "$CFG" add "$(cat .agents/workflow-live-20261030/materials/round2.txt)"

# 4) 相同请求恢复；外层 bash 1200000 ms
python -m openlibr --config "$CFG" add "$(cat .agents/workflow-live-20261030/materials/round2.txt)"

# 5) 第二轮 ask：吞吐与延迟权衡、适用条件和证据
python -m openlibr --config "$CFG" ask "Using both supplied synthetic observations, explain the throughput and latency trade-off between batch sizes 1 and 4. Distinguish fixed observations from posterior explanations, state the conditions under which each configuration may be preferable, and cite the total-time evidence (40 versus 25 ms) and p95 latency evidence (20 versus 80 ms). Do not claim these supplied records are real benchmark measurements."
```

`add` 的文本作为参数传入，模型收到的是明确标注的 supplied records；不是让模型跳过工作流状态，也不是让模型提交预置答案。

## 3. 运行、状态和耗时

### 3.1 五条运行记录

耗时优先取日志 `run_finished.data.durationSeconds`；中断运行没有 `run_finished`，取首事件到最后事件的时间跨度，并单独注明。

| # | 阶段 | runId | 原生会话数 | 开始（UTC） | 结束（UTC） | 耗时 | 结果 |
| --- | --- | --- | ---: | --- | --- | ---: | --- |
| 1 | 第一轮 add | `69d1dc44ce97433ea20de855f8d8229d` | 5 | 13:44:01.467 | 13:51:03.931 | 422.386 s（meta） | `succeeded`，停在 `edit_facts/edit_description`，产生提交 1 |
| 2 | 第一轮 ask | `28ee075075f042ff9b7b7d64ab6a22b2` | 1 | 13:51:16.499 | 13:52:22.668 | 66.169 s（meta） | `succeeded`，停在 `answer_question/compose_answer` |
| 3 | 第二轮 add 首次 | `093683b084bd40b4ae3ed59196d25166` | 4 | 13:52:34.350 | 14:01:27.214 | 532.864 s（首尾跨度，**无 `run_finished`**） | 被外层 600000 ms（10 分钟）超时中断；checkpoint 留在 `retag_experiences/tag_derived`，`marked1 checked2` |
| 4 | 第二轮 add 恢复 | `69b9de09907446d895e15f7de978a0ef` | 2 | 14:03:08.335 | 14:10:06.542 | 418.208 s（meta） | `succeeded`，停在 `edit_facts/edit_description`，产生提交 2 |
| 5 | 第二轮 ask | `3da16d14fc1f4c3c943e9f8ddd92e084` | 1 | 14:10:15.042 | 14:11:24.199 | 69.158 s（meta） | `succeeded`，停在 `answer_question/compose_answer` |

### 3.2 五状态与 action 序列

两轮 add 都完整经过五个业务状态：

`initialize_experience` → `question_experiences` → `reorganize_prior` → `retag_experiences` → `edit_facts`

每轮另有一次检索状态 `answer_question/compose_answer`。按 action **类型**计，每轮覆盖 9 类：

`prepare_input`、`tag_fact`、`judge_current`、`reorganize_tags`、`edit_derived`、`tag_derived`、`tag_facts`、`edit_description`、`compose_answer`

按状态内实际消费次数计：

- 第一轮 add 共 8 次消费：`prepare_input` → `tag_fact` → `judge_current` → `reorganize_tags` → `edit_derived` → `tag_derived` → `tag_facts` → `edit_description`。第一轮只有 1 条事实，因此 `judge_current` 只消费 1 次。
- 第二轮 add 共 9 次消费：同样的 8 类，但 `judge_current` 对 2 条事实各消费 1 次，合计 9 次。

因此“每轮五状态、九类 action”成立；若把“nine action”理解为每轮 9 次状态内消费，则第一轮不成立，日志显示为 8 次，第二轮为 9 次。这里按实际日志分别记录，不用最终状态替代过程计数。

### 3.3 同一 Agent 的顺序与质疑循环

| 核对项 | 结果 | 证据 |
| --- | --- | --- |
| 第一轮 `reorganize_tags` → `edit_derived` 同一 Agent | 通过 | 两次消费均为 `invocation-4ce1b6a1d3214a579aec211480b8c63b` |
| 第一轮 `tag_derived` → `tag_facts` 同一 Agent | 通过 | 两次消费均为 `invocation-fe9b35dd8c5643aa90e8c60aadbc3f97` |
| 第二轮 `reorganize_tags` → `edit_derived` 同一 Agent | 通过 | 两次消费均为 `invocation-dcae773dbf1241c089151ae86e8b9f58` |
| 第二轮两条事实在同一质疑 invocation 内判断 | 通过 | `invocation-843076b46bb04b42848c6ac454b6767d` 内连续消费两次 `judge_current`，进度从 `chk1` 变为 `chk2` |
| 第二轮 `tag_derived` → `tag_facts` 同一 Agent | 通过 | 恢复段两次消费均为 `invocation-118c8b02bbdb4a45a44193e769be05a9` |

进度核对：

- 第一轮最终 checkpoint 进度为 `markedTagCount=0`、`checkedFactCount=1`、`scopeIteration=1`。
- 第二轮最终 checkpoint 进度为 `markedTagCount=1`、`checkedFactCount=2`、`scopeIteration=2`。

### 3.4 真实中断与恢复（不掩盖 10 分钟超时）

第二轮 add 的第一次执行是**真实中断**，不是成功或被静默跳过：

- 日志 `20261030T135234.350225Z.log` 没有 `run_finished`。
- 最后事件为 `2026-10-30T14:01:27.214Z` 的 `state_invocation_started`，activity/action 为 `retag_experiences/tag_derived`；最后已发布进度为 `marked1 checked2`。
- 日志首尾跨度为 532.864 秒；主代理的公开 CLI 外层 bash 超时为 `600000 ms`（10 分钟），最终中断了该次执行。日志的最后发布事件停在 `tag_derived` 启动，之后没有新的发布事件；超时或强制终止不一定留下结束事件，因此 OpenLibr 日志没有 `run_finished`。OpenLibr 自身日志也不记录外层 bash 超时值；中断事实由“无 `run_finished` + 最后停在 `tag_derived` 启动事件”与主代理终端记录共同确定。这里明确保留该 10 分钟超时，不把它写成一次成功运行。
- 主代理在中断后用 `pgrep` 确认无残留进程，然后以相同请求、外层 `1200000 ms` 重试。`pgrep` 是主代理终端记录，未写入 OpenLibr 日志，无法从现有产物独立复核。
- 恢复日志 `20261030T140308.335767Z.log` 的首事件 `previous_state_found` 记录：`hasCheckpoint=true`、`runId=093683b084bd40b4ae3ed59196d25166`、`status=running`、`activity=retag_experiences`。这正是被中断的运行。
- 恢复后的首个状态快照直接进入 `retag_experiences/tag_derived`，进度仍为 `marked1 checked2`；恢复段没有 `question_experiences`、`prepare_input` 或 `reorganize_tags` 消费，因此两条已查事实没有被重新质疑，前序已消费阶段没有被重做。
- 中断发生在 `tag_derived` 启动后、任何 `tag_derived` 提交被消费前；恢复重新进入该 action，属于未完成 action 的继续，不是已消费判断或已提交结果的重复消费。
- 第二轮最终只有一次知识提交（`8bca734`），没有因恢复产生重复提交；`library` reflog 也只有两个提交。

## 4. 知识版本与 Git 证据

### 4.1 两个提交

| 提交 | 消息 | 提交时间 | Tree | 变更 |
| --- | --- | --- | --- | --- |
| `4bf13e0e4738f0a904f3e1c164f1aa23427a8eca` | `openlibr add: 235d0eb6fa94` | 2026-10-30 21:51:03 +0800 | `5a14af32c0aca0d286e3cabef5725a4bead93247` | 初始提交，`tag.jsonl`、`fact.jsonl`、`deriv.jsonl` 三文件；第一轮知识 |
| `8bca734ab772ef31f845e31bdd54e90cd0a46a21` | `openlibr add: 05866b82e757` | 2026-10-30 22:10:06 +0800 | `faecd8565655afabae1896fb097300dba0c5effc` | 修改同样三个文件；第二轮知识 |

- 知识库 `git ls-files` 只有 `tag.jsonl`、`fact.jsonl`、`deriv.jsonl`。
- 最终 `git status --porcelain` 为空，工作区 clean。
- `git fsck --no-reflogs` 无错误输出。
- `git reflog --all` 只有上述两个提交，没有额外的 amend、重写或第二次提交。
- 两个提交的时间分别紧随第一轮 add 的 `run_finished`（13:51:03.931Z）和第二轮恢复的 `run_finished`（14:10:06.542Z），差值均小于 5 秒。

### 4.2 提交与请求身份

`add` 的提交消息后缀是请求 key 的前 12 位。用两轮材料文本重新计算 `requestKey`，得到：

- 第一轮：`235d0eb6fa94b05cb956550852fa94122c29821b16674f3995f913b38b195c93`，对应提交消息 `235d0eb6fa94`。
- 第二轮：`05866b82e7571473358b32295ce1e4c665e174138d4af2a4c8754687e7872453`，对应提交消息 `05866b82e757`。

这说明两个提交分别绑定第一轮和第二轮材料；第二轮恢复继续的是与首次尝试相同的请求身份，而不是换了一个新请求。

### 4.3 第一轮固定 facts 跨第二轮未改

- 第一轮事实 `exp-def146ef` 在提交 1 和最终 HEAD 中都存在。
- 其固定 `facts`（`environment`、`background`、`process`、`results` 及其内嵌依据）的规范化 SHA-256 在两版中一致：`0e0471ae0d1633de22d4c2a256136cb32ce82e75b95ceda5d924722500e1785e`。
- 该事实的 `title`、`cue`、`conclusion` 和 `tagAsso` 在该次运行中也没有变化；即第二轮没有改写第一轮的固定事实或可编辑共有字段。
- 作为对照，第一轮派生 `exp-f60fe30d` 在第二轮有内容变化（`desc`、`conclusion`、`tagAsso` 更新），这属于派生内容的可编辑维护，不影响第一轮事实固定字段的结论。

### 4.4 最终知识版本哈希

最终三份 JSONL 的 SHA-256：

| 文件 | SHA-256 |
| --- | --- |
| `tag.jsonl` | `d4d747d83d0a4ef93a42dafa9f55967a88b4c5fed8a2339bcd7d3678bf3f8c11` |
| `fact.jsonl` | `cd2b0fdc7fc1d3fe46d9b57f233501bf8d0b5eb42951d48fdeba789a10e71367` |
| `deriv.jsonl` | `2a115ef1b4b8e84c492b75291a2a06d0d2953b0b1e9e51711d1112e213138c8c` |

最终对象：

- 事实：`exp-def146ef`（第一轮）、`exp-79f0bac5`（第二轮）。
- 派生：`exp-f60fe30d`（第一轮）、`exp-b8fec4cb`（第二轮）。
- 标签：`tag-d2bd91c0`（batch size）、`tag-91ff7ebe`（processing time）、`tag-a81f378f`（p95 latency）。

## 5. state.json 清理

- 配置的 `state.json` 路径在成功运行后不存在。
- 第一轮 add 成功后，第一轮 ask 的首事件 `previous_state_found` 为 `hasCheckpoint=false`，说明第一轮 checkpoint 已清理。
- 第二轮 add 恢复成功后，第二轮 ask 的首事件 `previous_state_found` 也为 `hasCheckpoint=false`，说明第二轮 checkpoint 已清理。
- 中断现场在恢复前确实存在 checkpoint（恢复日志 `hasCheckpoint=true`），恢复完成后被正常清理；不是一开始就没有 checkpoint。

## 6. ask 输出的证据边界

OpenLibr 日志只记录 `answer_question/compose_answer` 的状态推进，不持久化 ask 的 `abstract` 和 `reference` 正文。因此本审计**不从日志或未保存的回复中重构 ask 原文**，也不把模型隐藏推理当作证据。

主代理终端输出已验收，记录如下：

- 第一轮 ask 成功返回事实 `exp-def146ef` 和派生 `exp-f60fe30d`。
- 第二轮 ask 引用两条事实 `exp-def146ef`、`exp-79f0bac5` 和两条派生 `exp-f60fe30d`、`exp-b8fec4cb`。
- 回答包含第一轮 total `40 ms` vs `25 ms`、第二轮 p95 `20 ms` vs `80 ms`，并给出两种 workload 适用条件不同、不存在普遍机制的结论。

程序侧佐证：

- 最终知识图中上述四个 id 都存在，且类型分别为事实、事实、派生、派生。
- `openlibr/workflows/controller.py` 的 `_compose` 对每个 `reference` 执行精确校验：id 必须存在，且提交的 `title`、`cue` 必须与当前经验完全一致；未知 id 或条目不一致会直接报错。两次 ask 都以 `answer_question/compose_answer` 的 `succeeded` 结束，说明提交的引用在提交时通过了该精确校验。该佐证只证明引用合法，不替代主代理终端对回答文字的验收。

再次强调：`40/25 ms` 和 `20/80 ms` 来自明确标注的 synthetic supplied records，不是本机或真实负载的性能基准。

## 7. 核对结论

| 核对项 | 结论 | 关键证据 |
| --- | --- | --- |
| 两轮各一次提交 | 通过 | 仅 `4bf13e0`、`8bca734` 两个 commit；reflog 无额外提交 |
| 仅三文件 tracked | 通过 | `git ls-files` = `tag.jsonl`、`fact.jsonl`、`deriv.jsonl` |
| 最终 clean | 通过 | `git status --porcelain` 为空；fsck 无错误 |
| state 成功清理 | 通过 | `state.json` 不存在；两次 ask 的首事件均 `hasCheckpoint=false` |
| 第一轮固定 facts 跨第二轮未改 | 通过 | `exp-def146ef` 固定 facts 哈希两版一致 `0e0471ae...` |
| 每完整轮五状态 | 通过 | 两轮 add 都经过 `initialize_experience`、`question_experiences`、`reorganize_prior`、`retag_experiences`、`edit_facts` |
| 九类 action | 通过 | 每轮覆盖 9 类 action（含 `compose_answer`）；消费次数第一轮 8、第二轮 9 |
| 质疑两事实同一 invocation | 通过 | 第二轮 `judge_current` 两次均在 `invocation-843076b4...` |
| `reorganize_tags` → `edit_derived` 同 Agent | 通过 | 两轮各自同一 invocation |
| `tag_derived` → `tag_facts` 同 Agent | 通过 | 两轮各自同一 invocation |
| 恢复不重做 checked 两事实 | 通过 | 恢复段无 `question_experiences`，起始进度 `chk2` |
| 恢复不重复提交 | 通过 | 第二轮只有一个 commit；中断段未提交 |
| 真实 10 分钟中断 | 记录并保留 | 首次第二轮 add 无 `run_finished`，停于 `tag_derived` 启动；外层 `600000 ms` 超时；随后 `1200000 ms` 恢复 |
| ask 引用合法 | 通过 | 四个 id 均存在；controller 精确校验 id/title/cue；两次 ask `succeeded` |
| 真实模型、非替身 | 通过（按现有产物） | 13 个原生 OpenCode 1.19.4 会话，模型 `cannbot/GLM-5.3-Flash`；sandbox + bwrap 0.6.1；无替身 harness 配置 |

## 8. 审计方法与限制

确定性审计脚本：`.agents/workflow-live-20261030/audit.py`。

执行命令：

```bash
cd /home/acelych/workspace/openlibr
python3 .agents/workflow-live-20261030/audit.py
```

审计只做以下只读操作：

- 读取 workflow `config.json` 的模型、沙箱和路径字段，不打开原生 OpenCode 配置、认证或绑定源。
- 解析 5 个 JSONL 日志的 `run_started`、`state_changed`、`state_invocation_started`、`run_finished`、`previous_state_found` 事件，核对 runId、seq、activity/action、progress 和 invocationId。
- 用 `KnowledgeLibrary.parseContents` 解析两个提交快照，用 `KnowledgeLibrary` 解析最终库；比较固定 facts 哈希、对象 id、类型和标签名。
- 通过只读 `git` 子命令核对提交、tracked 文件、clean、fsck、reflog、tree 和 blobs。
- 只读 `sessions/opencode.db` 的 `session` 元数据（id、directory、agent、model、version、时间），不读 `message`、`part` 正文或隐藏推理。
- 运行 `opencode --version` 和 `bwrap --version`，不调用模型。

本次审计的实际结果为 **99 项通过、0 项失败**，最终输出 `AUDIT OK`。审计输出文件为 `.agents/workflow-live-20261030/audit-output.txt`。

限制与边界：

- 外层 bash 的 `600000 ms` 超时和 `pgrep` 检查属于终端层记录；OpenLibr 日志能证明“无 `run_finished` 且停在 `tag_derived` 启动”，但不能单独证明外层超时值或 pgrep 结果。
- ask 的 `abstract/reference` 正文不持久化；本报告接受主代理终端输出作为回答文字证据，并用 controller 精确引用校验和最终 id 存在性作程序佐证。
- 未读取模型隐藏推理、原生配置或认证材料；未运行真实性能基准，未把 synthetic 数值当成真实性能结论。
- 本报告只针对第 7 项这次隔离运行，不扩展为对全部业务路径或全量回归的结论。
