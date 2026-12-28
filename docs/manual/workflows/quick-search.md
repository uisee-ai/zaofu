# 为 Orbit 设计快捷搜索

[English](quick-search.en.md) · [手册](../00-index.md) · [观看 20 秒演示](../../../assets/readme/tour-zh.mp4)

这次练习在启动前结束。你将发布一版需求，从确认记录找到任务，再判断是否应该让智能体开始开发。示例使用带标准 PRD 工作流的测试项目 Orbit，界面为英文。

## 从空白对话开始

[接入一个测试仓库](../01-quickstart.md#添加一个项目)，打开 **Chat → New chat**，核对下方的项目名和 Git 分支。已有对话时可以另开一条，原来的审阅记录会留在原对话中。

[![空白的 Orbit 对话，输入区下方显示项目和分支](../../../assets/readme/chat.png)](../../../assets/readme/chat.png)

打开右上角 **More chat actions → View requirements**，点 **Publish**。在标题框填入 `Quick search`，将下面的内容粘贴到 **PRD Markdown**，然后点 **Publish revision**。这一步直接使用你写的文字。

```markdown
# Quick search

## Goal
Open search from anywhere in Orbit.

## Acceptance criteria
- AC-1. Press Ctrl + K to focus the search field.
- AC-2. Press Escape to return to the previous view.

## Scope
Update the search panel and keyboard tests.

## Verification
Check both shortcuts from the project list and an open document.
```

## 先确认行为，再选择路线

打开刚发布的版本。如果你离开过页面，可以在原对话的 **Reviews in this chat → Review requirements** 里找回。核对两个快捷键的预期行为。需要补充时选 **Request changes**。确认内容后点 **Confirm & match**。

[![Quick search 需求原文与两条验收条件](../assets/tour/orbit-review.png)](../assets/tour/orbit-review.png)

记下 **Approval recorded** 旁的任务编号。此时只确认了需求，工作流还在[等待你选择路线](../assets/tour/orbit-route.png)。

| 工作台提供的选择 | 何时使用 |
| --- | --- |
| **Implement the approved requirements** | 目标明确，准备检查实现范围与分工 |
| **Research first** | 还要调查已有快捷键绑定或兼容性风险 |
| **Hold for now** | 保留任务，稍后再决定 |

路线取决于项目配置。如果提示 **No eligible workflow with complete inputs**，先检查项目是否有可用的 PRD 工作流、需求是否为当前版本、必要输入是否齐全。只创建了草稿配置的项目可能没有可用路线。处理后点 **Match again**。

## 找出不该启动的原因

选实现路线，点 **Preview Workflow → Prepare execution plan**。在 **Work items → Workflows → Needs attention** 找到刚才的任务，打开 **Execution plan**。核对 **Execution steps**、**Launch impact** 和 **Acceptance criteria**。

[![执行方案处于 Awaiting approval，右侧显示允许修改的路径和启动影响](../assets/tour/orbit-plan.png)](../assets/tour/orbit-plan.png)

这次方案列出了规划、实现、验证和评审，但 **Scope** 只包含 `docs/prd/`，搜索面板和键盘测试都在范围之外。**Launch impact** 还提示启动会在本地提交配置变更。保留 **Awaiting approval**，到这里演示就完成了。

真实项目可点 **Ask Agent to revise**，请助手补齐实际源码和测试路径，再核对新版本。修订可能调用模型。只有确认影响并获得授权后才启动。

[检查审批与合并条件](controlled-workflow-start.md) · [看一次已完成的独立交付](../getting-started/first-verified-delivery.md)
