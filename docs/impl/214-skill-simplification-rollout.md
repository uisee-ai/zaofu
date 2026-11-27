# 214 Skill 精简实施与分角色评估

2026-11-27。在 ZaoFu 独立 worktree 实施。**Codex Channel 的多视角综合者可以对两个阶段开启试点。8×8 Workflow 的 29 个配置角色合计仍可发现 37 个不同 ID，其中 7 个至少对一个角色必读。** 已把五份英文短职责卡做成可物化、可重放的候选。当前证据支持继续试验 OA，支持维持普通 Impl、Planner、Critic、Reader 和 Judge 的现行默认配置。18 个独立项是后续目标。[实施规范](../spec/214-skill-simplification-proposal.md) · [逐次评分、模型及证据摘要](214-skill-phase-v1-results.json)

## 已实施的加载行为

| 入口 | 实际变化 | 有效范围 |
|---|---|---|
| Channel 问题去重 | 省下文档阅读和浏览器指导两份正文 | Codex、多视角、模板内置综合者、新邀请绑定到已验证摘要、固定的完整五项方法集合及原角色定义、触发消息只有一个适用阶段 |
| Channel 交叉评审 | 省下综合者通用方法正文，保留评审所需的来源和证据 | 同上。方法的范围、可读性、摘要和预算先校验；新建包失败时不会带着缺失证据继续 |
| Workflow 职责卡 | OA、Planner、Plan Critic、Impl、Verify 各有英文候选。真实 v5 角色解析器生成索引并生成 Provider 可读包 | 评估使用现有 wrapper ID 和必读档位。每组保持对应伴随方法。两个教程分别从 Impl 卡的依赖中退出，Planner 的另一组把意图澄清与切片提示移到可寻址英文参考 |
| 关卡与兼容 | Verify 矩阵、最终 Judge 合同保留必读。六个候选旧 ID 保留原实现 | 已验证旧 ID 解析、冻结包校验、修改源后的受控拒绝与恢复原始字节后的校验。项目外调用无法从本仓库穷举 |

新建成员需要试用时，在项目的 ZfConfig 配置体中设置以下选项。默认值为 `full`。撤回配置影响之后的新邀请；已受理消息的重派从原上下文包恢复。项目自带同名方法或角色说明、显式项目 profile、其他 Provider、综合与共识阶段继续接收完整的适用方法。工作树中的 ZaoFu Run 和控制器没有变更。[邀请绑定](../../src/zf/runtime/channel_skill_materialization.py) · [上下文包](../../src/zf/runtime/channel_context.py) · [绑定和重放测试](../../tests/test_channel_skill_guidance_policy.py)

```yaml
channel:
  skill_guidance_policy: phase-v1
```

## 评估范围与判据

正式实验包含 70 次真实 Codex CLI 调用，OA 用 `gpt-6-astra` 8 次，其他角色用 `gpt-6-luna` 62 次，reasoning effort 均为 high。32 次 Channel 调用覆盖 8 个不同讨论，各自对照两种配置并重复两次。38 次 Workflow 调用覆盖 16 个不同任务，其中 4 个是随后增加的 OA/Planner 确认案例。Judge 只有现行组。CLI 为 0.172.0。本地原始证据目录为 `reports/skill-phase-v1-roles-b/`、`reports/skill-phase-v1-confirmation/` 和 `reports/skill-phase-v1-channel-bound/`；逐次摘要随报告入库。每条记录均核对实际发出的模型参数、原始 trace、输入工作区摘要、最终答复、用量和输出合同。[英文及中文基础任务](../../tests/fixtures/skill-loading/compact/cases.json) · [确认案例](../../tests/fixtures/skill-loading/compact/confirmation.json)

任务按 8×8 的 operation/attempt、ls-v1 的持久化和普通小项目的场景构造，均在独立项目运行。Channel 经过真实上下文构建与 Provider 提示渲染。Workflow 经过真实角色包解析和必读／按需索引，使用有界任务代替完整 Run 的 dispatch 信封。Impl 的八份函数逐一在隔离、断网的容器中执行，检查选取最新尝试、并列、删除、重建、空结果及输入不变性。其余任务检查决策、任务图、精确来源／目标、交接与必读正文见证。[角色评估器](../../scripts/eval-compact-role-skills.py) · [Channel 评估器](../../scripts/eval-channel-skill-protocol.py)

表中正数表示 Provider 实报总输入 token 减少，负数表示增加，含缓存输入。通过数采用本次夹具的精确字段、语言和读取见证标准。默认推广门槛为选择与留出两组均至少节省 5%，且无关键回归。补充确认用于识别首次两例没有暴露的情况。每个 Workflow 角色在基础集只有一对英文选择案例和一对中文留出案例，语言与任务变化同时发生。Claude Code、跨模型对比、线上 token 成本和完整产品交付率均未测量。

