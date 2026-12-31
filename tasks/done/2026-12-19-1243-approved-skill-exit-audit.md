# 逐项评估 12 个角色和按需方法的退出影响

> 状态: done
>
> 实现 commit: 5a15f81a test: measure supporting skill removal, replay and guidance effects

承接[上一轮目录核对](2026-12-19-1138-approved-retire-skills-aliases.md)。冻结已识别的 12 个包，评估去掉单一包的收益和代价。授权范围包含完成评测、记录退出结论和实施有充分证据支持的精简。保留旧任务回放和用户已有的真实项目配置。

- [x] 调用链 -> verify: 逐个区分声明、条件调用、手工入口、文档、旧配置和已观察读取。单独核对本地项目覆盖范围。
- [x] 目录消融 -> verify: 基线和每次移除一个包的隔离副本，比较角色、依赖、频道、动态入口及历史恢复；验证没有从本机其他目录补读。
- [x] 方法消融 -> verify: 冻结入口正文和成对中英文问题，覆盖应用、边界、无关和协议场景；分开记录有效对照、退步、用量及未知。
- [x] 退出评估 -> verify: 逐包给出去留、影响和下一步证据；核对变更区域测试、发布范围和兼容风险。

## 结论

本轮保留 12 项，未改变发布范围、默认加载方式、开发镜像或工作流。`yoke/` 仍有 56 个包，两个开发镜像各有相同的 16 个。本轮只评估[发布清单](../../yoke/publication.json)中，常用模板基础角色和 Channel 都未覆盖的 12 项。逐一移除后，PRD、Issue、Lite 5.2 基础角色的必读入口文件总量变化均为 **0 字节**。因此靠删除这些包无法减少这三份模板的基础必读量。

其中 11 项的元数据默认为按需。唯一默认必读的是 `zf-evidence-synthesis`，两个通用控制器各有 5 个角色将其列为必读，每个角色对应 3,067 字节。这里统计角色配置，具体任务仍可能使用不同的加载策略。优先评估这 5 个角色能否只读自己阶段的规则，验证采集独立性、来源绑定、冲突处理和验证裁决后再决定是否缩短。未将预期节省计入本次结果。

## 逐项调用与退出影响

每行依次给出不提供材料、仅提供名称和描述、提供完整 `SKILL.md` 时的应用与边界题得分。满分 12，两轮对照中的完整组均为 12。移除实验中 6 项改变了配置解析或项目适配结果，另外 6 项还需看专用入口。源码中的文字提示只能证明有调用指引。

| 方法 | 得分 | 核对到的调用与移除后果 | 处置 |
| --- | --- | --- | --- |
| `zf-evidence-synthesis` | 12 / 12 / 12 | [通用控制器](../../controllers/general-workflow-v3.yaml)及 [Claude 版](../../controllers/general-workflow-v3-claude.yaml)共 10 个必读绑定转为缺失 | 保留，优先做分角色对照 |
| `zf-dynamic-artifact-gate` | 12 / 12 / 12 | [适配策略](../../controllers/common/skill-adapter-policy.yaml)的 PRD 与 Issue 从 PASS 变为 WARN，重构也新增推荐项缺失 | 保留推荐，验证动态验收配置后再考虑合并 |
| `zf-refactor-parity-contract` | 12 / 12 / 12 | 同一策略的重构场景新增推荐项缺失。该样例原有 WARN，未发生硬阻断 | 保留重构专用入口 |
| `zf-harness-design-handoff` | 6 / 12 / 12 | [Codex](../../tests/fixtures/legacy/tmp/zf-full-codex.yaml) 和 [Claude](../../tests/fixtures/legacy/tmp/zf-full-claude.yaml) 旧配置中 arch、critic 共 4 个绑定缺失。在活动控制器和运行代码未找到直接按名调用 | 保留旧版兼容，先核对存量项目和既有绑定迁移。无需给 5.2 增加阶段 |
| `zf-harness-backlog-synthesis` | 12 / 12 / 12 | 两个旧配置共 2 个 orchestrator 绑定缺失，[运行简报](../../src/zf/runtime/orchestrator_briefing.py)另有指引 | 旧链路退出时连同简报一起迁移 |
| `zf-harness-gate-evaluator` | 12 / 12 / 12 | 两个旧配置共 8 个绑定缺失，另有[扇出简报测试](../../tests/test_reader_fanout_runtime.py)和内部评审指引 | 保留按需裁决规则，移除前覆盖失败和升级分支 |
| `zf-gap-task-synth` | 8 / 12 / 12 | [语义重规划](../../src/zf/runtime/semantic_replan.py)按角色技能兜底选路，[重规划方法](../../yoke/zf-goal-closure-replan-contract/SKILL.md)引用增量字段 | 保留，防止错误替代旧任务 |
| `zf-integration-acceptance-review` | 12 / 12 / 12 | [风险评审配置](../../src/zf/core/config/task_pipeline_profile.py)和[派发](../../src/zf/runtime/task_pipeline_dispatch.py)检查专用角色及技能名称 | 保留专用入口，名称约束并不能证明实际读取 |
| `zf-self-repair` | 12 / 12 / 12 | [受控修复派发](../../src/zf/runtime/repair_dispatch.py)要求在隔离工作区读取该方法 | 保留授权后的按需入口 |
| `zf-workflow-synthesis` | 12 / 12 / 12 | [合成请求](../../src/zf/runtime/workflow_synthesis_support.py)及 [OA 指引](../../yoke/zf-yoke-orchestrator-role-context/SKILL.md)引用 | 保留，替代前验证控制器选择和审批原文绑定 |
| `zaofu-bug-fix-cycle` | 12 / 12 / 12 | [人工修复命令](../../src/zf/cli/bug_fix_cycle.py)打印操作手册路径 | 暂留，可试迁手册，核查重启和接管场景 |
| `zf-harness-design-impl-game-review` | 12 / 12 / 12 | [内部简化审计](../../yoke/zf-find-simplifications/SKILL.md)指向该评审方法，未发现默认产品角色 | 合并候选。先与 `zf-cr` 对比真实裁决分歧和漏报 |

