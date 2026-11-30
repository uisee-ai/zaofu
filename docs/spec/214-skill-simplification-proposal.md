# ZaoFu Skill 精简实施规范

后续工作按[下一阶段演进方向](214-agent-contracts-and-skill-reduction-roadmap.md)推进，其中列出了当前基线、必须保留的合同，以及首项 Impl → Verify 合并实验的验收条件。

执行版，2026-11-27。基线为 ZaoFu `a3e22ee9`，对照为 LoopForge `d58a85ad`。本轮重新核对目录、角色解析和加载实现，复用已有行为对照。下列迁移、取消入口和数字目标均待验证。

**建议把 8×8 配置跨角色可见的独立 Skill 从 37 个逐步收敛到 18 个，先试 Channel 局部裁剪，再试 Impl 与 Planner。** 五个角色的必需职责进入各自的短 profile。Verify 的矩阵方法、Judge 的闭环合同、Impl 的证据交接继续有明确责任人。普通编码、调试和写作首先让模型依靠目标、代码和验收标准完成；只为模型难以从项目推断的要求保留说明。

## 1. 今天的负担在哪里

规范目录共有 84 项（`skills/` 74、`yoke/` 10，Provider 副本不重复计算）。当前 8×8 配置跨角色解析到 37 个不同 ID，其中 7 个至少在一个角色必读，30 个按需。其余 47 项中，按首次命中归类，12 项用于其他 Kanban/Channel 入口，4 项见于其他控制器示例，31 项未命中本次检查的静态入口。最后一组仍包含运行时按名调用及人工操作方法，例如自修复和 Workflow 合成。[配置](../../zf-prd-v5.yaml) · [入口与行为对照](../impl/214-kanban-channel-workflow-skills.md) · [自修复派发](../../src/zf/runtime/repair_dispatch.py) · [合成调用](../../src/zf/runtime/workflow_synthesis_support.py)

下表按当前配置展开依赖、去重并渲染简报。正文大小取必读包入口 `SKILL.md` 的 UTF-8 字节和，未加参考文件。索引是直接交给模型的元数据，必读正文按角色要求另行打开。表内大小不代表每次已经读取，也不能换算成计费 token。[解析与加载策略](../../src/zf/core/skills/provenance.py) · [简报渲染](../../src/zf/runtime/skill_briefing.py)

| 角色 | 当前索引数 / 必读数 | 必读正文 / 索引（字节） | 方案成熟后独立入口数¹ |
|---|---:|---:|---:|
| Product / Tech Scan | 14 / 2 | 23,025 / 4,131 | 6 |
| Planner | 12 / 2 | 23,025 / 3,633 | 5 |
| Plan Critic | 8 / 1 | 20,541 / 2,619 | 3 |
| Impl | 9 / 1 | 24,453 / 3,277 | 5 |
| Verify | 9 / 2 | 45,988 / 3,144 | 6 |
| Discovery | 10 / 1 | 33,814 / 3,170 | 5 |
| Judge | 1 / 1 | 6,578 / 648 | 1 |
| Orchestrator 角色 | 4 / 1 | 21,960 / 1,428 | 1 |

¹ 右列是把附录中的去向投影到当前角色后的静态估算，未计兼容别名、可选参考或 role profile。项目显式绑定和自定义角色可增加入口。Verify 的两份必读正文合计约 46 KB，适合先缩短每次都要读的 Reader 角色说明；Judge 原本就只有一个入口，调整优先级低。

## 2. LoopForge 哪些设计值得借鉴

