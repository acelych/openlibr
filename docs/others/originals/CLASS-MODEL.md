# OpenLibr UML 类模型

状态：设计讨论稿。包含知识图结构、经验内容与接口、标签关联变更及经验创建抽象工厂。经验目录／JSON 存储约定见 [经验内容设计](EXPERIENCE-CONTENT.md)。派生专有字段、底层文件提交和并发实现仍待细化。

所有操作的阶段顺序和模型可见范围遵循 [设计原则](DESIGN-PRINCIPLES.md)。数据结构同时保存两类经验，不意味着贴标签、质疑和重组时可以向管理员返回派生内容。

相关文档：[标签—经验网络](TAG-EXPERIENCE-NETWORK.md)、[动态流程](DYNAMIC-WORKFLOWS.md)、[上下文装配](CONTEXT-ASSEMBLY.md)、[经验内容设计](EXPERIENCE-CONTENT.md)、[PRD](PRD.md)。

## 1. 核心结构

知识图只有一个 `KnowledgeGraph`。它持有：

1. `tags: List<Tag>`：有哪些标签。
2. `experiences: List<Experience>`：有哪些经验。
3. `tagToExperiences: Map<Tag, List<Experience>>`：每个标签邻接哪些经验。

经验持有 `List<TagAssociation>`，由此取得相关标签及关系类型，不另外维护经验到标签的 Map。同类节点之间不直接连接。

### 1.1 完整核心类图

```mermaid
classDiagram
    direction TB
    class KnowledgeGraph {
        -tags : List~Tag~
        -experiences : List~Experience~
        -tagToExperiences : Map&lt;Tag, List&lt;Experience&gt;&gt;
        +getAllTags() List~Tag~
        +findExperiences(tag: Tag) List~Experience~
        +updateExperience(expId: String, patch: JsonObject) void
        +updateTagAssociations(expId: String, detach: List~Tag~, connect: List~TagAssociation~, revise: List~TagAssociation~) List~Tag~
        +createExperienceBuilder() ExperienceBuilder
    }
    class TagList["List&lt;Tag&gt;"]
    class ExperienceList["List&lt;Experience&gt;"]
    class TagToExperiencesMap["Map&lt;Tag, List&lt;Experience&gt;&gt;"]
    class Tag {
        +name : String
    }
    class Experience {
        <<abstract>>
        +id : String
        +title : String
        +cue : String
        +conclusion : String
        +furtherThoughts : String
        +tagAssociations : List~TagAssociation~
        +toText() String
        +updateEditable(patch: JsonObject) void
    }
    class FactualExperience {
        +environment : List~String~
        +background : String
        +process : String
        +results : List&lt;Tuple&lt;String, List&lt;Reference&gt;&gt;&gt;
        +toText() String
        +updateEditable(patch: JsonObject) void
    }
    class DerivedExperience {
        +toText() String
        +updateEditable(patch: JsonObject) void
    }
    class TagAssociation {
        +tag : Tag
        +relation : RelationType
        +reason : String
    }
    class RelationType {
        <<enumeration>>
        Dependency
        Association
        Aggregation
        Composition
        Generalization
        Realization
    }
    class ExperienceBuilder {
        <<interface>>
        +createFactual(id: String, facts: JsonObject, desc: JsonObject) FactualExperience
        +createDerived(id: String, content: JsonObject) DerivedExperience
    }
    class GraphExperienceBuilder {
        -targetGraph : KnowledgeGraph
        +createFactual(id: String, facts: JsonObject, desc: JsonObject) FactualExperience
        +createDerived(id: String, content: JsonObject) DerivedExperience
    }

    KnowledgeGraph "1" *-- "1" TagList : tags
    KnowledgeGraph "1" *-- "1" ExperienceList : experiences
    KnowledgeGraph "1" *-- "1" TagToExperiencesMap : tagToExperiences
    TagList "0..*" o-- "0..*" Tag : elements
    ExperienceList "0..*" o-- "0..*" Experience : elements
    TagToExperiencesMap "0..*" o-- "0..*" Experience : values 中引用的经验
    Experience "0..*" o-- "0..*" TagAssociation : tagAssociations
    TagAssociation "0..*" --> "1" Tag : tag
    TagAssociation "1" *-- "1" RelationType : relation
    FactualExperience --|> Experience
    DerivedExperience --|> Experience
    KnowledgeGraph ..> ExperienceBuilder : 返回抽象工厂
    KnowledgeGraph ..> GraphExperienceBuilder : 创建具体工厂
    GraphExperienceBuilder ..|> ExperienceBuilder
    GraphExperienceBuilder --> KnowledgeGraph : targetGraph
    ExperienceBuilder ..> FactualExperience : 创建事实经验
    ExperienceBuilder ..> DerivedExperience : 创建派生经验
    note for FactualExperience "environment、background、process、results 为固定事实，只读"
    note for DerivedExperience "事后解释；tag 重组完成后才加载，先改内容再贴标签"
```