## 证据与限制

- 以本批次起点 `34502391` 为固定基线。使用[离线工具](../../scripts/eval-skill-exit.py)在临时 Git 导出中逐包移除目录和发布项，确认没有从其他检出补读。7 份配置共 103 个角色实例、104 个技能分配位及 25 项 Channel 成员绑定均无变化。通用控制器另测，旧配置仅验证入选方法的绑定。两次完整结果逐字节一致。
- 在每项独立构造的显式读取阶段，绑定后能恢复，移走包后 12 项均因原路径缺失被拒，原样放回后恢复成功。[阶段恢复](../../src/zf/runtime/stage_definition_binding.py)会[复核快照及原路径摘要](../../src/zf/runtime/stage_method_binding.py)。这证明直接删除的兼容风险，无法据此推算线上正在恢复的任务数。
- 本机 9 份登记表中 10 个项目仅 3 个可访问。只读回放得到 6 张派发评估卡，未命中入选方法。另 7 个项目情况未知。[历史观测表](../../web/src/data/workflow-skill-observations.csv)共 1,106 行，只有 `zf-gap-task-synth` 命中 48 行，解析数合计 38，读取会话列合计 32，均无与本次入口文件一致的摘要。不能据此认定当前版本的使用率。

## 模型对照

按[操作指南](../../docs/manual/operations/skill-scope-evaluation.md)使用[中英文题集](../../tests/fixtures/skill-loading/margins-supporting.json)，两个支持方法评测均加 `--best-choice --base 34502391 --seed 12191243 --repeats 3 --timeout 90`。模型 `gpt-6.3-astra`，推理级别 low，客户端 `codex-cli 0.178.0`。每个方法每轮给出同组 8 道题，顺序打乱。模型只能选择或短答，无工具执行。短答无依据时允许回答 unknown。

| 条件 | 应用与边界 | 无关请求 | 协议短答 | 总输入 / 缓存命中 / 未缓存 | 总输出 | 调用耗时中位数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 空材料 | 134/144 | 72/72 | 0/72 | 375,422 / 294,912 / 80,510 | 2,095 | 9.98 秒 |
| 上组配对完整入口 | 144/144 | 72/72 | 72/72 | 402,298 / 294,784 / 107,514 | 2,148 | 9.80 秒 |
| 仅名称和描述 | 144/144 | 72/72 | 0/72 | 377,753 / 278,400 / 99,353 | 2,018 | 10.32 秒 |
| 上组配对完整入口 | 144/144 | 72/72 | 72/72 | 402,187 / 286,720 / 115,467 | 2,148 | 11.00 秒 |

- 各行 36 次调用。首次两组 144 次发现 3 个包的短答词出现在同组选项或题干中。原始空材料和描述组短答为 6/72、8/72。保留原始记录并去除线索，仅针对内部评审、门禁裁决和集成验收三个包再做 36 次配对调用。均未改变正确答案。总计 180 次，全部通过回执校验，表中剔除 36 次旧题调用。逐条核对最终 144 次的题目、答案键和提示摘要与修正后整套计划一致。
- 未给材料时，有 6 次把结构化清单对象当成 `arch.proposal.done.artifact_refs` 的内容。[交接约定](../../yoke/zf-harness-design-handoff/references/handoff-examples.md)要求路径字符串，未据此声称所有事件入口都强制校验。另 4 次将 `supersedes_task_ids` 分给首节点或全链，[替换逻辑](../../src/zf/runtime/module_gap_replacement.py)及[回归测试](../../tests/test_gap_explicit_replacement.py)支持由唯一末端节点承接。两种完整组都没有决策退步。
- 两个对照组在最终短答上均为 72 次主动弃答，完整组均答对。相对只给名称和描述，完整入口每次平均多约 679 个输入 token。缓存比例不同，实际费用未知。未测客户端自动发现、全流程完成率或真实节省。题目按既有约定编写，未做独立盲评。简单选项容易满分，翻译、重复采样和同组问题相关，不能当成独立生产任务。

## 验证

- `dev-verify.py plan` 与 `run` 使用批次起点 `34502391`，合并基点相同。范围为文档、工具与测试，选中 21 个测试文件，304 项通过。2 项跳过，分别缺少可选 GitLab CI 清单和旧示例依赖的外部技能来源。另跑扇出简报针对性断言通过。
- `bash scripts/dev-premerge-gate.sh -rs` 通过，55 项通过、1 项因公开导出缺少设计文档而跳过。手册检查、Ruff 和差异空白检查通过。未运行全量 pytest 或真实 PRD、Issue、Lite 工作流。
- 本机证据放在 `reports/skill-exit-audit-20261219/`。`exit-baseline.json` 与 `exit-repeat.json` 为最终离线对照，`projects.json` 为去标识统计，`verified-results.json` 为修订题目的合并结果，原计划与回执按轮次独立存放。可用 `python reports/skill-exit-audit-20261219/consolidate.py` 离线复算。
