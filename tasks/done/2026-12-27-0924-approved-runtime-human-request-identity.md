# 运行处置请求与内核使用同一人工决策身份

> 状态: done

仓颉在 09:22:57 正式交付后，内核无人工待办，运行处置接口仍返回 1 条已解决的请求和 2 条对应通知。仅修复只读运行处置视图的关联与历史归档，不改变审批收件箱范围、权限或内核决策。

- step -> verify: 通过实际运行处置 API 复现没有显式令牌时的重复记录与通知滞留。
- step -> verify: 复用内核决策身份规则，仅对明确引用来源的同运行关联通知投影终态，保留未处理、其他运行及无关联通知。
- step -> verify: 核实历史可见与审批边界，用真实事件只读重放，执行分层回归和 agent-browser 验证。

> 实现 commit: de168a90 fix: reconcile legacy runtime requests with Run Manager decisions

## 交付与验证

- 基于 e528feb3，运行处置 API 先复现无显式令牌的升级记录与内核使用不同标识。修复后通过 37 项聚焦、870 项分层测试，合并前检查 55 通过、1 跳过。失败的处置、无关联及其他运行的提醒仍保留。
- 4,045、4,050 和 4,071 条真实事件分别回放未处理、已确认待应用和已应用状态。处置视图只读，审批收件箱范围及受控操作权限不变。
- 8002 运行处置页通过 agent-browser 实测从 3 条滞留待办降为 0，包含历史时可见 4 条。API 为两条 applied、两条 superseded，原始决策和对应通知都有记录。未变更控制器、模型或 8001。
- 证据见本工作树 reports/cangjie-graph-recovery-20261227/ 的 decision-red、decision-focus、decision-replay、decision-plan、decision-run 和 decision-gate。
