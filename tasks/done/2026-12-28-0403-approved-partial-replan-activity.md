# 局部返工后，工作流活动视图漏计仍有效的跨代并行操作

> 状态: done

> 实现 commit: 2ad09326 fix: retain active task stages across partial workflow replans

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

## 验收

- 修复前真实事件序号 9464、9577、10122 分别显示 1、0、0 个活动操作，后两个为 recovering。序号 10125 为执行预算终止。修复前 3 个投影测试和新增的尝试替代测试分别失败，修复后 7 个回归用例在干净实现提交通过。
- 本地 1225 起点 e2afca2e。dev-verify 选取 15 个测试文件，401 项通过。Web 类型检查、单元测试、构建及包大小检查通过。另跑 106 项流程、恢复、预算和契约检查通过。合并门禁 55 通过、1 跳过。未执行全量、独立性能或真实 Provider 派工。
- 使用真实仓颉历史只读回放。内核活动、长程状态、工作流详情和图一致。先在本机只读服务，再在 8003 对结构图及完整图检查 4 个历史点和实时状态。两次用 Agent Browser 逐一回放，依次为 running 2、running 1、running 1、blocked 0。回到实时保持 blocked。浏览器为英文界面，最初中文文本断言超时后按实际语言复验通过。
- Web 已切换到实现工作树。原常驻内核未重启，未执行写操作、发起派工、修改额度或变动仓颉源码。8003 的实时阻塞来自 workflow.budget.exceeded。原始验证材料在执行机 ~/.local/state/zaofu/partial-replan-activity-20261228/ 。docs/impl/workflow-activity.md 为本地说明，共享操作说明已同步至 docs/manual/operations/workflow-durability.md。
