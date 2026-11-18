# OpenLibr：数据结构与经验文件

业务活动与状态转换以 [DESIGN.md](DESIGN.md) 为基线；通用执行包、Harness 与上下文建模见 [AGENT.md](AGENT.md)，OpenLibr 控制面、Agent 接入和工具提交协议见 [WORKFLOW.md](WORKFLOW.md)。本文说明知识图的核心类型、经验内容、存储约定与公开接口。

## 1. 一个图，两类节点

概念上经验连接多个标签，是多元关系／超边；程序采用二分关联。只有 Tag 和 Experience 两类节点，同类节点不直接连边。

KnowledgeGraph 持有：

1. `tags: List<Tag>`：全量标签清单。
2. `experiences: List<Experience>`：全量经验清单。
3. `tagToExperiences: Map<String, List<Experience>>`：按标签 id 索引的邻接。
4. `resources: Map<String, Tag|Experience>`：按全局资源 id 索引的标签和经验。
5. `tagsByName: Map<String, Tag>`：按唯一名称索引的标签查找表。
6. `reservedIds: Set<String>`：已删除或历史上出现过的资源 id，不再用于新资源。

经验持有标签关联集合，从它取得标签，不另建经验到标签的 Map。TagAssociation 是关系记录，不是第三类知识节点。经验中平台、对象、方法、条件和结果的共同语境保留在内容中，不把一条多元经验拆成若干无语境二元关系。

### 1.1 核心类图

