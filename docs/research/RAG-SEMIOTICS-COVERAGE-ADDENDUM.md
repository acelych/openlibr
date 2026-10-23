# 用户补充的直接 RAG 研究：覆盖缺口与初步核验

日期：2026-10-23。本文在主 Agent 初判及三份独立分析报告完成后补记，不改写它们的原始阅读范围。

## 最新获取结果：目标全文已全部取得

用户要求加深抓取后，三个 subagents 并行尝试并共享成功环境。新增 5 份 PDF，已通过 PDF 解析、首页身份与 SHA256 检查，并完成文本提取：

| 文献／版本 | 本地 PDF | 页数 | 实际获取路径 |
| --- | --- | --- | --- |
| FRS，SSRN 版 | [jung-frs-2026.pdf](../../.agents/papers/jung-frs-2026.pdf) | 13 | SSRN 摘要页的真实下载链接，同一浏览器会话 |
| Sem-G-RAG，英文匿名投稿版 | [sem-g-rag-openreview.pdf](../../.agents/papers/sem-g-rag-openreview.pdf) | 12 | OpenReview 原站 PDF |
| Sem-G-RAG，TALN 2026 法文署名版 | [sem-g-rag-taln-2026.pdf](../../.agents/papers/sem-g-rag-taln-2026.pdf) | 20 | 经 HAL 题录核验的 [hal-05708371](https://hal.science/hal-05708371) 文件副本 |
| The Memory That Does Not Forget，v1 | [bonomo-wunderblock-2026-v1.pdf](../../.agents/papers/bonomo-wunderblock-2026-v1.pdf) | 13 | Preprints.org 页面提供的真实文件链接 |
| From the Encyclopaedia to the Vector，v1 | [bonomo-encyclopaedia-vector-2026-v1.pdf](../../.agents/papers/bonomo-encyclopaedia-vector-2026-v1.pdf) | 13 | 同一 Preprints.org 浏览器会话 |

OpenReview 英文版首页匿名，不能声称已核验其作者署名；法文会议版首页确认六位作者。两个版本分别保存，未假定内容逐字相同。

**解决方法：** 普通 HTTP／Chromium 请求受阻后，OpenReview 与 SSRN 用 Firefox 浏览器会话取得；Preprints.org 使用 Playwright Firefox，从落地页读取真实下载链接。TALN 主站维护返回 503，转向 HAL 的同篇公开副本。此前以直接请求失败作为获取终点，尝试不够充分。

可复用脚本：`fetch_openreview_browser.py`、`fetch_frs_camoufox.py`、`fetch_wunderblock.py`、`fetch_sem_g_rag.py`，均位于 `.agents/scripts/`。详细记录见 [Sem-G-RAG 日志](../../.agents/papers/sem-g-rag-fetch-log.json)、[FRS 日志](../../.agents/papers/frs-fetch-log.json)、[Bonomo 日志](../../.agents/papers/wunderblock-fetch-log.json)。

获取阶段完成首页／摘要核验后，现已进一步核读新增论文正文、结果与限制，并形成 [综合结论](SEMIOTIC-RETRIEVAL-CONCLUSIONS.md)，逐篇实际阅读范围见该文末节。**下文受阻及摘要阅读描述保留为首次核验的历史记录，不代表当前缺文件或仍只读摘要。**

## 此前覆盖情况

**FRS、Sem-G-RAG、The Memory That Does Not Forget、AutoPsyC 均未纳入此前报告及 subagents 的共同阅读语料。** 相近的理论讨论不能算已研究这些具体方法。此前找到的 Bonomo 论文是 From the Encyclopaedia to the Vector，DOI 10.20944/preprints202606.1698.v1，与这次的记忆论文不同。

三个 subagents 独立分析的是同一批已取得文献，未开展三个独立的完整文献发现过程，不能补足这一共同语料缺口。

## FRS

Jae Hoon Jung，2026，Fluid Relational Semiotic: A Model of Meaning Construction Beyond Static Vector Representation，DOI：[10.2139/ssrn.6471100](https://doi.org/10.2139/ssrn.6471100)。

本轮核验 [Crossref 第一方摘要及书目](https://api.crossref.org/works/10.2139/ssrn.6471100)。摘要明确将意义定义为由关系结构与时间变化构成的符号过程，讨论集体互动中的习惯模式与流动性。SSRN 页面和 PDF 均返回 403，未取得全文；其全部 RAG 论证、形式化定义、实现或实验尚待核读。

## Sem-G-RAG

题名：Sem-G-RAG: Combining Graph-based Semantic Symbolism and LLM for RAG；TALN 2026 有对应法语题名版本。已定位 [OpenReview 条目](https://openreview.net/forum?id=AGa3mZ3Bnv) 与 [TALN PDF](https://talnarchives.atala.org/TALN/TALN-2026/30.pdf)。

目前证据为第一方条目的搜索摘录：将基于 FrameNet 与 PENMAN 图格式的显式语义表示加入生成阶段给 LLM 的指令。OpenReview 页面要求浏览器验证、PDF 返回 403；TALN PDF 返回 503。未取得全文，不登记性能结论。

“符号语义表示”与“以符号学理论设计方法”不是同一个已核实事实；“结构先于意义”尚未核实为作者自己的理论定位。

## The Memory That Does Not Forget

Hudson A. R. Bonomo，2026-06-24，The Memory That Does Not Forget: The Wunderblock, Conditional Memory, and Variable Resolution in Psychoanalytic AI，DOI：[10.20944/preprints202606.1752.v1](https://doi.org/10.20944/preprints202606.1752.v1)。

已核验 [Crossref 第一方摘要](https://api.crossref.org/works/10.20944/preprints202606.1752.v1)，正文页返回 403。摘要明确提出：以 Wunderblock 为设计类比的四层分层记忆；flat memory 丢失时间、类型和谱系区分；conditional memory、curated memory unit、conditional unavailability、variable resolution 四个概念。

作者限定贡献在于为精神分析研究组合类型层次、可变分辨率、术语策展、来源及理论传统间的冲突治理，而非首次提出层次／时间／遗忘感知记忆。成本例子是**假想说明场景，不是受控评估结果**。“1953 与 1973 年无意识表述”具体例子尚未通过正文核对。

## AutoPsyC

Hossain 等，2025，CLPsych，pp. 12–25，DOI：[10.18653/v1/2025.clpsych-1.2](https://doi.org/10.18653/v1/2025.clpsych-1.2)。已读 [ACL 书目与摘要](https://aclanthology.org/2025.clpsych-1.2/)，下载 [14 页 PDF](../../.agents/papers/autopsyc-clpsych-2025.pdf) 并提取文本；本轮只核读摘要与引言，未逐项核读方法、数据划分及消融。

摘要与引言说明：结合参数高效微调、RAG、摘要及模型集成，处理约 90 分钟 OPD 访谈；数据为 141 次访谈，研究四种心理动力冲突的识别。这是心理动力学任务中的 RAG 应用，不直接等于拉康派记忆架构；作者报告的分类效果不自动等于临床有效性或一般知识检索效果。

## 对此前判断的影响

此前初判可作为传统理论文献导出的设计判断，但**不足以描述符号学／精神分析与 RAG 结合的现有研究全貌**。“精神分析主要只能提供目标层批评”须限于分析者对已读材料的取舍，不能当作整个领域缺少架构尝试的结论。记忆论文摘要已显示直接的架构设计尝试，其合理性和效果需另读正文判断。

同时，“所有 RAG 都假设意义可完整固定在一个静态向量中”不是本轮能够确认的前提。批评静态单一嵌入的充分性，与证明向量无法参与动态意义组织，应分开。
