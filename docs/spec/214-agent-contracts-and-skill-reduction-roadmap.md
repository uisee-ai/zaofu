# ZaoFu 下一阶段演进方向

**减少独立 Skill，让 Agent 自主选择工作方法，由框架保证每次调用的输入可追溯、输出可验收、失败可恢复。** 一项 Skill 值得独立保留，需要说清谁在什么场景使用它、它提供了什么独有知识、撤掉后会损失哪项能力。通用实现、调试、测试设计由 Agent 根据任务决定。任务合同明确规定的验收步骤依然要完成。

本路线以 2026-11-27 试验工作树 `83d37dc3` 的 v5 配置为基线。第一项改动聚焦 **Impl → Verify 的 Git 证据交接**。先验证一个完整交接，再把方法推广到规划、Kanban 和 Channel。[当前默认配置](../../zf-prd-v5.yaml) · [前轮实测](../impl/214-skill-simplification-rollout.md)

## 四个核心结论

1. **每次派发，Agent 最少需要收到什么？** 框架在阶段卡中给出任务目标与验收条件、允许操作的范围、当前版本、必读材料及其读取入口，以及结果格式、提交入口和受阻时的报告方式。Impl 收到工作基线，Verify 收到待验的冻结提交。必需输入缺失时要能指出缺哪一项、由谁提供。恢复时复用本次操作绑定的合同并核验版本。[阶段卡](../../src/zf/runtime/task_pipeline_briefing.py) · [操作绑定](../../src/zf/runtime/workflow_operation.py) · [交接签收](../../src/zf/runtime/task_handoff_receipt.py)
2. **哪些字段由框架填写，哪些由 Agent 判断？** 框架绑定 operation、attempt、lease 和预期目标。执行工具或宿主记录实际执行的目标、退出码与输出引用。Impl 说明交付内容与已知缺口，Verify 对照预期目标和实际回执，逐项判断验收条件是否满足，Judge 独立作最终裁决。[生产结果提交](../../src/zf/runtime/result_submit.py) · [宿主事实校验](../../src/zf/runtime/task_host_evidence.py)
3. **哪些方法由 Agent 自选？** 普通编码、调试、任务拆解和测试设计交给 Agent。Prompt 给当次目标与材料，角色 profile 说明职责和授权边界，Skill 保留项目特有方法、独立验收合同和可复用的专项操作。按需 Skill 的阅读记录用于分析行为，决定是否保留时检查交付质量、下游能否接手，以及 prompt、profile 和参考资料的总成本。[分角色试验](../impl/214-skill-simplification-rollout.md)
4. **失败后谁处理，从哪里继续？** 提交格式有误，由原 Agent 在同一 operation 内修正。缺少必要宿主回执，由获授权的执行方补证，Reader 取得绑定当前目标的回执后继续独立验证。证据确认产品缺陷时，由 Impl 按发现返工，再交 Verify。过期结果由 Kernel 拦截，重复提交只允许一次有效推进。中断后按冻结合同和最近已确认的交接状态恢复。[格式修复](../../tests/test_call_result_repair_reconciliation.py) · [宿主补证与接力](../../tests/test_task_host_verification_handoff.py) · [重试与幂等](../../tests/test_workflow_operation.py)

普通 Kanban 或 Channel 对话可以自由表达。回复一旦形成正式提案、审批或 Workflow 启动请求，就按对应身份和版本验收。OA 提出业务处置建议，Kernel 执行获准的状态变化。[Kanban 执行门控](../../src/zf/runtime/kanban_proposals.py)

## 哪些 Skill 保留，哪些可以减少

| 决定 | 全库规范 ID | 8×8 当前可见 ID | 处置 |
|---|---:|---:|---|
| 保留独立合同 | 2 | 2 | `zf-project-adapter-matrix-enrichment` 保留适用角色的验收矩阵，`zf-goal-closure-judge-contract` 保留最终 Judge 的独立裁决。 |
| 保留按需和专项入口 | 51 | 16 | 全库有 13 个任务方法、38 个专项方法。按项目、阶段或明确意图启用，例如正式 Task Map、完工交接、浏览器验收和授权自修复。 |
| 保留兼容入口 | 6 | 0 | 已确认 CLI、旧控制器或其他方法仍有调用，保留原 ID 和实现。 |
| 角色职责迁入短 profile 的候选 | 5 | 5 | Planner、Critic、Impl、Verify、OA 的职责有明确归属。逐角色验证权限、交接和弃权语义后，再撤独立入口。 |
| 合并独有条款的候选 | 18 | 11 | 指定一个承接合同或参考页，处理声明依赖和正文引用。优先合并 `git-evidence` 的交接条款。 |
| 通用教程撤减候选 | 2 | 2 | `incremental-delivery`、`debugging-triage` 分别试验。专项修复任务仍显式引用 `debugging-triage`。 |
| **合计** | **84** | **36** | **全库 25 个减项候选，当前 8×8 涉及 18 个。** |

