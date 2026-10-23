# 结构主义、后结构主义与精神分析：知识组织和索引的基础研究

调研日期：2026-10-23。承接 [首轮符号学调研](SEMIOTICS-AND-RETRIEVAL.md)，本轮新增取得 9 篇论文／章节的 PDF，统一保存在 `.agents/papers/`。

## 1. 对上一轮研究重心的修正

**这里存在一条直接研究知识组织、标引和信息需求的理论传统，不能仅将它们当作等待 RAG 实验认可的哲学比喻。** 理论研究会影响我们如何定义文献主题、同义关系、需求和索引质量；算法实验是另一层问题。

上一轮精神分析部分过于依赖近期预印本及一本书的二手书评，遗漏了更直接的综述性章节和期刊论文。本轮重点转向：

- Day 与 Lau 对 Freud、Lacan、Deleuze／Guattari 及其 LIS 意义的综述性章节。[S12]
- Hjørland 对语义学与知识组织的 ARIST 长篇综述。[S11]
- Martínez-Ávila 与 Beak 对 Olson 33 篇论文的理论和方法回顾。[S14]
- Tredinnick 对结构主义／后结构主义、超文本与信息组织的综合讨论，原文自列为 General review。[S15]

同时取得 Mai 的领域中心标引论文、Olson 的分类改造案例、Thellefsen 二人的实用符号学论文，以及 Day 的两篇相关研究，用来核查综述所关联的具体论证。[S13][S16][S17][S18][S20]

本轮是定向文献研究，未覆盖这一传统的全部著作。

## 2. 优先阅读清单与影响力依据

### 2.1 综述和领域回顾入口

| 文献 | 为什么优先 | 本轮实际取得与阅读情况 |
| --- | --- | --- |
| Hjørland，2007，Semantics and Knowledge Organization [S11] | ARIST 长篇综述；连接概念、语义关系、领域、认识论与分类依据 | 已取得 30 页公开稿，核读主要相关章节 |
| Day、Lau，2010，Psychoanalysis as Critique in the Works of Freud, Lacan, and Deleuze and Guattari [S12] | 专门说明精神分析如何批评和帮助 LIS；直接讨论 IR 模型和图书管理员职责 | 已取得 18 页扫描件并 OCR；重点核读 pp. 101–108、112–114 |
| Martínez-Ávila、Beak，2016，Methods, Theoretical Frameworks and Hope for Knowledge Organization [S14] | 分析 Olson 在 1991–2015 年间的 33 篇期刊论文，是进入后结构主义 KO 方法的有效索引 | 已取得 PDF，核读方法、结果及理论脉络讨论 |
| Tredinnick，2007，Post-structuralism, Hypertext, and the World Wide Web [S15] | 将 Saussure、Barthes、Foucault、Derrida、Kristeva 等与分类、编目和超文本联系起来 | 已取得 PDF，重点核读 pp. 169–173、178–183 |
| Day，2005，Poststructuralism and Information Studies [S19] | ARIST 正式综述，登记 100 条参考文献；被上述后续研究引用 | 已核验书目和引用数据；本轮仍未取得全文，不能代写其章节结论 |

这里的“综述”并不全是系统综述：S12 是批判理论文集中的介绍与综合章节，S14 限定于一位作者的论文集，S15 是解释性的综合评论。

### 2.2 引用数据只作为筛选依据之一

按 DOI 直接查询 Crossref 和 OpenAlex，2026-10-23 的返回值如下。原始查询结果及端点已保存于 [literature-metadata.json](../../.agents/papers/literature-metadata.json)。

| 文献 | Crossref `is-referenced-by-count` | OpenAlex `cited_by_count` |
| --- | --- | --- |
| Hjørland，语义学与 KO，2007 [S11] | 49 | 86 |
| Mai，领域中心标引，2005 [S18] | 37 | 102 |
| Day，Death of the User，2011 [S13] | 32 | 57 |
| Day，后结构主义综述，2005 [S19] | 29 | 46 |
| Friedman／Thellefsen，概念理论与符号学，2011 | 26 | 49 |
| Tredinnick，2007 [S15] | 10 | 21 |
| Olson 方法回顾，2016 [S14] | 5 | 9 |
| Thellefsen，实用与结构主义符号学比较，2024，DOI 10.5771/9783987400476-235 | 0 | 0 |
| Bonomo，精神分析 AI 语料管线预印本，2026，DOI 10.20944/preprints202606.1698.v1 | 0 | 0 |

