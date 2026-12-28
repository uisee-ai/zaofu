# 从需求查看任务和分工

[English](08-new-task-agent-squad.en.md) · [PRD 示例](workflows/quick-search.md) · [Team 与 Swarm](workflows/team.md)

在 **Tasks** 页面点击 **New task** 会转到 **Chat**。先说明目标、范围和验收标准。也可以在对话里发布 PRD 并使用 **Confirm & match**，或从[频道中已确认的 PRD](workflows/channel-to-prd.md)发起任务交接。若出现任务提案，先检查标题、路径、优先级和验收条件再确认。

## 复现录像里的单词计数任务

在测试项目打开 **Chat → More chat actions → View requirements → Publish**。将下方文字粘贴到 **PRD Markdown** 后点 **Publish revision**。已有 `docs/prd/` 文件时，也可以选择 **Preview and pin**。

<details>
<summary>复制录像中的需求原文</summary>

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

</details>

在原对话审阅两条验收条件，点 **Confirm & match**，记下 **Approval recorded** 旁的任务编号。录像中这条任务出现在 **Todo**。无需批准执行就可以检查交接单。

[发布版本](assets/tour/prd.mp4) · [确认并匹配任务](assets/tour/match.mp4) · [查看路线选项](assets/tour/match-matched.png)

## 检查任务详情

1. 从 **Tasks → Board** 找到对应任务。使用 **List** 或 **Table**、筛选和排序缩小范围。切换项目后请重新核对任务编号。
2. 打开 **Word counter**，核对两条验收条件、来源和最近进展。打开「交接单分栏、依据与恢复条件」，查看内核已核验事实、缺失的证据和智能体备忘。
3. 在 **Work items → Workflows** 中搜索同一编号，查看提案或运行状态。若仍在 **Awaiting approval**，当前只有待审方案。不要仅凭一条任务会话回复就判定已完成。

[![单词计数器任务中的验收条件和交接单](assets/tour/task-handoff.png)](assets/tour/task.mp4)

[录屏中的任务](assets/tour/task.mp4)来自 Chat 中的 PRD 确认。它仍在 Todo，尚无验收证据。要在 Chat 内给助手安排工作，请看 [Team](workflows/team.md)。以下是运行时开发者使用的分工意向接口。

## 提出 Assignment Intent

在 Task 的 `Summary` 中找到 `Assignment Intent`，填写需要变更的字段：

- `Role`：期望承担工作的角色或实例；
- `Backend`：Codex、Claude Code 等已配置 backend；
- `Channel`：需要关联的 Channel Group；
- `Supervisor`：期望的监督入口；
- `Reason`：本次分配意图的原因。

点击 `Propose Assignment` 后，Web 追加 `assignment.intent.proposed`：

```json
{
  "type": "assignment.intent.proposed",
  "payload": {
    "task_id": "TASK-...",
    "role": "dev-ui",
    "backend": "codex",
    "channel_id": "",
    "supervisor": "",
    "reason": "operator assignment intent",
    "dispatches": false
  }
}
```

`dispatches=false` 是硬约束。这条事件记录可审计的分配意图，不改变当前 Worker，也不等于
`task.dispatched`。真正启动工作仍需经过已批准的 Task-bound Workflow 或 Kernel 控制的
dispatch action。