```mermaid
classDiagram
    direction TB
    class KnowledgeGraph {
        -tags : List~Tag~
        -experiences : List~Experience~
        -tagToExperiences : Map&lt;String, List&lt;Experience&gt;&gt;
        -resources : Map&lt;String, Tag|Experience&gt;
        -tagsByName : Map&lt;String, Tag&gt;
        -reservedIds : Set~String~
        +getAllTags() List~Tag~
        +getTag(tagId: String) Tag
        +getResource(resourceId: String) Tag|Experience
        +findTag(name: String) Optional~Tag~
        +registerTag(tag: Tag) Tag
        +createTag(name: String, id: Optional~String~ = null) Tag
        +renameTag(tagId: String, name: String) Tag
        +nextResourceId(prefix: String, source: String, reserved: Iterable~String~ = ()) String
        +isResourceIdTaken(resourceId: String) bool
        +reserveResourceId(resourceId: String) void
        +reserveResourceIds(resourceIds: Iterable~String~) void
        +reservedResourceIds() Set~String~
        +resolveTagName(name: String, pending: Map, reserved: Iterable~String~ = ()) Tag
        +getExperiences() List~Experience~
        +findExperiences(tag: Tag) List~Experience~
        +getExperience(expId: String) Experience
        +registerExperience(experience: Experience, associations: List~TagAssociation~ = null) Experience
        +removeExperience(expId: String) Experience
        +updateExperience(expId: String, patch: JsonObject) void
        +updateTagAssociations(expId: String, detach: List~Tag~|List~String~, connect: List~TagAssociation~, revise: List~TagAssociation~) List~Tag~
        +createExperienceBuilder() ExperienceBuilder
    }
    class TagList["List&lt;Tag&gt;"]
    class ExperienceList["List&lt;Experience&gt;"]
    class TagToExperiencesMap["Map&lt;String, List&lt;Experience&gt;&gt;"]
    class ResourceMap["Map&lt;String, Tag|Experience&gt;"]
    class TagsByNameMap["Map&lt;String, Tag&gt;"]
    class ReservedIdSet["Set&lt;String&gt;"]
    class Tag {
        +id : String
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
        Primary
        Related
    }
    class ExperienceBuilder {
        <<interface>>
        +createFactual(id: Optional~String~, facts: JsonObject, desc: JsonObject) FactualExperience
        +createDerived(id: Optional~String~, content: JsonObject) DerivedExperience
    }
    class KnowledgeLibrary {
        +contents() Map~String, String~
        +parseContents(contents: Map~String, String~) KnowledgeGraph
        +resourceIds(contents: Map~String, String~) Set~String~
        +readVersion(commit) KnowledgeGraph
        +history(target, limit, startCommit, visible = null) List~dict~
        +resolveCommit(hash) String
    }
    class GraphExperienceBuilder {
        -targetGraph : KnowledgeGraph
        +createFactual(id: Optional~String~, facts: JsonObject, desc: JsonObject) FactualExperience
        +createDerived(id: Optional~String~, content: JsonObject) DerivedExperience
    }
    KnowledgeGraph "1" *-- "1" TagList : tags
    KnowledgeGraph "1" *-- "1" ExperienceList : experiences
    KnowledgeGraph "1" *-- "1" TagToExperiencesMap : tagToExperiences
    KnowledgeGraph "1" *-- "1" ResourceMap : resources
    KnowledgeGraph "1" *-- "1" TagsByNameMap : tagsByName
    KnowledgeGraph "1" *-- "1" ReservedIdSet : reservedIds
    TagList "0..*" o-- "0..*" Tag : elements
    ExperienceList "0..*" o-- "0..*" Experience : elements
    TagToExperiencesMap "0..*" o-- "0..*" Experience : values 中引用的经验
    ResourceMap "0..*" o-- "0..*" Tag : 按 id 索引
    ResourceMap "0..*" o-- "0..*" Experience : 按 id 索引
    TagsByNameMap "0..*" o-- "0..*" Tag : 按唯一名称索引
    Experience "0..*" o-- "0..*" TagAssociation : tagAssociations
    TagAssociation "0..*" --> "1" Tag : tag
    TagAssociation "1" *-- "1" RelationType : relation
    FactualExperience --|> Experience
    DerivedExperience --|> Experience
    KnowledgeGraph ..> ExperienceBuilder : 返回抽象工厂
    KnowledgeLibrary ..> KnowledgeGraph : 当前加载；历史只读图复用同一构建工厂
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
- 图组合持有六个容器／索引实例：标签清单、经验清单、按 id 的邻接、统一资源索引、名称索引和预留 id 集合。容器生命周期不自动决定其中节点对象的删除规则。
- 清单和 Map 聚合其引用的节点；同一经验可以被全量清单和多个标签索引共同引用，移除一处引用不删除经验。
- `resources` 同时索引标签和经验，`tagsByName` 只按唯一名称索引标签；二者都不复制节点，也不改变全量清单的所有权。
- `tagToExperiences` 的值清单与图的全量经验清单只是同为 `List<Experience>`，不是同一实例；不画邻接 Map 拥有全量清单的线。
- Experience 聚合 TagAssociation；后者通过关联引用 Tag。relation 按内嵌枚举值建模为组合，组合的是该实例的属性值，不是枚举类型定义。
- 实线空心三角表示经验子类泛化；虚线空心三角表示具体工厂实现接口。普通实线箭头表示可导航引用，虚线箭头表示使用依赖。

UML2 对组合属性包含对象或值的说明见 [Property 文档](https://download.eclipse.org/modeling/mdt/uml2/javadoc/5.0.0/org/eclipse/uml2/uml/Property.html)。知识关系枚举与软件类图的关系是两个层面，不能因关联取 Primary 就改变软件对象所有权。

### 1.3 Tag、经验身份与共有字段

Tag 是冻结的 `Tag(id, name)` 资源：`id` 是程序生成并持久化的稳定身份，`name` 是唯一、非空、不得含空白字符且最长 32 个字符的 Unicode 名称，可以包含中文。值对象自身校验 id 与 name 为非空字符串，并以 `renamed(name)` 保留身份生成改名后的值；名称格式与名称／id 的交叉唯一性仍由 graph 统一校验，创建、关联候选、加载和改名不能绕过。名称用于查找和提交输入，不替代资源身份；改名只替换名称，保留 id 和全部既有关联。范围由事实关联形成，不增加 definition、boundary、aliases、revision 等成员。它可指平台、运算、方法、环境、问题或条件，不预设同一概念层级。

Experience 声明 id、title、cue、conclusion 和标签关联，两个子类继承共有成员，不再单列 furtherThoughts。事实经验增加 environment、background、process、results 固定字段；派生经验增加 desc 文本字段。desc 可像百科条目那样自由分节、展开管理员自己的理解，不要求固定栏目，也不压缩到共有的 conclusion 中。经验 id 来自 JSONL 记录键，不通过可编辑内容补丁改名。

资源 id 在 Tag 和 Experience 之间全局唯一。默认 id 由 graph 的共享 `nextResourceId` 按资源家族生成：标签以 `Tag.name` 为原文使用 `tag` 前缀，事实和派生都以自身 title 为原文使用同一个 `exp` 前缀；取原文 UTF-8 的 SHA-256 前八位小写十六进制，形成 `tag-XXXXXXXX` 或 `exp-XXXXXXXX`。若候选与任一当前资源 id、非 live 预留、调用方显式预留或同一操作中的 pending 候选 id 相同，或与任一当前 name／title 相同，则把原始原文与新的 `time.time_ns()` 拼接后重新哈希，直到得到可用 id；因此同一原文在空库中稳定，但不保证跨保留集合或跨库映射固定。显式提供的 id 不走哈希格式限制，原样保留，但仍须满足同一唯一性条件。

名称、标题与 id 的交叉唯一性由 graph 的统一校验器负责：任何 name／title 恰等于任一当前或预留 id、或等于同一操作中的 pending 候选 id，均无效；任何新显式或生成 id 也不得等于任一现有 name／title。创建、加载以及改名／改标题共用这些校验；改名或改标题只替换文本，保留 id 与全部既有关联；加载从不生成 id，也不按名称猜测身份。工厂只选择用 name 还是 title 作为原文并请求分配，算法本身不散落到 controller、CLI 或 storage。

所有当前及非 live 预留的完整 id 对任何新资源都不可复用，因此已删除或只出现在旧版本中的 id 不会被重新分配；显式提供的 id 也必须满足同一条件。删除经验时图会把其 id 加入非 live 预留；库 reload 会重新读取所有可到达历史提交的三份 JSONL 资源键和提交消息 trailer 中的预留 id。workflow checkpoint 另以 `controller.reservedResourceIds` 保存完整的非 live 预留集合，包括历史已记录 id 和本轮尚未提交的删除；只有已经进入历史记录（blob 键或 trailer）的 id 能在新进程重新打开库时重新建立；未提交删除在 checkpoint 清理前只由当前 live graph／checkpoint 保留，同一实例 reload 会保留该内存预留。改名、创建和删除都通过 graph 接口完成，不新增单独的 CLI rename action。id 生成只影响新资源的选择，不改变统一资源索引、历史、checkpoint、`tag.jsonl` 记录结构或 CLI 输入。

图中字段表示内容及其读取视图；调用方通过规定接口访问，不能直接赋值绕过校验。事实固定字段只读；可编辑字段通过规定操作修改。`JsonObject` 表示 `Map<String, JsonValue>`，不是新增业务类；当前领域类型别名随 Experience 接口定义在 core/experience.py 中，不单建根目录类型工具模块。上游执行 package 的 `JsonValue` 由 `openlibr.agent.utils` 自行定义，不从本领域模块反向导入；边界见 AGENT 2.2，不改变本节数据协议。Reference 指第 5 节的内嵌依据形式，不预先新增一组内容 OOP 类。

### 1.4 阶段与通用图

通用图可以持有两类经验；事实暂定标签、问题范围发现与标签重组活动暴露给管理员的读取结果仍只包含事实。读取范围由 DESIGN 活动图中的当前活动及进入条件决定，过滤由程序和接入工具落实，不给 Tag 增加可见性开关，不拆成两张知识图。

标记、待查事实与已查记录是流程状态，不是知识实体成员。图的修改接口本身不发起质疑递归；时机和两类经验的更新顺序由 DESIGN 规定。

### 1.5 容器与关联的构造示例

```text
tags = [Tag("tag-1", "T1"), Tag("tag-2", "T2")]
experiences = [E1, E2]
tagToExperiences = {
    "tag-1": [E1, E2],
    "tag-2": [E1]
}
resources = {
    "tag-1": tags[0],
    "tag-2": tags[1],
    E1.id: E1,
    E2.id: E2
}
tagsByName = {"T1": tags[0], "T2": tags[1]}
E1.tagAssociations = [
    TagAssociation(tags[0], Primary, "本次实验的运行条件和结果都属于 T1 指定的情形。"),
    TagAssociation(tags[1], Related, "本次实验涉及 T2 对应的比较对象，但不以它界定问题范围。")
]
E2.tagAssociations = [TagAssociation(tags[0], Related, "本次记录提到 T1 对应情形，但不由它决定归类。")]
```

全量清单、资源索引和邻接清单引用相同的 Tag 与 E1、E2，不复制节点对象；经验持有相应标签关联。例子说明数据组织，不代表真实实验或两级关系词汇的最终使用规范。

## 2. 标签关联

关联项只保存：

| 成员 | 类型／文件表达 | 用途 |
| --- | --- | --- |
| tag | Tag；fact.jsonl／deriv.jsonl 中写标签 id，CLI 提交写名称 | 与哪个标签关联 |
| relation | RelationType；文件中用枚举文本 | Primary 或 Related |
| reason | String | 该关联成立及选择该层级的具体解释 |

| 枚举值 | 含义 |
| --- | --- |
| Primary | 经验确实落在该标签的问题范围内；标记该标签时沿此关联扩展待查事实 |
| Related | 经验与该标签有可用于组织或查询的联系，但不因此把经验纳入该标签的问题范围 |

两级关系不表示关联强度，也不表示递归深度。Primary 是范围归属：标记一个已有标签时，只有通过 Primary 关联到它的未查事实才去重入队；Related 仍可出现在读取、重组和历史查询中，但在范围扩展时不入队，除非当前事实自身被检查并重新判断。一个经验对同一标签至多保留一条关联，层级变化通过 revise 修改。

reason 是经验到标签关联的具体解释：说明这一经验为何适用该标签，以及为何选择 Primary 或 Related 这一层级。它不是事实证据，不是标签定义，也不是递归深度或流程状态；理由中的断言仍需由经验内容或事实支持，并且必须可测试。

持久化关联只保存标签 id，不使用名称；加载时先读 tag.jsonl，再由 id 取得 canonical Tag。CLI 的关联提交仍以名称为输入（允许中文），在 graph 边界按唯一名称查找或创建候选并解析为 Tag 后写入。tagAsso 中不重复保存经验 id、事实、完整分析或一套独立证据字段。具体解释保留在经验内容；主观原因属于派生建模，不作为事实记录。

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
      "tag": "tag-1",
      "relation": "Primary",
      "reason": "本经验记录的检查条件和结果都属于结果一致性这一范围，因此按主要关联归类。"
    }
  ],
  "conclusion": "结论应对应本次记录，不把一次检查扩大成所有情形下的判断。"
}
```

