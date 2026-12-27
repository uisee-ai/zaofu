# 修复同编号任务重开后任务图误报 Evidence Missing

> 状态: done
> 实现 commit: 3486825e fix: prefer current task records over superseded archives in workflow graphs
> 授权: 用户要求记录并修复 8001 工作流证据误报，持续监工
> 起点: 086154c4

## 范围和验证

- step -> verify 复现已归档的 TASK-ROAM-05 同编号重新开发时旧终态覆盖当前状态，核对当前绑定和独立执行历史。
- step -> verify 仅修复工作台读模型，验证任务图和 HTTP 缓存，保留真实缺证拦截、跨 Run 隔离和已完成记录。
- step -> verify 执行相关回归和 Web 验证，通过 agent-browser 检查 8001 页面。

## 验证结果

- 原版两个回归均失败，修复后任务图、工作台缓存及预览 136 通过。按变更范围执行 dev-verify，270 通过，Web 类型检查和单元测试通过。premerge 55 通过 1 跳过，流程烟测 10 通过。
- 实际事件重建及 8001 的 agent-browser 0.45 复验一致。重载前 05 被旧归档覆盖，重载 Web 后 10 Done、2 In Progress（父任务与 05）、1 Cancelled、0 Evidence Missing。控制器和 tmux 面板不变。截图 reports/cangjie-roam-phase2-20261225/phase2-current-05-fixed.png。
- 此修复只变更 Web 投影，不改内核事件。未触发新模型验收。
