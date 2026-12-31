# 限制写入阶段拒绝波及的任务范围

> 状态: done
> 实现 commit: 95a35ea3 fix: limit writer admission rejection to selected tasks

任务级重规划 evt-aacefb69088f 只派发第 10 项的替换，拒绝时却将第 11 项保留为 fanout_affinity_cancelled:task_map_policy_failed。新计划接纳后 evt-a3af12f39115 已替换 blocked_by，旧状态仍会使任务在依赖完成时停留于 blocked。

- step -> verify: 验证机械检查以及数量限制均能检测全图，拒绝时不得将未选中的待执行任务交给阻塞处理器。
- step -> verify: 核对实际受控 Web update-task 操作前置条件，只清理遗留取消标志，保留新依赖、原验收、待派发状态。

## 验证结果

- 修复前 4 个失败，1 个通过。修复后 5 个全通过，覆盖 gap、未选行出错、机械冲突、整图和波次。写入及机械检查专项 382 通过，自动回归 5205 通过、9 跳过，门禁 55 通过、1 跳过，冒烟 10 通过。
- 已验证前后两个 gap-only 计划的唯一选择均为替换任务。经 8001 受控操作 evt-f8ea72e99660，仅清除第 11 项遗留的策略阻塞，更新至 backlog。原合约不变，依赖 TASK-ROAM-10-R1 未变。agent-browser 回看模块图 phase2-dependency-restored.png，无 Blocked 或 Evidence Missing。旧运行的常驻进程保持在线，防止中断执行中的任务。