图中 `List<Tag>`、`List<Experience>`、`Map<Tag, List<Experience>>` 是参数化容器类型，不是新增业务类型。成员栏和容器框共同说明键、值及元素类型。

经验成员栏表示内容字段及其读取视图；id 和事实字段不通过内容接口修改，可编辑字段也通过规定接口写入，不表示调用方可以直接赋值绕过校验。`JsonObject` 表示 JSON 对象，即 `Map<String, JsonValue>`，不是新增业务类。

知识图独占持有 `tags`、`experiences`、`tagToExperiences` 这三个容器实例，故三条关系均为组合，实心菱形位于 `KnowledgeGraph` 一端。这里约束的是容器的所有权，不自动声明容器对所引用经验对象的删除语义。

全量经验清单和 Map 值所指的邻接清单只是同为 `List<Experience>` 类型，不是同一个容器对象。Map 的键和值类型由 `Map<Tag, List<Experience>>` 直接表达，不画 Map 从属于或拥有全量经验清单的连线。

清单对元素、Map 对其各值清单所引用的经验采用聚合：容器持有这些节点引用，同一经验可同时出现在全量清单及多个标签的邻接中，移除某处引用不删除经验。Map 到 `Experience` 的聚合线表达这种共享持有；它不表示 Map 拥有图的全量 `List<Experience>` 容器。图组合持有容器，容器聚合节点，是两个不同层次。

实线空心三角用于两个经验子类到抽象父类的泛化；两个子类分别实现 toText 和 updateEditable。经验与标签关联使用聚合，不使用组合。具体创建工厂通过虚线空心三角实现 ExperienceBuilder 接口，并通过普通关联持有目标 graph，不引入第二个知识图。

### 1.2 Tag

`Tag` 只有一个成员：`name: String`。

标签用于划分哪些条目有关、哪些无关。适用范畴由实际关联体现；名称不承担独立的定义、边界或判定规则。邻接表属于知识图，不属于 Tag。

### 1.3 标签关联与枚举

`TagAssociation` 保存三个成员，对应 desc.json 中每项标签关联：

```text
tag: Tag
relation: RelationType
reason: String
```

`RelationType` 包含六项：

| 枚举值 | 关系 |
| --- | --- |
| `Dependency` | 依赖 |
| `Association` | 关联 |
| `Aggregation` | 聚合 |
| `Composition` | 组合 |
| `Generalization` | 泛化 |
| `Realization` | 实现 |

它记录标签、关系类型及一句话理由，不保存经验 ID、环境、结果或额外的证据字段。文件中的 `tagAsso` 按标签名称、枚举值和理由记录，加载后形成对应关联对象。

`relation: RelationType` 按内嵌值建模：每个 `TagAssociation` 持有自己的关系值，该值随关联实例的生命周期存在，因此标为组合属性，实心菱形位于 `TagAssociation` 一端。组合的是这个属性值，不是枚举类型定义或共享的枚举常量对象；不同关联可以具有相同的枚举取值。

