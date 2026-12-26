# 限制写入阶段拒绝波及的任务范围

> 状态: active

任务级重规划 evt-aacefb69088f 只派发第 10 项的替换，拒绝时却将第 11 项保留为 fanout_affinity_cancelled:task_map_policy_failed。新计划接纳后 evt-a3af12f39115 已替换 blocked_by，旧状态仍会使任务在依赖完成时停留于 blocked。

- step -> verify: 验证机械检查以及数量限制均能检测全图，拒绝时不得将未选中的待执行任务交给阻塞处理器。
- step -> verify: 核对实际受控 Web update-task 操作前置条件，只清理遗留取消标志，保留新依赖、原验收、待派发状态。