全库的 84 个规范 ID 来自 `skills/` 的 74 项和 `yoke/` 的 10 项。其中 53 个建议独立保留，另有 6 个兼容入口和 25 个减项候选。36 是 29 个角色可见 ID 的并集，其中 6 个至少在一个角色必读。上表的两份合同之外，Planner、Critic、Impl、Verify 当前使用的四份角色说明仍有必读绑定。前轮已使 `zf-harness-state-sync` 退出 8×8 默认索引，37 降到 36。OA 手册降为按需后仍计入 36。逐项原始建议和后续兼容决定以两份记录对读。[84 项逐项去向](214-skill-simplification-proposal.md#附录84-项逐项去向) · [六个旧 ID 的消费者](../impl/214-skill-simplification-rollout.md#六个旧-id-的去向) · [专项修复任务绑定](../../src/zf/core/self_eval/backlog.py)

每轮分别统计仓库规范 ID 数、默认配置可见的不同 ID 数和各角色必读数。另记正文实际读取和包含修正重试的总输入。减少必读、撤出默认索引、退役规范 ID 分别记账。18 项全部通过验证时，8×8 的独立入口才会从 36 收敛到 18。

## 第一个可交付的改动

**合并 `git-evidence` 与 `zf-harness-done-contract` 的重复入口。** 生产角色解析显示，两项都通过开发者角色说明出现在 8 个 Impl lane。首次写 Git 引用前已经需要知道可写范围、并行提交保护和 `remote_policy`。完工时才需要把 `task_ref`、实际提交和自查证据交给 Verify。前一组规则须在首次写入前可得，后一组归入完工交接合同。操作员的提交发布入口继续承接其独有职责。[开发者角色说明](../../skills/zf-yoke-dev-worker-role-context/SKILL.md) · [Git 证据方法](../../yoke/git-evidence/SKILL.md) · [完工交接合同](../../skills/zf-harness-done-contract/SKILL.md) · [操作员发布入口](../../skills/zf-harness-commit-push/SKILL.md)

隔离解析只调整开发者角色的一条依赖，29 个角色中恰有 8 个 Impl 发生变化。下表是静态结果，业务交付效果仍待配对验证。

| 指标 | 现行 | 候选静态结果 |
|---|---:|---:|
| 单个 Impl 可见 ID | 9 | 8 |
| 8×8 可见的不同 ID | 36 | 35 |
| 各角色可见入口数之和 | 222 | 214 |
| 至少一个角色必读的不同 ID | 6 | 6 |

1. **先固定交接基线。** 用生产提交与准入路径重放正确提交、另一个提交的回执、缺少宿主回执、真实产品缺陷、重复提交和中断恢复。以 Verify 能否取得正确材料并作出正确处置为终点。已有的 Verify 草稿预填 `passed`，带命令的样例也预填退出码 0。若试验由 Agent 显式填写判词，先单独对照并固定结果合同，再做 Skill 合并实验。[Verify 草稿](../../src/zf/runtime/task_pipeline_briefing.py) · [结果准入](../../src/zf/runtime/typed_result_admission.py) · [宿主接力用例](../../tests/test_task_host_verification_handoff.py)
2. **再单独试合并。** 两组使用相同模型、任务、工具、输出合同和证据。候选组只改 Git 规则的承接位置和独立入口。核对角色依赖、正文引用、项目显式绑定、Provider 分发与旧包重放。更新到的 Skill 指令及参考正文使用英语，用户交付语言沿用任务要求。
3. **按结果逐项发布。** 先决定 `git-evidence` 能否退出新配置，再分别试两份通用教程。取普通构建和真实故障分诊对照，保留显式修复任务的专项入口。随后评估 Planner 的 `grill`、`vertical-slicing` 与 Task Map 的重复条款。Verify 矩阵和最终 Judge 合同继续保留。Kanban、Channel 分别在 PRD 预览、去重、交叉评审和正式启动等适用入口复验。[历史 8×8 与 ls-v1](../impl/214-workflow-skill-field-audit.md) · [各入口既有结果](../impl/214-kanban-channel-workflow-skills.md)

## 怎样决定采纳

- **样本与模型。** 从 8×8 和 `ls-v1` 选普通、失败和恢复案例，另留一个未参与调优的小项目验证通用性。按现有评估规则冻结输入与判据，分开选择集和留出集。OA 用 `gpt-6-astra`，其他角色用 `gpt-6-luna`。记录实际模型、Provider 和客户端版本，Codex 与 Claude Code 分别报告。
- **交接质量。** 用生产准入和下游消费评分，记录首次接手、修正后接手、误放行、误阻塞和实际产品结果。错目标获准、缺必要证据获准、重复副作用或旧包失去恢复能力，任一发生即保留现行配置。按需方法的阅读记录用来解释结果，合同明确要求的读取另行核验。
- **成本和决策。** 结构合并要逐项记录退出的 ID、承接者、旧调用方和下游验收结果。改变默认加载时，沿用 214 的采纳门槛，选择集和留出集分别至少节省 5% 输入且无关键回归，同时公布时延与修正次数。业务含义存疑时由本次处置之外的独立只读评审者复核。采纳只作用于新绑定，历史尝试沿用原合同和 Skill 包。模型、客户端或合同升级后重跑同一组案例，再决定哪些指导仍值得保留。[任务评分与配对规则](214-workflow-skill-evaluation-and-optimization.md) · [Verify 留出集结果](../impl/214-task-verify-skill-evaluation.md)

首轮交付物包括一张 Impl → Verify 字段责任表、一组有正反例和恢复场景的可重放任务，以及 `git-evidence` 的保留或合并决定。SkillEvaluator 的兼容性检查、重叠检测和有无 Skill 的对照可帮助挑选候选，ZaoFu 的正式结果提交与下游接手记录用于验收。[NVIDIA SkillEvaluator](https://github.com/NVIDIA/SkillEvaluator)

这条路线吸收了 Orca 的短入口和版本匹配指南、T3 Code 对普通编码使用原生 Agent 的做法，以及 Paseo 允许直接通过工具完成交接的设计。LoopX 的当前任务合同与 LoopForge 的下游产物交付，则用于检验框架是否已经给了接手者足够的输入。ZaoFu 的保留数量最终由自己的交接质量和项目证据决定。[Orca](https://github.com/stablyai/orca/blob/75627d50329bdd9a031152de6d3836b82527dd44/skills/orchestration/SKILL.md) · [T3 Code](https://github.com/pingdotgg/t3code/blob/1cb7c46eac3a2914d613641f4b98c4669bef36b9/packages/provider-core/src/server/orchestrationInstructions.ts) · [Paseo](https://github.com/getpaseo/paseo/blob/dbba977ab85739f9ed76dbc10cca5265d6df2ade/public-docs/skills.md) · [LoopX](https://github.com/loopx-project/loopx/blob/00ef1c79ae5dfed0dfc4681968ee12369b510345/skills/loopx-project/SKILL.md) · [LoopForge](https://github.com/Tencent/LoopForge/blob/d58a85ad03635e832146916cec374b5673b76987/internal/engine/node_outputs.go)

## v5 首轮实施与验收

生产模板在 `PrdFlow.spec.roleDefaults` 为生成的角色指定 `gpt-6-luna`。显式声明的六个协作角色也绑定 Luna，OA 的配置和常驻角色都绑定 `gpt-6-astra`。启动与恢复均传递明确的模型参数。8 个开发 lane 各自只有一份必读角色说明，完工方法通过依赖按需提供。独立 Verify、宿主事实与 Judge 继续沿用现有准入路径。最小 PRD 的首跑暴露了一个派发前置条件。框架应在 Plan 阶段给出候选 Reader 的实际座位，并在冻结前验证所选座位和输入选择器，使 Planner 能在当前合同中修正错误。[生产 YAML](../../zf-prd-v5.yaml) · [解析与派发测试](../../tests/test_prd_v5_config.py)

| Impl → Verify 交接项 | 产生者 | 接手者如何使用 |
|---|---|---|
| 任务、operation、attempt、lease、允许写域、合同摘要及预期目标 | Kernel 在派发时绑定 | Impl 和 Verify 分别核对自己的派发。重试读取当前身份，宿主旧回执保留原始出处。 |
| 工作区、实际 HEAD、提交可达性及交付的 task ref | Impl 在授权工作区提交，宿主观察，框架发布 task ref | Verify 在绑定提交上验证。脏工作区或新的 HEAD 不能沿用先前提交的成功收据。 |
| 实际命令、执行者、源码版本、退出码、输出引用及摘要 | 执行工具或获授权宿主记录 | Reader 消费该回执并核对目标、命令与来源。签名、可读输出及匹配的目标支撑具体执行事实。 |
| 已交付的功能、本阶段 AC 自查、残余风险与返工映射 | Impl 在当前结果合同内填写 | Verify 可以复用合同允许的执行证据，独立决定 AC 判词。失败应能归属到受影响的目标、命令和责任人。 |
| 独立判词、恢复与终态 | Verify 与 Judge 分别给语义判词，Run Manager 协调恢复，Kernel 执行合法状态变化 | 证据缺失或错绑走取证或有界恢复。真实产品失败按验收归属返工。对已准入的同一结果按原记录幂等接续。 |

候选 Reader 可以补充原始样例遗漏的产品反例。OA 判定产品合同不变并选择后继任务时，Kernel 要核对前代 Task Map、基线提交、复制的任务行及原验收合同。验收 ID、语义断言、Reader 座位和读取权限由原合同确定。当前任务 ID 则应随已验证的替代关系同步到所有权字段、候选验收分配和跨任务检查，并保留前代工件与摘要用于审计。[验收合同继承](../../src/zf/runtime/plan_acceptance_rework.py)

首轮配对使用当前英语角色说明与完工合同构造分立入口对照，以隔离语言变化。保留六个预先固定的决策用例并记录错误输出、输入量、耗时和实际读取。历史生产包、复用 lane 和显式旧 ID 另经真实解析与冻结包回放检验。小项目通过本地 CLI 正式点火，收集真实 Provider 回执和实际候选结果。[配对用例](../../tests/fixtures/skill-loading/impl-git-handoff.json) · [回放与验收结果](../impl/214-impl-git-handoff-validation.md)

首轮处置已按留出门槛落地。工作树的 v5 默认保留分立 Git 方法，全流程仍可见 36 项，每个 Impl lane 可见 9 项，其中角色卡必读，其余按需。35 项合并包通过评估器显式构造。两个包都与真实确认轮的逐项摘要相符，后续变更可以在同一输入上重测。[默认加载与实验隔离测试](../../tests/test_prd_v5_impl_skill_loading.py)

后续评估分别记录每个角色可见的 Skill 数、实际打开的正文、启动的 Reader 数和它们验证的不同输入。真实单任务 PRD 显式分配时派发 1 个 Reader，省略分配时按模板派发 8 个。8 个 Reader 和最终 Judge 都通过了四个冻结样例，同一提交在额外的带加号与前导零输入上出现错误。对开放输入域，应从需求选取未暴露的边界例检查交付物，并将结果与正式判词并列保存。这样才能看出精简指导后，Agent 的独立验证有没有退化。[真实验收与反例](../impl/214-impl-git-handoff-validation.md)

## 按任务和阶段加载

v5 的 Task Pipeline 在派发前合并角色方法、阶段池方法、所选 worker profile 方法及 Task Map 中的 `skills_required`，再展开依赖。阶段简报发布名字、适用条件与读取入口。标为必读的条目随阶段产生读义务，其他正文由 Agent 按任务读取。当前 `skills_required` 属于整项任务，Impl 和 Task Verify 都会收到；已有 CLI 可以查看当前配置的方法及健康状态。[派发实现](../../src/zf/runtime/task_pipeline_runtime.py#L725) · [简报渲染](../../src/zf/runtime/skill_briefing.py) · [Skills CLI](../../src/zf/cli/skills.py)

希望减少的是每次派发需要看到和读取的内容。项目方法仍可登记在目录中。演进顺序如下。

| 何时选择 | 谁决定 | 适用范围 |
|---|---|---|
| 派发前固定 | Kernel 绑定权限、目标、证据格式、独立验证和恢复身份；角色履职所需的必读合同随阶段固定 | 每次交接都应得到同一版本的义务与材料。 |
| 派发时按任务补入 | Planner 在 Task Map 声明该任务共用的方法，阶段池为该阶段提供方法 | 整项任务都要用的方法可以走已有字段。仅某个任务的 Impl 需要、Verify 无需看到的方法，还需能表达任务与阶段两者的交集。 |
| 执行中临时取用 | Agent 遇到实际故障或专项请求后，从当前阶段允许的目录查找和读取 | 此项属于后续设计。应记录 operation、方法版本、摘要与读取原因，恢复时沿用已绑定版本。一般调试与试解先交给模型。 |

下一批从常驻清单撤出的候选需要同时覆盖普通交付、提前声明的专项、执行中意外故障及宿主补证。按派发分别数可见 ID、正文实际读取、隐含的跨阶段新增项和下游误处置。2026-11-28 的四组试验已覆盖两份 Impl 教程。双撤组能将普通任务的 Impl 索引从 9 降到 7，但两次将错提交回执交回原负责人，影响下游恢复。正式默认保留 36 项，34 项仅是此候选在无额外任务声明时的配置并集。[分组数据与反例](../impl/214-impl-git-handoff-validation.md#两份-impl-教程按任务加载的对照)
