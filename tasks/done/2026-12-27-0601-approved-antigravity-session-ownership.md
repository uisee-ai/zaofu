# 避免 Antigravity 在恢复时接入其他角色会话

> 状态: done

仓颉重规划中编排角色恢复了与 Run Manager 共享的项目根会话，工具校验报 role_mismatch。按已授权的恢复、隔离和监工处置范围，修复基于目录观察的会话归属，并在当前验收工作流通过正式入口恢复。

- step -> verify: 对共享目录、错目录和失效的观察会话拒绝自动绑定或恢复，保留可确证的独立会话恢复。
- step -> verify: 先用隔离模拟传输检查真实 spawn 调用、注册表和命令参数，再在仓颉通过单角色重启恢复已冻结的计划操作。保持原工作流、模型和其他角色。
- step -> verify: 执行分层检查、模拟恢复及入口回归，单列宿主与真实 Provider 证据。

> 实现 commit: 1fd832b0 fix: isolate observed Antigravity sessions during role recovery

## 交付与验证

- 基线 bee32cd9。仓颉重规划时误将项目根目录的观察会话恢复到候选目录，出现跨角色工具执行和 role_mismatch。旧代码在模拟传输的 4 个案例复现，补丁在恢复前核对目录归属，排除已绑定的其他角色，以及同目录未识别会话的角色。
- 先运行隔离模拟及多后端用例 17 项通过。真实环境只读预检证实旧路径会恢复，新检查会拒绝。运行 zf restart orchestrator，06:03:58 UTC 单角色重启且 is_resume=false，原 Run Manager、控制器继续运行，同一派发 06:10:51 交回报告，06:11:14 T4 重新派发。后续发现独立的多窗口终端识别问题，单列跟进。
- 第一轮分层检查缺少可选 controller 依赖，两个模块收集失败。从锁文件安装 controller 后聚焦回归 90 项通过，分层重跑 5199 项通过、4 项跳过、2 条警告，另有串行 4 项通过。dev-premerge-gate.sh 通过 55 项、跳过 1 项。未执行全量、合并或推送。
- 证据在本工作树本地 reports/cangjie-graph-recovery-20261227。真实运行只对该角色使用新版重启入口，未替换正在运行的控制器。