示例中的 `tag` 是持久化标签 id；提交关联时仍使用名称，由 graph 边界解析。这些字段由抽象 Experience 声明，两类经验共同继承；随各自 JSONL 记录保存当前值，不是补丁历史或待回放日志。conclusion 保存当前结论，不另设扩展思考字段。派生的完整解释由子类 desc 承载。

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

### 3.5 tag.jsonl：标签资源

每个标签一行 `{id: {name}}`，id 是稳定身份，name 是唯一名称；孤立标签也保留：

```jsonl
{"tag-1":{"name":"结果一致性"}}
{"tag-2":{"name":"packing"}}
```

加载时先读标签，再读事实和派生；经验记录中的 `tagAsso.tag` 必须是对应标签 id。名称只用于查询和提交输入，不写入持久化关联。

## 4. 操作接口

### 4.1 经验接口

| 接口 | 契约 |
| --- | --- |
| `toText() -> String` | 确定性地输出经验标识、描述、实际内容和关联；保留结果句与引用对应关系 |
| `updateEditable(patch: JsonObject) -> void` | 逐键替换对应可编辑项，未提供项不变；格式不符报具体错误 |
| `editableFields -> frozenset<String>` | 返回该具体经验被 `updateEditable` 接受的字段名；只读，不改变内容 |

