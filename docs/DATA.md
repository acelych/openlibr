# OpenLibr：数据结构与经验文件

工作流程以 [DESIGN.md](DESIGN.md) 为唯一基线；harness、上下文和提交协议见 [AGENT.md](AGENT.md)。本文合并原类模型的核心部分、经验内容与存储约定，保留已确定接口和示例，不新增内容类型体系。

## 1. 一个图，两类节点

概念上经验连接多个标签，是多元关系／超边；程序采用二分关联。只有 Tag 和 Experience 两类节点，同类节点不直接连边。

KnowledgeGraph 持有：

1. `tags: List<Tag>`：全量标签清单。
2. `experiences: List<Experience>`：全量经验清单。
3. `tagToExperiences: Map<Tag, List<Experience>>`：标签到经验的邻接。

经验持有标签关联集合，从它取得标签，不另建经验到标签的 Map。TagAssociation 是关系记录，不是第三类知识节点。经验中平台、对象、方法、条件和结果的共同语境保留在内容中，不把一条多元经验拆成若干无语境二元关系。

### 1.1 核心类图

```mermaid
classDiagram
    direction TB
    class KnowledgeGraph {
        -tags : List~Tag~
        -experiences : List~Experience~
        -tagToExperiences : Map&lt;Tag, List&lt;Experience&gt;&gt;
        +getAllTags() List~Tag~
        +getExperiences() List~Experience~
        +findExperiences(tag: Tag) List~Experience~
        +getExperience(expId: String) Experience
        +registerExperience(experience: Experience, associations: List~TagAssociation~) Experience
        +removeExperience(expId: String) Experience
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
        +desc : String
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
    note for FactualExperience "四部分事实只读；重组后先贴标签，再改可编辑内容"
    note for DerivedExperience "继承共有字段；desc 自由展开理解；重组后才加载，先内容后标签"
```

### 1.2 容器、类型与所有权

- List、Map 框是参数化容器类型，不是新的领域类型；键、值和元素直接标在类型中。
- 图组合持有三个容器实例。容器生命周期不自动决定其中经验对象的删除规则。
- 清单和 Map 聚合其引用的节点；同一经验可以被全量清单和多个标签索引共同引用，移除一处引用不删除经验。
- Map 的值清单与图的全量经验清单只是同为 `List<Experience>`，不是同一实例；不画 Map 拥有全量清单的线。
- Experience 聚合 TagAssociation；后者通过关联引用 Tag。relation 按内嵌枚举值建模为组合，组合的是该实例的属性值，不是枚举类型定义。
- 实线空心三角表示经验子类泛化；虚线空心三角表示具体工厂实现接口。普通实线箭头表示可导航引用，虚线箭头表示使用依赖。

