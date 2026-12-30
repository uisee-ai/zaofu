> 状态: active

# Kite 暴露的工作流 P0 与 P1 修复

基线 8220cc14。保留监督模式、源码审批、候选绑定和原运行现场。

- P0-01 跨任务证据 -> verify: 允许重规划保留未归属的明确失败，禁止越权写入、缺失或重复证据。
- P0-02 回执 -> verify: 接收、拒绝和实际应用分开，拒绝及未生效不得记成功，核对决定与重新规划事实。
- P0-03 已拒绝决策 -> verify: 校验授权、冻结证据与版本后受控重新审阅，重复提交和重启不重复派工。
- P1-01 计划 -> verify: 提前发现集成验收责任、缺少范围及测试文件归属，保留独立候选验收。
- P1-02 输入 -> verify: 无效范围和 PRD 明确报错，保留标准工作项类型。
- P1-03 投影 -> verify: 列表与实际活动一致，收件箱区分审批与运行等待，使用 Agent Browser。
- 在隔离环境重放 Kite 真实证据并核对合成故障反例，不修改在线运行。

## 实现范围

- Run Manager 通过受控的 Web 决策重新审阅原冻结证据，内核校验并生成独立的语义检查请求。人工授权限于重审，不授予写权限、交付或合并权限。
- 自动和人工触发的重新规划共享后继任务图核验。旧回执在投影时重新判断，原始事件保留。
- 规划契约增加可选的集成回归文件清单。接收新验收结果时拒绝格式错误的路径。保留原有 Feat 与 Issue 归一化规则。列表和收件箱消费运行等待状态。
- 入口为 `run_manager_tick`、`candidate-recovery-decision`、`reconcile_candidate_recovery`、`apply_orchestrator_agent_decision` 与 `evaluate_plan_candidate_preflight`。
- 调用方回归见 `tests/test_candidate_review_recovery.py` 与 `tests/test_candidate_workflow_boundaries.py`。本地说明 `docs/impl/kite-candidate-review-recovery.md` 由仓库忽略。
