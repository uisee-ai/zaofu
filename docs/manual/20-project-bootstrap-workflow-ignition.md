# 从接入仓库到第一条工作流

[English](20-project-bootstrap-workflow-ignition.en.md) · [使用手册](00-index.md) · [首次登录](01-quickstart.md)

添加项目后，**Overview** 显示零个任务是正常的。你可以马上和 Main Agent 讨论代码。接下来如果需要独立验收、多人分工或交付记录，再为具体需求启动工作流。

## 先检查仓库

选择一个你有权操作的 Git 仓库。首次尝试时，用已经有一次提交的独立测试仓库，保留一份干净的基线。如果工作台在远程机器上，路径、助手账号和文件权限都以那台机器为准。

在项目选择器中点 **Add Project**。填写 **Server project path** 并点 **Inspect**，确认返回的路径和仓库一致。按页面提供的操作继续。

[![工作台检查已有仓库并展示技术栈和助手选项](assets/tour/project-inspect.png)](assets/tour/project.mp4)

| 看到的状态 | 应当检查什么 |
| --- | --- |
| 需要初始化 | 核对项目名称、技术栈和 **Primary provider**。可选填项目简介，点 **Initialize & Open** 前确认允许生成配置与 Git 钩子。 |
| 发现 `zf.yaml`，缺少运行状态 | 先核对配置中的 `project.state_dir`、挂载目录和权限。已有项目应先找回原来的运行目录。 |
| 可以注册或打开 | 用 **Register** 或 **Open** 继续，沿用现有配置和角色。 |
| **Blocked** | 展开诊断，检查路径、Git 状态、文件权限和当前会话的写入权限。 |

进入 **Overview** 后查看初始化结果。用编辑器检查配置、角色、Skill 和 Git 钩子的变更。打开 **Chat** 核对分支和工作树。先做一次[只读文件问答](01-quickstart.md#核对真实回复)，再决定是否允许修改文件。

## 让需求进入工作流

| 你已经有了 | 接下来做什么 |
| --- | --- |
| 一次讨论 | 在[频道](workflows/channel-to-prd.md)里收集意见，写下目标、允许修改的范围和可检查的验收条件。 |
| 一份 PRD | 在 **Chat → More chat actions → View requirements** 发布版本。审阅后点 **Confirm & match**，记下关联的任务编号。 |
| 一个任务 | 选择可用路线，点 **Preview Workflow** 检查分工和验证步骤。点 **Prepare execution plan** 生成方案。 |
| 一份待审批方案 | 在 **Work items → Workflows** 找到原任务，[核对启动影响与交付策略](workflows/controlled-workflow-start.md)。批准后查看运行编号和实际尝试。 |

一个项目可以有多条请求。**Request** 记录这次要做的事，**Run** 记录实际执行。频道的讨论记录和已确认的需求都可以继续保留，是否执行由你决定。

## 暂时没有合适的路线

路线取决于当前项目的工作流、角色、助手能力和必要输入。只生成草稿配置的项目可能还没有可选路线。先核对[项目配置](02-zf-yaml-control-plane.md)和已确认的需求版本，再重新匹配。

有些项目提供 **Research first**。适合先调查兼容性或现有方案。阅读调研报告、证据和未决问题后，再决定是否修订 PRD 并交给开发。

[跟做快捷搜索](workflows/quick-search.md) · [在 Loop 追踪执行](06-web-observability-e2e.md) · [验收交付](getting-started/first-verified-delivery.md)
