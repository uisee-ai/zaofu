> 状态: done

# 修复受控重建后历史超时阻碍验收记录发布

Kite 产品验收在修复证据误判后，已重新派发的 Reader 仍被上轮 fanout.timed_out 拒收。范围仅限 ZaoFu Reader 的工作记录绑定与验证，不更改原始证据、结果和审批权。

- 以受控重建产生新分派 -> verify: 真实工作记录入口允许绑定当前合法尝试，保留历史超时记录。
- 对照关闭条件 -> verify: 取消、当前轮超时、非法重派或失效租约仍然拒绝。
- 对照 Kite 原始事件顺序 -> verify: 只读重放，区分当时有效的尝试和当前租约。

> 实现 commit: 7c171405 fix: recognize admitted reader rebuilds after historical fanout timeouts

- 新回归用例先在发布入口复现历史超时错误，再通过托管重建、真实工作记录发布及取消、当前超时和身份篡改验证。增量验证 333 项和独立运行目录 141 项均通过。
- 只读回放 01:07:46 UTC 的实际派发、发送和心跳后，旧版误拒，新版授权。16 条观察原文无需改变。当前已结算的操作仍然拒绝。只读回放没有写入任何工作记录或验收意见。
- 控制进程加载 7c171405，保留 11 个工作窗口，无重复分派。原流程 Reader 的弃权结果原样保留，正式重验及 Web 更新单独跟进。
- 核对依据在本机操作目录 `~/.local/state/zaofu/kite-managed-20261228/acceptance-20261231-0007/` 的 `retry-red-fast.log`、`retry-verify.log`、`replay-prior.log`、`replay-fixed.log` 和 `upgrade/switch-kernel.log`。