toText 不调用 LLM 重新解释，不自动执行引用脚本，也不把全部数据和日志加载进输出。具体文本排版不改变结构化存储。

```json
{"title":"更新后的标题","conclusion":"更新后的结论"}
```

该补丁只替换两个字段。有一项不合法则整份不应用。错误包括非对象、未知键、类型错误、修改 id 或固定事实。tagAsso 不走普通补丁，由 graph 专用入口修改。事实内容补丁允许 title、cue、conclusion；派生还允许 desc，各字段均为文本，逐键整体替换，不隐式追加或深合并。

### 4.2 知识图接口

| 接口 | 行为 |
| --- | --- |
| `getAllTags() -> List<Tag>` | 全量标签清单，包括无经验邻接的孤立标签 |
| `getTag(tagId: String) -> Tag` | 按稳定资源 id 取得 canonical Tag；不存在时报错 |
| `getResource(resourceId: String) -> Tag\|Experience` | 按全局 id 取得标签或经验；不存在时报错 |
| `findTag(name: String) -> Tag\|None` | 按唯一名称查找，不生成 id，也不创建资源 |
| `registerTag(tag: Tag) -> Tag` | 显式登记已完整标识的 Tag；id 已存在或已预留、名称重复、名称等于现有 id，或 id 等于现有名称／标题时拒绝 |
| `createTag(name: String, id=None) -> Tag` | 唯一名称下创建标签；未给 id 时以 name 为原文经共享分配器生成 `tag-XXXXXXXX`，显式 id 原样使用 |
| `renameTag(tagId: String, name: String) -> Tag` | 保留 id 和关联，只替换唯一名称；不新增 CLI action |
| `nextResourceId(prefix, source, reserved=()) -> String` | 前缀限 `tag`／`exp`；取 source UTF-8 SHA-256 前八位，遇当前／预留／显式／pending id 或当前名称／标题冲突时拼接原文与纳秒时间戳重哈希 |
| `isResourceIdTaken(resourceId) -> bool` | 检查 id 是否为当前资源或非 live 预留；不创建对象 |
| `reserveResourceId(resourceId)`／`reserveResourceIds(resourceIds)` | 将非 live id 加入预留，供历史加载和 checkpoint 恢复使用 |
| `resolveTagName(name, pending, reserved=()) -> Tag` | 在 graph 边界将名称解析为 canonical Tag 或本次工厂／关联操作的未登记候选；候选共享 pending，生成时避开显式预留 id，操作成功才登记 |
| `reservedResourceIds() -> Set<String>` | 返回完整非 live 预留集合（历史已记录及未提交删除）的独立副本 |
| `getExperiences() -> List<Experience>` | 全量经验清单的浅拷贝；经验对象本身仍共享 |
| `findExperiences(tag: Tag) -> List<Experience>` | 返回标签邻接；事实暂定标签、问题范围发现与标签重组活动中，管理员的工具读取层只返回事实 |
| `getExperience(expId: String) -> Experience` | 按 id 定位经验；不存在时报错，不返回空经验 |
| `registerExperience(experience, associations=None) -> Experience` | 校验后注册已构建经验，可给出初始关联；id 已存在或已预留、标题等于现有 id，或 id 等于现有名称／标题时拒绝，失败不改变容器 |
| `removeExperience(expId: String) -> Experience` | 删除派生经验及其邻接引用并预留其 id；事实经验拒绝整体删除 |
| `updateExperience(expId: String, patch: JsonObject) -> void` | 定位经验并修改可编辑内容，拒绝 tagAsso |
| `updateTagAssociations(expId, detach, connect, revise) -> List<Tag>` | 修改关联并同步拓扑，返回本次直接涉及的旧标签 |
| `createExperienceBuilder() -> ExperienceBuilder` | 返回绑定当前 graph 的经验创建抽象工厂 |

不存在的目标、格式错误或违反约束应报告错误，不能用空结果伪装修改成功。邻接 Map 的值仍是经验，不变成经验 id 或包装对象；关系和理由从经验的关联集合取得。资源 id 的当前存在、非 live 预留和可见性分开判断：预留中的 id 不再分配，但不因此伪造当前对象。分配算法和名称／标题交叉唯一性校验集中在 graph；业务调用点只经 `createTag` 或经验工厂触发，不各自复制规则。

### 4.3 标签关联的三组输入

| 参数 | 类型 | 含义 |
| --- | --- | --- |
| detach | `List<Tag>` 或 `List<String>` | 解除目标经验已有连接；名称在 graph 边界解析为 canonical Tag |
| connect | List<TagAssociation> | 新建连接，标签可以已在图中或尚未创建 |
| revise | List<TagAssociation> | 修改已有连接的 relation 与 reason，不借此改标签名称 |

