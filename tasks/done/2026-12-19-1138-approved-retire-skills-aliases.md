# 移除仓库根目录的旧技能入口

> 状态: done
>
> 实现 commit: 9f1e25d3 refactor: retire root skill aliases and read repository methods from yoke
>
> dda64491 fix: resolve diagnostic and historical skills from the selected checkout

- [x] 核对发布范围 -> verify: 按清单列出 16 个开发技能，核查 56 个包的来源和加载方式。
- [x] 核对并移除旧目录 -> verify: 旧目录内只有指向 yoke 的已跟踪相对链接，删除后所有源码和资源仍存在。
- [x] 迁移调用方 -> verify: 开发指引、运行入口、镜像安装和测试均使用实际来源，保留既有项目、历史 Git 版本及逻辑引用兼容。
- [x] 复验 -> verify: 两端镜像一致，配置、安装、评测、模拟工作流和受影响的回归测试通过。

[原迁移范围](../../docs/spec/approved/yoke-skill-source.md) · [发布清单](../../yoke/publication.json) · [评测指南](../../docs/manual/operations/skill-scope-evaluation.md) · [前次真实 PRD 验证](2026-12-19-1005-approved-yoke-skill-source.md)

## 造父自身研发使用的 16 个包

两端各分发相同的 16 个包。前 12 项允许客户端自动匹配。后 4 项在 Claude 与 Codex 中均关闭隐式触发。客户端可见范围、运行时交付和模型已读正文分别取证。

| 方法 | 适用场景 |
| --- | --- |
| [zf-backlog-batch-closeout](../../yoke/zf-backlog-batch-closeout/SKILL.md) | 执行获批任务，将实现、验证证据和归档关联 |
| [zf-bug-reproduction](../../yoke/zf-bug-reproduction/SKILL.md) | 在本地复现缺陷、定位原因、验证修复 |
| [zf-ci-failure-triage](../../yoke/zf-ci-failure-triage/SKILL.md) | 对比基线，区分 CI 回归、环境问题与偶发失败 |
| [zf-cr](../../yoke/zf-cr/SKILL.md) | 只读审查代码、差异和架构风险 |
| [zf-find-simplifications](../../yoke/zf-find-simplifications/SKILL.md) | 核对调用方，识别可以删除或简化的代码 |
| [zf-harness-commit-push](../../yoke/zf-harness-commit-push/SKILL.md) | 按授权提交、合并、推送及清理工作树 |
| [zf-harness-self-improve](../../yoke/zf-harness-self-improve/SKILL.md) | 利用历史会话和运行证据改进提示、方法与研发流程 |
| [zf-record-browser-demo](../../yoke/zf-record-browser-demo/SKILL.md) | 按明确的录制需求制作可复现的浏览器演示 |
| [zf-refactor-generalization-audit](../../yoke/zf-refactor-generalization-audit/SKILL.md) | 判断本次重构或修复迁往其他项目所需的前提 |
| [zf-spec-format](../../yoke/zf-spec-format/SKILL.md) | 编写和评审规格、范围、决策与验收标准 |
| [zf-verify-zaofu](../../yoke/zf-verify-zaofu/SKILL.md) | 选择比较基线和验证层级，记录证据与缺口 |
| [zf-workflow-start-planner](../../yoke/zf-workflow-start-planner/SKILL.md) | 在启动之前为跟踪任务建议工作流路线，不创建 Planner 阶段 |
| [zf-advisor](../../yoke/zf-advisor/SKILL.md) | 显式请求另一家模型提供只读意见 |
| [zf-committee](../../yoke/zf-committee/SKILL.md) | 显式发起两方独立评审，核实重大分歧 |
| [zf-dynamic-workflow](../../yoke/zf-dynamic-workflow/SKILL.md) | 显式编写或预览带类型约束的动态工作流 |
| [zf-research-fanout-trigger](../../yoke/zf-research-fanout-trigger/SKILL.md) | 显式准备固定角色的并行研究任务 |

## 其余 40 个包的使用范围

按 5.2 角色、其他配置角色、Channel 绑定的顺序去重。每个第一方角色包只计入第一个命中的组。这里的 7 份配置包括默认配置与 PRD、Issue、Lite 各两版。归组只反映声明和可达性。

