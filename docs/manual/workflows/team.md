# 用 Team 分工

[English](team.en.md) · [对话入门](../01-quickstart.md) · [频道与 PRD](channel-to-prd.md)

先选项目，打开 **Chat → Team**。一个人可以负责的问题用 **Assign**。需要并行分析、汇总和独立复核时用 **New Swarm**。只想记录问题或收集意见，先开 [Channel](channel-to-prd.md)。

## 检查执行条件

在 **Provider** 查看实际可选项。当前[团队能力检查](../../../src/zf/web/main_bot_providers.py)支持 Codex 和 Antigravity 的团队操作。在只有 Claude Code 的设备上，项目对话可以选择 Claude，团队表单显示 **No available provider**。请先在运行工作台的机器上安装、登录受支持的 CLI，确认工作台进程能找到它，再重新检查。仅更改聊天模型无法补齐缺失的 CLI。

## 指派一名评审者

先准备[单词计数的三个例子](../01-quickstart.md#添加一个项目)。在 **Chat → Team → Assign** 里填成员名 `Input review`，选择 **Review · Read only**、**Codex** 和主工作树。该角色可以直接查看主工作树。

1. 填写「只读 README.md。测试需要按顺序断言哪三个数字？用一行回答。不要修改文件。」
2. 点 **Dispatch**。观察成员从 **Running** 变成 **Replied**，核对答案 `0、3、4` 和 **Net file changes: 0**。这一步让成员检查了例子，尚未运行测试。
3. 点 **Link to Channel** 可以[在频道中单独追问](channel-to-prd.md#单独询问已关联的评审者)，也可以留在原对话中继续。

[![Codex 评审成员返回三个计数，文件净变更为零](../assets/tour/assign-result.png)](../assets/tour/assign.mp4)

[查看只读派工表单](../assets/tour/assign-ready.png) · [观看派工和回复](../assets/tour/assign.mp4)

## 设置多人并行评审

[![只读 Swarm 的目标、人数、复核方式和当前可用的提供方](../assets/tour/team-swarm.png)](../assets/tour/team.mp4)

[观看团队设置与启动前检查](../assets/tour/team.mp4) · [查看写入时缺少工作树的提示](../assets/tour/team-worktrees.png)

1. 在 **Team** 页选 **New Swarm**。填写 **Shared goal**，例如「评审单词计数器。第一位作者核对标准输入和输出，第二位作者分析空输入和连续空格。汇总一份测试计划，列出仍有分歧的地方。」把必要信息写入共享目标。成员能看到目标和共享看板上的帖子。
2. **Authors** 选 2，可选 1 至 6。检查页面上的人数，示例包含一位协调者、两位作者和一位复核者。
3. 保持 **Write in isolated worktrees with approvals** 未勾选。**Read-only method** 可选常规汇总、终稿复核或按风险分工并复核终稿。检查 **Channel name**、**Provider**、**Members and checkouts** 和所选分支。
4. 确认可用预算和时间限制后才点 **Confirm and launch**。这会创建频道并在后台派工。到 **Board** 查看分工、成员回复和阻塞项，打开对应成员继续跟进。在频道核对复核结论与未解决问题。

Swarm 设置录像展示缺少可用助手和工作树时的提示。上方单人评审录像实际派出了一名成员。多人 Swarm 需要另行启动。

## 允许写入前

每位作者需要独立的 Git 工作树。先在项目仓库用 `git worktree list` 核对分支和路径。勾选写入后，给每位作者指定工作树、允许修改的确切文件和已有的 Python 或 Node 测试。多位作者写入还需选择组合测试。工作树数量不足时返回只读模式或补齐工作树。

逐次检查写入审批中的目标版本、文件和测试。对照[测试证据检查](../../../src/zf/web/main_bot_swarm_evidence.py)核实版本与文件内容。若要交付到项目，继续走[工作流审批](controlled-workflow-start.md)。
