# 修复拒绝返工后的工作流图与重新派发状态

> 状态: done
> 实现 commit: b48a5223 fix: preserve admitted task evidence and follow authorized discovery retries

- 目标：处理监工时发现的工作流证据展示问题。候选复核时，未准入的返工不得覆盖原任务的交付凭证。重启新的复核轮次需要实际派发才显示运行。
- 复现：8001 的 modules 图显示 4 个 Done、10 个 Draft，而内核已完成 13 个任务。重启后 `evt-92573659a7fa` 执行同一冻结候选的复核，交付卡仍显示旧阻塞。
- 方法：只修复投影，补拒绝与未拒绝、跨运行、待准入及新派发的测试。用 agent-browser 回看实际网页。

## 验证结果

- 新增端到端投影用例先复现 2 项失败，修复后跨运行、父代不匹配、未授权、未派发、变更提交、历史游标等 14 项通过。聚焦 225 通过。相对 `d433a009` 的自动回归 1026 通过，Web 类型和单测通过，门禁 55 通过及 1 跳过，冒烟 10 通过。
- 已审计 `evt-5a6b5a167d9e`、`evt-cb608edfe4e7`、`evt-388567673c99`、`evt-92573659a7fa`。同一批原始事件回放从 4 Done / 10 Draft 恢复到 13 Done / 1 In Progress。
- 仅重载 8001。agent-browser 确认 13 Done、1 In Progress、0 Evidence Missing，交付卡从 Blocked 恢复为 Running / Reviewing、Active roles 1，控制器与 tmux 进程保持不变。