UML2 对组合属性包含对象或值的说明见 [Property 文档](https://download.eclipse.org/modeling/mdt/uml2/javadoc/5.0.0/org/eclipse/uml2/uml/Property.html)。知识关系枚举与软件类图的关系是两个层面，不能因枚举取 Composition 就改变软件对象所有权。

### 1.3 Tag、经验身份与共有字段

Tag 只有 `name: String`。范围由事实关联形成，不增加 definition、boundary、aliases、revision 等成员。它可指平台、运算、方法、环境、问题或条件，不预设同一概念层级。

Experience 声明 id、title、cue、conclusion 和标签关联，两个子类继承共有成员，不再单列 furtherThoughts。事实经验增加 environment、background、process、results 固定字段；派生经验增加 desc 文本字段。desc 可像百科条目那样自由分节、展开管理员自己的理解，不要求固定栏目，也不压缩到共有的 conclusion 中。两类经验的 id 均来自 JSONL 记录键，不通过可编辑内容补丁改名。

字段在图中表示内容及其读取视图，不表示调用方可直接赋值绕过接口。事实固定字段只读；可编辑字段通过规定操作修改。`JsonObject` 表示 `Map<String, JsonValue>`，不是新增业务类；JsonValue、JsonObject 的类型别名随 Experience 接口定义在 core/experience.py 中，不再单建根目录类型工具模块。Reference 指第 5 节的内嵌依据形式，不预先新增一组内容 OOP 类。

### 1.4 阶段与通用图

通用图可以持有两类经验；事实暂定标签、问题范围发现与标签重组活动暴露给管理员的读取结果仍只包含事实。读取范围由 DESIGN 活动图中的当前活动及进入条件决定，过滤由程序和接入工具落实，不给 Tag 增加可见性开关，不拆成两张知识图。

标记、待查事实与已查记录是流程状态，不是知识实体成员。图的修改接口本身不发起质疑递归；时机和两类经验的更新顺序由 DESIGN 规定。

### 1.5 容器与关联的构造示例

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

全量清单和邻接清单引用相同的 E1、E2，不复制经验对象；经验持有相应标签关联。例子说明数据组织，不代表真实实验或六种关系词汇的最终使用规范。

## 2. 标签关联

关联项只保存：

| 成员 | 类型／文件表达 | 用途 |
| --- | --- | --- |
| tag | Tag；文件中用名称文本 | 与哪个标签关联 |
| relation | RelationType；文件中用枚举文本 | 六种关系之一 |
| reason | String | 一句话理由 |

| 枚举值 | 含义 |
| --- | --- |
| Dependency | 依赖 |
| Association | 关联 |
| Aggregation | 聚合 |
| Composition | 组合 |
| Generalization | 泛化 |
| Realization | 实现 |

关系类型不等于关联强度。例如实现运算、依赖平台和属于某种概念是不同关系，不能一律解释为强关联。六种词汇如何对应各类知识联系仍需细化。

tagAsso 中不重复保存经验 id、事实、完整分析或一套独立证据字段。具体解释保留在经验内容；主观原因属于派生建模，不作为事实记录。

## 3. 经验内容与文件

### 3.1 固定部分与可编辑部分

| 类型 | 固定内容 | 可编辑内容 |
| --- | --- | --- |
| 事实经验 | id、环境、背景、过程、有引用的结果及内嵌依据 | title、cue、tagAsso、conclusion；不能整体删除 |
| 派生经验 | id 是记录定位键，不走内容补丁改名 | 共有可编辑字段、desc 与关联都可修改，经验可整体删除 |

派生是事后解释，不是先验答案。事实暂定标签、问题范围发现与标签重组活动禁止读取派生正文、标题、cue、摘要和转述。事实的共有 conclusion 也是理解，不等于固定的客观实验观察。

`body` 是正文统称，不是一个必须存储的字段。结构化内容可以渲染为字符串供阅读，但不能因此抹掉分区和引用。

文本语言：JSON 键和字段结构固定；title、cue、environment、background、process、results、conclusion、desc 等正文默认使用英文。依据中的素材原文、代码、专有名词保留原语言。

### 3.2 fact.jsonl：事实记录

每行一个 `{id: {...}}` 记录，记录值同时保存共有字段和 facts 固定部分。环境是列表；背景和过程是文本。结果保留逐句绑定依据的组织，依据内容内嵌 JSON，不依赖经验文件树。下面展开一条记录以便阅读；实际 JSONL 每条记录占一行。

```json
{
  "factual-example": {
  "title": "A recorded check",
  "cue": "Conditions and observations from one check.",
  "tagAsso": [],
  "conclusion": "The observation is limited to the recorded conditions.",
  "facts": {
    "environment": ["与本经验有关的环境项"],
    "background": "当时具体在做什么事情。",
    "process": "实际发生了什么。",
    "results": [
      [
        "一项具体结果陈述。",
        [
          {"source": "run.log", "lines": [12, 18], "content": "Original observed output."}
        ]
      ]
    ]
  }
  }
}
```

本文件的条目、路径、脚本及操作例子均为结构示意，不表示已完成真实实验或已存在对应材料。

客观性体现为忠实记录实际条件、过程、结果与缺口，不补造未记录配置、未执行步骤或未观测结果。“启用后耗时下降”与“因为缓存命中而下降”不是同一性质；后者的原因解释放在派生经验。信息不足可以保留，不能为追求完整伪造可复现性。

### 3.3 共有可编辑字段

```json
{
  "title": "示例实验的检查结果",
  "cue": "记录一次具体检查及其适用条件，可用于了解该次检查得到的结果。",
  "tagAsso": [
    {
      "tag": "结果一致性",
      "relation": "Association",
      "reason": "本经验记录了与结果一致性有关的一次检查。"
    }
  ],
  "conclusion": "结论应对应本次记录，不把一次检查扩大成所有情形下的判断。"
}
```

这些字段由抽象 Experience 声明，两类经验共同继承；随各自 JSONL 记录保存当前值，不是补丁历史或待回放日志。conclusion 保存当前结论，不另设扩展思考字段。派生的完整解释由子类 desc 承载。

title 标识条目和现象，cue 是选择材料的线索，可交代问题、条件、值得读的结果或认识。二者可编辑，不设独立 LLM 事实核实阶段，也不把写作忠实性要求扩张成无限自审。

原网络设计中的构造 cue 示例：

> 某类重复调用中，数据整理成本超过计算；复用整理结果后改善。是否适用取决于输入是否变化。

它让读者看出问题、结果和关键条件，比只列主题词更能决定是否深入。完整过程与数据放在经验内容，不把 cue 当无损正文或最终结论。

### 3.4 deriv.jsonl：派生记录

派生经验统一存为 deriv.jsonl，每行一个 `{id: {...}}` 记录。共有字段由抽象父类继承，增加 desc 文本，允许 Markdown 分节：

```jsonl
{"derived-example-a":{"title":"An explanatory model","cue":"A possible relationship among recorded observations.","tagAsso":[],"conclusion":"The model remains conditional.","desc":"## Phenomena\nDescribe the observations.\n\n## Interpretation\nDevelop relationships, possible mechanisms, and limitations."}}
```

desc 是已确定的派生正文字段，供管理员自由展开自己的理解，不强制示例中的栏目；conclusion 仍是共有结论。记录可整体编辑或删除，不预设为只追加事件日志。

派生综合事实经验、标签及模型的世界知识，描述事物关系并提出大概模型。可以围绕现象、对象与条件、机制和关系、模型及解释不了的事实展开，不是逐篇摘要拼接。百科式的整体说明和主题分节可以借鉴，但不强制固定栏目或导语字段，也不套用禁止管理员原创综合的限制。

更新时先处理派生内容，再贴标签；事实则先新标签后可编辑描述。两类经验的后置维护不自动重开本轮范围发现，模型变化不改写原观察。

## 4. 操作接口

### 4.1 经验接口

| 接口 | 契约 |
| --- | --- |
| `toText() -> String` | 确定性地输出经验标识、描述、实际内容和关联；保留结果句与引用对应关系 |
| `updateEditable(patch: JsonObject) -> void` | 逐键替换对应可编辑项，未提供项不变；格式不符报具体错误 |

toText 不调用 LLM 重新解释，不自动执行引用脚本，也不把全部数据和日志加载进输出。具体文本排版不改变结构化存储。

```json
{"title":"更新后的标题","conclusion":"更新后的结论"}
```

该补丁只替换两个字段。有一项不合法则整份不应用。错误包括非对象、未知键、类型错误、修改 id 或固定事实。tagAsso 不走普通补丁，由 graph 专用入口修改。事实内容补丁允许 title、cue、conclusion；派生还允许 desc，各字段均为文本，逐键整体替换，不隐式追加或深合并。

### 4.2 知识图接口

| 接口 | 行为 |
| --- | --- |
| `getAllTags() -> List<Tag>` | 全量标签清单，包括无经验邻接的标签 |
| `getExperiences() -> List<Experience>` | 全量经验清单的浅拷贝；经验对象本身仍共享 |
| `findExperiences(tag: Tag) -> List<Experience>` | 返回标签邻接；事实暂定标签、问题范围发现与标签重组活动中，管理员的工具读取层只返回事实 |
| `getExperience(expId: String) -> Experience` | 按 id 定位经验；不存在时报错，不返回空经验 |
| `registerExperience(experience, associations=None) -> Experience` | 校验后注册已构建经验，可给出初始关联；失败不改变容器 |
| `removeExperience(expId: String) -> Experience` | 删除派生经验及其邻接引用；事实经验拒绝整体删除 |
| `updateExperience(expId: String, patch: JsonObject) -> void` | 定位经验并修改可编辑内容，拒绝 tagAsso |
| `updateTagAssociations(expId, detach, connect, revise) -> List<Tag>` | 修改关联并同步拓扑，返回本次直接涉及的旧标签 |
| `createExperienceBuilder() -> ExperienceBuilder` | 返回绑定当前 graph 的经验创建抽象工厂 |

不存在的目标、格式错误或违反约束应报告错误，不能用空结果伪装修改成功。Map 的值仍是经验，不变成经验 id 或包装对象；关系和理由从经验的关联集合取得。

### 4.3 标签关联的三组输入

| 参数 | 类型 | 含义 |
| --- | --- | --- |
| detach | List<Tag> | 解除目标经验已有连接 |
| connect | List<TagAssociation> | 新建连接，标签可以已在图中或尚未创建 |
| revise | List<TagAssociation> | 修改已有连接的 relation 与 reason，不借此改标签名称 |

按 Tag.name 识别既有标签，只有 connect 可以创建新 Tag。detach、revise 要求连接存在，connect 要求尚未连接；同一标签不能在多组中出现。先校验再应用，不能留下单边修改。

- 脱钩同时移除经验关联与该标签邻接引用，不自动删除标签。
- 连接复用旧 Tag 或创建新 Tag，同步经验关联和邻接。
- 只改枚举或理由时，连接集合不变就不重建拓扑。

“旧标签”按操作前已在 graph.tags 中存在判断，返回三组输入直接涉及的旧标签，去重，不扩展成所有邻居、不包含本次新 Tag。revise 值未变也可返回请求涉及的旧标签，但不制造变化。

例：图原有 A、B、C，目标经验原连 A、B；脱钩 A，连接 C 和新 N，修改 B：

```json
{
  "expId": "exp-example",
  "detach": ["A"],
  "connect": [
    {"tag":"C","relation":"Association","reason":"该经验涉及 C 所指的情形。"},
    {"tag":"N","relation":"Association","reason":"该经验提供了 N 对应的新划分入口。"}
  ],
  "revise": [
    {"tag":"B","relation":"Dependency","reason":"该经验的适用条件依赖 B 所指的前提。"}
  ]
}
```

返回 A、B、C，不返回 N；最终连接为 B、C、N。这是方法参数示意，不是另一份持久化文件协议。返回列表是变更信息，不自动启动本轮第二次问题递归。

### 4.4 经验创建抽象工厂

ExperienceBuilder 固定创建两种经验，无 ExperienceKind 枚举、通用类型分派或动态注册机制：

| 方法 | 行为 |
| --- | --- |
| `createFactual(id: String, facts: JsonObject, desc: JsonObject) -> FactualExperience` | 接收 id、四部分固定事实及初始可编辑描述 |
| `createDerived(id: String, content: JsonObject) -> DerivedExperience` | 接收 id 和初始可编辑内容 |

GraphExperienceBuilder 实现接口，持有目标 graph。创建前检查 id 不重复、类型内容及初始关联格式；成功后注册，经验清单、标签及邻接一致，失败不发布半成品。

工厂不决定业务控制流。新事实整理是输入准备；新派生只在标签重组完成后的派生维护中形成，先内容后标签，不借初始关联参与此前的事实分类与标签组织。事实后置维护仍先标签后描述。createFactual 的 desc 参数只是共有可编辑字段的输入对象，不是持久化文件或事实子类字段；派生的 desc 则是正文文本字段。物理写入、失败恢复与并发控制尚未设计。

派生内容维护可先以空 tagAsso 创建新内容，内容形成后再用 graph 的关联接口贴标签。低层工厂接受初始字段，不改变活动图规定的内容与标签先后顺序。

### 4.5 提交数据约束与规范位置

提交答案使用 JSON 对象；CLI 输出不是 JSON，见 DESIGN 3.7。按当前实现，可执行的数据约束如下：

- 事实记录：`facts` 必须同时包含 environment、background、process、results；environment 为 string[]，background／process 为 string，results 为 `[string, Reference[]]` 数组。
- 依据：source 为非空 string，content 为 string，lines 可选且为 `[start, end]` 正整数。
- 关联：tag 为非空 string，relation 为六种枚举文本之一，reason 为 string；同一标签不能在同一 change 的 detach／connect／revise 中重复。
- 补丁：事实只接受 title、cue、conclusion，派生再接受 desc；值为 string，未知键拒绝。
- 检索：abstract 为 string，reference 每项必须含 id、title、cue，且与当前经验一致。
- id 不得与现有经验重复；新建事实的 tagAsso 只能为空，派生内容维护阶段也不能提交非空 tagAsso。

各 action 的完整字段表见 DESIGN 3.7，检索输出与提交结构见 DESIGN 5.4；运行时以 `task --get` 的当前任务说明为准。规范目前分散在 DESIGN 字段表、本文约束、`workflows/controller.py` 的 task 示例与各 handler 校验，以及 `core/builder.py`、`core/factual.py`、`core/experience.py` 的校验中；没有独立 JSON Schema 文件，也没有统一的机器可读 schema。不要把输出示例或分散校验误解成新的协议。

## 5. 结果引用

结果的每一句话绑定自己的一个或多个内嵌依据，JSON 用长度为二的数组表示 `(结果句, 依据列表)`。实际依据内容存入 fact.jsonl，属于固定事实，不只保存外部路径。

| 引用 | 形式 |
| --- | --- |
| 来源与内容 | `{"source":"run.log","content":"原始观测输出"}` |
| 来源、行范围与内容 | `{"source":"run.log","lines":[12,18],"content":"对应行的原始内容"}` |

source 保存原始来源定位，不要求存储目录中存在同名文件；content 保存实际依据文本，保留原语言。可选 lines 从 1 开始，包含首尾。脚本如需保留，也保存实际文本与来源，不把脚本路径当成已经取得的观测结果，不在初始化或读取时自动执行。

不同结果句分别记录，避免多个可分陈述失去各自证据。二进制素材的接入、脚本运行与输出判断协议仍待细化，不通过恢复文件树隐式扩展本版存储。格式检查不等于证明事实为真。

## 6. 存储布局与初始化

```text
<library>/
├── fact.jsonl
└── deriv.jsonl
```

知识存储只区分两个 JSONL 文件，不再为每条事实建立目录、base.json、desc.json 或依据文件树。事实的固定内容、依据及共有可编辑字段在同一记录中；派生的共有字段与 desc 在同一记录中。输入目录只是本轮素材来源，不成为持久化经验目录。

初始化逐行读取两个文件，用记录键作为 id，构建经验，再根据 tagAsso 建立关联与邻接；两个文件之间也不得有重复 id。不自动执行内嵌脚本。不存在的库可初始化为空集合。

程序可以持有完整数据，模型按当前活动的可见范围读取；事实暂定标签、问题范围发现与标签重组活动看不到派生内容、标题、cue 和摘要，重组完成后进入派生维护才首次加载。程序可保存后续处理的定位，不提前泄露内容。图保存的是关联与结构化经验，不是全文字符串。

## 7. 一致性与待定实现

成员修改经规定接口实施，图与经验关联必须一致。引用目标应存在，删除派生需清理引用；事实不可整体删除。标签拆并不能抹去固定事实、历史来源和有效发现路径。旧标签清理与标签重组、后置维护中的中间状态发布仍需设计，不承诺已有跨文件事务。

读取和写入可以检查 JSON、字段类型、引用结构、枚举和结果元组等确定性约束，不增加 LLM 自检。普通补丁不能直接改 tagAsso，也不能用理由润色制造拓扑变化。

尚未确定：检索索引结构、二进制输入和脚本运行协议、id 分配、持久提交恢复（提交字段校验已在控制面与 core 实现）、并发和旧标签清理、关系词汇在具体知识中的使用、关联强度／取用价值／适用性的表示。派生 desc 和两个 JSONL 文件的划分已确定，不再列为待定项。当前图不新增这些机制的类型。