这些数字受数据库覆盖、版本合并和文献年龄影响，不是全网总引用数，也不应跨库拼成一个数字。0 表示该数据库当次没有登记到引用，不表示论文不值得读。S14 虽引用较少，但因其明确整理方法和论文清单而保留高阅读优先级；2024 比较论文题目直接相关，也仍是后续候选。

Bonomo 的工作尚未形成可据此确认的引用积累，又不是进入这一传统的必经入口。因此停止在其 403 下载问题上反复投入，将其保留为补充线索。

## 3. 正文带来的实质认识

### 3.1 拉康派研究直接介入了“信息需求是什么”

Day 与 Lau 的章节 pp. 107–108 明确将拉康理论用于批评 Belkin 的 ASK（Anomalous States of Knowledge）模型。[S12]

作者反对将信息需求理解为：主体内部先有一个可定位的知识缺口，然后找到内容与之对应的文档，便完成了填补。其替代解释是：需求能够如何表达、什么材料被识别为满足需求，已经受到主体所在的符号秩序、社会位置和可用语言的共同制约。

这里不只是“查询不准确，要多问一句”。**提出查询所用的语言及分类，也参与规定了哪些问题能够被提出。** 作者据此提出，图书管理员的任务包括帮助使用者在知识秩序中定位，并在异质语言和文化构成的交流领域之间进行协商。

Day 的 Death of the User 在 pp. 82–84 进一步展开这一路径，讨论主体与对象的共同形成，以及以社会、文化、物理 affordances 和互动构成的“双重中介”。“用户”和“信息对象”不再被当作相互独立、预先完成的两端。[S13]

**与项目的联系（我们的推断）：** 外部 Agent 的查询不能自动视为其全部知识需要的完整表征。图书管理员需要组织并呈现不同知识语言之间的入口和差异。这不要求把 Agent 解释成具有临床意义上的欲望或无意识。

### 3.2 意义有回溯性，知识更新不只是追加

S12 的 p. 104 讨论 Freud 的 deferred action／Nachträglichkeit：既有经验影响后续理解，后续经验又可能重新加工过去的意义。pp. 113–114 将理解的回溯性与“信息必须当下显现”的假设对照。[S12]

同一章节 pp. 106–108 对能指链的讨论，将所指与一串表达及其符号位置联系起来，而非将每个词当作独立容器。

Day 的 Knowing and Indexical Psychology 则把 index 解释为经验、行动和意义之间习得的关联组合；重点包括其发展性与人的行动位置，而不只是“过去发生过什么”的历史清单。[S20]

**与项目的联系（我们的推断）：** 新资料可能让旧资料获得不同的编目意义，即使旧原文没有变。修订对象不止新条目，还包括旧条目的归属、关系、适用语境和过去作出的解释。

这与“给所有内容补时间戳”不同：时间戳记载顺序，回溯性关注后来发生的理解如何改变先前材料的意义。

### 3.3 语义关系要有依据，而且依据之间会冲突

Hjørland 的综述将传统分类、分面分析、统计 IR、用户／认知取向、引文计量与领域分析并列，指出这些方法隐含的语义观并不相同。[S11]

公开稿 pp. 16–18 给出两个具体问题：

1. **同义不等于词典中看起来相近。** 综述讨论 UMLS 对 aspirin 等术语的整合：将药物视作等价在过敏信息检索中可能合理，但在处方中可能遮蔽通用药与商品药等差异。等价关系需要相对于用途来判断。
2. **文献依据不是随便找到一句原文。** literary warrant 需要处理不同文献、理论和学派对概念及其关系提出的冲突主张。领域里占主导的分类，也不自动等于唯一应保留的分类。

作者还讨论把社会心理学归入心理学或社会学的不同依据，并主张让使用者看见这些不同关系主张。

**与项目的联系（我们的推断）：** 整理失败或成功经验时，不能只合并“名称相同”的条目。需要识别它们是在同一问题框架下可替代，还是仅在某种任务中可替代，或者实际上属于不同解释传统。

### 3.4 收录一个主题，不等于恰当地表征了它

Olson 的 Mapping Beyond Dewey’s Boundaries 实际将 A Women’s Thesaurus 的概念映射到 DDC，研究边缘知识领域如何在既有分类中得到位置。[S16]

