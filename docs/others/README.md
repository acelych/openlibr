# 背景材料与合并前原稿

当前设计从 [DESIGN.md](../DESIGN.md) 开始，知识模型、通用执行与业务编排分别见 [DATA.md](../DATA.md)、[AGENT.md](../AGENT.md)、[WORKFLOW.md](../WORKFLOW.md)。本目录只保存背景与原稿，不作为当前设计入口。

- [知识组织叙事](KNOWLEDGE-ORGANIZATION-NARRATIVE.md)：保留论述及文献引用。
- [早期问题备忘](SEMIOTIC-DESIGN-NOTES.md)：保留理论线索、研究问题与历史约束。
- `originals/` 中的九份初始设计原稿完整保留，来源为检查点 `eaa756f`。其中含有被七步流程取代的旧方案，不作为当前流程。
- [AGENT 图表合并前源稿](originals/AGENT-UML-before-consolidation.md)：后续图表整理的留底，含八张旧类图、两张旧时序的文本源和逐节迁移表；不属于上述九份初始原稿。
- [已撤销的接口型 Runtime 方案](originals/AGENT-runtime-interface-proposal.md)：确认单一抽象基类前的图源与边界契约留底；当前设计见 AGENT，不恢复旧方案中的跨界请求和执行实体。
- [执行 package 建模前的完整 AGENT 原稿](originals/AGENT-before-upstream-package.md)：来源为 `4a44756` 的 `docs/AGENT.md`，保留原三分区模型、应用装配、CLI、接口示例和实测。上游 UML 现归 AGENT，业务控制面及下游接入归 WORKFLOW，逐章节去向见 AGENT 第 8 节与 WORKFLOW 第 7 节；不据原稿恢复对下游的依赖。

原稿不重写正文；其中的相对路径按合并前 `docs/` 目录理解。阅读当前设计请使用上面的设计入口；原稿用于逐章比对和恢复，不作为新的导航入口。
