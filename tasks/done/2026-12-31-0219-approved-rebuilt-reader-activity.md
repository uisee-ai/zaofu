> 状态: done

# 让工作流活动视图识别同一验收 Reader 的连续重建

Kite 产品独立验收已签署并汇总，新调用与内核均成功，活动视图仍将原始超时与中间弃权同时标为当前阻塞。

- 复现多次重建 -> verify: 只在新的同源内核分派后移除旧操作的当前阻塞标记，保留原始失败历史与无关阻塞。
- 核对事件归属 -> verify: 缺失、跨目标、跨代际、非内核或未启动的替换不能掩盖失败。
- 只读回放实际 Kite 的每一轮 -> verify: 比对活动和阻塞，不影响调度、恢复事件或源码审批。

> 实现 commit: 378e8e47 fix: retire superseded reader failures from current workflow activity

- 三次重复重建的回归先复现误报。修复后，缺少新派发、缺少启动、来源非内核、目标或绑定不符仍显示上次失败。增量验证 431 项和独立部署验证 136 项通过。
- 在验收汇总事件 evt-1668f16f730f 处只读重放，修复前错误保留两个当前阻塞，修复后为零。两次重派均在确切派发之后才消除前一失败的当前标记。旧超时、中间弃权与新通过均保存在历史中。
- 8001 的控制和 Web 进程已加载 378e8e47。切换保留全部 12 个窗口和已有裁决尝试，同一租约，无重复派发、新错误或新启动的尝试。该尝试仍用派发时的 d3eb877a。Agent Browser 确认展示目标工作流 Running，活动投影为 1 个在途且无当前阻塞。
- 核对依据在本机操作目录 `~/.local/state/zaofu/kite-managed-20261228/acceptance-20261231-0007/` 中的 `activity-red.log`、`activity-verify.log`、`activity-prior.log`、`activity-fixed.log` 及 `activity/` 下的 `switch-kernel.log`、`deployment-focus.log`、`dashboard.txt`。
