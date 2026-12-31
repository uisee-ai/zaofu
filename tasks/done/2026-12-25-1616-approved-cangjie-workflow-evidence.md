# 修复模块图错误显示 Evidence Missing

> 状态: done
> 实现 commit: 0e451a89 fix: show verified pipeline integration receipts in workflow module status
> 2026-12-25 UTC，用户明确报障并要求修复。与候选冻结修复按独立路径提交。

## 现场与验收

- step -> verify: agent-browser 0.45.0 在 8001 的指定模块图复现，13 个完成任务都显示 Evidence Missing。现场是 task.done 绑定 integration.queue.integrated 和独立集成回执，task.done.accepted 数量为 0。
- step -> verify: 仅凭任务表完成状态、无回执或跨运行、跨任务、过期代际、篡改证据均不得显示已完成。保持历史读取和原有接纳方式。
- step -> verify: 回执修复与损坏可使缓存失效。使用 agent-browser 核对用户原链接和详情。

## 验证结果

- 复现当前和部分更新代际各一次误报。专项测试 143 通过，含侧文件损坏、恢复与 ETag 行为。相对 4218ebcf 的 dev-verify 选择 13 个文件，272 项通过，Web 类型和单元检查通过。
- 8001 已重新加载，后台控制器与活动会话未被重启。使用 agent-browser 0.45.0 和 Chrome 149.0.7827.55 访问用户指定的 graph=modules 链接。修复前完成的 13 项全报 Evidence Missing，修复后 13 Done、0 Evidence Missing、1 Todo（PRD 入口）。展开 TASK-10-R1 来源与执行证据，可见 evt-5cec8b0aae79。截图位于本工作树本地 reports/cangjie-prd52-neon-20261225/agent-browser-modules-{before,after,detail}.png。
- 保留任务范围与集成回执逐项校验，没有修改 Cangjie 状态或整体验收结论。
