# ZaoFu 使用手册

[English](00-index.en.md) · [首页](../../README.zh-CN.md) · [操作实录](showcases/README.md) · [系统架构](architecture.md)

**第一次使用，先做一次有明确结果的尝试。** 如果你还没登录编程助手，可以手写一份需求，看工作台如何给出路线、分工和待审批方案。如果已有助手账号，就从自己的项目里挑一个问题，请两位智能体分别给出看法。

[![Main Agent 查阅项目文件，两位智能体并行评审撤销功能，私下追问后审阅工作流方案。](../../assets/readme/tour-zh.gif)](../../assets/readme/tour-zh.mp4)

[播放有声短片 · 20 秒](../../assets/readme/tour-zh.mp4) · [用快捷搜索练习写需求](workflows/quick-search.md) · [看完整的交付记录](getting-started/first-verified-delivery.md)

## 打开第一个项目

1. [安装工作台](getting-started/install.md)，登录并修改初始密码。远程使用时，先确认哪台机器在运行服务。
2. [添加仓库](01-quickstart.md#添加一个项目)，核对分支和助手。选一个可以安全试验的项目。
3. [给 Main Agent 一个文件](01-quickstart.md#核对真实回复)，检查它读了什么、结论来自哪里。示例里有 Codex 和 Antigravity 的真实回复。

## 组织团队

| 你现在想做什么 | 打开这里 |
| --- | --- |
| 再找一个人检查我的方案 | [指派只读评审者](workflows/team.md#指派一名评审者)，核对回复和文件变动 |
| 让多位成员从不同角度找漏洞 | [Team 与 Swarm](workflows/team.md)，设置共同目标、职责、工作树与预算 |
| 把评审者拉进同一个讨论 | [频道与私下追问](workflows/channel-to-prd.md)，保留决策和分歧 |
| 交给开发前核实需求和设计 | [PRD 与设计评审](workflows/prd-design-review.md)，把验收条件关联到对应版本 |

## 从方案到验收

| 所处阶段 | 下一步 |
| --- | --- |
| 需求已写好 | [发布 PRD 并匹配路线](workflows/quick-search.md)，确认任务编号 |
| 方案等待批准 | [审阅启动影响](workflows/controlled-workflow-start.md)，检查权限、配置和交付策略 |
| 开发进行中 | [查看任务](08-new-task-agent-squad.md)，从[工作项和 Loop](06-web-observability-e2e.md)进入某次执行 |
| 运行停住了 | [找出等待条件](06-web-observability-e2e.md#运行停住了怎么办)，辨别是需要审批、验证失败还是执行超时 |
| 任务显示通过 | [核对交付版本](getting-started/first-verified-delivery.md#核对交付版本)，检查目标分支、测试和完成凭据 |

## 让项目持续运行

[安排周期报告](workflows/automations.md) · [接手浏览器终端](24-web-terminal.md) · [检查服务状态](06-web-observability-e2e.md#从哪里查起)

<details>
<summary>维护者与贡献者</summary>

- [项目接入](20-project-bootstrap-workflow-ignition.md) · [控制面配置](02-zf-yaml-control-plane.md) · [技能与工作树](05-skills-workdirs-git-evidence.md)
- [核心概念](concepts/README.md) · [运行时](04-harness-runtime.md) · [规划与任务图](13-plan-task-map-orchestrator-dispatch.md) · [交付追踪](14-delivery-trace-usage.md)
- [工作流](workflows/README.md) · [频道机制](15-channel-collaboration.md) · [集成](integrations/README.md) · [运维](operations/README.md) · [参考资料](reference/README.md)

</details>