| 核对层级 | LoopForge 的实际做法 | ZaoFu 可采用的做法 |
|---|---|---|
| 平台公开模板 | 后端交付、前端交付、缺陷修复、产品方案四份 seed 的 `Skills` 均为空，所列 7、7、7、4 个 Agent 条目也均未绑定 Skill。平台运行时按 `agent.Skills` 取资产，再为选中的项目提供名称、描述、路径与原生调用说明。市场或用户配置可以另行绑定。 | 角色先有目标、责任、允许的输入和结果。仅当任务需要专有操作或项目合同，才增加独立方法。 |
| 本地 Portable 流程 | 两个规范 Skill 入口为 `devflow` 和 `devflow-clarify-requirements`。内部清单有 10 个逻辑角色、8 份阶段规则、5 类专项规则。提示构造器装入核心规则、当前阶段规则、命中的专项规则及当前角色。上游已批准产物提供有界交接。 | 把角色边界放回 profile。在现有分派中按阶段、输入和项目能力选一小段说明，并记录入选依据。完整方法可以保留为可寻址参考。 |
| 小任务与独立入口 | Portable 的 small 路由为 SOLO → SUMMARY；medium/large 才划分多阶段。仓库根部另有上报用量的 Skill，Classic 及其 Provider 分发属于另一套实现。 | 让普通问答和小改保持轻量，遇到必须独立签收的任务再选择相应角色。ZaoFu 的 8×8 仍保留并行写入、冻结版本、独立验收与接力。 |