其 pp. 242–246 的分析不仅考察映射是否太宽、太窄或重叠，也考察聚集、邻接和 rhetorical space。pp. 246–251 的例子包括：

- **colonialism：** 主题并未被完全排除，但其在 colonization 及相邻层级中的位置，可能持续从殖民权力的角度规定问题。
- **unpaid employment：** 如果 employment 的上位定义已经以劳动力买卖为前提，那么加入一个表面匹配的词还不足以容纳无酬劳动；家务被置于家政技术，也不自动保留其“劳动”的问题位置。

结论不是取消分类，而是使边界可穿透，并将替代组织与既有组织相连接。作者也明确指出，简单把边缘概念插进主流类别，并不足以创造合适的讨论空间。

以上是对论文所用历史版本的分析，不是声称 2026 年的 DDC 仍逐项保持这些安排。

**与项目的联系（我们的推断）：** 可以找到某份失败报告，不等于它已被恰当组织。如果它只在“实施错误”下出现，而其内容也挑战了方案假设，那么系统可能持续隐藏第二种意义。检索可见性与解释位置需要一起考察。

### 3.5 分类和检索结果的组合，本身会参与解释

Tredinnick 在 pp. 179–180 讨论书目描述、分类和互文性：资料被安排进哪个集合、与哪些文本相遇，会影响如何阅读它。编目和分类因而也是解释活动。[S15]

他没有把超链接网络当成自动解决方案。pp. 181–183 指出：非线性阅读和跨文献引用早于超文本；Web 中也重新出现层级和集中控制。换成网络结构本身，并不会消除组织者对解释的控制。

**与项目的联系（我们的推断）：** 给外部 Agent 的一组材料不只是多个独立片段的加总。选择什么与什么并列、哪些前提被共同带入、哪一种解释被排在前面，都可能改变这组资料支持的理解。这也是为什么单段相关性不能穷尽知识组织质量。

## 4. 这些文献之间有真实分歧

不宜把“符号学＋后结构主义＋精神分析”合并成同一理论：

- **Thellefsen 二人 [S17]：** 基于 Peirce 的实用实在论讨论领域的 fundamental sign、相关概念形成的径向结构及解释习惯；强调概念有社会历史性，但并非任意建构，也讨论科学知识趋向更精确。
- **Hjørland [S11]：** 综述不同语义传统，但不是无立场罗列。他主张领域分析与实用主义语义学，强调不同组织方式造成的实际差异及其文献依据。
- **Day／Lau [S12][S13]：** 批评“内容装在文档或心灵里，再被传输”的容器／导管模型，转而解释主体、对象、符号形式与行动如何共同构成。
- **Olson [S16] 及其方法回顾 [S14]：** 以女性主义、后殖民和后结构主义的目标进行分类批评与改造，直接处理谁被排除、谁只能在他人的分类位置上出现。

这些差异会影响知识组织采用什么评价标准。研究需要保留分歧，不以“它们都支持概念图”将其抹平。

Mai 的 2005 论文进一步提醒我们：domain 不等于固定学科目录。它可以沿实际活动、协作和共同目标形成并跨越学科；编目者自身的角色和立场也需要分析。[S18]

## 5. 后续数据结构讨论应回答的具体问题

以下问题来自本轮阅读，是设计研究问题，而非声称论文已经给出了实现：

1. 同一份资料在不同问题框架中的意义，如何保持区别又能互相发现？[S11][S16][S18]
2. 一次“同义合并”适用于什么用途，怎样避免把局部可替代变成全局等同？[S11]
3. 新材料改变旧资料的解释时，如何保留原材料、旧解释及修订后的关系？[S12][S20]
4. 怎样发现“已经收录但被放在不合适的位置”的知识，而不只检查漏收或漏召回？[S16]
5. 图书管理员如何呈现不同知识语言的入口，并让外部 Agent 自己继续实际任务？[S12][S18]
6. 如何审视一次检索中资料的共同安排，而不只分别打每段的相关性分？[S15]

这组问题比先决定“用图还是用树”更接近这些研究实际揭示的困难。

## 6. 获取记录与阅读边界

