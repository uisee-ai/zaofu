# 修复同编号任务重开后任务图误报 Evidence Missing

> 状态: active
> 授权: 用户要求记录并修复 8001 工作流证据误报，持续监工
> 起点: 086154c4

## 范围和验证

- step -> verify 复现已归档的 TASK-ROAM-05 同编号重新开发时旧终态覆盖当前状态，核对当前绑定和独立执行历史。
- step -> verify 仅修复工作台读模型，验证任务图和 HTTP 缓存，保留真实缺证拦截、跨 Run 隔离和已完成记录。
- step -> verify 执行相关回归和 Web 验证，通过 agent-browser 检查 8001 页面。