对照说明“入口少”可以与“流程完整”并存。两边覆盖面与部署目录不同，不能从入口个数推得 token 节省或交付质量。以下链接均对应此次读取的提交。[LoopForge 平台 seed](https://github.com/Tencent/LoopForge/blob/d58a85ad03635e832146916cec374b5673b76987/migrations/seed/001_public_catalog.sql) · [资产选择](https://github.com/Tencent/LoopForge/blob/d58a85ad03635e832146916cec374b5673b76987/internal/engine/assets.go) · [按角色物化](https://github.com/Tencent/LoopForge/blob/d58a85ad03635e832146916cec374b5673b76987/internal/runtime/materialize.go) · [Portable 入口](https://github.com/Tencent/LoopForge/blob/d58a85ad03635e832146916cec374b5673b76987/local/skills/devflow/SKILL.md) · [阶段提示](https://github.com/Tencent/LoopForge/blob/d58a85ad03635e832146916cec374b5673b76987/local/skills/devflow/scripts/build_stage_prompt.py) · [路由](https://github.com/Tencent/LoopForge/blob/d58a85ad03635e832146916cec374b5673b76987/local/skills/devflow/config/workflow.json)

## 3. 什么算必须

| 必须保留的能力 | 责任归属 | 何时出现 |
|---|---|---|
| 身份与版本绑定、读写授权、结果 schema、重复提交、人员批准、状态迁移、恢复走同一条受控路径 | Kernel、准入器和现有状态存储。阶段卡给出当前允许的输入、提交入口和阻塞出口。 | 由代码始终执行，模型无需背诵一份平行规则表。 |
| Planner 切片与交付责任、Critic 独立异议、Impl 写域及交接、Reader 独立验收、Orchestrator 建议与执行权限分界 | 对应角色的短 profile；只保留会改变下一步决定的指令。 | 角色被派发时必达。恢复再次绑定同版本角色合同。 |
| 矩阵义务与最终目标闭环 | `zf-project-adapter-matrix-enrichment`、`zf-goal-closure-judge-contract`。 | 维持当前 Matrix 必读角色；Judge 合同只给最终 Judge。 |
| 具体阶段的业务合同 | 产 Task Map 前消费来源/所有权/恢复义务；Impl 交接前绑定当前提交、命令及证据；Verify 核对适用断言、回执与失败语义；Discovery 有已接纳缺口才转交重规划。 | 在对应动作触发时必需，普通轮次只给角色目标。宿主回执证明其记录的执行，Reader 独立判定它覆盖哪些验收义务。 |
| 通用推理与编程习惯 | 模型根据任务自行拆步、阅读、诊断、写测试。已有项目惯例可以从代码和测试得到。 | 首批尝试移除泛化教程；合同特有的 RED/GREEN、命令、提交与取证条款继续可取。 |

例如，普通 Impl 修改函数时只需要知道当前 Task、允许的路径与验收目标。它准备交接时才需要 ZaoFu 的证据规则。模型可以自行选择如何定位 bug；模型能力再强，也无法从一段通用调试建议推断哪份宿主回执绑定本次 operation、哪个 Reader 拥有签收权。[结果准入](../../src/zf/runtime/call_result_admission.py) · [Judge 结果](../../src/zf/runtime/goal_closure_result.py) · [Reader 与恢复的双语试验](../impl/214-skill-content-and-language.md)

## 4. 七种处置

| 建议去向 | 全库 | 8×8 目前涉及 | 做完之后 |
|---|---:|---:|---|
| 角色职责迁入 profile | 5 | 5 | 一个角色一张短卡，批准／拒绝／弃权／接力的独有职责保留。原文中的通用建议删节，复杂分支另存。 |
| 保留角色必读的独立合同 | 2 | 2 | 矩阵和最终 Judge 保留现行角色边界。 |
| 独立保留，按任务或动作触发 | 13 | 12 | 保留自然语言和绑定式发现。包括 Task Map、完工交接、取证、独立评审等。 |
| 有用条款并入现有阶段参考 | 18 | 12 | 原 ID 通过兼容映射过渡；正文只在具体分支打开。 |
| 普通场景先让模型完成 | 2 | 2 | 增量交付、普通调试做无教程对照；异常场景仍可查原方法。 |
| 限定为专项入口 | 38 | 4 | Channel、研究、运维、自修复、兼容审查等由各自的模板、派发或请求加载。 |
| 评审旧调用后考虑退役 | 6 | 0 | 清查动态派发、旧控制器、外部项目和手工入口。存在消费者就留兼容入口。 |
| **总计** | **84** | **37** | 每项只有一个主要去向。 |

按此分法，8×8 跨角色保留 **18 个独立索引项**（2 + 12 + 4）。全库有 **53 项建议保留独立入口**（2 + 13 + 38），其中大部分属于专项能力。这个目标衡量模型可发现的入口数；旧 ID、文档和兼容映射的物理文件可能继续存在。验收同时计算角色卡、参考正文、重复阅读和总输入，避免把 84 份说明原样搬进 prompt。

## 5. 实施顺序及停止条件

1. **先缩 Channel 的两个已测阶段。** 在多视角综合者的问题去重中省去文档阅读和浏览器方法，交叉评审省去综合者方法；综合、共识、自定义方法各自保持其原有范围。完整协议试验在两个阶段均为现行 4/4、候选 4/4，输入分别少 17.50%、16.69%，每阶段只有两个英文独立案例。先补中文、项目自定义方法和重派样本，再开小范围可回退试点。Kanban 文档方法改成只提供文件后，保留集从 6/6 降到 2/6，该入口暂保留内联。[入口和阶段实测](../impl/214-kanban-channel-workflow-skills.md)
2. **再试普通 Impl 的减法。** 把角色卡缩成任务目标、授权范围、输入、输出和受阻出口；以普通切片为例，单独比较有无增量交付教程，再单独比较调试教程。进入 rework、Git 发布受阻、交接签收时仍给精确路径与证据规则。`incremental-delivery` 在 8×8 / ls-v1 的 Impl 读见证为 1 / 93。选择两个项目正反例做成对比较，检查最终切片、测试和可接续证据。保留自然语言简化发现，此前仅靠显式绑定会漏读。[现场使用与归因边界](../impl/214-workflow-skill-field-audit.md)
3. **然后试 Planner 与共享章节。** 先处理重复的意图确认、垂直切片与重规划说明，分别检查初次规划、已完成任务保护、并行装配和来源绑定。旧版试验中 Task Map 分章在保留集少 21.36% 输入，仍有一次回复语言错误；沿用完整入口作为对照。切换 profile 与移动章节分开试，保留中文任务输出。Verify 继续独立维护检查表与评审方法，先前共享规则候选在保留集多用 16.95% 输入。Task Verify 矩阵必读判对 8/8，按需 7/8 且两次漏读；保持必读。[双语与矩阵结果](../impl/214-skill-content-and-language.md)
4. **最后处理兼容与退役。** 对六个候选各查 YAML、角色依赖、代码中的字符串派发、安装包和项目覆盖。只有替代入口可用、老标识可解析、冻结 Run 可按原摘要恢复，才停止向新角色展示。跨版本读不到原合同、错误放行、错绑 operation、用执行故障拒绝产品、或跳过必需验收，立即退回旧配置。尚未获得项目使用情况的项可继续留在专项包。

**采纳方式。** 在相同模型、CLI、输入、角色和阶段上比较现行与候选，按模型版本分开记账。选择集用于调试，留出集用未参与设计的任务；至少覆盖中文、英文、8×8、ls-v1、一个普通小项目及失败/恢复。比较交付物和签收结论、证据 ID、错误放行、错误阻塞、返工与实际输入 token。对保留的必需方法检查真实正文见证；对“无教程”组按职责和产物评分。建议沿用 214 的零关键回归及选择/留出两组至少 5% 输入节省门槛。只有索引变短但业务质量或总使用量没有改善时，保留原策略。Codex 与 Claude Code 分别验证，旧 Run 继续使用冻结的配置、ID 和内容摘要。[既有评估规范](214-workflow-skill-evaluation-and-optimization.md)

## 6. 发布单元与验收合同

每项处理独立比较现行配置和候选。新邀请可显式试用 Channel 的 phase-v1 策略，旧邀请、项目覆盖、其他角色和讨论阶段继续按原绑定。完整上下文包与证据摘要照常校验，重派读原包。只有多视角综合者的问题去重、交叉评审可以省略已经固定版本的内置指导正文。

Workflow 先交付能用真实角色索引和文件运行的候选。分别对照普通 Impl 移除增量教程和调试教程、短角色职责、Planner 的意图确认与切片参考、OA 的短职责。显式任务绑定、特殊操作、Reader 矩阵与 Judge 合同优先保留。历史 ID 在消费者清查和跨版本恢复验证完成前继续解析。37 → 18 是完整迁移的目标，单个试验失败时按第 5 节保留旧策略。

实现完成后在隔离项目评估，OA（配置的 orchestrator 角色）使用 `gpt-6-astra`，其余角色使用 `gpt-6-luna`。报告记录实际发出的模型参数、角色、基线/候选、样本、业务断言、工具/来源证据和提供者回报的输入 token。OA 判断派发或恢复，不替代独立 Reader、Judge 或机械准入。评估方法受限于实际可用的客户端，各客户端独立发布。仅更新已达到第 5 节门槛的默认行为。

本轮已交付 Channel 试点、五份英文职责卡候选、两组教程消融和六个旧 ID 的恢复验证。逐阶段决策、配置示例、样本边界及重放入口见[实施与评估报告](../impl/214-skill-simplification-rollout.md)。

首项默认精简已通过复测并用于新建的 v5 配置。OA 独立状态同步入口退出默认索引，完整角色手册按异常场景读取。跨角色实测为 36 个可见 ID、6 个至少在一个角色必读。对照结果见[首项默认精简](../impl/214-skill-simplification-rollout.md#首项默认精简)。

## 附录：84 项逐项去向

每项列出现行入口的首次命中归类，详细角色和可见依赖见上面的入口清单。表中的迁移与退役均为建议。

### 角色必需，迁入阶段 profile（5）

| Skill | 当前主要入口 | 触发或迁移位置 |
|---|---|---|
| [zf-yoke-planner-role-context](../../skills/zf-yoke-planner-role-context/SKILL.md) | 8×8 必读 | Planner/Scan 的输入、任务切片、交付权限和阻塞出口进入对应角色卡。 |
| [zf-yoke-critic-role-context](../../skills/zf-yoke-critic-role-context/SKILL.md) | 8×8 必读 | Plan Critic 或 Risk Critic 保留独立审查、反例与异议出口。 |
| [zf-yoke-dev-worker-role-context](../../skills/zf-yoke-dev-worker-role-context/SKILL.md) | 8×8 必读 | Impl 保留写域、固定目标、交付与受阻交接；常规编码教程退出。 |
| [zf-yoke-test-evaluator-role-context](../../skills/zf-yoke-test-evaluator-role-context/SKILL.md) | 8×8 必读 | Verify/Discovery 保留独立读证、宿主回执、执行失败弃权与恢复；细节按上下文打开。 |
| [zf-yoke-orchestrator-role-context](../../skills/zf-yoke-orchestrator-role-context/SKILL.md) | 8×8 必读 | 仅配置编排 Agent 时生效；保留建议权、受控动作和状态归属。 |

### 角色必读，保留独立合同（2）

| Skill | 当前主要入口 | 触发或迁移位置 |
|---|---|---|
| [zf-goal-closure-judge-contract](../../skills/zf-goal-closure-judge-contract/SKILL.md) | 8×8 必读 | 最终 Judge 的唯一合同；绑定原目标、版本、waiver 和独立结果，保留 blocked/rejected/passed 区别。 |
| [zf-project-adapter-matrix-enrichment](../../skills/zf-project-adapter-matrix-enrichment/SKILL.md) | 8×8 必读 | Verify 保持必读；Planner、Product Scan、Tech Scan 暂维持配置，分别验证后再动。 |

### 保留独立入口，按触发使用（13）

| Skill | 当前主要入口 | 触发或迁移位置 |
|---|---|---|
| [zf-document-reading](../../skills/zf-document-reading/SKILL.md) | 8×8 按需 | 完整 PRD/Plan 的可读正文和来源；沿用 Kanban 已验证的内联入口。 |
| [zf-plan-task-map-contract](../../skills/zf-plan-task-map-contract/SKILL.md) | 8×8 按需 | 提交或修改正式 Task Map 时必用；保留机器消费者和恢复义务。 |
| [zf-plan-execution-readiness](../../skills/zf-plan-execution-readiness/SKILL.md) | 8×8 按需 | 规划或评审出现可执行性、跨域依赖疑问时查相应章节。 |
| [zf-harness-done-contract](../../skills/zf-harness-done-contract/SKILL.md) | 8×8 按需 | Impl/Fix 准备交接时核对当前命令、源码及验收证据；普通编码回合无需全文。 |
| [zf-harness-evidence-collection](../../skills/zf-harness-evidence-collection/SKILL.md) | 8×8 按需 | 需要证据归档、收据或非终态工作记录时读取；保留被多个角色引用的单一来源。 |
| [zf-harness-verification-checklist](../../skills/zf-harness-verification-checklist/SKILL.md) | 8×8 按需 | Verify 需要核对目标、宿主证据、覆盖与责任时触发；已测去重未节省成本。 |
| [verify-review](../../yoke/verify-review/SKILL.md) | 8×8 按需 | 独立评审、发现和分级报告；保留与验收检查表不同的职责。 |
| [zf-verify-gap-producer-contract](../../skills/zf-verify-gap-producer-contract/SKILL.md) | 8×8 按需 | 已接纳证据发现可复现缺口时启用；保留缺口生产者与重规划消费者两个身份。 |
| [zf-browser-e2e-contract](../../skills/zf-browser-e2e-contract/SKILL.md) | 8×8 按需 | 验收合同选用浏览器或有 UI 旅程时才加载。 |
| [zf-find-simplifications](../../skills/zf-find-simplifications/SKILL.md) | 8×8 按需 | 保留自然语言简化请求的可发现性；普通交付无需阅读全文。 |
| [tdd-evidence](../../yoke/tdd-evidence/SKILL.md) | 8×8 按需 | 涉及测试先行、返工或需证明 RED/GREEN 时保留证据与例外约定。 |
| [source-verification](../../yoke/source-verification/SKILL.md) | 8×8 按需 | 版本敏感、来源缺失或互相冲突时启用，在 Build 与研究任务间复用。 |
| [zf-workflow-start-planner](../../skills/zf-workflow-start-planner/SKILL.md) | Kanban／Channel | Kanban/Channel 需要产生基于已登记路由的启动提案时启用，审批与启动分开。 |

### 拆出独有条款，试行取消独立入口（18）

| Skill | 当前主要入口 | 触发或迁移位置 |
|---|---|---|
| [git-evidence](../../yoke/git-evidence/SKILL.md) | 8×8 按需 | 交接合同的 Git 章节只保留 task_ref、冻结提交及重放身份；人类提交发布另有操作入口。 |
| [grill](../../yoke/grill/SKILL.md) | 8×8 按需 | 把 owner 决策与事实区分、未经确认不得缩小原意放入需求核对章节。 |
| [vertical-slicing](../../yoke/vertical-slicing/SKILL.md) | 8×8 按需 | 将独立可演示、跨包所有权、例外条件放入 Task Map 的切片参考。 |
| [context-hygiene](../../yoke/context-hygiene/SKILL.md) | 8×8 按需 | 将必读分页、恢复与检查点留在角色共享的恢复参考；缩删注意力管理常识。 |
| [zf-harness-state-sync](../../skills/zf-harness-state-sync/SKILL.md) | 8×8 按需 | 编排角色的状态接力章节，按恢复/交班触发。 |
| [zf-gap-task-synth](../../skills/zf-gap-task-synth/SKILL.md) | 8×8 按需 | Planner 的增量 Task Map 章节，保留 gap/diagnosis 两种来源与已有任务保护。 |
| [zf-goal-closure-replan-contract](../../skills/zf-goal-closure-replan-contract/SKILL.md) | 8×8 按需 | Planner 的重规划章节，保留受控修改、已完成工作与原验收责任。 |
| [zf-verify-rescan-replan](../../skills/zf-verify-rescan-replan/SKILL.md) | 8×8 按需 | 将复扫职责挂到 Discovery 的缺口检查章节；重规划从该章节转交 Planner。 |
| [zf-mechanical-claim-verifier](../../skills/zf-mechanical-claim-verifier/SKILL.md) | 8×8 按需 | 把逐 claim 的证据、unknown 与目标变更放到 Verify 检查表的独立参考。 |
| [zf-prd-plan-synth](../../skills/zf-prd-plan-synth/SKILL.md) | 8×8 按需 | PRD 专有输入和输出放入 Planner 的 PRD 阶段参考。 |
| [zf-issue-plan-synth](../../skills/zf-issue-plan-synth/SKILL.md) | 其他控制器示例 | Issue 专有的证据与派发合同作为 Planner 的 Issue 参考。 |
| [zf-refactor-plan-synth](../../skills/zf-refactor-plan-synth/SKILL.md) | 其他控制器示例 | 重构的行为保持、比较基线和职责放入 Planner 的 refactor 参考。 |
| [zf-requirement-reconciliation](../../skills/zf-requirement-reconciliation/SKILL.md) | 8×8 按需 | PRD/Plan/Channel 共用来源、撤回与冲突参考；避免增加 Kanban 每轮内联的正文。 |
| [zf-workflow-adaptation-boundary](../../skills/zf-workflow-adaptation-boundary/SKILL.md) | 8×8 按需 | 项目适配与内核的权责分工只在适配或审查时打开；保留 Verify 的自然语言触发。 |
| [zf-harness-instruction-hygiene](../../skills/zf-harness-instruction-hygiene/SKILL.md) | 其他／动态或人工 | 指令优先级归仓库/阶段已有入口；实质冲突保留澄清路径。 |
| [zf-harness-persistent-working-memory](../../skills/zf-harness-persistent-working-memory/SKILL.md) | 其他／动态或人工 | 把有来源的接力笔记、读取与失效约定归共享恢复参考。 |
| [zf-harness-lane-goal-continuation](../../skills/zf-harness-lane-goal-continuation/SKILL.md) | 其他／动态或人工 | 把 lane 范围内的继续/停止条件放进 writer 或显式 goal-mode 参考。 |
| [zf-harness-spec-bridge](../../skills/zf-harness-spec-bridge/SKILL.md) | 其他／动态或人工 | 下游依赖 Markdown 规格时，在规格交付参考中保留绑定步骤。 |

### 通用操作，试行交给模型（2）

| Skill | 当前主要入口 | 触发或迁移位置 |
|---|---|---|
| [incremental-delivery](../../yoke/incremental-delivery/SKILL.md) | 8×8 按需 | 普通实现的拆步、迭代建议先做无正文对照；保留按验收切片、可回滚交付的业务约束。 |
| [debugging-triage](../../yoke/debugging-triage/SKILL.md) | 8×8 按需 | 普通调试先比较无教程的效果；反复故障、停滞和升级仍能打开专项方法。 |

### 专项能力，限定到对应入口（38）

| Skill | 当前主要入口 | 触发或迁移位置 |
|---|---|---|
| [diagnosis](../../yoke/diagnosis/SKILL.md) | 8×8 按需 | 只在 Tier-2 停滞诊断派发中使用，保留提案与执行的授权区别。 |
| [zf-cr](../../skills/zf-cr/SKILL.md) | 8×8 按需 | 独立代码审查或明确的研究审查任务。 |
| [zf-project-suggest](../../skills/zf-project-suggest/SKILL.md) | 8×8 按需 | 需要依据项目资料形成项目建议时。 |
| [zf-research-adaptive-root](../../skills/zf-research-adaptive-root/SKILL.md) | 8×8 按需 | 自适应研究根角色。 |
| [zf-channel-discussion-participant](../../skills/zf-channel-discussion-participant/SKILL.md) | Kanban／Channel | 多视角讨论成员及其专有回复协议。 |
| [zf-channel-discussion-synthesizer](../../skills/zf-channel-discussion-synthesizer/SKILL.md) | Kanban／Channel | 多视角综合者；去重、交叉评审按阶段裁剪，合成保留。 |
| [zf-channel-incident-triage](../../skills/zf-channel-incident-triage/SKILL.md) | Kanban／Channel | 事件分诊群。 |
| [zf-channel-quick-change](../../skills/zf-channel-quick-change/SKILL.md) | Kanban／Channel | 小改讨论群。 |
| [zf-channel-research-participant](../../skills/zf-channel-research-participant/SKILL.md) | Kanban／Channel | 研究评审群成员。 |
| [zf-channel-research-synthesizer](../../skills/zf-channel-research-synthesizer/SKILL.md) | Kanban／Channel | 研究评审群综合者。 |
| [zf-channel-security-review](../../skills/zf-channel-security-review/SKILL.md) | Kanban／Channel | 明确分配安全评审的群成员。 |
| [zf-harness-design-impl-game-review](../../skills/zf-harness-design-impl-game-review/SKILL.md) | Kanban／Channel | 架构对照评审。 |
| [zf-harness-gate-evaluator](../../skills/zf-harness-gate-evaluator/SKILL.md) | Kanban／Channel | 特定 Channel Critic 或显式 gate 评估。 |
| [zf-research-fanout-trigger](../../skills/zf-research-fanout-trigger/SKILL.md) | Kanban／Channel | 明确请求研究分工时的入口。 |
| [zf-research-preflight-law](../../skills/zf-research-preflight-law/SKILL.md) | Kanban／Channel | 研究任务的证据准备与前置条件。 |
| [zf-evidence-synthesis](../../skills/zf-evidence-synthesis/SKILL.md) | 其他控制器示例 | 证据综合 workflow。 |
| [zf-harness-spec-freeze-contract](../../skills/zf-harness-spec-freeze-contract/SKILL.md) | 其他控制器示例 | 需要冻结规格的重构等流程。 |
| [zf-backlog-batch-closeout](../../skills/zf-backlog-batch-closeout/SKILL.md) | 其他／动态或人工 | ZaoFu 维护者执行 backlog 批量收尾时。 |
| [zf-dynamic-artifact-gate](../../skills/zf-dynamic-artifact-gate/SKILL.md) | 其他／动态或人工 | 声明运行期矩阵或工件 gate 合同的项目。 |
| [zf-harness-archive-contract](../../skills/zf-harness-archive-contract/SKILL.md) | 其他／动态或人工 | 归档/交付操作。 |
| [zf-harness-clean-state-checklist](../../skills/zf-harness-clean-state-checklist/SKILL.md) | 其他／动态或人工 | 请求受控清理时使用。 |
| [zf-harness-commit-push](../../skills/zf-harness-commit-push/SKILL.md) | 其他／动态或人工 | 明确要求提交、合并、发布的操作员。 |
| [zf-harness-eval-harness](../../skills/zf-harness-eval-harness/SKILL.md) | 其他／动态或人工 | 设计评估任务与运行评估工具时。 |
| [zf-harness-evaluator-scoring](../../skills/zf-harness-evaluator-scoring/SKILL.md) | 其他／动态或人工 | 独立评分人或评估任务。 |
| [zf-harness-goal-loop-contract](../../skills/zf-harness-goal-loop-contract/SKILL.md) | 其他／动态或人工 | 显式长程 goal 循环的 operator；保留机械终态条件。 |
| [zf-harness-self-improve](../../skills/zf-harness-self-improve/SKILL.md) | 其他／动态或人工 | 研究或复盘改进工作。 |
| [zf-integration-acceptance-review](../../skills/zf-integration-acceptance-review/SKILL.md) | 其他／动态或人工 | 需要独立集成验收的专业评审。 |
| [zf-memory-context-parity](../../skills/zf-memory-context-parity/SKILL.md) | 其他／动态或人工 | ZaoFu 上下文与记忆迁移。 |
| [zf-provider-contract-parity](../../skills/zf-provider-contract-parity/SKILL.md) | 其他／动态或人工 | Provider 适配或迁移。 |
| [zf-record-browser-demo](../../skills/zf-record-browser-demo/SKILL.md) | 其他／动态或人工 | 用户请求录制演示时。 |
| [zf-refactor-generalization-audit](../../skills/zf-refactor-generalization-audit/SKILL.md) | 其他／动态或人工 | 重构泛化审计。 |
| [zf-self-repair](../../skills/zf-self-repair/SKILL.md) | 其他／动态或人工 | 已授权的自修复派发，运行时按名引用。 |
| [zf-self-repair-apply-closeout](../../skills/zf-self-repair-apply-closeout/SKILL.md) | 其他／动态或人工 | 独立的人工应用/收尾授权；与发现修复分开。 |
| [zf-tool-skill-parity](../../skills/zf-tool-skill-parity/SKILL.md) | 其他／动态或人工 | 维护 Provider 分发一致性时。 |
| [zf-verify-zaofu](../../skills/zf-verify-zaofu/SKILL.md) | 其他／动态或人工 | 验证 ZaoFu 自身的工程维护任务。 |
| [zf-webui-tui-parity](../../skills/zf-webui-tui-parity/SKILL.md) | 其他／动态或人工 | UI/TUI 兼容迁移评审。 |
| [zf-workflow-resume-operator](../../skills/zf-workflow-resume-operator/SKILL.md) | 其他／动态或人工 | 人工或获授权的恢复监督。 |
| [zf-workflow-synthesis](../../skills/zf-workflow-synthesis/SKILL.md) | 其他／动态或人工 | 已确认需求的 FlowSpec 合成回调，存在按名调用；保留与启动审批的边界。 |

### 候选退役，先核旧调用（6）

| Skill | 当前主要入口 | 触发或迁移位置 |
|---|---|---|
| [zaofu-bug-fix-cycle](../../skills/zaofu-bug-fix-cycle/SKILL.md) | 其他／动态或人工 | 项目专属故障剧本；核对 cangjie 使用方后迁项目包，保留自修复授权动作。 |
| [zf-harness-backlog-synthesis](../../skills/zf-harness-backlog-synthesis/SKILL.md) | 其他／动态或人工 | 检查旧设计审批和 backlog 事件的消费者，把仍适用的交付映射保留在对应旧流程。 |
| [zf-harness-design-handoff](../../skills/zf-harness-design-handoff/SKILL.md) | 其他／动态或人工 | 与前项配对核查旧 arch/critic 交接及六项引用；旧控制器仍使用时留在兼容包。 |
| [zf-harness-error-attempt-ledger](../../skills/zf-harness-error-attempt-ledger/SKILL.md) | 其他／动态或人工 | 核查旧角色的失败计数、三次升级与当前可配置恢复策略，保留不能由运行时重建的事实。 |
| [zf-yoke-quality-gate-role-context](../../skills/zf-yoke-quality-gate-role-context/SKILL.md) | 其他／动态或人工 | 与现行 Judge 核对旧 gate 的独有输入和签收权；有调用的旧角色保留兼容 profile。 |
| [zf-yoke-review-role-context](../../skills/zf-yoke-review-role-context/SKILL.md) | 其他／动态或人工 | 与现行独立审查按职责核对；保留代码审查和验收两条消费者路径。 |