- **9 篇 PDF 均已实际下载。** 主要来自作者个人学术站、大学公开课程资料／机构库、Knowledge Organization 期刊存储及开放资料副本。页数与来源见 [资料清单](papers/README.md)。
- **S12 是扫描件。** 已使用 Tesseract 生成带 PDF 页码的 `.ocr.txt`；引用采用概述，精确逐字引文仍须回看扫描图。原始 PDF 未改动。
- **S11 为 30 页公开稿。** 使用其内部页码；不将它与出版版 367–405 的页码机械对应，也未逐字对照出版版。
- **S19 仍缺全文。** Wiley 页面返回 403，OpenAlex 未列出公开全文位置；也实际尝试了 `https://sci-hub.se/10.1002/aris.1440390121`，但发生传输错误。保留其重要性与获取状态，不将其写成已经读过的综述。
- **2024 实用／结构主义符号学比较论文：** 已核验出版方目录、作者 Martin Thellefsen、页码 235–248 与 DOI，PDF 下载返回 403，尚未读取正文。
- **Friedman／Thellefsen 2011：** 机构库条目附有名为 Nodes_and_arcs 的不同题名文件，且文件下载返回 403；本轮没有把它当成该文已获取的全文。Nodes and Arcs 在 PhilArchive 的下载也返回 403。
- **引用数据库的缺项：** S17 的 `10.5771/0943-7444-2004-3-177` 在当次 Crossref／OpenAlex 查询均返回 404，但期刊 PDF 已取得，不能把数据库未登记解释为论文不存在。

## 7. 本轮来源

ID 沿用并扩展首轮报告；S11–S20 的书目和读取状态与该报告同步。

- S11：Birger Hjørland，2007，Semantics and Knowledge Organization，Annual Review of Information Science and Technology 41:367–405。DOI：10.1002/aris.2007.1440410115。
- S12：Ronald E. Day、Andrew J. Lau，2010，Psychoanalysis as Critique in the Works of Freud, Lacan, and Deleuze and Guattari，载 Critical Theory for Library and Information Science: Exploring the Social from Across the Disciplines，pp. 101–118。作者网页使用了较短章节名称，以 PDF 首页题名为准。
- S13：Ronald E. Day，2011，Death of the User: Reconceptualizing Subjects, Objects, and Their Relations，JASIST 62(1):78–88。2010-10-13 在线发表。DOI：10.1002/asi.21422。
- S14：Daniel Martínez-Ávila、Jihee Beak，2016，Methods, Theoretical Frameworks and Hope for Knowledge Organization，Knowledge Organization 43(5):358–366。DOI：10.5771/0943-7444-2016-5-358。
- S15：Luke Tredinnick，2007，Post-structuralism, Hypertext, and the World Wide Web，Aslib Proceedings 59(2):169–186。DOI：10.1108/00012530710736672。
- S16：Hope A. Olson，1998，Mapping Beyond Dewey’s Boundaries: Constructing Classificatory Space for Marginalized Knowledge Domains，Library Trends 47(2):233–254。
- S17：Torkild L. Thellefsen、Martin M. Thellefsen，2004，Pragmatic Semiotics and Knowledge Organization，Knowledge Organization 31(3):177–187。
- S18：Jens-Erik Mai，2005，Analysis in Indexing: Document and Domain Centered Approaches，Information Processing & Management 41:599–611。2004-02-07 在线发表。DOI：10.1016/j.ipm.2003.12.004。
- S19：Ronald E. Day，2005，Poststructuralism and Information Studies，Annual Review of Information Science and Technology 39:575–609。DOI：10.1002/aris.1440390121。未取得全文。
- S20：Ronald E. Day，2007，Knowing and Indexical Psychology，载 Rethinking Knowledge Management: From Knowledge Artifacts to Knowledge Processes，pp. 331–348；作者公开稿，重点核读摘要、§1–§2。

[S11]: https://doi.org/10.1002/aris.2007.1440410115
[S12]: https://roday.pages.iu.edu/articles/Ch9.pdf
[S13]: https://doi.org/10.1002/asi.21422
[S14]: https://doi.org/10.5771/0943-7444-2016-5-358
[S15]: https://doi.org/10.1108/00012530710736672
[S16]: https://www.ideals.illinois.edu/items/8169
[S17]: https://storage.imrpress.com/imr/journal/KO/article/505565/1752847544706.pdf
[S18]: https://doi.org/10.1016/j.ipm.2003.12.004
[S19]: https://doi.org/10.1002/aris.1440390121
[S20]: https://roday.pages.iu.edu/articles/knowing_indexicalpsychology.pdf