CLI 的 detach／connect／revise 仍使用名称输入（允许中文）；graph 按名称查找既有标签，只有 connect 可以为尚不存在的名称创建候选 Tag，并在操作成功时登记。持久化和邻接使用 Tag id，不按名称保存关联。detach、revise 要求连接存在，connect 要求尚未连接；同一标签不能在多组中出现。先校验再应用，不能留下单边修改。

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
    {"tag":"C","relation":"Primary","reason":"该经验属于 C 所指的情形，并应由该标签组织。"},
    {"tag":"N","relation":"Primary","reason":"该经验提供了 N 对应的新划分入口，属于该范围。"}
  ],
  "revise": [
    {"tag":"B","relation":"Related","reason":"该经验仅与 B 所指的前提相关，但不以它界定本轮范围。"}
  ]
}
```

示例中的 A、B、C、N 是 CLI 名称输入；解析后返回旧标签 A、B、C 的 Tag 实例，不返回新标签 N。最终连接为 B、C、N 的 canonical 资源。这是方法参数示意，不是另一份持久化文件协议。返回列表是变更信息，不自动启动本轮第二次问题递归。

### 4.4 经验创建抽象工厂

ExperienceBuilder 固定创建两种经验，无 ExperienceKind 枚举、通用类型分派或动态注册机制：

| 方法 | 行为 |
| --- | --- |
| `createFactual(id: Optional~String~, facts: JsonObject, desc: JsonObject) -> FactualExperience` | id 为 None 时按已校验 title 经共享分配器生成 `exp-XXXXXXXX`；显式 id 原样保留。接收四部分固定事实及初始可编辑描述 |
| `createDerived(id: Optional~String~, content: JsonObject) -> DerivedExperience` | id 为 None 时按已校验 title 生成 `exp-XXXXXXXX`；显式 id 原样保留。接收初始可编辑内容 |

GraphExperienceBuilder 实现接口，持有目标 graph。工厂只决定生成来源（标签用 name，事实和派生用 title）以及是否需要分配 id；id、name 和 title 的交叉唯一性由 graph 的统一校验器执行，创建、加载与改名／改标题使用同一规则。创建前还检查类型内容及初始关联格式；成功后注册，经验清单、标签及邻接一致，失败不发布半成品。显式 id 不要求哈希格式，加载历史从不生成 id。

工厂不决定业务控制流。新事实整理是输入准备；新派生只在标签重组完成后的派生维护中形成，先内容后标签，不借初始关联参与此前的事实分类与标签组织。事实后置维护仍先标签后描述。createFactual 的 desc 参数只是共有可编辑字段的输入对象，不是持久化文件或事实子类字段；派生的 desc 则是正文文本字段。物理写入按阶段 `save` 只改工作区，整轮成功后才提交一次 Git 版本；同一请求的恢复由 DESIGN 8.4 的 checkpoint journal、材料清单和 checkpointDigest 提供，外部并发读取语义见第 7 节。

派生内容维护可先以空 tagAsso 创建新内容，内容形成后再用 graph 的关联接口贴标签。低层工厂接受初始字段，不改变活动图规定的内容与标签先后顺序。

### 4.5 提交数据约束与规范位置

提交答案使用 JSON 对象；CLI 输出不是 JSON，见 DESIGN 3.7。按当前实现，可执行的数据约束如下：

- 事实记录：`facts` 必须同时包含 environment、background、process、results；environment 为 string[]，background／process 为 string，results 为 `[string, Reference[]]` 数组。
- 依据：source 为非空 string，content 为 string，lines 可选且为 `[start, end]` 正整数。
- 关联：提交中的 tag 是非空名称 string（允许中文），relation 为 `Primary` 或 `Related`，reason 为 string；同一标签不能在同一 change 的 detach／connect／revise 中重复。持久化时该字段改写为标签 id。
- 补丁：事实只接受 title、cue、conclusion，派生再接受 desc；值为 string，未知键拒绝。
- 检索：abstract 为 string，reference 每项必须含 id、title、cue，且与当前经验一致。
- id 可选；缺省时由工厂按已校验 title 生成 `exp-XXXXXXXX`，显式 id 原样使用且无哈希格式限制。任何 id 不得与当前 Tag／Experience、已预留资源或同一操作中的 pending 候选 id 重复，也不得等于任何现有 name／title；任何 name／title 也不得等于当前或预留 id。新建事实的 tagAsso 只能为空，派生内容维护阶段也不能提交非空 tagAsso。

各 action 的完整字段表见 DESIGN 3.7，检索输出与提交结构见 DESIGN 5.4；运行时以 `task --get` 的当前任务说明为准。WorkflowTask 沿用现有字段；新任务的 `instruction` 冻结当前 action 的任务说明、方法与边界文本（含来源引用和 sha256 修订），当前权限与 scope 随 `details`／backend 结构化数据返回；`details` 仍是现有 `tuple[str, ...]`，CLI 以“范围”键列出，权限行与 scope 行共用同一元组，不新增字段或详情协议，旧回执保留原快照。AgentContext 的 always-on section 只放 system 与状态内稳定的 auxiliary／工具文本，不重复 method／boundary。规范目前分散在 DESIGN 字段表、本文约束、`workflows/controller.py` 的 task 示例与各 handler 校验，以及 `core/builder.py`、`core/factual.py`、`core/experience.py` 的校验中；没有独立 JSON Schema 文件，也没有统一的机器可读 schema。输出示例和分散校验均按现有格式解释，不引入新的协议。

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
<library>/                 # 默认 ~/.config/openlibr/library
├── tag.jsonl
├── fact.jsonl
└── deriv.jsonl
```

