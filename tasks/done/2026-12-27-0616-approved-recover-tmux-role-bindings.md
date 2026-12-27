# 角色重启后保留仍有效的终端绑定

> 状态: done

仓颉恢复流程中单角色重启完成，但旧控制器在继续派发时重建了同名窗口并清掉其他有效映射，导致存活的编排进程误报 pane_dead。本轮沿已授权的持久化恢复和运行状态一致性范围修复。

- step -> verify: 模拟旧布局与新进程的交错操作，恢复时保留仍有效的角色绑定，重复窗口仅接受同会话唯一归属，不能串角色。
- step -> verify: 隔离 tmux 验证新旧控制器分配、查找及进程保留，实际仓颉通过 ZaoFu 入口识别当前编排角色，核对兄弟进程未中断。
- step -> verify: 执行调用方回归、分层和合并前检查，区分模拟和实际运行。

> 实现 commit: 8a2ea601 fix: retain live tmux role bindings after single-worker restarts

## 交付与验证

- 基于 b3f7ac9a 修复常驻控制器在单角色重启后清除新绑定的问题。仅删除旧面板编号，跨同名窗口按明确标记查找，拒绝同一角色的多个归属。窗口丢失时优先复用仍存活的角色窗口。
- 4 个实际 tmux 回归案例先红后绿。补充失效缓存的确定性用例，并将主机用例改用独立套接字。相关调用方、主机和模拟恢复合计 91 通过。分层验证 1876 通过、2 警告，合并前检查 55 通过、1 跳过。统一验证另以 0eb33343 为起点覆盖最终测试版本。
- 在仓颉 workflow-759c45bd886fd148 上通过 zf attach orchestrator 识别 %27，原版传输随后可同时识别 %27 与 %28，两边进程 ID 不变。未重启常驻控制器，未替换运行中的编排任务，未运行额外的真实模型回归。
- 证据位于本工作树 reports/cangjie-graph-recovery-20261227/ 的 red-grid、green-grid、grid-before、grid-after、grid-focused2 和 verify-grid-*。独立的 panes doctor 对私有套接字的诊断偏差另记。
