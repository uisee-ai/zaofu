# Warp 软件工厂怎样把工作交给下一位，以及 ZaoFu 218 可以借鉴什么

2026-11-29 对照 Warp Factories 的公开产品合同、三个固定版本的官方示例和 Oz for OSS 的可运行适配器。产品文档说明用户能依赖的行为，示例说明工厂作者实际配置了什么，离线试验只覆盖开源适配器。ZaoFu 的设计取舍与资格试验见 [218 的整份 PRD 长程交付](../spec/218-oa-authored-run-workflows.md#整份-prd-的长程交付)。

## 一件工作怎样从入口走到交付

| 环节 | Warp 的实现与作者需要提供的内容 |
| --- | --- |
| 定义工厂 | 仓库里的 `factory.yaml`、worker、automation、runner、Skill、scorer 共同构成可审查的版本。服务整体验证后应用配置，配置无效时沿用上次有效版本。公开客户端脚本收集定义文件并提交服务验证，部分环境或集成问题要到应用时才能确认。[Factory as code](https://docs.warp.dev/factories/factory-as-code/) · [校验客户端](https://github.com/warpdotdev/warp/blob/f3ab08cf8d9c224dfef42b93ab022a8389694894/resources/bundled/skills/factory-files/scripts/validate_factory_files.py#L379) · [校验覆盖范围](https://github.com/warpdotdev/warp/blob/f3ab08cf8d9c224dfef42b93ab022a8389694894/resources/bundled/skills/factory-files/references/validation.md) |
| 收件与派工 | 用户请求或匹配过滤条件的 GitHub、Linear、Slack 事件进入工厂。采用 Blueprint 时，foreman 补齐所声明的输入，再把当前阶段交给指定 worker。阶段名与 worker 分开，同一 worker 可以承担多步，负责子阶段的 worker 可以协调子成员，叶节点返回该步输出。已开始的工作沿用所选 Blueprint。[工作原理](https://docs.warp.dev/factories/how-factories-work/) · [Blueprint](https://docs.warp.dev/factories/blueprints/) |
| 路由与返工 | 协调 Agent 根据当前输出，按声明顺序选择第一条匹配的自然语言 `when` 条件，再交给下一阶段。没有适用条件时请求澄清。需要原执行者修改时可沿原会话继续。接力时给下游可打开的 issue、spec、分支或 PR，使换会话也能找回对象。[转移规则](https://docs.warp.dev/factories/blueprints/routes/) · [按已提交的 spec 接续](https://github.com/warpdotdev/warp-factory-examples/blob/76f0f06f59a3c3d5fc29eb7699fe281073fa58c1/examples/26-product-change-implementation/agents/foreman/agent.md#L20) |
| 等待决定与完成 | Blueprint 的人工 gate 可在请求来源等待答复，再走接受或返工分支。示例 02 由人合并，automation 收到实际 merged 事件后才把关联工作标记完成，PR 关闭未合并则回报到 issue。评审结论、交付链接和外部效果有各自的来源。[人工 gate](https://docs.warp.dev/factories/blueprints/gates/) · [处理 PR 终态的 automation](https://github.com/warpdotdev/warp-factory-examples/blob/76f0f06f59a3c3d5fc29eb7699fe281073fa58c1/examples/02-sdlc-issue-to-pr/automations/github-pr-closed-or-merged/automation.md) |
| 人接手后交还 | Factory MCP 的 `get_task(start_working=true)` 可取历史、当前状态和建议的 worktree，调用本身不会锁定任务或暂停既有工作。人提交并推送修改后，用 `send_task` 带原任务、分支和证据交还。ZaoFu 可以借鉴接手材料的内容，写域排他和恢复派发仍由 WRC 核验。[Factory MCP](https://docs.warp.dev/factories/factory-mcp/) |

## 三个官方示例实际写了多少 Skill

按同一提交的完整目录树计数。worker 计 `agents/*/agent.md`，包含 foreman，项目自定义 Skill 计示例目录内的 `SKILL.md`。这批 `v1alpha1` 示例把路线写在 foreman 和 automation 文件中。上表的显式 Blueprint 来自公开产品文档，两个来源体现了不同的流程表达方式。[固定版本的示例目录](https://github.com/warpdotdev/warp-factory-examples/tree/76f0f06f59a3c3d5fc29eb7699fe281073fa58c1/examples) · [Blueprint 定义](https://docs.warp.dev/factories/blueprints/)

| 工厂 | worker | 项目自定义 Skill | 实际承担的交付 |
| --- | ---: | ---: | --- |
| [02 · Issue 到 PR](https://github.com/warpdotdev/warp-factory-examples/tree/76f0f06f59a3c3d5fc29eb7699fe281073fa58c1/examples/02-sdlc-issue-to-pr) | 6 | 2 | 仓库约定由全厂共享，测试规范仅归 implementer。涉及 iOS 时另派 macOS worker，在对应仓库产生单独 PR，交接前同时查看后端与移动端结果。 |
| [26 · 产品变更](https://github.com/warpdotdev/warp-factory-examples/tree/76f0f06f59a3c3d5fc29eb7699fe281073fa58c1/examples/26-product-change-implementation) | 4 | 1 | 唯一自定义方法是 spec 格式。一个 PR 能承载的小改动才被接收。先交 draft spec PR，人确认后按该分支已提交的版本实现，再独立评审。明确缺陷可汇总后回传一次，判断有分歧的项交人。README 中的过程是示意。 |
| [05 · UI 验证](https://github.com/warpdotdev/warp-factory-examples/tree/76f0f06f59a3c3d5fc29eb7699fe281073fa58c1/examples/05-ui-verification) | 1 | 0 | 专用 verifier 的职责文件说明如何查看实际行为，环境配置提供执行条件，按请求交回截图或录屏证据。 |

Warp 另有平台、集成和标准角色提供的内置方法，也支持工厂共享与 worker 私有方法。会话 API 的 `read_skill` 行为和 `bundled_skill_id` 可帮助区分实际使用与目录声明。上表的 0、1、2 说明工厂作者可以很少编写自定义方法。比较 ZaoFu 时，应同时量启动简报、profile 和实际读取正文的成本，避免把长手册移到角色文件后误算节省。[Factory Skills](https://docs.warp.dev/factories/factory-skills/) · [会话里的 Skill 行为](https://docs.warp.dev/factories/api-and-sdk/#skill-actions-in-conversation-data)

## 能从代码验证的恢复机制

Oz for OSS 是 Warp 公开的 GitHub/Vercel 适配器。Webhook 把事件路由到对应动作，有些确定性动作可直接处理。需要 Agent 的动作提交远端执行，保存 run ID、任务类型、仓库与相关上下文到持久 KV。定时轮询器读取在途记录，成功时加载产物并调用业务处理器，处理完成后清除记录。处理器报错时保存尝试数和错误，供后续轮询在预算内重试。这个实现展示了远端执行结果怎样交回业务系统，托管工厂内部调度器的实现细节超出该仓库的证据范围。[Webhook](https://github.com/warpdotdev/oz-for-oss/blob/9fd1e5478e835539c5796b6eaa2356e6eab74e31/api/webhook.py#L124) · [派发与持久化](https://github.com/warpdotdev/oz-for-oss/blob/9fd1e5478e835539c5796b6eaa2356e6eab74e31/core/dispatch.py#L184) · [处理结果与轮询](https://github.com/warpdotdev/oz-for-oss/blob/9fd1e5478e835539c5796b6eaa2356e6eab74e31/core/poll_runs.py#L253)

在该提交离线执行上游 `tests.test_poll_runs`，内存存储下 **14/14** 通过。另取同一个已成功 run 连续轮询两次，用内存列表模拟一个外部交付。第一次处理先登记效果再抛出异常模拟回执丢失，第二次正常返回。两组都调用了处理器两次。直接追加时出现 **2** 次效果，接收端按稳定的 run 与业务操作键去重时只有 **1** 次。此为对重试边界的故障注入。ZaoFu 应据此验收自己的交付适配器，对效果未知的原操作先查证，拿到匹配回执后再推进。[上游轮询测试](https://github.com/warpdotdev/oz-for-oss/blob/9fd1e5478e835539c5796b6eaa2356e6eab74e31/tests/test_poll_runs.py#L148) · [ZaoFu 的恢复职责](../design/200-agent-recovery-ownership-and-unified-runtime.md)

## 工厂怎样衡量改进

Warp Benchmark 可固定仓库版本、对一个 worker 或指定阶段重复试验，也能比较不同工厂定义分支。Scorer 按量表评估产物或过程，失败可以归类后提出改定义的 PR 供审查。对 ZaoFu，单阶段试验适合比较“删掉教程后 Reader 是否仍会用证据”，整份 PRD 另按用户旅程与实际交付计分。改进评分属于事后分析，交付权限仍来自原 Run 的批准与回执。[Benchmarks](https://docs.warp.dev/factories/benchmarks/) · [Scorers](https://docs.warp.dev/factories/measure-and-improve/scorers/) · [Self-improvement](https://docs.warp.dev/factories/measure-and-improve/self-improvement/)

## 对 218 的取舍

| 工厂问题 | 建议 |
| --- | --- |
| 相同类型 PRD 反复进厂 | 复用有版本的 PRD 交付预设，普通路径沿已批准的 Task Map 前进。OA 对陌生目标、意外证据或需求变化提出有界修订。Agent 可解释语义并提交判词，WRC 按已准入的字段、目标与权限执行。[218 的控制权分配](../spec/218-oa-authored-run-workflows.md#复盘后的演进方向) |
| 一个产品跨多份改动、多次会话 | 从 Warp 借“交可打开的工作对象”和“等实际外部效果”。ZaoFu 再把 PRD 条款、集成版本、未履行义务和新会话接手者绑在同一根 Run 上，用当前候选重跑跨模块用户旅程。示例 02 的多 PR 汇合没有提供整份产品合格率。[候选交接](../../src/zf/runtime/milestone_handoff.py#L86) · [新会话接手](../../src/zf/runtime/milestone_successor.py#L82) |
| 更强模型是否还要读很多方法 | 让普通 Impl 自选实现、测试与排错手段。优先试零份开工必读，保留按动作绑定的方法与独立验收。用同一编译程序、同一模型和跨项目留出输入比较。Anthropic 的应用开发实验也曾随模型能力移除早先有用的固定 sprint 仪式，收益取决于任务和模型。[长程应用开发实验](https://www.anthropic.com/research/harness-design-long-running-apps) · [218 的激进减量试验](../spec/218-oa-authored-run-workflows.md#普通派发的激进减量试验) |
| 如何证明跨版本能交付 | 同时检查新需求和原版本的重要行为，保留独立留出旅程、重新安装与恢复记录。SWE-EVO 按 7 个 Python 项目的 48 项版本演进任务检查新增功能和回归，提供了构造历史样本的思路。ZaoFu 还要单独验收其多 Agent 接力、外部交付和人工决定。[SWE-EVO 论文](https://arxiv.org/abs/2512.18470) · [218 的分批放行](../spec/218-oa-authored-run-workflows.md#分批实施与放行) |
