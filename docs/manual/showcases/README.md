# 操作视频

[English](README.en.md) · [手册首页](../00-index.md)

[**从 Main Agent 到工作流方案 · 20 秒**](../../../assets/readme/tour-zh.mp4)

连续点两次撤销会怎样？先看 Main Agent 查阅项目规则，再看 **Team** 两位成员并行评审，最后在**频道**私下追问其中一位。短片将真实 Codex 会话的界面特写配上音乐，结尾停在**工作流**的待审批方案。

**离线播放** · 在本地检出的仓库中用浏览器打开 [index.html](../assets/tour/index.html)。保留整个 `tour` 文件夹即可选集、切换语言和查看原图。

下表中的分步实录均为无声 MP4。点击标题即可打开。如果只看到文件信息，请下载或用离线播放器观看。录屏来自 Docker 中的 Chromium，部分等待回复的时间已缩短。

新 Ubuntu 设备用于验证安装。Codex 和 Antigravity 对话、Team 派工、私下追问和轻量 PRD 执行在本机的独立工作区完成。手写 PRD 示例有范围偏差，保留在待审批状态。**counter-lab** 的任务通过后，父级触及演示时限。**counter-proof** 使用默认轻量工作流，交付到了示例仓库。

| 视频 | 时长 | 观察要点 | 步骤 |
| --- | ---: | --- | --- |
| [首次设置与密码入口](../assets/tour/setup.mp4) | 0:17 | 选择助手、检查 tmux、进入工作区、打开改密表单。 | [手册](../01-quickstart.md) |
| [接入项目](../assets/tour/project.mp4) | 0:27 | 检查路径，选择 Python 和 Codex，初始化后从 Overview 切到 Chat。 | [手册](../01-quickstart.md) |
| [Main Agent](../assets/tour/chat.mp4) | 0:20 | 选择 Plan、查看命令、引用 README，准备一条只读请求。停在发送前。 | [手册](../01-quickstart.md) |
| [用 Codex 读文件](../assets/tour/codex.mp4) | 0:27 | 选择模型和 Plan，引用 README.md，核对返回的 0 和 3。 | [手册](../01-quickstart.md) |
| [核对 Antigravity 的回复](../assets/tour/antigravity.mp4) | 0:18 | 重新打开通过 Main Agent 接口提交的对话，展开文件读取记录，对照答案 4。 | [手册](../01-quickstart.md) |
| [创建频道](../assets/tour/channel.mp4) | 0:23 | 发送一条本地消息，查看未通知成员的回执。 | [手册](../workflows/channel-to-prd.md) |
| [成员与讨论模式](../assets/tour/members.mp4) | 0:15 | 查看新增角色的权限和讨论设置。没有授予权限。 | [手册](../workflows/channel-to-prd.md) |
| [Team 与 Swarm](../assets/tour/team.mp4) | 0:21 | 比较单人派工和并行评审的配置，查看缺少助手与工作树时的提示。 | [手册](../workflows/team.md) |
| [指派一名评审者](../assets/tour/assign.mp4) | 0:25 | 让 Codex 只读检查三个例子，核对 Replied 和零文件改动。 | [手册](../workflows/team.md) |
| [把团队关联到频道](../assets/tour/link.mp4) | 0:19 | 选择成员，创建 Counter review 频道，检查关联和空时间线。 | [手册](../workflows/channel-to-prd.md) |
| [私下追问评审者](../assets/tour/follow.mp4) | 0:24 | 在 Private 里询问纯空白输入，核对答复和频道时间线。 | [手册](../workflows/channel-to-prd.md) |
| [发布 PRD](../assets/tour/prd.mp4) | 0:19 | 由人粘贴 Markdown，发布草稿并打开阅读器。 | [手册](../08-new-task-agent-squad.md#复现录像里的单词计数任务) |
| [确认与匹配](../assets/tour/match.mp4) | 0:19 | 审阅来源，确认版本，查看生成的任务与路线。 | [手册](../08-new-task-agent-squad.md#复现录像里的单词计数任务) |
| [查看任务](../assets/tour/task.mp4) | 0:13 | 从 Todo 核对两条验收条件与交接单中的证据缺口。 | [手册](../08-new-task-agent-squad.md) |
| [预览与生成方案](../assets/tour/workflow.mp4) | 0:20 | 对照范围和角色，查看配置变更。停在执行审批前。 | [手册](../workflows/controlled-workflow-start.md) |
| [Work items](../assets/tour/work-items.mp4) | 0:24 | 找到待审批方案，查看执行图、产物页和 YAML。 | [手册](../06-web-observability-e2e.md) |
| [Loop 与 Traces](../assets/tour/loop.mp4) | 0:23 | 查看启动前的空时间线、等待条件和提案事件。 | [手册](../06-web-observability-e2e.md) |
| [跟踪已启动的 PRD](../assets/tour/running.mp4) | 0:18 | 在另一个项目按 Running 筛选，查看轻量 PRD 的 Activity 与尚未结束的尝试。 | [手册](../06-web-observability-e2e.md) |
| [核对任务验证事件](../assets/tour/verified.mp4) | 0:15 | 在 Loop 对照开发与验证记录，查看事件来源。父级候选验证另行跟踪。 | [手册](../06-web-observability-e2e.md) |
| [核对最终交付](../assets/tour/outcome.mp4) | 0:20 | 在 counter-proof 筛选 Completed，核对交付提交、完成回执和父级验证与评审。 | [手册](../getting-started/first-verified-delivery.md) |
| [Web Terminal](../assets/tour/terminal.mp4) | 0:23 | 通过 Herdr 打开真实 Claude Code 终端，查看控制菜单。未调用模型。 | [手册](../24-web-terminal.md) |
| [自动化模板](../assets/tour/automations.mp4) | 0:12 | 预览定期报告和时区设置，未保存或发送。 | [手册](../workflows/automations.md) |
| [运行诊断](../assets/tour/operations.mp4) | 0:13 | 从 Traces 查看运行状态与未启用的遥测，再回看事件。 | [手册](../21-metrics-observability-operations.md) |

早期的[跨设备终端案例](web-terminal.md)保留了当时的客户端与版本信息。当前按钮和流程以[终端手册](../24-web-terminal.md)为准。