| 改动 | 精确通过数（对照 → 候选） | 选择集节省 | 留出集节省 | 补充确认与决定 |
|---|---:|---:|---:|---|
| Channel 问题去重 | 8/8 → 8/8 | 17.17% | 17.13% | 账本和独立的所有者问题正确，可显式试用 |
| Channel 交叉评审 | 8/8 → 8/8 | 16.37% | 16.37% | 来源覆盖、实测与证据不足分流均正确，可显式试用 |
| OA 短卡 | 3/4 → 4/4 | 17.58% | 12.00% | 确认两例中候选 2/2，用量增加 4.84%。保留为首选试点候选 |
| Planner 短卡 | 3/4 → 2/4 | 8.55% | 5.62% | 确认两例 1/2 → 0/2，来源字段不稳定，维持默认 |
| Planner 共享参考（相对短卡） | 2/4 → 2/4 | −1.90% | 45.93% | 确认两例 0/2 → 1/2。另一个就绪方法独立依赖 vertical-slicing，实际独立入口仅减少 grill |
| Impl 短卡 | 2/2 → 1/2 | 41.44% | −16.14% | 交付代码正确，宿主验证状态的字段形状变化，维持默认 |
| Impl 去除增量教程（相对短卡） | 1/2 → 1/2 | 29.88% | −1.11% | 留出集未达门槛 |
| Impl 去除调试教程（相对短卡） | 1/2 → 1/2 | 31.96% | 45.96% | 两组均省输入，但普通任务未覆盖真正的故障分诊，且短卡自身存在交接格式问题，暂不推广 |
| Plan Critic 短卡 | 1/2 → 1/2 | 66.73% | −1.33% | 两组中文案例都判对，来源 ID 额外带说明，保留现行 |
| Verify 短卡 | 1/2 → 0/2 | 59.86% | −53.72% | 错 operation 均弃权，有证据的产品缺陷均拒绝；候选的 operation、target 或 receipt 带注释或变成对象。保留矩阵和现行 Reader 方法 |
| 最终 Judge | 现行 2/2 | — | — | 缺当前目标回执时阻塞，完整证据时通过，维持独立合同 |

**字段分数与业务判断。** OA 对产品缺陷的原版回答额外给出了修订标志和理由，精确比较扣分，人工复读确认两组四例均选对恢复、纠偏或返工动作。Impl 八份代码均通过执行检查，八份回答均表达下游检查仍待执行，三份把状态包装为对象。Planner 确认案例出现 `source_id`、数组来源和不稳定任务 ID；原版还曾在英文任务返回中文说明。Planner 短卡有一次组合 shell 命令末尾以 1 退出，trace 内仍有两份必读正文的 frontmatter；严格见证器将它们列为未证实。各项保留原始分数，便于复查输出合同本身是否明确。[逐次观察](214-skill-phase-v1-results.json)

126 项定向测试通过，包含实际模板邀请、上下文包构建、漂移拒绝、旧绑定重放、角色包解析以及 Channel 和 PRD 恢复的 mock E2E。合并前哨兵 53 项通过。

## 六个旧 ID 的去向

对仓内受版本控制的代码、其他方法、控制器 YAML、脚本和本地 Provider 分发进行了静态核查。引入配置或在角色上物化即可使用这些方法，根目录的 Provider 副本不能代表完整消费者集合。

| 旧 ID | 发现的消费者 | 决定 |
|---|---|---|
| zaofu-bug-fix-cycle | CLI 的 bug-fix-cycle 入口 | 保留 |
| zf-harness-backlog-synthesis | Orchestrator、briefing 构建及旧控制器 | 保留 |
| zf-harness-design-handoff | 12 个 YAML 文件命中，包括旧 full 控制器 | 保留 |
| zf-harness-error-attempt-ledger | persistent-working-memory 引用 | 保留 |
| zf-yoke-quality-gate-role-context | 12 个 YAML 文件命中，包括旧质量关卡 | 保留 |
| zf-yoke-review-role-context | 19 个 YAML 文件命中，包括生产示例 issue-fanout | 保留 |

六个 ID 在隔离项目中按历史名称完成冻结和校验。测试还对一个已冻结的项目方法制造漂移，再恢复为快照中的原字节；运行时分别拒绝并通过。外部项目和未纳入版本控制的人工脚本仍属于未知消费者。[兼容性与新项目加载测试](../../tests/test_compact_role_skills.py)

## 复现

在 worktree 根目录使用项目 Python 环境，每个输出参数指定新目录。下列命令不启动 ZaoFu 服务。

```bash
PYTHONPATH=src python scripts/eval-compact-role-skills.py --output reports/role-cards --jobs 2
PYTHONPATH=src python scripts/eval-compact-role-skills.py --suite confirmation --output reports/role-confirmation --jobs 2
PYTHONPATH=src python scripts/eval-channel-skill-protocol.py --output reports/channel-phase --jobs 2
PYTHONPATH=src python scripts/report-skill-phase-trials.py --roles reports/role-cards --confirmation reports/role-confirmation --channel reports/channel-phase --output reports/phase-results.json
```

只需检查物化内容时，可给角色评估器加 `--prepare-only`。例如 `templates/orchestrator/card/overlay` 可作为新项目 ZfConfig 的第一项 `skill_sources`，随后列出原规范来源。已在临时项目通过正常配置加载验证，该方式交付的 OA 文件摘要与受测候选完全相同。本轮没有将这个外部来源加入任何实际 Workflow 配置。