UML2 的 `Property.isComposite` 语义包括属性中包含的对象或值，并不因属性是枚举值而排除组合。参见 [UML2 Property 文档](https://download.eclipse.org/modeling/mdt/uml2/javadoc/5.0.0/org/eclipse/uml2/uml/Property.html)。

同一经验涉及哪些标签，从它持有的关联集合读取。枚举值是知识关系的标注，不等于改变本软件类图中的继承或聚合结构。

## 2. 事实经验与派生经验

### 2.1 共同成员与内容映射

`Experience` 增加 `id: String`，用于在图和存储中定位经验。事实经验的 id 来自 base.json，派生经验的 id 来自 JSONL 记录键。id 不属于可编辑内容补丁。

父类的共同可编辑字段对应 desc.json：

| 内存成员 | JSON 键 | 类型 |
| --- | --- | --- |
| `title` | `title` | `String` |
| `cue` | `cue` | `String` |
| `conclusion` | `conclusion` | `String` |
| `furtherThoughts` | `furtherThoughts` | `String` |
| `tagAssociations` | `tagAsso` | `List<TagAssociation>` |

这是文件内容加载后的字段视图，不另存一份与 desc/jsonl 相互独立的事实。标签关联仍通过 graph 的专用入口修改。

上述共有字段统一声明在抽象父类 `Experience`，事实经验和派生经验直接继承；各自的专有字段由子类补充，尚未确定的派生字段不预先编造。

两者都属于经验侧，区别在可编辑程度及固定内容：

| 类型 | 已明确的内容 | 可编辑范围 |
| --- | --- | --- |
| `FactualExperience` | 除共同字段外，具有 environment、background、process、results 四项固定事实；来源为 base.json | desc 内容可编辑；固定事实不属于常规编辑范围，经验不能整体删除 |
| `DerivedExperience` | 继承共同字段，在派生 JSON 记录中还可以有派生专有字段；综合事实经验、标签和世界知识提出模型 | JSON 记录值中的内容可修改，经验也可整体删除；记录键 id 不通过内容补丁改名 |

派生经验不是本轮标签组织的既定答案。事实贴标签、质疑、扩标记和 tag 重组的模型读取层只提供 FactualExperience，不把 DerivedExperience 的文本、标题、cue 或转述混入。事实 desc 中的结论仍是理解，不代替 base 的实验记录。

重组完成后的操作顺序明确为：DerivedExperience 先 updateEditable 或创建／删除内容，再应用标签关联；FactualExperience 先应用新标签关联，再 updateEditable。固定事实不变，后置修改不自动重开本轮范围发现。

`results` 的元素类型直接表示为 `Tuple<String, List<Reference>>`，不是一个整体正文字符串。`Reference` 指已经确定的两种引用结构：文件与行范围，或脚本入口，详见 [经验内容设计](EXPERIENCE-CONTENT.md)。不为这些 JSON 结构额外增加一组未设计的内容类。

### 2.2 经验接口

| 接口 | 契约 |
| --- | --- |
| `toText() -> String` | 将结构化内容转换为文本，包含经验标识、描述、实际内容及标签关联；事实输出保留结果句与引用的对应关系；派生输出包含已定义的派生字段 |
| `updateEditable(patch: JsonObject) -> void` | 按给定键替换对应可编辑配置项；未提供的键不变；格式不符合时报告错误 |

toText 是确定性的格式转换，不调用 LLM 重新分析，不自动执行引用脚本，也不把实验材料全部读入输出。具体文本排版可以单独实现，不改变结构化存储。

补丁采用逐配置项替换，不是字符串替换或历史补丁回放。例如：

```json
{"title":"更新后的标题","conclusion":"更新后的结论"}
```

只替换这两个字段。集合或对象字段若允许更新，同样替换整个对应值，不隐式追加或递归深合并。全部键和值应在应用前校验；有一项错误则不应用这份补丁。

格式错误包括：非 JSON 对象、未知键、值类型错误、修改 id 或事实经验的固定字段。普通内容补丁还排除 tagAsso，避免只改关联内容而不改图；关联由 3.2 的专用操作处理。格式错误应能定位到具体配置项，不增加 LLM 核实阶段。

编辑和删除限制由操作入口检查，不靠 UML 聚合关系推导。聚合表示持有关系，不代替两类经验的业务规则。

## 3. 邻接表与对外能力

### 3.1 知识图公开接口

| 接口 | 行为 |
| --- | --- |
| `getAllTags() -> List<Tag>` | 返回全量标签清单 |
| `findExperiences(tag: Tag) -> List<Experience>` | 通用图查询返回标签邻接；向阶段 1—5 管理员暴露的读取结果由程序只保留事实类型 |
| `updateExperience(expId: String, patch: JsonObject) -> void` | 找到目标经验，校验并调用 updateEditable；不允许修改 tagAsso |
| `updateTagAssociations(expId, detach, connect, revise) -> List<Tag>` | 在相应修改阶段同步经验内容与拓扑，返回旧标签作为变更信息；不自动启动本轮问题递归 |
| `createExperienceBuilder() -> ExperienceBuilder` | 返回绑定当前 graph 的经验创建抽象工厂，固定提供事实和派生两个创建方法 |

目标经验不存在或输入格式错误时报告错误，不以空列表伪装修改成功。读取经验后，关联及理由可从经验的 tagAssociations 取得。

### 3.2 标签关联修改

三组输入分别为：

| 参数 | 类型 | 含义 |
| --- | --- | --- |
| `detach` | `List<Tag>` | 与目标经验脱钩的已有标签 |
| `connect` | `List<TagAssociation>` | 与目标经验新建的连接；标签可以已经存在于图，也可以是新标签 |
| `revise` | `List<TagAssociation>` | 修改已有连接的 relation 和 reason，不以此参数给标签改名 |

connect、revise 使用现有的标签关联结构，不增加一套连接记录类型。按 Tag.name 识别图中的已有标签；只有 connect 允许创建尚不存在的 Tag。

先校验三组输入、关系枚举及理由格式。detach、revise 的连接应已存在，connect 的连接应尚不存在；同一标签不能在多组中出现，避免依赖隐式执行顺序。校验失败不应用本次变更。

应用时分别处理：

1. **脱钩**：移除经验中的对应关联，并将经验从该标签的邻接清单移出。不因此删除标签节点。
2. **连接**：复用已有 Tag 或建立新 Tag，再向经验关联及该标签的邻接清单加入相应内容。
3. **修改关系或理由**：更新经验中的关联对象。如果标签连接集合没变，邻接 Map 不需要改写。

经验内容与 graph 必须形成一致结果，不能只保存一侧。文件提交与失败恢复的底层实现仍待细化。

返回值中的“旧标签”按操作前已在图中存在判断，不只限于目标经验原来连接的标签。它是这三组输入直接涉及的旧标签去重列表，不自动扩展成整个图的递归邻居，也不包含本次新建的标签。

```text
oldTags = 操作前 graph.tags 的快照
touched = detach ∪ connect 中的标签 ∪ revise 中的标签
返回 touched ∩ oldTags，按标签去重
```

例：图原有 A、B、C，目标经验原来连接 A、B。本次脱钩 A，连接 C 和新标签 N，修改 B 的关系与理由，则返回 A、B、C；N 不返回。修改 B 时只改关联描述，不重建 B 的邻接；C、N 新增邻接，A 移除邻接。

对应的参数内容可以表示为：

```json
{
  "expId": "exp-example",
  "detach": ["A"],
  "connect": [
    {"tag": "C", "relation": "Association", "reason": "该经验涉及 C 所指的情形。"},
    {"tag": "N", "relation": "Association", "reason": "该经验提供了 N 对应的新划分入口。"}
  ],
  "revise": [
    {"tag": "B", "relation": "Dependency", "reason": "该经验的适用条件依赖 B 所指的前提。"}
  ]
}
```

这是方法参数的 JSON 表示，标签名称在调用边界解析为 Tag，不是新增的持久化文件格式。

若 revise 给出的内容与原值相同，不制造额外拓扑变化，但该旧标签仍是请求直接涉及的标签。返回值不是范围已经闭合或全库重组完成的标志。新七步流程在改组前已经通过事实质疑完成标记与队列，不能再用这里返回的旧标签自动重新入队。

### 3.3 ExperienceBuilder 抽象工厂

ExperienceBuilder 保留创建入口的命名，职责为抽象工厂，固定创建事实经验和派生经验。调用方通过两个方法直接选择产品，不使用类型枚举和通用分派参数：

| 操作 | 行为 |
| --- | --- |
| `createFactual(id: String, facts: JsonObject, desc: JsonObject) -> FactualExperience` | 用 id、四部分固定事实和初始可编辑描述创建事实经验 |
| `createDerived(id: String, content: JsonObject) -> DerivedExperience` | 用 id 与初始可编辑内容创建派生经验 |

`GraphExperienceBuilder` 是当前具体工厂，实现这两个创建方法，持有目标 graph。KnowledgeGraph 负责创建它，对外返回 ExperienceBuilder 接口；接口自身不持有 graph 成员。

创建方法检查 id 不重复、内容符合对应类型、初始关联格式正确，再构造并入图；失败时不发布半成品。成功后经验清单、标签清单及邻接与新经验一致，初始连接中的新旧标签处理复用 3.2 的规则。这里只设置两种既有产品，不引入动态产品注册机制。

工厂本身不决定业务阶段。在七步更新中，新派生经验只在第 6 步创建：先形成内容，随后贴标签，不能借创建时的初始关联反过来参与第 1—5 步。新事实的经验化与载入是输入准备，重组后的维护仍按第 7 步先标签、后可编辑内容执行。

构造、入图是创建方法的逻辑契约；目录／JSONL 的物理写入、提交失败恢复及并发控制按存储实现细化，不在类图中引入新的事务或版本类。

### 3.4 容器与关联示例

```text
tags: List<Tag>
experiences: List<Experience>
tagToExperiences: Map<Tag, List<Experience>>

experience.tagAssociations: List<TagAssociation>
```

例如：

```text
tags = [T1, T2]
experiences = [E1, E2]
tagToExperiences = {
    T1: [E1, E2],
    T2: [E1]
}
E1.tagAssociations = [
    TagAssociation(T1, Dependency, "本次实验运行依赖 T1 指定的平台。"),
    TagAssociation(T2, Association, "本次实验涉及 T2 对应的比较对象。")
]
E2.tagAssociations = [TagAssociation(T1, Association, "本次记录包含 T1 对应情形下的结果。")]
```

容器与既有读取能力的对应：

| 能力 | 数据来源 |
| --- | --- |
| 获取所有标签 | `tags` 清单 |
| 获取所有经验 | `experiences` 清单 |
| 获取某标签关联的所有经验 | `tagToExperiences[tag]` |
| 获取该标签对于某经验的关系 | 在该经验的 `tagAssociations` 中取得对应关联，包含 `relation` 和一句话 `reason` |
| 从经验取得相关标签 | 读取该经验的 `tagAssociations` |

这些能力不要求把邻接 Map 的值改成经验 ID、关联对象或结果包装类。需要同时返回经验和关系时，读取 Map 中的经验，再读取它持有的标签关联。

关联修改必须由 graph 统一维护：经验中的标签关联与 `tagToExperiences` 保持一致，Map 引用的标签及经验属于两个全量清单。删除派生经验时也要清理邻接引用；事实经验的整体删除应被拒绝。

## 4. 更新、检索与图的关系

更新和检索共用第 1 节这一张图，不再重复画另一份图容器。

- 更新先在不改组织的条件下质疑事实，只扩大问题 tag 和事实队列；已知事实检查完成后才重组，再后置维护派生及事实。
- 检索从标签清单取得入口，通过 Map 找经验，再沿经验持有的标签关联继续探索。返回经验条目及分析摘要。
- 关于定义、用法和边界的管理员综述属于派生经验；客观实验描述保留在事实经验中。

既有经验化、编目、复核职责和队列传播继续按 [动态流程](DYNAMIC-WORKFLOWS.md) 讨论。经验采用目录中的 base.json／desc.json 及派生 JSONL 存储，按上述内容补丁和标签变更接口修改；底层提交和并发机制另行设计。

步骤 1—5 的 CLI／harness 接入负责事实读取范围；不为此给 Tag 添加开关，不恢复 ExperienceKind 枚举，也不把通用 graph 拆成事实图和派生图。问题标记、待查事实和已查记录是编排状态，具体表示待定。

## 5. Harness 抽象工厂

保留已经明确的接入设计：OpenCode、Claude Code、pi 各自创建配套的上下文适配器、执行接口和结果适配器。它们不创建另一张知识图。

```mermaid
classDiagram
    direction TB
    class HarnessFactory {
        <<interface>>
        +createContextAdapter(config) HarnessContextAdapter
        +createRuntime(config) HarnessRuntime
        +createResultAdapter(config) HarnessResultAdapter
    }
    class OpenCodeHarnessFactory
    class ClaudeCodeHarnessFactory
    class PiHarnessFactory
    class HarnessContextAdapter {
        <<interface>>
        +normalizeIteration(nativeInput)
        +prepare(contextPlan)
    }
    class HarnessRuntime {
        <<interface>>
        +capabilities()
        +execute(nativeRequest)
    }
    class HarnessResultAdapter {
        <<interface>>
        +normalize(submittedResult, executionState)
    }
    OpenCodeHarnessFactory ..|> HarnessFactory
    ClaudeCodeHarnessFactory ..|> HarnessFactory
    PiHarnessFactory ..|> HarnessFactory
    HarnessFactory ..> HarnessContextAdapter : 创建
    HarnessFactory ..> HarnessRuntime : 创建
    HarnessFactory ..> HarnessResultAdapter : 创建
```

具体产品分别实现相应接口：

| 工厂 | 上下文产品 | 执行产品 | 结果产品 |
| --- | --- | --- | --- |
| `OpenCodeHarnessFactory` | `OpenCodeContextAdapter` | `OpenCodeRuntime` | `OpenCodeResultAdapter` |
| `ClaudeCodeHarnessFactory` | `ClaudeCodeContextAdapter` | `ClaudeCodeRuntime` | `ClaudeCodeResultAdapter` |
| `PiHarnessFactory` | `PiContextAdapter` | `PiRuntime` | `PiResultAdapter` |

这些是拟议实现名，原生协议和目标版本仍需核验。启动装配按配置选择工厂，将同一产品族交给 `AgentExecutor`；输入材料的来源与内部执行 harness 的选择分开。

## 6. 上下文与统一执行器

```mermaid
classDiagram
    direction LR
    class AgentExecutor {
        +run(invocation) AgentExecutionResult
    }
    class ContextAssembler {
        +assemble(invocation, profile, capabilities) ContextPlan
    }
    class HarnessContextAdapter {
        <<interface>>
        +prepare(contextPlan)
    }
    class HarnessRuntime {
        <<interface>>
        +capabilities()
        +execute(nativeRequest)
    }
    class HarnessResultAdapter {
        <<interface>>
        +normalize(submittedResult, executionState)
    }
    AgentExecutor --> ContextAssembler : assembler
    AgentExecutor --> HarnessContextAdapter : contextAdapter
    AgentExecutor --> HarnessRuntime : runtime
    AgentExecutor --> HarnessResultAdapter : resultAdapter
```

`ContextAssembler` 组织系统提示词、职责方法、项目背景及文件，形成 always-on 上下文与首条用户启动消息。harness 产品负责原生转换、执行和结果归一化。详细装配约定见 [上下文装配设计](CONTEXT-ASSEMBLY.md)。

装配器和运行期读取均按七步阶段选择材料；结果适配器取得提交 CLI 已接收的本次成果及会话状态，不从模型最后一条回复猜测格式。事实范围阶段不得复用已读过派生内容的会话。
