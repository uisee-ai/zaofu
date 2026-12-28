# 从手写 PRD 到待审批的工作流

[English](first-verified-delivery.en.md) · [先接入项目](../01-quickstart.md) · [工作项与 Loop](../06-web-observability-e2e.md)

下面用单词计数器演示从需求到执行方案的全过程。你可以直接粘贴 Markdown，先走到 **Awaiting approval**，无需等待模型生成需求。示例保留了一个需要修改的范围问题。**请停在审批前**，先核对自己项目的实际路径。

## 1. 发布一个版本

在项目的 **Chat** 中新建对话。点击右上角 **More chat actions** 的省略号，选择 **View requirements**。在右侧的 **PRD** 页点击 **Publish**。标题可以留空，由一级标题推断。把下面的内容粘到 **PRD Markdown**，点 **Publish revision**。

```markdown
# Word counter

## Goal
Count words on standard input using Python 3. Print one integer and a newline.

## Acceptance criteria
- AC-1. Empty input prints 0.
- AC-2. Two words separated by repeated spaces print 2.

## Scope
Use src/counter.py and tests/test_counter.py. No new dependencies.

## Verification
python3 -m unittest discover -s tests
```

[![PRD 发布表单中的可选路径和 Markdown 正文](../assets/tour/prd-publish.png)](../assets/tour/prd.mp4)

如果仓库已有 `docs/prd/*.md`，可在文件列表中选 **Preview and pin**。发布后应能看到带版本号的草稿。关闭页面后找不到草稿时，打开 **Conversations** 选回发布时的对话。不同会话各自保留需求记录。

## 2. 确认需求，核对生成的任务

从 **Reviews in this chat → Review requirements** 打开阅读器。用 **Full text** 或 **Source** 逐项检查输入、输出、验收条件与允许修改的路径。需要改动时选 **Request changes**。若审批按钮不可用，先刷新 **PRD**，重新审阅最新草稿。

[![PRD 阅读器中的版本、验收条件与 Confirm & match](../assets/tour/prd-review.png)](../assets/tour/match.mp4)

在这个测试项目中，点击 **Confirm & match** 后，卡片变成 **Approval recorded**，出现一个 `TASK-PRD-…` 编号和 **Workflow Route Match**。在 **Tasks** 的 **Todo** 列可以找到同名任务，点开能读到两条验收条件。此时还没有启动工作流。

[观看确认与匹配](../assets/tour/match.mp4) · [查看路线卡片](../assets/tour/match-matched.png) · [查看任务和交接单](../assets/tour/task.mp4)

## 3. 先预览，再生成方案

| 路线卡片 | 适用场景 |
| --- | --- |
| **Implement the approved requirements** | 目标和验收条件已明确。示例项目推荐 `delivery:prd:standard`。 |
| **Research first** | 要先调查现状和风险。先确认项目提供的研究路线和预期报告。 |
| **Hold for now** | 保留任务，稍后再选路线。 |

选择第一项，点击 **Preview Workflow**。按任务编号核对目标、范围、执行者、验收条件和复核者。展开 **Nodes, triggers and roles** 查看各阶段的关系。可选路线取决于当前项目的 `zf.yaml`。

[![路线预览中的 Scope、执行者和阶段列表](../assets/tour/workflow-preview.png)](../assets/tour/workflow.mp4)

**本例需要复核范围。** PRD 提到了 `src/counter.py` 和 `tests/test_counter.py`，预览中 **Scope** 却显示 `docs/prd/`。录屏继续点 **Prepare execution plan** 来查看差异，在 **Approve config and start** 前停止。遇到这种情况，请用 **Ask Agent to revise** 要求修正路径，核对新版本的任务范围及配置差异，确认两条验收条件仍然保留。

## 4. 离开对话后继续审阅

打开 **Work items → Workflows → Needs attention**，选择刚才的目标。应看到 **Awaiting approval**、**Not started** 和两条验收条件。检查 **Execution plan**、**Execution graph**、**Raw YAML** 及启动影响。若显示 **Commits zf.yaml to local Git**，启动会提交本地配置。先检查 `git status --short`，不要夹带无关变更。

[![工作流方案的阶段、启动影响和审批按钮](../assets/tour/work-items-proposal.png)](../assets/tour/work-items.mp4)

命令行也能核对路线和最近事件。在项目根目录运行，替换任务编号。

```bash
zf workflow routes --task TASK-ID
zf status
zf events --last 3
```

在 [Loop 和 Traces](../06-web-observability-e2e.md) 中，`workflow.request.proposed` 表示已有提案。此时没有工作者尝试是预期现象。

## 5. 获准执行后如何验收

以下步骤需要正确的范围、可用的模型账号、预算和执行授权。录屏没有执行这一段。

1. 复核刚才的版本并完成项目要求的启动审批。观察 **Activity** 中的实际执行和 **Inbox** 中待处理的问题。若后续计划还有审批要求，请继续逐项核对。
2. 在 **Artifacts** 中找到产物与验证记录。核对实现和检查针对同一候选版本。若项目要求本地合并，再单独查看[合并审批](../workflows/controlled-workflow-start.md)。
3. 在要验收的版本执行以下命令。前两条应分别输出 `0` 和 `2`，测试应覆盖两种输入。发现失败时保留失败命令、实际输出和版本信息，转到[恢复指南](../operations/recover-long-running-run.md)。

```bash
python3 src/counter.py </dev/null
printf 'red  blue' | python3 src/counter.py
python3 -m unittest discover -s tests
```
