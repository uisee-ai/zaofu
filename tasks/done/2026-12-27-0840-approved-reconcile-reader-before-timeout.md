# 读者超时判定前核对已准入的真实回执

> 状态: done

仓颉第三次独立验收在 08:38:55 已由内核准入，操作与尝试均成功。08:39:00 扇出在结果投影前仍按空闲终止。沿已批准的持久化恢复和状态一致性方向修复。

- step -> verify: 在真实扇出入口模拟先准入、后投影的时序，复现错误超时和重复重试风险。
- step -> verify: 在过期决策前对照当前派发的真实准入，保留结果原有裁决，覆盖失败结果、错误身份、缺少回执和有效截止时间。
- step -> verify: 隔离回放当前事件、执行调用方及分层回归，核验新一轮真实独立验收。保留此前不可变失败记录，限定恢复在本阶段。

> 实现 commit: 4bf07830 fix: project admitted Reader results before fanout timeouts

## 交付与验证

- 基于 fe8c913c。超时或重派前重新检查同一内核派发、工作流、操作、请求哈希、尝试与结果来源。由原始验收入口处理源结果。若仅有准入事件，等待仍受空闲阈值和原有阶段截止限制。
- 真实事件在 evt-033a31a874fb 前截断，仅在临时副本中回放。静默 943 秒，原保护已结束。修复后两次检查合计仅产生一次 fanout.child.completed、一次 fanout.aggregate.completed 和一次 flow.discovery.completed，未调用模型，未改写正式事件。真实运行的历史超时仍需受控重试。
- 先重现通过、拒绝两项错误超时。22 项边界、273 项聚焦测试通过。分层回归 4,294 通过、9 跳过，合并前检查 55 通过、1 跳过，模拟工作流 10 通过。各组存在交集。
- 证据见本工作树 reports/cangjie-graph-recovery-20261227/ 的 timeout-red、timeout-green、timeout-replay、timeout-focus、timeout-plan、timeout-run、timeout-gate。
