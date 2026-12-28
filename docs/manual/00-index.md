# ZaoFu 使用手册

[English](00-index.en.md) · [23 段操作视频](showcases/README.md) · [架构](architecture.md) · [CLI 命令索引](reference/cli-command-index.md)

用单词计数器熟悉工作台。有模型账号时，可以[核对真实回复](01-quickstart.md#核对真实回复)，再[核对 PRD 的最终交付](getting-started/first-verified-delivery.md#7-核对交付版本)。暂时没有可用账号时，可以手写 PRD，先查看待审批的执行方案。

| 从这里开始 | 看到什么再继续 |
| --- | --- |
| 1. [安装和远程连接](getting-started/install.md) | `/readyz` 返回 `{"ok":true}`，浏览器能打开工作台 |
| 2. [接入项目，使用 Main Agent](01-quickstart.md) | 已改密，Chat 显示正确的项目和分支，能够引用文件 |
| 3. [讨论需求](workflows/channel-to-prd.md) 或 [给 Team 分工](workflows/team.md) | 选择频道成员、权限和预算。单人练习可以直接跳过 |
| 4. [发布 PRD 并准备工作流](getting-started/first-verified-delivery.md) | 能从已确认版本找到任务编号、路线、范围和配置差异 |
| 5. [核对 Work items、Loop 和 Traces](06-web-observability-e2e.md) | 清楚区分等待审批、已在执行和完成验证 |

## 更多任务

| 我想做什么 | 操作指南 | 完成标志 |
| --- | --- | --- |
| 把 PRD 与设计交给开发并评估阅读效果 | [PRD 与设计交接](workflows/prd-design-review.md) | 同版设计/AC/任务可追溯，方法验证与真实产品效果分别报告 |
| 为已有 Task 选择并启动 Workflow | [受控 Workflow 启动](workflows/controlled-workflow-start.md) | exact proposal 获批并产生 `workflow.invoke.requested` |
| 签收 PRD、Issue、Refactor、General、Research 五类真实 Workflow | [五类 Workflow 真实 E2E](18-product-fanout-real-e2e.md) | exact Run 到达 family 对应终态，identity、artifact 和 evidence 全程可回读 |
| 判断一个长期目标是否真的完成 | [观察一次交付](operations/observe-delivery.md) | 能从 Goal、Claim、Task、Evidence、Gap、Closure 解释结论 |
| 处理停滞、失败或无进展 Run | [恢复长期 Run](operations/recover-long-running-run.md) | Run 恢复推进，或有证据地收敛为 blocked/failed/cancelled |
| 将已验证的经验变成可撤销的复用能力 | [自我进化与能力积累](23-self-evolution-learning.md) | 能从来源 Archive、trial、evaluator、canary 与 asset lifecycle 解释结论 |
| 理解跨 Agent 的上下文和证据如何继承 | [上下文、Artifact 与 Handoff](operations/context-handoff-artifacts.md) | 能定位 current contract、required reads、result 和 lineage |
| 排查 Provider、SSE、Runtime Log、OTLP 或系统运维信号 | [Metrics、Observability 与 Operations](21-metrics-observability-operations.md) | 能区分交付事实、事件、运行日志、低基数 metrics 与 exporter health |
| 在浏览器中运行真实 Claude Code/Codex TUI | [Web Terminal](24-web-terminal.md) | Herdr capability 可用，Project Provider 菜单正确，CLI 可重连、旁观和控制 |
| 接入飞书、Automation 或 Provider | [集成](integrations/README.md) | 外部入口通过 projection/controlled action 工作，不产生第二真相 |
| 查命令、配置或稳定合同 | [参考](reference/README.md) | 从生成的当前命令目录或专题参考定位准确入口 |
| 开发、评审或验证 ZaoFu 本身 | [架构总览](architecture.md) | 能区分 Kernel、Agent、Store、Artifact、Projection 和两种编排模式 |
| 区分开发与交付方法 | [Skill 分发与评估](operations/skill-scope-evaluation.md) | 能核对角色和实装引用，区分模型决策和读到方法 |
| 修改审查技能并验证效果 | [审查技能对照评估](operations/review-skill-evaluation.md) | 质量无回退、分发兼容，并有真实轨迹支持效率结论 |

## 按主题浏览

- [入门](getting-started/README.md): 最短成功路径和完整安装路线。
- [概念](concepts/README.md): 交付模型、运行权威和 Loop Engineering。
- [工作流](workflows/README.md): Channel、PRD、Issue、Refactor、Research 与受控点火。
- [运维](operations/README.md): 观察、批准、恢复、上下文接力和 Web 维护验证。
- [集成](integrations/README.md): 飞书、Automation、Provider 和外部入口。
- [参考](reference/README.md): parser 生成的 CLI 目录、配置与 currentness 规则。
- [案例](showcases/README.md): 可复现演示和证据边界。

## 兼容专题

以下高流量路径继续保留；新读者优先使用上面的任务路径。

- [01 完整快速开始](01-quickstart.md)
- [02 `zf.yaml` 控制面](02-zf-yaml-control-plane.md)
- [03 CLI 操作流程](03-cli-operations.md)
- [04 Harness 运行流程](04-harness-runtime.md)
- [05 Skills、Workdir 与 Git Evidence](05-skills-workdirs-git-evidence.md)
- [06 Web Dashboard 使用](06-web-observability-e2e.md)
- [07 故障排查](07-troubleshooting.md)
- [08 创建 Task、Assignment Intent 与 Agent 协作](08-new-task-agent-squad.md)
- [09 CLI 使用参考](09-zaofu-cli-usage.md)
- [10 Autoresearch](10-autoresearch-usage.md)
- [11 Feishu Automation、Kanban 与 Project 协作群](11-feishu-automation-kanban-sync.md)
- [12 Supervisor Inspection](12-supervisor-inspection-usage.md)
- [13 Plan、Task Map 与调度](13-plan-task-map-orchestrator-dispatch.md)
- [14 Delivery Trace](14-delivery-trace-usage.md)
- [15 Channel 协作](15-channel-collaboration.md)
- [16 真实 Provider Preflight](16-real-codex-provider-preflight.md)
- [18 Product Fanout 与五类 Workflow 真实 E2E](18-product-fanout-real-e2e.md)
- [19 Feishu AI-Native Bridge、实时会话与审批](19-feishu-ai-native-direct-bridge.md)
- [20 Project、Bootstrap 与 Workflow 点火](20-project-bootstrap-workflow-ignition.md)
- [21 Metrics、Observability 与 Operations](21-metrics-observability-operations.md)
- [22 Provider Native Telemetry 与 OTLP](22-provider-native-telemetry.md)
- [23 自我进化与能力积累](23-self-evolution-learning.md)
- [24 Web Terminal：真实 Coding Agent CLI](24-web-terminal.md)

## 文档状态

能力是否存在不能仅由设计标题推断。每个当前能力必须同时有用户手册、代码入口和
测试证据，并登记在
[能力覆盖清单](reference/capability-coverage.md)。文档维护规则见
[文档 currentness 与发布门禁](reference/documentation-currentness.md)。
