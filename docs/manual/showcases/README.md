# 操作视频

[English](README.en.md) · [手册首页](../00-index.md)

**离线播放** · 在本地检出的仓库中用浏览器打开 [index.html](../assets/tour/index.html)。保留整个 `tour` 文件夹即可选集、切换语言和查看原图。

在 Ubuntu 上运行 ZaoFu，使用 Docker 中的 Chromium 录制实际页面。示例项目、问题和 PRD 专为本次操作创建。视频为无声 MP4，点击标题打开。若网页只显示文件信息，请下载播放或在本地打开 `docs/manual/assets/tour/` 中的文件。

录屏展示真实工作台操作，未使用模拟模型回复。设备的 Claude Code 授权失效，团队所需的助手也未就绪。工作流保留在待审批状态。内容不包括模型成功回复、实际派工、恢复成功或交付完成。

| 视频 | 时长 | 观察要点 | 步骤 |
| --- | ---: | --- | --- |
| [首次设置与密码入口](../assets/tour/setup.mp4) | 0:17 | 选择助手、检查 tmux、进入工作区、打开改密表单。 | [手册](../01-quickstart.md) |
| [接入项目](../assets/tour/project.mp4) | 0:27 | 检查路径，选择 Python 和 Claude Code，初始化后从 Overview 切到 Chat。 | [手册](../01-quickstart.md) |
| [Main Agent](../assets/tour/chat.mp4) | 0:21 | 选择 Plan、查看命令、引用 README，准备一条只读请求。停在发送前。 | [手册](../01-quickstart.md) |
| [创建频道](../assets/tour/channel.mp4) | 0:23 | 发送一条本地消息，查看未通知成员的回执。 | [手册](../workflows/channel-to-prd.md) |
| [成员与讨论模式](../assets/tour/members.mp4) | 0:15 | 查看新增角色的权限和讨论设置。没有授予权限。 | [手册](../workflows/channel-to-prd.md) |
| [Team 与 Swarm](../assets/tour/team.mp4) | 0:21 | 比较单人派工和并行评审的配置，查看缺少助手与工作树时的提示。 | [手册](../workflows/team.md) |
| [发布 PRD](../assets/tour/prd.mp4) | 0:19 | 由人粘贴 Markdown，发布草稿并打开阅读器。 | [手册](../getting-started/first-verified-delivery.md) |
| [确认与匹配](../assets/tour/match.mp4) | 0:19 | 审阅来源，确认版本，查看生成的任务与路线。 | [手册](../getting-started/first-verified-delivery.md) |
| [查看任务](../assets/tour/task.mp4) | 0:13 | 从 Todo 核对两条验收条件与交接单中的证据缺口。 | [手册](../08-new-task-agent-squad.md) |
| [预览与生成方案](../assets/tour/workflow.mp4) | 0:20 | 对照范围和角色，查看配置变更。停在执行审批前。 | [手册](../getting-started/first-verified-delivery.md) |
| [Work items](../assets/tour/work-items.mp4) | 0:24 | 找到待审批方案，查看执行图、产物页和 YAML。 | [手册](../06-web-observability-e2e.md) |
| [Loop 与 Traces](../assets/tour/loop.mp4) | 0:23 | 查看启动前的空时间线、等待条件和提案事件。 | [手册](../06-web-observability-e2e.md) |
| [Web Terminal](../assets/tour/terminal.mp4) | 0:23 | 通过 Herdr 打开真实 Claude Code 终端，查看控制菜单。未调用模型。 | [手册](../24-web-terminal.md) |
| [自动化模板](../assets/tour/automations.mp4) | 0:12 | 预览定期报告和时区设置，未保存或发送。 | [手册](../11-feishu-automation-kanban-sync.md) |
| [运行诊断](../assets/tour/operations.mp4) | 0:13 | 从 Traces 查看运行状态与未启用的遥测，再回看事件。 | [手册](../21-metrics-observability-operations.md) |

早期的[跨设备终端案例](web-terminal.md)保留了当时的客户端与版本信息。当前按钮和流程以[终端手册](../24-web-terminal.md)为准。