知识存储只区分三个 JSONL 文件，不再为每条事实建立目录、base.json、desc.json 或依据文件树。标签资源存于 tag.jsonl；事实的固定内容、依据及共有可编辑字段在同一记录中；派生的共有字段与 desc 在同一记录中。输入目录只是本轮素材来源，不成为持久化经验目录。知识库默认由 Config 的 `paths.library` 指向用户配置目录下的 `library`；Git 仓库只管理 `tag.jsonl`、`fact.jsonl` 和 `deriv.jsonl`，不纳入配置、日志、认证、会话或 checkpoint。仓库内锁文件只用于写入互斥，不是知识记录。

初始化先逐行读取 tag.jsonl，用记录键作为 Tag id 登记标签；再读取 fact.jsonl 和 deriv.jsonl，用记录键作为经验 id，构建经验，并按 `tagAsso.tag` 的 id 解析已登记标签、建立关联与邻接。三个文件之间不得有重复资源 id。加载从不生成新 id，也不迁移旧名称引用；找不到对应标签 id 时按上下文报错。若磁盘记录把名称写进 `tagAsso.tag`，不会按名称猜测或建立迁移协议，而会以未知标签 id 的具体错误失败。不自动执行内嵌脚本。不存在的库可初始化为空集合。

库级初始化和重置是公开生命周期操作，不是普通知识 CRUD。`initialize` 只用于创建尚不存在的空库；`reset` 删除旧库的三份 JSONL 与库自身 Git 历史后重新建立空库，不归档旧内容，也不保留历史资源 id 预留。两者共用 `lockRoot` 的真实库锁，重置始终保留库根目录和原 `.openlibr.lock` inode，避免并发者打开旧锁文件后与新锁分裂。专用根目录只允许三份 JSONL、`.git` 和 `.openlibr.lock` 这些顶层资源；其他文件、危险根路径、符号链接祖先或知识文件、外部 gitdir／common-dir／linked worktree 登记 以及跟踪非知识文件的仓库都被拒绝。重置不要求先严格解析损坏的 JSONL；删除或新库初始化失败时报告实际剩余现场和具体错误，不宣称已回滚或成功。配置、日志、state 和会话等资源与库位置的重叠由后端结合 Config 检查，核心承担库范围基本校验。

KnowledgeLibrary 的公开操作：

| 操作 | 契约 |
| --- | --- |
| `load(source) -> KnowledgeLibrary` | 从 Config 或路径打开库；打开是只读的，不创建目录或 Git 仓库 |
| `reload() -> void`、`contents() -> dict`、`serialize() -> dict` | 重新读取三份文件，保留当前图已有预留，并预留所有可到达历史 blob 键及提交消息 trailer 中的资源 id；`contents` 返回磁盘原文并保留 CRLF／空白；`serialize` 把内存图渲染为 canonical JSONL 文本 |
| `parseContents(contents: dict) -> KnowledgeGraph` | 用与 `reload` 相同的严格逐行解析，把三份 JSONL 快照构建为只读 KnowledgeGraph；保留事实／派生分类、标签关联和标签名称。非法记录、未知标签 id、跨文件重复 id 等直接报错。controller 的 scope 校验、恢复和基线核对通过该图及其公开方法检查，不调用私有 JSONL 解析 |
| `resourceIds(contents: dict) -> set[str]` | 基于 `parseContents` 的同一严格解析提取全部 tag／fact／deriv 资源 id；不另写宽松解析。controller 的恢复、预留和基线核对只调用公开接口，不自行解析 JSONL |
| `compareContents(before, after, *, visible=None) -> list[dict]` | 用 `parseContents` 构建两个只读图并复用历史 `_changesBetween`，返回与 `history` 同形的经验／标签变更：`kind=experience/tag`、`change=created/updated/deleted`，标签记录含 `name`；`visible` 过滤隐藏派生。纯函数，不读写文件、不生成 id、不改变当前 graph |
| `save() -> void`、`install(contents) -> void` | 只重写工作区三份 JSONL，不暂存、不提交 Git；workflow 只安装图表示真正变化的文件，未变文件保留原文 |
| `lockRoot(root)` | 类方法；在不加载 graph 的情况下从库根取得同一非阻塞写锁，返回上下文中的根路径；实例 `lock()` 复用它 |
| `initialize(root) -> dict` | 只接受不存在或仅含 `.openlibr.lock` 的空目录，建立三份空 JSONL，不初始化 Git、不创建空提交，已有知识文件或 `.git` 时拒绝；返回 `{path, status:"initialized", counts:{facts:0,derived:0,tags:0}, git:false}` |
| `reset(root) -> dict` | 保留同一库根与 `.openlibr.lock` inode，删除旧三份 JSONL 和库自身 `.git`，再建立新的空库；不归档、不保留历史或身份预留，返回 `status:"reset"` 的同形结果 |
| `lock()` | 非阻塞取得库内写锁；已被其他 workflow 占用时立即抛出 LibraryBusyError，不等待 |
| `version() -> Optional[str]` | 返回库自身 Git 的 HEAD，未出生时返回 None |
| `assertIterationStart() -> void` | 新一轮更新开始前拒绝无 checkpoint 授权的未提交知识变化、外来暂存文件、非本库仓库根和其他受跟踪文件 |
| `finalizeIteration(finalize: dict) -> dict` | 核对最终快照、基线、可选预留数组和仓库根后提交一次；只跟踪三份 JSONL。无变化不提交；已有匹配提交时在有限祖先中验证而不重建；HEAD 外移且无匹配时拒绝 |

