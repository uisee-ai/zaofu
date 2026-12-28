# 局部返工后，工作流活动视图漏计仍有效的跨代并行操作

> 状态: active

批准范围为修复 ZaoFu 局部返工后的活动投影，核实仓颉真实运行，不改变派工、审批权限或仓颉产品代码。

- 回放跨代并行及独立验证两个真实前缀 -> verify: 活动分别保留两项和一项，仍在执行的工作不显示为恢复中。
- 先用回归测试重现，再复测按任务替换、跨 Run 隔离、过期操作及整图替换 -> verify: 已被替代的操作不回流，其他任务保持可见。
- 检查工作流详情及相关调用方，运行门禁和定向测试 -> verify: 内核与 Dashboard 采用一致的活动范围，回放不触发调度或写入。

在 1225 合并提交 e2afca2e 复核仓颉 workflow-75bb25b90d2ff362。按原始事件顺序截取到 evt-090d1a6f686f（2026-12-28 04:02:35 UTC）。未写运行状态。

- 首次后继准入 evt-ea611ffa3418 的 7ae8e5d9146a 包含 TASK-P4-04-R1，新准入 evt-a6e2f01ae0a5 的 fae0313b7b2e 仅覆盖 TASK-P4-02-R1。
- reduce_workflow_operations 按 Run 得到两条 running 操作，分别是 02-R1 验证和 04-R1 实现。task_pipeline_generation_contexts 显示两者都匹配各自最新准入。心跳 evt-090d1a6f686f、evt-d345f39d96ad 分别匹配对应 active_attempt_id。
- project_workflow_activity 返回 running，active_operation_ids 仅包含 02-R1。workflow_activity._current_operations 在按任务归并之前使用整个 Run 的最新代次过滤。需核对 Main Agent、工作流、长程状态与恢复判断的调用方。
- 建议按 Run 与任务各自的有效准入核验并行操作，保留替代、撤销和过期尝试过滤。以原事件前缀验证两条并行可见，验证 02-R1 结束时 04-R1 仍可见，覆盖同 Task 重跑、整图替换与跨 Run 隔离。此问题只证实投影漏计，未证实派工丢失。

第二个真实状态也已复现。02-R1 在 evt-162e90d8b9a4 完成。04-R1 的 verify 由 evt-318af2e5459b 派出，evt-f8416044c957 仍有心跳。在 evt-c86f4a83e2e7 附近，操作归并和任务存储均显示 04-R1 仍在验证。project_workflow_activity 却返回 active_operation_ids=[]、phase=recovering。8003 工作流详情 API 也返回 lifecycle.execution_phase=recovering，同时 candidate_recovery.status=recovered。应区分已完成的规划恢复和仍在执行的独立验证。
