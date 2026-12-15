# Main Agent P0/P1 验收跟进

> 状态: active

基线 dev_nightly_1213 的 40665372。仅本轮批准的 P0/P1，核对其余参考方向，排除 Boost。GitLab 离线。实施说明见 docs/impl/agent-delivery-verification.md。

- step -> verify: 同一父聊天中批准、拒绝和取消不同成员，按回合区分执行状态、审批决定、冻结文件差异，核对停止边界和旧请求。
- step -> verify: 回归后改变工作树，列明偏移文件和历史证据，禁止验收，恢复后可重新核对。
- step -> verify: 模型在同一聊天内切换再重开，保留明确选择的推理强度，跨聊天隔离且不扩大权限。
- step -> verify: 选择第二个工单浏览器场景，检查创建、刷新、编辑、再次刷新及持久化，区分场景证据，保留原场景。
- step -> verify: 复测受控的 Codex、Antigravity 审批，记录真实与模拟结果和剩余范围。