三份 JSONL 的逐行解析、记录结构校验、资源 id 提取和图构建只有 `KnowledgeLibrary` 一个所有者；`reload`、历史读取、`parseContents`、`resourceIds` 共用同一严格解析规则，不静默跳过非法记录。controller 的 scope 校验使用 `parseContents` 返回图的公开查询方法，恢复、journal／base 快照预留把原始文本交给 `parseContents`／`resourceIds`；不保留私有 `_parseKnowledge` 或跳过非法行的平行实现。当前实现已删除 controller 的私有解析，统一使用这些公开接口。

更新流程在取得非阻塞库锁后先 `reload`，再读取知识原文和 `baseVersion`；其他 config 在打开库与取得锁之间提交的版本因此不会被旧图覆盖。锁被占用时直接报 LibraryBusyError，不排队等待。

历史查询的存储接口（已实现）：

| 操作 | 契约 |
| --- | --- |
| `resolveCommit(hash) -> str` | 将不带 # 的提交哈希解析为完整提交标识；拒绝歧义和非提交对象，前八位仅用于展示 |
| `readVersion(commit) -> KnowledgeGraph` | 读取该提交的 tag.jsonl／fact.jsonl／deriv.jsonl，并用既有经验工厂构建只读历史图；不 checkout，不替换当前 graph，不写当前文件或 checkpoint |
| `history(target, limit=1, startCommit=None, visible=None) -> list[dict]` | 无对象时查询全库可见变更；有 Tag 实例时按 id、有 Experience 实例时按 id 筛选；`visible` 用于过滤隐藏派生内容；起点默认 HEAD，有 trace 上下文时使用所选提交；返回至多 limit 条相关记录，每条为 `{commit, parent, changes}`；commit 与非 null 的 parent 均为前八位，不另设 commit8／parent8 |

以上接口归已有 KnowledgeLibrary，不新增历史知识类型、版本包装经验或根目录 Git 工具模块。history 复用 Git 提交元数据和原有对象，不把整个 JSONL 的任意改动当作某个对象的改动；过滤与计数规则见 DESIGN 5.5。实际暴露给 Agent 的历史结果仍必须先经过当前阶段的读取权限过滤，storage 可读取完整历史图不等于模型获得派生权限。查询链在服务端一次请求内完成并在段间保持实例；存储接口本身不打印、不渲染 YAML，也不改变 workflow state。

标签历史使用稳定 id 作为身份，不按名称追认同一对象；改名产生同一 id 的 `updated`，记录中带当前或该版本名称。标签变更形如 `{kind:"tag", id, name, change}`，经验变更形如 `{kind:"experience", id, change}`。孤立标签没有经验成员也保留并进入历史；前后都只被隐藏派生关联的标签不产生可见历史事件，也不泄露隐藏成员信息，而孤立标签仍可见。标签的实际存在、历史状态和当前阶段可见性分开判断。

历史图只属于本次查询，不是第二个可写知识库。版本来源在查询执行上下文中随实例传递，Tag 与 Experience 的存储字段不增加 commit 属性。当前不存在的对象不产生占位实例；删除事件来自相邻提交的对比，查看对象需选到它仍存在的版本。

三份 JSONL 在工作区与历史提交中都必须是普通文件。历史条目只接受 Git 的普通文件模式与 blob 类型，符号链接的目标文本不能被当作 JSONL 内容解析；工作区符号链接（含失效链接）、FIFO、socket 或目录在打开前就被拒绝。无效哈希、歧义哈希和非提交对象属于可修正的查询输入错误；Git 进程或实际读取故障仍按执行错误停止。

阶段安装保留未变更 JSONL 的原始字节，包括 CRLF 和空白；只有图表示真正变化的文件才写入 canonical 文本。仅回执或状态推进而没有知识变化时，不重写任一文件。无变化成功不制造空提交，旧库没有 `.git` 时也不会因 no-op 初始化仓库。

`finalizeIteration` 只提交 `tag.jsonl`、`fact.jsonl`、`deriv.jsonl`，并拒绝库路径不是自身 Git 根或历史中存在其他受跟踪文件的情况；在父仓库内建库时初始化自己的根，不向父仓库写入。已有 HEAD 但三份 JSONL 中任一项尚未被跟踪时，按存在变化处理。另一 config 已提交后，当前 checkpoint 的提交可在最多 100 个祖先中按提交 message、父版本和 Git clean／filter 后的 blob oid 找到；找到只确认该版本，不覆盖新 HEAD。找不到匹配则拒绝。工作区外变仍按原始文本比较，Git 验证支持 autocrlf 和 gitattributes。

