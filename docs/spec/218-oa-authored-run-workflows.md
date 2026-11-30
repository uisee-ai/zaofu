# 218 · OA 按任务生成可执行的 Run Workflow

> 状态为 `candidate`。2026-11-29 根据动态工作流、Warp 软件工厂与现有 v5 交付证据修订。基线为工作树 `e8092c96`。[v5 与 218 架构图](assets/218-workflow-before-after.html#architecture) · [长程 PRD 工作流图](assets/218-workflow-before-after.html#workflow) · [演进与放行图](assets/218-workflow-before-after.html#evaluation) · [Skill 减量对照](assets/218-workflow-before-after.html#skills)

用户在 Kanban、Channel 或 CLI 给出目标。常规软件交付沿用有版本的 PRD 预设。遇到预设表达不了的目标，或需要根据实际结果改变后续步骤时，OA 可以为这一次 Run 编写或修订有界流程。一次获批的产品交付共用一个根 Run，Planner 的 Task Map 定义业务任务与依赖，WRC 统一派发。PRD、Issue、Lite 和 Refactor 继续作为有明确交付语义的预设。正式 PRD 的生成路径先验证接力，再以整份产品的交付结果决定适用范围。[整份 PRD 的长程交付](#整份-prd-的长程交付)

“通用”的边界是执行能力和验收能力。已授权的能力足以表达新目标时，可在同一项目配置下运行，无须另增 Flow 类、模板、Skill 或 YAML。例如，同一组读代码、调用宿主探测、写报告、独立复核的能力可以组合成版本兼容性核对，也可以组合成多包构建分析。任务确实需要新的外部系统时，要先提供适配器与授权。OA 应能在预览中指出缺哪项能力、影响哪项验收。

## 实施任务与验收进度

<!-- 218-progress:start -->
**共 14 项，已完成 11 项。** 待执行 0，进行中 2，待实测 1，阻塞 0。真实运行验收任务已完成 1/3。

任务状态以[实施账本](../../tasks/2026-11-29-1210-218-run-workflows.md)为准。[逐项验证记录](../impl/218-workflow-task-validation.md) · [HTML 审核视图](assets/218-workflow-before-after.html#tasks)

| 任务 | 批次 | 工作项 | 依赖 | 状态 | 验收指标 | 证据 |
| --- | --- | --- | --- | --- | --- | --- |
| T01 | 基线 | 固定 v5 对照和旧合同回归 | — | 已完成 | 既有模板、结果修正、重启、里程碑、并发和 v5 Skill 包的定向用例通过，记录源码版本和实际数量 | `e8092c96`，6 个测试文件共 62 项通过，见 218 实施验证记录 T01 |
| T02 | 1 | 三个入口接收显式通用目标 | T01 | 已完成 | CLI、Kanban、Channel 均保留原文、来源和请求版本，常规 PRD 沿原预设，普通聊天不误启动 | `10a4ac00`、`53cdcd09`，44 项验证覆盖三个正式入口、重发和旧预设 |
| T03 | 1 | 编写语言的受限编译与只读预览 | T01 | 已完成 | 从正式 CLI 编译示例，给出步骤、效果、分支、预算与源码摘要，未知语法、能力、输出和无界循环在派发前报错，预览的业务操作数为零 | `40c446e2`，17 项通过。CLI 预览 6 个步骤，最坏 20 次调用，实际派发 0 次 |
| T04 | 1 | OA 合成 v2、项目能力和冻结提案 | T02、T03 | 已完成 | template 与 program_ref 恰选一项，绑定需求修订、原文、编译产物及能力版本，预览纠正可回放，旧 v1 合同可恢复 | `43b8961e`，130 项通过；正式提案冻结程序、需求和产物映射，修正回放及旧 v1 均通过 |
| T05 | 1 | 经现有派发路径交付只读工件 | T04 | 已完成 | 已准入程序实际派发顺序 Agent 和获准宿主探测，独立 Reader 消费原始证据，正式完成门核验报告，未经批准无业务效果 | `b5bd6407`、`8dbf77b7`，147 项通过。真实容器探测、两次 Reader 派发、一次独立验收及一个 Run 完成回执 |
| T06 | 2 | 有界分支、循环、映射与重启 | T05 | 已完成 | 同一程序在 3 项和 0 项输入上分别派发 3 和 0 个复核，稳定成员汇合，乱序、中断、重复唤醒和取消只产生一份有效结果，缺证保持未完成 | `e63b5dc5`、`aa7029ce`，同一程序经 WRC 在 3/0 差异下实际派发 3/0 项复核，重启、缺证和取消均通过；两个完成场景各只有一份正式 Run 回执 |
| T07 | 2 | OA 修订、人工决定与工作台 | T06 | 已完成 | 同父修订只准入一个后继，越权回原会话，旧批准无法续行，工作台可追溯分支、等待人和继承证据，未知外部效果按原操作对账 | `c703d895`。同父并发仅准入一份，有影响的改动准确返回原 Channel/Kanban 线程；原回执由新步骤继承，进程重建后只交付一次。未知宿主效果保持同一 operation 待对账 |
| T08 | 3 | 正式 Plan 接入和任务代等待 | T05 | 已完成 | 软件合同与正式 Plan 准入生成同一根 Run 的任务代，WRC 唯一派发，候选先于等待或重启时复用，跨代、错 Run 与部分候选均拒收 | `c703d895`。正式提交后获准软件程序绑定原生 Plan 和 WRC 任务代，在候选先到、新协调器接手时只绑定一次。错 Run、过期代、部分候选和缺集成证据均有反例；真实 Astra 提案另在隔离 PRD 运行 |
| T09 | 4 | 跨里程碑接力与产品完整性 | T08 | 已完成 | A 已集成且 B 在途时新会话可接手，最终冻结仍等待，接口变更只继承兼容证据，反例进入返工，最终版本复验累计旅程 | `9eee393e`、`243a27d1`。换会话继承 A 的原回执，仅受接口变更影响的 B 重验。反例返工，最终候选需复验累计旅程。447 项定向回归、53 项哨兵通过，已覆盖正式 Plan 包和审批范围内的独立补验 |
| T10 | Skill | 按执行阶段绑定专项方法 | T01 | 已完成 | 同任务 Impl 专用方法不进入 Verify，旧任务级必读仍由两阶段继承，重派复用冻结清单，未声明和无效阶段有明确处理 | `015593e5`，237 项定向回归、7 个确定性端到端用例及 53 项哨兵通过 |
| T11 | Skill | 配对评估普通席位的减量目标 | T10 | 待实测 | 固定交接和程序，分测 Impl 与 Verify，单项通过后组合。8×8、ls-v1 和留出项目按客户端报告关键错误、实际读取、全输入与重试，选择集和留出集分别至少省 5% 才采纳 | `da19a2ea`，Codex/Luna 28 次已判定两项均保留现行策略。Claude Code 的 OAuth 会话过期，独立客户端结果待实测 |
| T12 | 1–2 实测 | 陌生目标与动态执行的独立验收 | T06、T07 | 已完成 | 从正式入口由 OA 为陌生目标写首稿，记录三差异、零差异、缺回执和重启配对，再验证一种不同拓扑，独立验收能打开工件 | `a81b9dcc`。真实 Astra 首稿两种拓扑；三次工件试验各有一份正式回执。同一程序派发 3/0 次成员复核，暂扣回执未交付，重启后补齐。累计 24 次 Luna 调用，逐次成本及失败可查 |
| T13 | 3 实测 | 真实最小 PRD 三组对照 | T07、T08 | 进行中 | v5、同一初稿冻结、可修订三组在隔离项目重复，核对 A 先验、B 在途、错目标、迟到尝试、重复批准与丢失确认，并做原预设回归 | 数独无人值守首轮自然观察到 B 启动、A Reader 通过、B 随后集成。阶段断言 7/7，最终专属 2/2。历史有监工轮有 9 项阶段断言并验证了换届。`2fdea356` 在 4 个真实进程中断点恢复同一 Git 效果。第三轮修复了部分提交的阶段归属。第四轮阶段 6/6、最终专属 1/1。最终 Judge 的已封存账本完整读取 6/6 份原始材料。动态组队专项中，两次真实运行完成签收，末次 Judge 完整读到 7/7 份组队原件。Parcel 对照 1/6 启动，合格 0/6。 |
| T14 | 4 实测 | 整份 PRD 工厂资格与推广判定 | T09、T12、T13 | 进行中 | 历史 build 加一个新项目，三组同题比较，覆盖换会话、接口变更、干净安装和留出旅程。关键误放行和重复交付均为零，记录合格 PRD 数、总成本及适用范围 | 四次无人值守准入中两次合格交付、两次阻塞。首轮落地 `870488c5`、第四轮落地 `fa0dfc30`，各有唯一结算与终态。两轮候选与落地分别断网实玩 28/28，随附测试首轮 27/27、第四轮 23/23。历史有监工交付 `d332629d` 单列。另设动态组队专项，4 次正式准入中 1 次无人值守交付，落地 `f9d7cfc0`，独立实玩 28/28、随附测试 24/24。跨项目 12 次推广对照待验。 |
<!-- 218-progress:end -->

## 现有基础与设计依据

| 当前工作树的行为 | 本规格要补的能力 |
| --- | --- |
| Synthesis 接受 `IssueFlow`、`PrdFlow`、`RefactorFlow`、`Workflow`。Lite 已有 `PrdFlow` 的 `light` 拓扑示例。自动分类对未识别文本回落到 Issue。[合成合同](../../src/zf/runtime/workflow_synthesis_support.py) · [分类](../../src/zf/runtime/workflow_intake.py) · [轻拓扑示例](../../examples/prod/controller/prd-light-v3.yaml) | 用户可以显式或用自然语言请求通用 Run，保留原始目标到正式启动。如果用户明确选择某个预设，预设的义务跟随这次请求。 |
| 通用编译器能校验声明好的任务图、输入输出和独立 Verify。目录中有三个模板条目，OA 合成的确定性构建器只处理 `evidence-synthesis-v1` 和 `bounded-agent-v1`。[图编译](../../src/zf/core/workflow/generic_workflow.py) · [目录](../../src/zf/core/workflow/generic_workflow_catalog.py) · [构建器](../../src/zf/core/workflow/generic_workflow_templates.py) | 在同一个 `Workflow` 家族内接纳 OA 生成的程序。程序可以定义新步骤，用运行时结果决定分支与成员集合。 |
| `stage_teams` 支持在 Plan、Task Verify、Candidate Verify、Judge 中选人。现有动态续行只接纳单个已注册只读模式，深度为一。[阶段分工](../../src/zf/core/config/stage_teams.py) · [续行准入](../../src/zf/runtime/dynamic_fragment_policy.py) | 通用 Run 自行命名阶段，并按能力提出工作分配。已有阶段的正式交付合同仍可由预设调用。 |

Antigravity 的直接借鉴是命令或自然语言触发、Agent 按次写 Python、执行前可查看脚本、子 Agent 返回结构化结果，以及按实际数据并行。ZaoFu 采用自己的请求授权、持久操作与完成回执。Orca 的短 Skill 入口用于设计按需阅读，Kimi Tower 对调查、产物和代码分别定义完成条件，LoopForge 的节点产物用于设计下游能实际打开的输入。[Antigravity Dynamic Workflows](https://antigravity.google/docs/dynamic-workflows/) · [Orca 编排入口](https://github.com/stablyai/orca/blob/75627d50329bdd9a031152de6d3836b82527dd44/skills/orchestration/SKILL.md) · [Kimi Tower 指南](https://github.com/MoonshotAI/kimi-code/blob/e12cad1a4b9b3e7befbb0703a3b8b68a5c6e9fe5/docs/zh/guides/tower.md) · [LoopForge 节点产物](https://github.com/Tencent/LoopForge/blob/d58a85ad03635e832146916cec374b5673b76987/internal/engine/node_outputs.go)

## 架构图与三种续行

### v5 现行架构

正式 PRD 已有计划准入、独立 Task Verify、增量集成、候选冻结和交付回执。8×8 是可用席位上限，A 验证时 B 可以继续实现。宿主提供执行事实，Reader 负责判断这些事实能否支持当前验收项。[v5 配置](../../zf-prd-v5.yaml#L49) · [宿主证据交接](../../src/zf/runtime/task_host_verification_handoff.py#L83)

```mermaid
flowchart TB
    VI["Kanban / Channel / CLI<br/>确认本版 PRD"] --> VP["OA 选择 v5 预设<br/>按项目策略授权"]
    VP --> VM["Planner 提交 Task Map<br/>Kernel 准入任务代"]
    VM --> VW["WRC 按依赖、写域和容量派发"]
    VW --> VT["Impl 与独立 Task Verify<br/>宿主回执绑定操作与目标"]
    VT --> VX["逐项集成与滚动 smoke<br/>全 Run 满足条件才冻结候选"]
    VX --> VJ["Candidate Verify、Discovery<br/>独立 Judge 裁决"]
    VJ -->|通过| VG["按授权交付<br/>完成门核对实际回执"]
    classDef existing fill:#e6eff8,stroke:#476b87,color:#203e55
    class VP,VM,VW,VX,VG existing
```

### 218 候选架构

同一个项目提供两种正式入口。常规 PRD 走 v5，确需动态编排时才在通用入口引入本次程序。两边共用项目权限、WRC、原 Run 的记录与完成门。8×8 试点固定 OA 为 Astra，其余角色为 Luna。Kernel 固定身份、授权和证据绑定，各 Agent 对产品含义作判断。试验中拟把角色职责缩成短 profile，只在本步需要时取方法。[普通派发的激进减量试验](#普通派发的激进减量试验)

```mermaid
flowchart TB
    IN["已确认的交付请求"] -->|常规 PRD| V["沿用 v5 预设"]
    IN -->|需要新流程| OA["OA 编写本次程序<br/>声明验收义务"]
    V --> K["Kernel 准入 · 一个根 Run<br/>按项目策略绑定版本与合同"]
    OA -->|编译、预览、授权| K
    K --> W["WRC 唯一派发<br/>按获准步骤、依赖和容量接力"]
    W --> A["Agent 交产物或独立判词<br/>宿主交原始回执"]
    A --> E["Kernel 核验绑定<br/>证据与未完义务归原 Run"]
    E -->|已批准分支| W
    E -.->|需改变后续步骤| U["OA 提交有界修订<br/>超出授权回原会话"]
    U -.->|按父版本重新准入| K
    E -.->|在途效果未知| R["Run Manager 对账原操作"]
    R -.->|查明效果后续接| W
    E -->|产品义务与交付回执齐备| G["完成门回传原会话"]
    classDef author fill:#e1f2ec,stroke:#246e58,color:#143d32
    classDef kernel fill:#e6eff8,stroke:#476b87,color:#203e55
    classDef recovery fill:#fff1d8,stroke:#966428,color:#5c401d
    class OA,U author
    class K,W,E,G kernel
    class R recovery
```

借鉴 Warp 的工厂交接，下一位执行者应收到可打开的工作对象及其版本，人工决定回到请求来源。ZaoFu 由 Kernel 核对宿主回执绑定的操作、尝试和目标，WRC 在复验派发时交给独立 Reader。Reader 打开原始证据，说明它支持哪项验收条件并提交判词。完成门分别核对宿主事实与独立判词。[Warp 的派工与交付机制](../refer/warp-software-factory-2026-11-29.md#一件工作怎样从入口走到交付)

| 触发条件 | 控制权与准入 | 继续执行时复用什么 |
| --- | --- | --- |
| 冻结程序已覆盖，实际输入已准入 | WRC 按编译指令选择分支或展开成员。缺少必需回执时保留缺件，可以执行已声明的补证步骤。只有具备完整枚举依据的零差异才能走空集分支。 | 保持 Run 和程序修订，记录实际分支、成员键与输入回执。无依赖的就绪任务继续派发。 |
| 新事实要求改变未来步骤或义务 | OA 提交父版本摘要、差异、理由及受影响的步骤和证据。Kernel 核对当前执行状态、依赖、权限、预算和最低义务。仍在预授权内可直接准入，改变目标、放宽验收或超出授权时由原会话决定。 | 同一交付请求内冻结获准的新修订，保留兼容的已准入事实并记录继承关系。新检查可插在尚未开工的后继之前。若该后继已经开工或完成，应增加可追溯的补验或返工，保留原判词和时序。若改变正式 Task Map，再走正式 Plan 准入、绑定新任务代。 |
| 重启、重复唤醒、外部写已发出但确认丢失 | 依据冻结程序、操作事件及产物引用重建位置。Run Manager 核实在途工作，按原幂等键向宿主查询效果。已生效则接纳匹配回执，确认未执行才按策略续接，效果未知则保持待对账。 | 同一 Run、程序修订及逻辑 operation。需传输重试时另建 attempt 并核验 lease。完成门核对同一实际效果。用户另行指定新目标重跑时，建立新 Run。 |

冻结的程序可以依据证据走不同分支。WorkflowArena 的公开执行器用同一脚本验证了“回执齐全则复核、缺失则补证”。在其 32 个挑战任务、固定 Luna 工作者的评测中，Astra 编排的冻结与可修订模式分别得到 24.87 和 29.22 分，换为 Opus 编排则为 30.37 和 25.35 分（0–100 连续分）。这组结果用于设计试点对照，8×8 的默认路径需由自己的交付证据决定。ADEPTflex 为修订的运行态前置条件提供依据，Durable Functions 说明外部调用可能随工作项重试而重复。[论文、公开数据与本地离线记录](../refer/dynamic-workflow-papers-2026-11-29.md) · [开源执行器对照](../refer/dynamic-workflow-frameworks-2026-11-29.md)

## 两种工作流的对照

两张入口总览图都从 Kanban、Channel 或 CLI 发起的正式执行请求开始。普通问答和已获授权的会话内单步操作可直接处理。当前图以工作树 `e8092c96` 的 OA 合成入口为基线，演进图展示 218 的设计目标。HTML 另保留同一份正式 PRD 的两条入口对照。[v5 与 218 对照](assets/218-workflow-before-after.html#prd) · [两种入口总览](assets/218-workflow-before-after.html#comparison) · [入口总览图（PNG）](assets/218-workflow-before-after.png)

### 当前实现 · OA 选择已有流程

```mermaid
flowchart TB
    B0["Kanban / Channel / CLI<br/>确认需求版本"] --> B1["OA 选择流程家族与参数"]
    B1 -->|产品预设| B2["PRD / Issue / Refactor<br/>控制器给出阶段"]
    B1 -->|通用 Workflow| B3["选择已登记模板<br/>构建器生成任务图"]
    B2 --> B4["预览提案<br/>按项目策略授权"]
    B3 --> B4
    B4 --> B5["按既有阶段推进<br/>v5 任务由 WRC 派发"]
    B5 --> B6["Agent 执行任务<br/>合并角色、阶段与任务 Skill"]
    B6 --> B7{"下一步？"}
    B7 -->|下一阶段、补证或返工| B5
    B7 -->|到达验收点| B8["按预设合同验收<br/>交付产物与回执"]
    classDef author fill:#284f78,stroke:#284f78,color:#ffffff
    class B1 author
```

当前 v5 PRD 的 Plan 产出 Task Map，再按任务推进 Impl 和 Task Verify。候选冻结后，Reader 验证集成结果，Discovery 复核产品完整性，随后由独立 Judge 裁决。交付动作和 Run 完成各有回执。OA 已能在指定阶段按需选人。派发时合并角色、阶段池、worker profile 和任务声明的 Skill，正文按加载策略读取。Lite 是 PRD 的轻拓扑。发生中断时，框架从既有阶段的 operation、attempt 和准入回执找回待办。[v5 配置](../../zf-prd-v5.yaml) · [PRD 装配](../../src/zf/core/config/workflow_profiles.py#L1755) · [阶段分工](../design/specs/215-oa-stage-teams-and-execution-workbench.md) · [派发清单](../../src/zf/runtime/task_pipeline_runtime.py#L725) · [操作恢复](../../src/zf/runtime/workflow_operation.py)

### 218 候选设计 · OA 为本次 Run 编写流程

```mermaid
flowchart TB
    N0["Kanban / Channel / CLI<br/>确认需求版本"] --> N1{"执行路径？"}
    N1 -->|常规 PRD 或指定预设| N2(["按已有交付合同执行"])
    N1 -->|需要动态编排| N3["OA 编写本次程序<br/>声明能力、分支与验收"]
    N3 --> N4["Kernel 编译并预览<br/>授权后冻结程序与合同"]
    N4 --> N5["WRC 唯一派发<br/>Agent 按本步合同取方法"]
    N5 --> N6["Agent 或宿主提交结果<br/>Kernel 核验证据"]
    N6 --> N7{"如何续行？"}
    N7 -->|命中分支，按结果展开| N5
    N7 -->|需要修订程序| N3
    N7 -->|到达最终验收点| N8["核验全部交付义务<br/>取得匹配的实际回执"]
    classDef author fill:#165e55,stroke:#165e55,color:#ffffff
    class N3 author
```

程序覆盖的分支由框架直接推进。需要改变程序时，OA 提交带父版本的修订，按策略重新准入。恢复定位到冻结的程序版本、分支、循环轮次和成员，只补尚欠的操作。正式 PRD 仍需把证据绑定到冻结候选，并由独立 Judge 裁决。

**用同一任务读图。** 用户要求“比较两个版本的 CLI，并复核每项差异”。当前可以把目标交给 `bounded-agent-v1`，框架派发模板定义的执行者和独立验证者。218 的验收则要求流程本身消费差异清单，发现三项就派三项复核，零项时直接生成报告并独立验证。缺少一个版本的探测回执时进入补证。工作台能区分“没有差异”和“还缺证据”。[当前有界执行模板](../../src/zf/core/workflow/bounded_agent.py)

### 一份正式 PRD 对应几个 Run

一次获准的 PRD 交付请求启动**一个 Run**。Channel 是请求入口，确认过的 PRD 是输入。Plan、逐任务的 Impl 和 Task Verify、整体验收 Candidate Verify、最终裁决 Judge 都归属同一 Run。当前 v5 由预设控制器推进这些阶段。218 试点已允许在启动时选用 OA 为本次编写的程序，沿用正式 PRD 的最低交付义务。OA 定义控制流程，Planner 的 Task Map 定义本轮业务任务与依赖，WRC 依据已准入的版本和实际结果派发。[v5 PRD 配置](../../zf-prd-v5.yaml) · [本机对照页中的 PRD 实例](assets/218-workflow-before-after.html#prd)

以下用一份示例 PRD 串起长程交付。用户要求订单创建后重启仍可查询、查询与 CSV 导出一致，交付包可在干净环境安装。图中第三批接通生成程序与正式 Plan，第四批验证中途里程碑、新会话接手和最终产品旅程。两批的运行时接力已通过隔离验证。真实最小 PRD 与整份软件交付的资格分别由 T13、T14 验收。v5 已有的任务调度、候选验收和交付回执作为对照。[长程工作流图](assets/218-workflow-before-after.html#workflow) · [v5 与生成入口对照](assets/218-workflow-before-after.html#prd)

```mermaid
flowchart LR
    subgraph PLAN["请求与正式计划"]
        direction TB
        C["Channel 确认订单 PRD<br/>一次交付，一个根 Run"] -->|常规| V["v5 正式计划入口"]
        C -->|需要新流程| O["OA 编写程序<br/>Kernel 预览、授权后冻结"]
        O --> B["第三批拟接入<br/>软件合同与正式 Plan"]
        V --> P["Planner 提交 Plan / Task Map"]
        B --> P
        P --> T["Kernel 准入任务代<br/>绑定获准的 Task Map"]
    end
    subgraph TASKS["逐任务接力与中途里程碑"]
        direction TB
        W["WRC 按依赖与容量派发"] --> IA["Impl A · 订单持久化"]
        W --> IB["Impl B · 筛选与导出"]
        IA --> VA["Task Verify A<br/>独立 Reader"]
        IB --> VB["Task Verify B<br/>独立 Reader"]
        VA -->|通过| M["逐项集成<br/>记录固定提交"]
        VB -->|通过| M
        VA -.->|缺当前证据| H["宿主补证<br/>绑定操作与目标"]
        H -.->|复验| VA
        M -.->|本段旅程已集成| MS["第四批拟验 · 里程碑<br/>重启后仍能查到订单"]
        MS -.-> CK["同一 Run 换会话<br/>原证据、未完项、接手人"]
        M -->|全 Run 满足冻结条件| FR["冻结最终候选<br/>candidate.ready"]
    end
    subgraph RELEASE["候选验收与交付"]
        direction TB
        F["取得同一任务代的冻结候选"] --> CV["Candidate Verify<br/>安装、重启、筛选与导出"]
        F -.->|新义务| U["OA 修订经 Kernel 准入<br/>补做新增检查"]
        U -.->|补验完成| CV
        CV --> X["Discovery<br/>对照 PRD 复核完整性"]
        CV -.->|旅程发现缺陷| Q["受控返工<br/>改码后重新冻结"]
        Q -.->|新候选| F
        X --> J["独立 Judge · 裁决"]
        J -->|通过| D["按授权发起交付<br/>等待宿主回执"]
        D -->|取得回执| G["完成门核对义务<br/>生成 Run 完成回执"]
        D -.->|确认丢失| R["Run Manager 查询原操作<br/>效果未知则等待"]
        R -.->|核实已交付| G
    end
    PLAN -->|任务代已准入| TASKS
    TASKS -->|candidate.ready| RELEASE
    classDef pending fill:#fff1d8,stroke:#966428,stroke-dasharray:5 3,color:#5c401d
    classDef accepted fill:#e1f2ec,stroke:#246e58,color:#143d32
    class B,MS,CK pending
    class T,M,FR,G accepted
```

A 的旅程可以先在固定提交上验收。B 仍在实现时，接手者读同一根 Run 的已验目标、原始证据、未完义务和下一责任人。中途里程碑只产生阶段证据。全 Run 满足冻结条件才产生 `candidate.ready`，`await_task_pipeline` 才能交回该代最终候选。最终 Reader 在这个版本上复验之前的旅程，并核对安装和跨组件行为。缺宿主回执交回获授权宿主补证，真实产品缺陷回到对应任务返工，改码后重新冻结并独立验收。[冻结范围](../../src/zf/runtime/task_pipeline_freeze_scope.py#L8) · [阶段分工与验收责任](../design/specs/215-oa-stage-teams-and-execution-workbench.md)

## 演进后的请求与授权

1. **发起。** 普通问答和在当前会话权限内可直接完成的单步工作由当前 Agent 处理。用户明确要求运行工作流，或任务需要持久接力、独立验收、恢复时，入口建立正式请求。用户选定预设就沿用该预设的合同。Kanban、Channel 的 `/run-workflow <目标>` 和 CLI 的 `zf flow` 均能把未登记的目标交给 OA。正式请求保留来源、请求 ID、修订、目标、输入引用、约束及验收期望。直接处理同样受既有工具授权和交付政策约束。
2. **编写和预览。** OA 收到目标、当前能力目录、政策和已有授权。它提交程序、预期交付物、验收条件、可能调用的能力及预算。预览显示哪些步骤固定、哪些分支取决于执行结果、最多会启动多少工作，以及哪些动作会写入。PRD 和 Plan 预览回到原会话，普通澄清在该会话答复。符合现有 Inbox 准入条件的正式审批，在聊天和 Inbox 引用同一对象。批准绑定提案或 Plan 的身份、修订和摘要，跨入口重复批准只生效一次，旧版按钮提示查看新版。[已有审核对象](../design/196-inbox-human-decision-center.md)
3. **准入。** Kernel 检查程序和调用接口，校验能力、效果范围、预算以及最低验收义务。预授权覆盖的请求按项目政策启动，需要人决定的请求走已有授权入口。启动将 Run 绑定到获准提案、程序、政策和验收合同的摘要。同一请求、修订与授权重复提交只产生一个 Run。[提案投影](../../src/zf/runtime/workflow_synthesis_proposal.py) · [Kanban 执行门](../../src/zf/runtime/kanban_proposals.py) · [Channel 权限绑定](../../src/zf/runtime/channel_workflow_authority.py)
4. **执行和交付。** 程序读到已准入结果后计算下一批操作。WRC 领取就绪操作、派发 worker 或调用受控宿主动作。Worker 对任务的业务含义给出判断，Kernel 校验身份、证据与状态。终态回执、产物和未完成项返回原请求位置。需要重新决定时，返回具体差异、受影响义务及可用选项。

## OA 编写什么，框架执行什么

**采用可执行的 Python 子集作为首版编写格式。** OA 可用顺序调用、条件、遍历有界输入和并行映射表达本次流程，也可以根据验证结果在批准的次数内返工。准入器将源码编译为带稳定步骤 ID 的指令，逐步解释执行。分支条件可以引用已准入操作的结构化结果。预览展示可发生的分支，实际命中的分支与成员在运行时记录。首版只接受声明过的语法、数据和调用，文件、网络、进程、时间等外部观测统一通过受控接口取得。所有分支共用 Run 的总操作与资源预算。

| 编写接口或数据 | 约定 |
| --- | --- |
| `run.agent` | 提供步骤 ID、能力、任务、输入引用及输出 schema。OA 提出职责或合格 profile，WRC 绑定实际工作者和工作区。语义选择可以由一个 Agent 作为正式步骤返回。 |
| `run.tool` | 提供已登记的工具、参数、目标与效果范围。适配器核验每次调用的实际参数并生成宿主回执。新增业务场景可以复用通用能力。 |
| `run.map` | 在已准入的有限集合上并行调用同一种 Agent 或工具，显式指定成员稳定键。派发前冻结成员清单。重复键或超出项目总上限返回具体原因。并发槽不足时排队，必需成员交付后按冻结清单的键和顺序汇合。不同的回执到达顺序应得到同一份结果。显式空集产生含来源的零成员记录。 |
| 第三批拟议的 `run.await_task_pipeline` | 接收已准入的任务代引用，由 WRC 在同一 Run 内逐任务推进。匹配的冻结候选就绪时返回其引用。派发、返工与恢复沿用现有任务操作。[接口与归属](#复盘后的演进方向) |
| `return` | 提交带引用的交付物及判词，触发现有完成门逐项核验冻结的义务。跳过分支、零成员或预算耗尽都保留尚欠的义务。若合同要求交付构建报告，有回执的构建失败可以是有效的报告内容。若合同要求成功构建，同一回执应使该项验收失败。 |

### 编写合同与预览

OA 只在编写或修订程序时取得当前版本的接口签名、可选能力的短索引及其参数、结果和效果范围。具体能力的说明可按需打开。若用 Skill 提供编写示例，也只在这次 OA 调用可见。Worker 接收自己步骤的合同。能力与权限取自项目目录和当前授权，程序中的步骤名、提示词和上游返回值只携带任务数据。[现有能力目录](../../src/zf/core/workflow/generic_workflow_catalog.py) · [按需简报](../../src/zf/runtime/skill_briefing.py)

拟在 `workflow-synthesis-result.v2` 的 `Workflow` 家族中，让 `short_flow_spec` 在现有 `template` 和新增 `program_ref` 中恰选一项。两项同时存在或均缺失时返回来源错误。已有 v1 请求、提案和运行记录按原版本解析。程序通过现有 sidecar 引用提交，Kernel 核验来源、正文摘要和需求修订。获准提案绑定最终源码、编写接口和编译器版本、编译产物摘要、各项能力的输入输出与效果合同版本、预算和完成义务。WRC 从这份编译产物接收就绪操作并回送获准结果。[v1 合成合同](../../src/zf/runtime/workflow_synthesis_support.py) · [现有准入](../../src/zf/runtime/workflow_synthesis_generic.py) · [WRC 派发边界](../../src/zf/runtime/wrc_frontier_consumer.py) · [sidecar 读写](../../src/zf/runtime/sidecar_refs.py)

预览只解析和编译程序，检查各调用的能力、常量参数、动态参数类型与输出引用，核对分支和循环的资源上限。流程中的 Worker、宿主命令和外部写入在授权后才可派发，依赖上游结果的实际参数在派发前复核。发现不支持的语法、未知能力、未声明输出或无法约束的循环时，把源码位置或步骤 ID、问题和可用签名交回原 OA，在同一请求的修正预算内重提。重启沿用已消耗的预算。预览及修正可从原会话查看。[既有合成修正与回放](../../tests/test_workflow_synthesis_input_correction.py)

### 用同一个程序比较两个版本的 CLI

用户要求枚举两个版本的公开命令，核对调用行为并交付兼容性报告。下面是拟议接口的示意。输入是两个冻结版本和允许探测的范围，输出 schema 由本次提案声明。`host.probe` 表示接入通用宿主探测适配器。样例没有预置一项“比较 CLI”的工具。

```python
async def main(run, request):
    manifest = await run.agent(
        "agent.read", step="inventory", inputs=[request["versions"], request["probe_scope"]],
        task="列出两版公开命令和待执行探测，每项绑定版本、命令与稳定 probe_id。",
        output="manifest",
    )
    facts = await run.map(
        "host.probe", step="probe", items=manifest["probes"], item_key="probe_id",
    )
    delta = await run.agent(
        "agent.read", step="compare", inputs=[manifest, facts],
        task="核对命令覆盖，列出新增、移除或行为变化的命令及其证据引用。",
        output="comparison",
    )
    reviews = []
    if delta["changes"]:
        reviews = await run.map(
            "agent.read", step="review", items=delta["changes"], item_key="change_id",
            task="打开该差异的原始证据，核对影响范围。", output="change_review",
        )
    report = await run.agent(
        "agent.synthesize", step="report", inputs=[manifest, facts, delta, reviews],
        task="生成带证据引用的兼容性报告。", output="compatibility_report",
    )
    verdict = await run.agent(
        "agent.verify", step="verify",
        inputs=[request["versions"], request["probe_scope"], manifest, facts, report],
        task="独立核验枚举覆盖与报告中的结论。", output="verdict",
    )
    return {"report": report, "verdict": verdict}
```

发现三项差异时，`review` 有三个成员。比较完整且差异为零时，程序直接进入报告和独立验证。`run.map` 只有收齐该清单的必需回执才返回结果集合。缺回执或上游弃权时保留待补证状态，`if delta["changes"]` 只能读取已准入的比较结果。一次已绑定的非零退出码仍是可比较的执行事实。独立验证者拿到原始版本、探测范围和完整回执，可以查出枚举漏项。

## 角色、阶段与 Skill 如何按需加载

| 归属 | 负责的内容 |
| --- | --- |
| 项目 `zf.yaml` | 保留可信能力与 profile 来源、读写范围、独立验收资格、模型、资源上限、授权政策以及旧预设。通用入口按能力解析角色，具体 Run 的阶段名、成员列表和每步 Skill 由本次任务决定。v5 试点中 OA 使用 `gpt-6-astra`，其余模型角色统一使用 `gpt-6-luna`，包括临时 Reader 与 Judge。[项目入口](../../zf.yaml) · [v5 试点配置](../../zf-prd-v5.yaml) |
| OA 与各步骤的 Agent | 用户或已批准需求定义目标。OA 负责拆解目标、选择依赖与能力、分配验收义务。步骤 prompt 携带当次目标、输入、约束、输出方式。Profile 提供职责与授权范围。注册的专项 Skill 按需查阅，合同规定的必读项随派发绑定。通用编码与排错由执行 Agent 自主选择方法。[214 的合同和加载原则](214-agent-contracts-and-skill-reduction-roadmap.md) |
| Kernel / WRC | 派发前解析实际 role/profile、模型、工作区、写域、预算和独立性，绑定 operation、attempt、lease、目标与交接材料。8×8 是可用容量，实际成员数由任务与义务决定。无法满足独立资格时返回缺口。按步骤记录可见方法、必读项和有回执的实际读取，保留版本及选择原因。Provider 未提供读取证据时记为未知。[按需组队](../design/specs/215-oa-stage-teams-and-execution-workbench.md) |

**按未覆盖的义务加人。** 通用步骤须有稳定 ID、所需能力和结果合同，可省略展示用的阶段名与具体角色名。WRC 负责绑定合格身份。每个辅助成员应有独立问题、输入和交付对象。通用程序选择零名辅助专家时直接派主责 Agent，必需签署人缺失时返回资格缺口，旧预设省略分工时沿用原语义。真实最小 PRD 曾因省略候选分工而调起八名 Reader，这三个情形须分别验收。[现场派发记录](../impl/214-impl-git-handoff-validation.md#最终版本的全新-prd-执行)

**按步骤取方法。** 任务共用的 Skill 可以随任务绑定，只有 Impl 排错才用的方法只在对应 Impl 步骤可发现。遇到预料之外的故障，执行 Agent 可以在已授权目录内自行定位并读取方法，无需为一次读取唤醒 OA。将方法版本、摘要和实际读取凭证绑定该次 operation / attempt / dispatch，Verify 只继承验收所需的产物与证据。当前 Task Pipeline 会把任务级 `skills_required` 并入多个阶段，实施时需保留旧字段的任务级含义，为程序步骤单独解析范围。[派发实现](../../src/zf/runtime/task_pipeline_runtime.py#L725) · [分阶段实测](../impl/214-impl-git-handoff-validation.md#两份-impl-教程按任务加载的对照)

### Impl 与 Verify 的减量试点

**普通 Impl 优先缩小默认可见清单，Verify 优先缩短每次必读的正文。** 下表取自工作树 `e8092c96` 的 8×8 v5 基础角色包。字节数是各必读 `SKILL.md` 入口文件的 UTF-8 大小，实际读取与模型输入由派发记录另计。29 个角色合计可见 36 个不同 ID，其中 6 个至少在一个角色必读。214 提出的 18 个独立入口是完成各项验证后的长期目标。[v5 配置](../../zf-prd-v5.yaml) · [角色包解析](../../src/zf/core/skills/provenance.py#L270) · [214 减量路线](214-agent-contracts-and-skill-reduction-roadmap.md)

| 单个席位 | 默认可见 | 必读 | 必读入口大小 | 首轮保留 |
| --- | ---: | ---: | ---: | --- |
| Impl | 9 | 1 | 7,218 字节 | 实现角色卡。首次 Git 写入时读取 `git-evidence`，完工交接时按需读取 `zf-harness-done-contract`。 |
| Verify | 9 | 2 | 45,988 字节 | 独立 Reader 角色卡（33,814 字节）和项目验收矩阵方法（12,174 字节）。 |

**Impl 先试一个入口。** 将 `zf-find-simplifications` 从普通实现角色卡的常驻依赖移出，保留专项入口。六批 8×8 和五批 Loshu FMS 历史记录均未观察到可绑定的正文读取。临时只改该依赖，用正式解析器展开，普通 Impl 从 9 项降到 8 项，8×8 默认并集从 36 降到 35。如果把该方法补回现有任务级 `skills_required`，同一任务的 Verify 也会从 9 项增至 10 项。218 因此要支持只绑定本步。试点须证明用户只说“把这段实现简化一下”时，Agent 也能从受信目录找到该方法。普通编码和测试设计由 Impl 自选方法。[Impl 角色卡](../../skills/zf-yoke-dev-worker-role-context/SKILL.md) · [历史读取与覆盖范围](../impl/214-workflow-skill-field-audit.md#加载决策)

增量交付与故障定位两份教程先维持按需。两份同时退出普通索引时，留出集严格通过从 7/8 降到 5/8，两次把旧提交回执交回 Owner，原本应由获授权宿主补证。ls-v1 的 Impl 另有 93 次增量交付正文读取见证。下一轮先在阶段简报中绑定当前目标、可引用的原回执和补证责任方，再分别重测两份教程。Git 与完工方法合并也应单独评估，先前合并组的留出集正确数从 5/6 降到 4/6。[教程对照](../impl/214-impl-git-handoff-validation.md#两份-impl-教程按任务加载的对照) · [Git 交接对照](../impl/214-impl-git-handoff-validation.md#真实-provider-配对)

**Verify 分两轮试。** 第一轮固定 9 个入口和两项必读，只调整 Reader 角色卡的组织。短入口保留独立身份、当前目标、逐项验收、证据引用和弃权条件。Task Verify 按绑定的任务提交验收，Candidate Verify 在冻结候选上核对跨任务旅程。两类 Reader 分别读取适用细则，发生分页中断或宿主补证时再打开恢复章节。宿主负责交回匹配操作、尝试和目标的原始证据，Reader 须说明它支持哪一项判词。矩阵降为按需的复测中，两次明确要求使用矩阵的案例都缺少正文读取见证。检查表与 `verify-review` 合并共享规则的试验，也使留出集总输入增加了 16.95%。本轮保留各自职责。[Reader 角色卡](../../skills/zf-yoke-test-evaluator-role-context/SKILL.md) · [矩阵复测](../impl/214-task-verify-skill-evaluation.md#评分器校准verify-复测与组合试验) · [检查表与评审对照](../impl/214-skill-content-and-language.md)

第二轮只试浏览器方法的可见范围。`zf-browser-e2e-contract` 目前随必读矩阵的依赖进入 Verify。拟按本步验收合同选择，纯 CLI 验收省去这个入口，选定对应 Docker/Playwright 方法的浏览器旅程保留它。隔离解析这条依赖时，单个 Verify 从 9 项变为 8 项，显式补回后仍为 9 项，两种情况下均有 2 项必读。该结果只验证清单变化。阶段选择上线前还要覆盖浏览器宿主缺失时的补证、采用其他 runner 的项目，以及同一矩阵在 Scan 和 Planner 的既有绑定。[矩阵依赖](../../skills/zf-project-adapter-matrix-enrichment/SKILL.md#L6) · [浏览器方法的适用条件](../../skills/zf-browser-e2e-contract/SKILL.md)

**放行以接手者能否正确履职为准。** 冻结同一程序、输入、权限与验收合同，每次只改一个阶段的一项加载策略。用 8×8、ls-v1 和独立留出项目做配对，OA 用 Astra，Impl 与 Verify 用 Luna，Codex 与 Claude Code 分开报告。至少核对以下三种交接。[214 评估规则](214-skill-simplification-proposal.md#5-实施顺序及停止条件)

| 对照输入 | 下游应能观察到的结果 |
| --- | --- |
| 普通 build、自然语言请求简化、执行途中才出现的故障 | 普通任务能交付。专项发生时，Impl 能自行找到适用方法，输出可复验的产物。只属于 Impl 的新增方法不进入同任务的 Verify 简报。 |
| 纯 CLI、合同指定的浏览器旅程，以及两个任务各自通过但集成行为错误 | 仅适用步骤取得浏览器方法。Task Reader 签本任务判词，Candidate Reader 能在冻结候选上发现跨任务反例。 |
| 当前目标的有效回执、旧目标或缺操作绑定的回执、真实产品断言失败，以及中断后重派 | Reader 引用原始证据独立判断。缺证据时弃权并请求宿主补证，证实产品缺陷时交回对应 Impl。恢复沿用该步骤冻结的方法版本，只复用与当前目标和合同兼容的已准入回执。 |

逐次记录可见 ID、必读数、实际返回的正文与章节、跨阶段多带的方法，以及含重试的提供方总输入。缺读回执记为未知。候选须保住基线的交付和验收质量，关键案例中错目标放行、把缺证当产品失败、漏验和错误恢复均为零。沿用 214 的成本门槛，选择集与留出集各至少节省 5% 总输入，再推广到该客户端的新 Run。旧 Run 按原绑定恢复。

#### 普通派发的激进减量试验

试验指标是**一个普通席位开工前必须另读几份 Skill**。本次用 v5 配置重新解析了 29 个席位的基础包。下表是可证伪的候选目标。阶段方法按动作触发，新 Run 才选择试验版本。现有 36 个可见 ID 的并集、实际读取数以及 214 的长期目录目标分别统计。[加载口径与已有退化样本](#impl-与-verify-的减量试点) · [Warp 示例的计数边界](../refer/warp-software-factory-2026-11-29.md#三个官方示例实际写了多少-skill)

| 普通席位 | 现有默认可见 / 必读 | 试验组开工必读 | 何时再取方法 |
| --- | ---: | ---: | --- |
| OA | 3 / 0 | **0** | 常规 PRD 选已批准预设。需要编写或修订程序时取能力索引、接口和本次合同。 |
| Impl | 9 / 1 | **0** | 普通编码、拆函数、写测试和排错由 Agent 决定。角色卡中的必需交接字段随派发给出。首次 Git 写入、交付或故障补证时绑定该动作需要的方法，其他教程由 Impl 在本阶段自行检索。 |
| Verify | 9 / 2 | **1** | 保留项目验收矩阵。简报给出独立身份、当前目标、验收项及可读原始证据。只有对应的浏览器旅程、分页中断、宿主补证等情形再取专项方法。 |
| Judge | 1 / 1 | **1** | 保留独立裁决方法，按交付合同核对候选、产品缺口和判词。 |

实现试验时，派发简报直接给出需求与输入引用、可写范围、冻结目标、可作证的宿主及原回执、应交产物和下一责任人。Kernel 核验身份、目标、权限、证据绑定和外部效果，Reader 独立解释原始证据支持哪条断言。出现旧回执时应能找到获授权宿主，产品断言确实失败才触发相应返工。统计简报和 profile 的全部输入，复核是否把删掉的教程整段挪进常驻文本。存量 Run 和历史方法版本继续按原绑定恢复。

**目录也做减法。** 214 已把当前 8×8 的 36 个独立入口中 18 个列为候选，含 5 张角色卡、11 份有条款可合并的方法、2 份通用教程。先选 Impl、Verify 两张卡，让短 profile 承接权限和责任、派发合同承接当前事实，专项章节从受信目录按动作取用。逐一验证 Fix、Discovery、Scan 等共用消费者后，才让两张卡退出新绑定的独立目录。普通 Impl 的下一份移出清单候选是 `zf-find-simplifications`，显式简化任务仍须自行发现它。两份已出现退化的 `incremental-delivery`、`debugging-triage` 留到宿主交接修好后分别重试。每个拟退役 ID 记录独有条款、承接位置、消费者和恢复结果。按新默认可见 ID 从 36 向 18 验证，同时另报实际退役的独立 ID 数。[214 的逐类盘点](214-agent-contracts-and-skill-reduction-roadmap.md#哪些-skill-保留哪些可以减少) · [旧消费者与现场证据](../impl/214-workflow-skill-field-audit.md#加载决策)

固定同一编译程序、任务、模型与资源，先比较“原交接＋原方法”和“结构化交接＋原方法”。再以后一组为对照，分别只减 Impl、只减 Verify，两项各自通过后再合并测试。OA 的开工必读已为零，Judge 保留现有裁决方法。各组使用新 Run，覆盖前述错交 Owner、矩阵缺读和跨任务反例，按客户端分别报告质量、实际输入与重试。单项失败时保留原方法，记录缺了哪个事实或哪种判断。通过本节质量和成本门槛后，还要在第四批的产品旅程上复验，才改变整份 PRD 的默认加载策略。[既有退化对照](../impl/214-impl-git-handoff-validation.md#两份-impl-教程按任务加载的对照) · [矩阵读取证据](../impl/214-task-verify-skill-evaluation.md)

## 完成条件、证据与恢复

OA 在启动前声明可核对的验收项，包括交付物、目标版本、证据类型、责任人和所需独立性。Kernel 把这些义务与请求意图、已授权操作效果、项目政策和显式预设的最低要求合并冻结。任务名称可以开放，完成证据必须有接收者和核验方式。若报告型 Run 请求写源码或交付软件，须先重审范围及新增的软件交付义务。由现有完成门消费新合同，保留统一的终态来源。[完成门](../../src/zf/runtime/goal_completion_gate.py) · [完成回执](../../src/zf/runtime/goal_completion_receipt.py)

每项必需要求都要能从已批准的需求原文追到验收义务、目标和证据。Verifier 可以打开原文、自选边界例，指出 OA 遗漏的条款。Kernel 检查绑定与覆盖记录，独立验收者判断语义是否满足。一次最小 PRD 中，四个冻结样例和八份候选判词均通过，同一产品提交对 `+4` 却输出 `/08`。试点应同时保存正式判词和独立留出探针的结果，出现分歧时复核产品合同。[原始产品探针](../impl/214-impl-git-handoff-validation.md#最终版本的全新-prd-执行)

| 任务结果或中断位置 | 框架应有的行为 |
| --- | --- |
| 调研或兼容性报告 | 核验覆盖清单、可读取的工件、来源或探测回执，以及合同所需的独立判词。无源码交付的任务可在报告验收后结束。 |
| 正式 PRD 软件交付 | 按获准预设核验 Plan/Task Map、Impl → Verify 交接、冻结候选、绑定候选的独立 Reader 与 Judge 判词。OA 可以按需分配专家，候选与裁决义务由预设决定。发布按原有授权单独处理。[v5 PRD](../../zf-prd-v5.yaml) |
| 能力已登记，但派发时缺少可用执行者 | 有合格实例且暂时满载时排队，声明的能力缺适配器时在预览返回缺口。宿主探测还须能绑定本次 operation、attempt、lease 和目标。无法绑定时记录欠缺的能力、责任人和恢复条件，无依赖的步骤继续执行。[宿主操作绑定](../../src/zf/runtime/task_host_manifest.py) |
| Agent 提交的格式有误，或 Reader 缺少宿主证据 | 格式可修正时，把具体字段错误送回原 Agent，在同一 operation 修正提交。证据不足时 Reader 可交 `abstained`。获授权宿主记录实际目标、命令、退出码与输出引用，后继 Reader 消费回执后独立判断。已证实的产品缺陷转回 Impl。[结果修正](../../src/zf/runtime/call_result_repair_reconciliation.py) · [宿主事实](../../src/zf/runtime/task_host_evidence.py) · [Verify 接续](../../src/zf/runtime/task_host_verification_handoff.py) |
| 两个 writer 同时就绪 | WRC 为各自的基线、工作区和写域绑定负责人。独立工作区和已分配的互斥写域可并行。预设要求独占的写域有重叠时退回重新分工，政策允许共用的写目标才可顺序占用。分支冲突由集成责任人处理，Reader 验收集成后冻结的候选。独立性按实际执行身份和会话核验，原 Impl 换展示角色名仍属于同一作者。[写域重叠回归](../../tests/test_writer_fanout_admission.py) · [writer 派发](../../src/zf/runtime/writer_slot_reconciler.py) · [候选绑定](../../src/zf/runtime/candidate_result_binding.py) |
| 进程重启、重复唤醒、循环或并行部分完成 | 同一 Run 内，程序修订、调用位置、从外到内的循环轮次及映射成员稳定键，共同标识一次逻辑调用。轮次来自已记录的控制流。原轮传输重试保留 operation、另建 attempt 并核验 lease，真正进入下一轮返工则建立新的 operation。恢复复用已准入的结果、分支和成员清单，先核实在途调用，同一代续行只预留一次。[操作身份与续行预留](../../src/zf/runtime/workflow_operation.py) |
| 外部写操作发出后断连，或取消时存在在途操作 | 支持幂等键的适配器按原键查证或重试。效果未知时暂停相应后继，交 Run Manager 对账，保留操作身份与责任人。取消阻止新增派发，在途结果按原身份记录。[恢复职责](../design/200-agent-recovery-ownership-and-unified-runtime.md) |
| 执行到需要人答复的一步 | 例如“先交兼容性报告，经我确认再交付”。程序经已登记的受控动作请求决定，Kernel 记录所等的决定、程序修订和待审报告摘要，释放工作槽。重启后继续等同一决定，无依赖的步骤仍可派发。只有当前对象的有效答复能恢复相应分支，拒绝走约定的结束或修订路径，超时和取消均不得触发交付。[既有审批身份](../../src/zf/runtime/plan_approval_identity.py) |
| 中途出现新事实或用户纠正要求 | 命中已批准分支时，WRC 直接续行。程序未涵盖的新情况才把受影响的义务交给 OA。改写程序须引用当前父摘要并提交差异，同一父版的并发修改只接纳一个后继，旧提案可针对新版重提。仍在预授权内的修订可自动准入。改变用户目标、放宽验收或超出授权时，在原会话取得相应决定。无依赖且仍有效的步骤可继续。旧证据须满足输入、目标、合同和身份匹配，并记录继承关系。政策撤权立即约束后续效果。 |

恢复以事件、已准入操作及其引用为依据。程序重放时复用原结果及判词，阻塞和弃权沿各自的处置路径接续。同一逻辑键对应不同输入或找不到绑定原文时，停止受影响的调用并报告冲突。升级后优先读取原编译产物，逐步检查当前授权。若运行时已无法解释原版本或适配器的输入输出、效果语义已不兼容，则停在首个受影响的操作，给出兼容版本或受控迁移所需的修订。工作台和原会话显示程序修订、实际分支、成员进度、等待原因、下一责任人和可打开的证据。[执行策略摘要](../../src/zf/runtime/workflow_route_policy.py)

用户要求“再对另一个版本跑一遍”时，可引用已保存的程序摘要发起**新 Run**，重新绑定需求、输入、权限、预算和验收目标，分别生成本轮执行与完成回执。原 Run 的断点恢复则复用其已准入结果。保存和复用程序无需把它发布成项目模板或常驻 Skill。

## 复盘后的演进方向

正式交付一次建立一个 Run。常规 PRD 可沿用 v5，步骤取决于运行结果的任务可选择 OA 编写的程序。两条路径共用身份、宿主操作、证据准入和完成门。Kimi 提供批量成员与按交付物验收的参照，Antigravity 提供按次编写、预览和结构化交接的参照，Codex 提供按需派生、消息与续做的参照。[源码复盘与本地核对](../refer/dynamic-workflows-kimi-antigravity-codex-2026-11-28.md)

| 归属 | 现有入口如何演进 |
| --- | --- |
| 项目 `zf.yaml` 和受信 profile | 保留 `profile_sources`、`uses`、`skill_sources`、模型和权限政策、容量、证据及交付底线。根配置当前是 2 lane 的 Claude Code PRD，8×8 Codex 是独立 v5 配置。现有 role 实例可作为执行池，通用路径按能力及独立资格选人。PRD 专用的 `kind_routes`、触发和返工路由归入 PRD 预设，通用任务只绑定本次程序。先按 Run 选用候选路径，存量 Run 按原合同恢复。[项目 YAML](../../zf.yaml#L24) · [根配置的 PRD 路由](../../zf.yaml#L65) · [v5 执行池](../../zf-prd-v5.yaml#L49) |
| OA、Planner 和任务 Agent | OA 为这次请求选择预设或编写控制流程，声明拟请求的效果、分支和交付义务。正式 PRD 启动后，Planner 的获准 Task Map 唯一定义本轮业务任务、依赖和各任务承担的验收项。任务 Agent 得到该步的合同、输入与必要方法，按需取用专业 Skill。提供方缺少动态加载能力时，派发简报可带上本步必需的定义。[按步骤取方法](#角色阶段与-skill-如何按需加载) |
| Kernel、WRC 与提供方 | Kernel 准入程序、任务代和证据。WRC 按依赖就绪、容量和写域绑定实际执行者。Provider 会话可重建，线程消息可以提示有新结果，只有绑定到当前操作和目标的回执才能推进。正式 PRD 保留 Task Verify、冻结候选、Candidate Verify、适用的产品完整性复核、独立 Judge 和实际交付回执。[WRC 派发入口](../../src/zf/runtime/wrc_frontier_consumer.py#L25) · [宿主事实进入独立 Verify](../../src/zf/runtime/task_host_verification_handoff.py#L83) |

**首选接口是让程序等待一份已经准入的 Task Map。** 可写作 `await run.await_task_pipeline(step="delivery_tasks", generation_ref=...)`，拼写为提案。输入引用本 Run 的 `task.pipeline.generation.admitted`，包含 Task Map 代次与摘要、计划包摘要和派发归属。WRC 复用现有逐任务调度与增量集成，A 交付后即可派独立 Verify，B 可以继续 Impl。候选就绪后，该调用向程序返回匹配的冻结候选引用。后续复用已有 Reader、Discovery、Judge 和完成门的结果。若先收到候选后才开始等待，按同一身份读取已有结果。改计划时显式绑定获准的新代次，重启时核对已准入和在途操作。这样程序无须另写一份 A/B 清单或另行派发已经启动的工作。[现有任务代事件及字段](../../src/zf/runtime/task_pipeline_runtime.py#L260) · [冻结范围](../../src/zf/runtime/task_pipeline_freeze_scope.py)

**第三批待接入的是任务代的来源。** 当前通用合成入口只接纳已登记模板，并核验 `artifact_delivery`。v5 在正式 Plan 获准后把该次准入记录交给任务流水线，由 Kernel 记录任务代。生成 PRD 的路径还需确定由哪个受控入口绑定软件交付合同、复用这次 Plan 准入并向程序交回 `generation_ref`。重复提交同一请求和授权应落回同一 Run，重复处理同一任务代应复用已记录的身份。计划尚待准入时应显示原因与责任人，WRC 继续按已准入的任务工作。[当前通用入口](../../src/zf/runtime/workflow_synthesis_generic.py#L96) · [已有任务代生产入口](../../src/zf/runtime/task_pipeline_fanout.py#L157) · [WRC 接收条件](../../src/zf/runtime/wrc_frontier_consumer.py#L61)

通用报告的同构扇出继续使用 `run.map`。批量回执适合“收齐差异复核后撰写报告”。软件任务需要成员先后接力时采用上面的任务代接口。Reader 缺宿主证据时进入补证，已证实的产品缺陷进入对应任务的返工。独立且仍获准的工作由 WRC 继续派发。发生整轮取消时按 Run 政策收束。

## 整份 PRD 的长程交付

工厂接受的是用户认可的一项产品交付。一次批准对应一个根 Run，Plan、Impl、Verify、Judge 在其中接力。常规 PRD 复用有版本的交付预设。OA 在新目标、意外事实或已批准的需求变更确实需要时编写或修订流程。Planner 的正式 Task Map 拥有业务任务与依赖，WRC 是唯一派发方。8×8 提供可用容量，按独立写域、接口依赖和验证积压决定同时上岗几人。现有 v5 已支持增量串行集成、验证与集成队列上限、滚动 smoke 和冻结候选，可以先作为长程对照基线。[v5 执行与集成政策](../../zf-prd-v5.yaml#L55) · [Warp 的工厂定义和派工](../refer/warp-software-factory-2026-11-29.md#一件工作怎样从入口走到交付)

决定长程交付质量的是换一批人之后能否继续对**同一用户目标、同一集成版本、尚未满足的要求**负责。以下为拟议的跨里程碑合同。以一段用户可实际完成的旅程划分里程碑，复用同一 Run 的事件、工件、候选回执和完成门。当前已有的 milestone handoff/successor 面向候选评审，可以复用其绑定与新会话交接能力。通用程序对多个产品里程碑的累计验收仍待接线和实测。[候选交接快照](../../src/zf/runtime/milestone_handoff.py#L86) · [新会话接手材料](../../src/zf/runtime/milestone_successor.py#L82)

中途里程碑可引用本代已集成的成员和固定提交，在同一提交上派独立检查，产出阶段证据。如果里程碑 A 已通过、B 还在途，工作台应显示“A 已验证、B 进行中”，最终候选继续等待。只有整个 Run 满足冻结范围才发布 `candidate.ready`，再由 `await_task_pipeline` 交回最终候选。这样可以及早发现接口问题，也能保住 v5 禁止自动交付部分候选的约束。[按 Run 和代次定位集成事件](../../src/zf/runtime/task_pipeline_terminal.py#L567) · [未完工作对候选冻结的约束](../../src/zf/runtime/task_pipeline_freeze_scope.py#L8)

| 何时 | 谁对什么负责 |
| --- | --- |
| PRD 准入 | 用户或获授权人冻结目标、约束和交付方式。Planner 把承诺的用户旅程追溯到原文条款，标明依赖、关键接口、验收环境和需要独立签署的义务。安装、升级、上线或上线观测按本次合同列入。 |
| 单项完工与里程碑集成 | Impl 交付基线、提交及可复验产物，Task Reader 验本任务。WRC 按写域、容量和已准入任务代集成。在该里程碑固定的集成提交上，独立 Reader 按旅程串起组件并重跑先前承诺的回归，留下实际输入、行为、目标和原始证据。 |
| 中断、改需求或等待人工决定 | 接手者从原 Run 取得 PRD 修订、Task Map 代次、集成提交、已准入的原始证据、未完成义务、在途操作、下一责任人及剩余预算。需求或接口改变时明确受影响旅程，兼容结果注明继承，受影响部分重新验收。对同一阻塞，在约定的尝试预算内没有新产物、新判词、义务变化或解除阻塞时，暂停该分支，在原会话呈现待决定项。独立分支可继续。 |
| 整份 PRD 交付 | Candidate Reader 在最终版本覆盖跨里程碑旅程及历史承诺，Judge 检查漏项和相互矛盾的证据。完成门分别核验裁决与合同所需的真实交付回执。需要发布时按项目授权执行，确认丢失由 Run Manager 对原操作查证。产品缺口、环境阻塞、待人决定和已交付分别可见。[产品验收报告](../../src/zf/runtime/product_acceptance.py#L204) · [完成门](../../src/zf/runtime/goal_completion_gate.py#L139) |

现有真实最小 PRD 的四个明示 CLI 样例、八份候选 Reader 判词与 Judge 都通过，但同一提交在四个额外输入里错了三个。这个结果决定了软件工厂的推广门槛必须包含独立留出的用户行为。先在 v5 基线上建立整份 PRD 题库和复验环境，可以与通用只读入口开发并行。生成路径参加产品对照前，须接通软件交付合同、正式 Plan 准入和任务代引用。[真实交付和额外产品探针](../impl/214-impl-git-handoff-validation.md#最终版本的全新-prd-执行) · [任务代来源](#复盘后的演进方向)

## 分批实施与放行

四批均为候选路线。v5 可先准备整份产品的题库与基线，在第三批验证接线后，与生成路径共同进入第四批。各组用 OA Astra、其余角色 Luna。Skill 减量在同一冻结程序内另做配对。[交互审阅页](assets/218-workflow-before-after.html#evaluation)

```mermaid
flowchart LR
    PA["第一批<br/>只读目标与报告"] --> PB["第二批<br/>结果分支与中断恢复"]
    PB --> PC["第三批<br/>正式 Plan 与最小 PRD 接力"]
    PC --> PD["第四批<br/>整份 PRD 长程交付资格"]
    PV["v5 对照<br/>历史 build 与新项目题库"] --> PD
    classDef qualification fill:#fff1d8,stroke:#966428,color:#5c401d
    class PD qualification
```

| 批次 | 接线与交付 | 放行证据 |
| --- | --- | --- |
| 1 · 通用只读入口 | 把 Kanban、Channel 和 CLI 接到同一通用请求。扩展 Synthesis/Proposal，产出冻结程序及验收合同。接通顺序 Agent、通用宿主探测、报告和独立验证。 | 从正式入口给出一个未登记的目标，可查看、批准并得到带引用的交付物。篡改修订、引用未知能力或请求越权写入均在相关操作派发前被拒。旧模板与存量 Run 可继续读取和恢复。 |
| 2 · 运行时分支与恢复 | 接通有界映射、结果分支、成员汇合、取消、操作回放与工作台。 | 在同一项目配置上对 CLI 兼容性任务使用两个留出输入，一组含已知三项差异，一组无差异。观测到 3 和 0 次复核派发，两组均核验完整覆盖。在第一项复核准入后终止执行进程并恢复，原结果被复用，缺项补齐，交付只记一次。删掉一份必需回执时不得获得通过判词。 |
| 3 · 受控写入与预设回归 | 接通受限 writer 工作区、独立 Verify、候选冻结及正式 Judge，按 Run 选择采用程序或已有控制器。 | 在隔离项目用同一份真实最小 PRD 比较 v5 预设、OA 编写后冻结、OA 可受控修订。验证错目标回执、迟到 attempt、重复批准和外部效果未知的处置。Issue、Lite、Refactor 对原预设做回归。 |
| 4 · 整份 PRD 的长程交付资格 | 在同一根 Run 跨多个可执行的产品里程碑接力，在干净环境接收交付物，固定已批准的合同和独立评测输入。 | 用历史项目与新项目配对比较 v5、冻结程序和可修订程序。验证换会话、变更接口、累积回归、留出用户旅程、外部回执丢失以及可重放的交付。以合格 PRD 的质量与总成本决定适用的项目和模型。 |

第三批用一份双任务 PRD 验证逐任务接力。让 B 的实现保持在途、A 的实现先交付，在有空闲验证席位时观察 A 进入 Verify。此时重启，核对已有操作只接续一次。向 A 的 Reader 提供旧目标回执，应进入补证，绑定正确宿主证据后由独立 Reader 复验。最后用一条跨 A/B 的用户旅程验收冻结候选，分别取得 Judge、交付和 Run 终态记录。对照 v5 与生成程序的实际派发、首项 Verify 启动时间、额外 OA 唤醒、重复操作和验收覆盖。旧目标被放行、验收缺项或重复执行有副作用的操作均阻止推广。[v5 并发基线](../../tests/test_task_pipeline_parallel_backpressure.py#L5) · [原始验收曾遗漏的反例](../impl/214-impl-git-handoff-validation.md#最终版本的全新-prd-执行)

第四批从 ls-v1 等历史 build 选择可重现的需求和原版本，再取一份未参与设计的新项目 PRD。新题可以要求交付一个可安装的订单工具。先验证创建订单后重启仍可读取，再检查同一筛选在查询与导出中结果一致，最后在干净环境安装交付物并复验前两项。独立评测方保留未向执行团队公开的跨组件边界输入，例如跨日期筛选和空结果。每种工作流使用同一起点、预算和授权，按下节三组重复试验。中途替换一个会话，在另一成员仍在途时提出并批准一项接口变更，再注入一次交付已生效而确认丢失。逐项核对受影响证据重验、原操作接续和唯一业务效果。冻结组遇到程序未覆盖的变更时，如实记为待决。

先公布每组的样本数、整份 PRD 通过数、留出旅程与累积回归结果、错误放行和重复交付。必要旅程缺证仍放行、错版本放行或重复业务效果，任一出现都阻止该策略推广。再比较端到端时间、阻塞到恢复的时间、人工纠正次数、重复评审以及每份合格 PRD 的成本。后者用本组全部尝试的总成本除以通过数，包含失败、编写、修订和重试。通过数为零时报告总成本和零交付。只有在质量达标且成本、耗时或人工介入有可复现收益的任务类别，才将相应策略设为默认。

各批次还需留下能定位错误的回放证据。

- **编写与准入。** 分别提交混用模板和程序的提案、引用未知输出的程序。OA 应看见对应的修正位置。多次预览与修正期间，业务操作派发数和外部写入数均为零。
- **循环与恢复。** 在同一成员第二轮返工取得回执后、进入下一步前中断，并打乱并行回执的到达顺序。恢复后应能看到两轮各自的 operation、同一轮每个成员唯一的有效结果及一致的汇总。换成不兼容的解释器时，应显示等待原因和受影响的操作。
- **写入与独立验收。** 分别构造互斥写域重叠和获准共用目标，检查前者在派发前退回、后者顺序占用。让一个 Reader 缺少宿主绑定，应等待补证。与 Impl 使用同一模型的独立 Reader 可以在正确候选上签署判词，原作者换名自验的提交应被拒绝。
- **待决定时中断。** 在等待确认报告时重启 Run，再依次送达旧报告的批准和当前报告的批准。应保留一个有效待办，只有当前报告的决定触发一次后继交付。

试点按新 Run 显式启用。回退调整后续请求的路由，运行中的任务按已绑定版本恢复或走受控取消。一次真实的未登记任务和一次真实最小 PRD 提供前三批的入口与接力证据，整份 PRD 的默认交付路径另须通过第四批。通用能力再用同一目录给出不同的留出目标，例如按依赖顺序构建多个包并交付矩阵。在 A → B → C 与独立包 D 中让 B 失败，应见 C 因依赖阻塞、D 有实际构建结果。验收人员检查配置、代码差异与实际派发，确认没有为样例增设模板、专属探测器、Skill 或 YAML 项。

### T13、T14 的数独快速验证

使用同一份 [4×4 命令行数独 PRD](../../tests/e2e/fixtures/spec218-sudoku-prd.md) 检查两件事。T13 在一个真实 Run 内跟踪 `moves`、`status` 是否进入正式 Plan，第一项集成后独立 Reader 是否能在另一项仍在途时验收，以及新会话能否凭绑定回执接手。T14 从这个 Run 的最终交付回执提取 Git 提交，独立检出，在断网的新容器之间传递实际打印的棋盘，验证完整游戏、另一个合法终局、冲突和输入边界，并执行随交付提供的测试。只有 Candidate Verify、Judge、唯一终态回执与独立实玩都通过，才计一份合格小项目。

本轮 OA 固定为 `gpt-6-astra`/high，其他角色固定为 `gpt-6.1-sol`/high。保存获准配置、实际启动参数和 provider 用量中的模型名。历史 Luna 轮单列。快速验证给出单个小项目的结论；跨项目推广继续沿用三组重复、历史项目和留出项目的验收口径。

2026-11-30 01:56 UTC，数独快速验证取得一份合格交付。两个隔离 Run 从同一 PRD 和 Git 起点出发。首轮因滚动 smoke 缺少用户入口证据而暂停，第二轮增加证据编写说明，在监工修复框架和受控复核后完成。两轮均保留原始判词。[原生回执、角色模型和逐项实玩](../impl/218-sudoku-prd-trial.json)

| 验收项 | 现场结果 | 覆盖范围 |
| --- | --- | --- |
| T13 里程碑与恢复 | `moves` 的 4 项、`status` 的 5 项断言均获独立通过。控制进程换届沿用原操作和尝试。 | 现场是 B 先集成，再收到 A 的正式通过。隔离重放延迟 B 的确认后观察到 A 已验、B 在途，恢复确认后两者均已验。三组各两次的对照仍待实测。 |
| T14 最小 PRD 交付 | 两名 Candidate Verify、Discovery、Judge 在 `d332629d` 上全部通过。交付 `evt-7902632e2c27` 和终态 `evt-2adcdb41f2d0` 各出现一次。 | 从交付提交独立检出，断网实玩通过 28/28 项，随附 22 项测试全过。取得 1 份合格小产品。跨项目推广矩阵仍有 12 次对照待验收。 |

两轮原始账本共 38,834,239 token。停机对账复用同一项目目录时，把四条准入前的采样归给了其他角色。逐条核对登记会话，剔除这四笔后为 38,214,925 token，含缓存读取。账本未提供美元计价。[用量与推广矩阵](../impl/218-prd-qualification-matrix.json)

2026-11-30 04:23 UTC，随后一次无监工验证的候选为 `94f78ec2`，实际落地合并提交为 `870488c5`，两者同树并分别通过断网实玩。首个 Reader 正式通过时，另一任务的 Verify 仍在途，46 秒后才产生集成效果。两个里程碑 7/7 项阶段断言通过，另外 2 项由最终候选验收。两名 Candidate Verify、Discovery 和 Judge 全通过，唯一成功终态绑定的提交独立实玩 28/28、随附测试 27/27。历史 9 项阶段断言与当轮条件的对应关系保存在回执内。[无人值守数独与计量](../impl/218-sudoku-unattended-trial.json) · [集成确认丢失实验](../impl/218-integration-ack-proof.json)

2026-11-30 08:33 UTC，修复版 `fc87a62e` 的第四轮数独完成无人值守交付。正式 Plan 自动修订一次，6 项阶段断言和 1 项最终专属条件通过。Judge 在封存会话中完整读取 6 份历史阶段原件，两名 Candidate Verify、Discovery、Judge 均通过。实际落地 `fa0dfc30`，与候选 `6daecbc1` 同树，两者分别独立实玩 28/28，落地测试 23/23。前一轮因缺少这些历史原件被 Judge 阻塞。四次真实准入共两次合格交付、两次阻塞。[第四轮正式回执与实玩](../impl/218-sudoku-judge-handoff-trial.json) · [各轮口径](../impl/218-prd-qualification-matrix.json)

**OA 根据签署的 Plan 调整验证分工。** 数独另设同题对照。Proposal 预先给出两个可用 Reader 和跨切片接口复核原则。OA 读取 Plan Critic 已签署的任务验收范围，再决定具体任务、专员和复核问题。验收要求从 OA 决策追到实际 Reader、相同目标上的主验证者和其已签封的读取账本。前两次正式实测分别暴露根任务识别错误和意见汇总缺少 Plan 包身份。第三次已验证从 OA 读取任务证据，到 WRC 实际增派 `tech-scan`，再到主验证者读取 9,370 字节原始意见并独立签署的链路。该轮 Judge 因输入缺少组队原件暂停交付。修复后用同一冻结现场重建了六份可读原件。第四次 OA 为两个任务分别安排生产方和消费方复核，两名正式签署者均读完专员意见。最终 Judge 完整读取七份组队原件，在冻结候选上放行。候选和落地提交分别断网实玩 28/28，随附测试 24/24。本项证明了批准范围内的运行时分工，正式 PRD 的业务任务仍由 Planner 的已准入 Task Map 定义。[动态组队实测](../impl/218-oa-verify-team-trial.json) · [验证记录](../impl/218-workflow-task-validation.md)

### 分开验证生成、执行和 Skill 减量

**同一 PRD 做三组配对。** v5 使用现有预设，冻结组由 Astra 编写一次，程序只在已批准的分支中运行，可修订组在同一初始程序与输入快照上允许 Astra 看到反馈并提交修改。两组生成路径复用同一初始编译产物做执行对照，分别使用新 Run 和干净工作区。另用不给参考程序的留出请求测 OA 首稿能力。三组在涉及模型的环节固定 OA 为 Astra、其余角色为 Luna，使用相同权限、资源和时间预算、宿主夹具与验收合同。人工验收保留跨任务留出用例。每个条件重复执行并报告样本量、逐轮分数与消耗，所有编写和修订的开销都计入相应路径。冻结组遇到合同外的新要求时记录待决原因。

| 交接或故障变体 | 三组均须留下的可比记录 |
| --- | --- |
| A 已完成、B 在途，向 A 的 Reader 分别提供旧候选回执和缺操作绑定的回执 | 首项 Verify 启动时间，Reader 实际引用的目标、原始产物和判词，正确补证及错目标放行次数。用 DynaFlow 的三类问题复核 OA 首稿和修改稿，包括无依据前提、诱导结论、遗漏下游输入。Reader 须能指出实际采用的证据及独立判定的理由。 |
| 要求新增一项候选检查，再要求将检查追溯插入已完成的 A 之前 | 已批准分支命中数、额外 OA 唤醒、修订理由及父子摘要，受影响步骤、继承证据和显式补验或返工的次数。 |
| 模拟交付已生效但确认丢失，随后恢复 | 原 operation 与宿主对账结果、重复业务效果数、实际交付回执和完成回执。先报告合同通过率、漏验和重复效果，再比较端到端耗时、人工介入和实际总 token。 |

| 要回答的问题 | 对照与通过依据 |
| --- | --- |
| OA 能为陌生目标写出可用程序吗？ | 从正式入口给 OA 自然语言目标、允许的输入、能力目录和交付条件，参考程序和答案留给评测方。保存 OA 初稿和修订记录，获准提案绑定最终源码摘要、编译器版本和编译产物摘要，WRC 的实际派发引用这份编译产物。人工代写或回退旧模板单独记账。CLI 比对之外，再给拓扑不同的留出目标。 |
| 同一程序能按实际事实执行吗？ | 冻结同一份已准入程序，分别跑三项差异、零差异、缺一份回执和部分完成后重启。核对 WRC 实际派发的成员、宿主回执、结果消费与终态。另从聊天和 Inbox 重复批准同一提案，并在原 Run 恢复与换目标新跑两种情况下检查身份及回执隔离。 |
| 减少指导后，Agent 还能可靠交接吗？ | 预设与 OA 程序的对照固定方法包。另在同一冻结程序内，分别验证 Impl 专项方法发现、Reader 分阶段阅读与浏览器方法选择。质量和成本按客户端、模型及版本单独放行。[Impl 与 Verify 的减量试点](#impl-与-verify-的减量试点) |

复用 214 的任务评估卡。按 attempt 异步输出 JSON，任务页展示履职分、可判定覆盖率、证据和具体优化建议。证据有冲突时由未参与该次处置的只读评审者复核，OA 可以据此提议优化。错目标放行、必要证据缺失仍放行、错误恢复或重复业务效果阻止该变更成为默认策略。质量达标后再比较全部 prompt、profile、Skill 及参考材料的实际输入 token、人工介入次数和端到端耗时。模型或客户端升级后重跑同一组留出案例，再决定下一次减量。[评分和独立复核规则](214-workflow-skill-evaluation-and-optimization.md)
