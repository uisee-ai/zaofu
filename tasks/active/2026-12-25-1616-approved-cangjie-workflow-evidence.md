# 修复模块图错误显示 Evidence Missing

> 状态: active
> 2026-12-25 UTC，用户明确报障并要求修复。与候选冻结修复按独立路径提交。

## 现场与验收

- step -> verify: agent-browser 0.45.0 在 8001 的指定模块图复现，13 个完成任务都显示 Evidence Missing。现场是 task.done 绑定 integration.queue.integrated 和独立集成回执，task.done.accepted 数量为 0。
- step -> verify: 仅凭任务表完成状态、无回执或跨运行、跨任务、过期代际、篡改证据均不得显示已完成。保持历史读取和原有接纳方式。
- step -> verify: 回执修复与损坏可使缓存失效。使用 agent-browser 核对用户原链接和详情。