提交消息使用 `OpenLibr-Reserved-Resource-Ids: [compact sorted JSON strings]` trailer 记录本轮完整的非 live 预留集合，使删除后从未进入任何 JSONL 的 id 也能在后续 reload 时重新预留。`prepareFinalize` 把 `finalize.reservedResourceIds` 固定为完整非 live 集合；`finalizeIteration` 可接收该数组，按唯一、非空字符串数组严格校验，未提供时才读取当前 graph 预留，并用排序后的 compact JSON 确定性追加 trailer，重试因此得到同一提交消息。该 trailer 不是独立 schema 或文件。只有存在 JSONL 净变化的成功轮次才提交一次；无净变化不提交，未提交-only 的 id 不写入 trailer，checkpoint 清理后不能声称仍持久，只能依靠当时的 live graph／checkpoint。

Git 命令尊重用户 hooks、GPG 和全局配置，提交身份只通过单次命令参数提供，不持久改写用户配置。知识库 Git 不自动提交 OpenLibr 源码仓库。

输入材料清单为每个目录保存原始路径和有序 entries；每个普通文件记录相对 path、size 和 sha256。目录自身、目录祖先或目录内出现 symlink，或出现非普通文件，都直接报错，不跟随、不静默跳过。请求 key 由操作、文字、材料清单、merge id 和问题一起计算；同一路径内容变化会改变清单和 key，重试因此被拒绝。

checkpoint 中的知识快照是最近确认持久化的三份原始 JSONL 文本（`knownKnowledge`），不是运行中刚从磁盘读到的内容；外部改写不能成为下一次提交的 before。`controller.reservedResourceIds` 保存完整非 live 预留集合（历史已记录 id 及本轮未提交删除），恢复时合并 base、当前和 journal 各知识快照中的资源 id，并重新读取历史 blob 键与提交 trailer。`state.json` 顶层另有 checkpointDigest，恢复前按同一 JSON 序列化重算，缺 digest 或不符即拒绝。

程序可以持有完整数据，模型按当前活动的可见范围读取；事实暂定标签、问题范围发现与标签重组活动看不到派生内容、标题、cue 和摘要，重组完成后进入派生维护才首次加载。程序可通过 DESIGN 8.4 的 checkpoint 保存后续处理定位，不提前泄露内容。图保存的是关联与结构化经验，不是全文字符串。

## 7. 一致性与待定实现

成员修改经规定接口实施，图与经验关联必须一致。引用目标应存在，删除派生需清理引用；事实不可整体删除。标签拆并不能抹去固定事实、历史来源和有效发现路径。旧标签清理仍需设计；阶段修改只写工作区，整轮成功且有 JSONL 变化时提交一次 Git 版本，无变化不空提交，失败不提交、不 reset。

三份 JSONL 文件不是跨文件原子写入：外部并发读取只承诺看到每个文件的完整旧版或完整新版，不承诺同一时刻看到三份文件的一致组合。workflow 的 checkpoint journal 在每次提交前保存 beforeKnowledge、在知识安装前保存 desiredKnowledge，因此本流程能识别并恢复“只安装了一个文件”的混合状态；它不把普通文件写入升级为跨文件事务，Git 也不替代操作 checkpoint。运行中若 JSONL 被外部改写，当前 before 仍取最近确认持久化的已知原文；submit、确认结束、推进和 finalize 会因当前原文不匹配而拒绝。

journal 已保存但尚未安装时，会再比较磁盘原文与 beforeKnowledge，不匹配则保留外部内容和 checkpoint 并停止。锁用于协调遵守本库协议的写入；不声称对任意绕过锁的外部写者提供文件级原子 CAS。所有纯 checkpoint 写点（`confirmStateEnd`、`advanceState`、`prepareFinalize`、`recordCommit` 及其他元数据变更）只写 checkpoint、不安装知识；持久化失败时恢复到写前内存状态并报错，不保留半成功结果。只有知识安装失败或安装后的 checkpoint 发布失败才进入 faulted；安装前 journal 失败只回滚当前提交。`state.json` 的发布是单文件原子替换，只有替换成功后才算发布成功，上层不得先报成功再以发布失败假报失败。

读取和写入可以检查 JSON、字段类型、引用结构、枚举和结果元组等确定性约束，不增加 LLM 自检。普通补丁不能直接改 tagAsso，也不能用理由润色制造拓扑变化。Git 命令尊重用户 hooks、GPG 和全局配置，身份只在单次命令参数中提供，不持久改写用户 Git 配置。

尚未确定：检索索引结构、二进制输入和脚本运行协议、外部并发读取的更强一致性、旧标签清理、关系词汇在具体知识中的使用、关联强度／取用价值／适用性的表示。派生 desc、tag／fact／deriv 三个 JSONL 文件的划分、资源 id 分配、checkpoint 恢复和整轮 Git 收尾已确定，不再列为待定项。当前图不新增这些机制的类型。