| 范围 | 数量 | 核对结果 |
| --- | ---: | --- |
| 5.2 角色 | 7 | OA、开发、验证、目标裁决、重规划、项目建议、研究入口 |
| 仅其他配置命中角色 | 4 | 文档阅读、状态同步、旧 Planner 与旧 Critic。5.2 无独立 Planner 或计划评审阶段 |
| 以上角色未覆盖的 Channel 方法 | 12 | 讨论、研究、快速修改、事故、安全、浏览器、证据和验收等 |
| 其他入口或历史兼容 | 12 | 适配策略、通用工作流、受控修复、交付验收、内部评审、手工调用与旧配置等 |
| 独立方法 | 5 | `context-hygiene`、`debugging-triage`、`diagnosis`、`source-verification`、`tdd-evidence`。其中来源核验由 PRD 5.2 研究角色按需使用 |

这 12 个归入其他入口或历史兼容的第一方包中，[适配策略](../../controllers/common/skill-adapter-policy.yaml)引用动态工件门禁与重构一致性，[通用控制器](../../controllers/general-workflow-v3.yaml)使用证据综合，[任务派发](../../src/zf/runtime/task_pipeline_dispatch.py)引用集成验收。[设计交接](../../yoke/zf-harness-design-handoff/SKILL.md)仍有旧夹具和测试引用。本次在活动控制器及运行代码中未找到该名称的直接引用。应先核实外部项目和历史回放的依赖，再决定是否退出。没有据静态引用次数删除任何方法。

## 对上下文的影响

按当前角色绑定逐项读取 Git 中对应的必读入口文件，按角色累计字节数。同一方法分配给多个角色时按角色分别计数。配置对照的唯一模板差异是来源目录。必读列表示至少有一个角色要求读取该方法。任务、阶段和 Channel 还能单独绑定方法。

| 5.2 模板 | 基础角色可用 / 其中必读 | 审计前 2c3b4205 | 移除链接前 2a70b8dc | 当前 dda64491 | 较审计前 |
| --- | ---: | ---: | ---: | ---: | ---: |
| PRD | 8 / 5 | 87,610 | 75,623 | 75,623 | −13.7% |
| Issue | 4 / 3 | 13,435 | 11,745 | 11,745 | −12.6% |
| PRD Lite | 4 / 3 | 13,435 | 11,745 | 11,745 | −12.6% |

PRD 5.2 的 25 个配置角色、Issue 和 Lite 各 4 个配置角色，每个角色基础清单各有 1 项。OA 的基础方法按需提供。开发、验证和 Judge 各自的角色方法为必读。角色可能不派发，也可能执行多次。这里无法推断单次模型输入、成本、质量或实际读取次数。

## 验证记录

- 基线为批次开始时的 `2a70b8dc`。删除前逐项确认根目录 53 个入口均为指向 `../yoke/` 的已跟踪相对链接，含 51 个包、索引与发布清单。129 个已跟踪文件全部保留。除索引更新外，6 份开发方法文件只替换物理目录名，两个开发镜像各 16 个包逐文件与源码一致。
- 7 份配置的角色分配、必读及按需方法、正文字节数和 Channel 绑定与删除前一致。5.2 共 33 个角色槽位，两种客户端的 66 项静态检查均能解析，预测可加载。另对 6 个变更包与试点角色执行 24 项静态检查。没有发起真实模型调用。
- 从 `71b1fe21`、`2a70b8dc`、`dda64491` 三种目录布局导出，开发包正文与各自版本一致，验证方法的原版、精简版和不给正文三种试验保持依赖隔离。修正旧控制器夹具、自动诊断及历史交付脚本，确保按实际检出版本选择目录。旧项目的真实本地覆盖、客户端目录、运行时目录和 Channel 逻辑引用保留。
- Docker 用云镜像的忽略规则与源码复制指令执行离线打包，从输出目录启用全部 6 个控制器并核验方法。未构建完整生产镜像。5 个模拟启动用例通过，覆盖 PRD 5.1、PRD 5.2 两种入口、Issue 5.2 和 Lite 5.2。没有重跑真实提供方工作流。
- 首轮影响范围回归中，两个旧控制器检查因共用夹具指向已删目录失败，另一个收件箱用例缺少当前环境的 `zf` 入口。修正夹具并在独立工作区补装本地项目，原有收件箱断言通过。关联测试 113 项通过。
- 以同一批次起点重跑 `dev-verify.py` 的自动验证，选中 440 个测试文件，5580 项通过、4 项跳过。前哨检查 55 项通过、1 项跳过。未执行全量 pytest。目录、元数据、静态评估和历史版本检查的本机证据在 `reports/retire-skills-20261219/`。
