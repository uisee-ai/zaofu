> 状态: done

# 修复独立验收多次重建时的交接读取绑定

原始工作记录来自第一次验收。首轮重建的 Reader 已保存交接文件的必读摘要，再次重建时错误继承旧摘要并中断准备。

- 真实独立验收多次重建 -> verify: 每次仅保留新身份对应的交接读取摘要，旧工作记录原样保留。
- 定制读取和损坏输入 -> verify: 不删除额外约束，历史清单和工作记录校验继续生效。
- 通过正式操作重验 -> verify: 保留上次拒绝记录和授权依据，核对最新分派。

## 单次补验决定

依照用户委托的监工权限，核对拒绝记录 `evt-d25402a5e17f` 与原申请 `evt-245343a33656`。三次重建用例先复现再通过，增量回归 162 项通过。批准在修复版本以原运行、冻结候选 767d175 和产品验收失败事件 evt-a69d045fb222 为限重试一次，仅允许创建新的独立验收尝试。保留原报告和源码审批，禁止改签旧结果。

> 实现 commit: d3eb877a fix: rebind derived handoff reads across repeated reader retries

- 三轮补验回归先复现 `source not found: reader-handoff/reader-handoff`，修复后每轮交接摘要与清单一致。增量验证 162 项通过、独立部署副本 127 项通过。严格自定义读取未被移除。
- 8001 控制进程与 Dashboard 都已加载 d3eb877a，校验配置、指令和路由通过。此次重启保留全部 10 个既有窗口，无重复派发或启动错误。
- 经鉴权的单次补验申请 evt-1182d9101c7f 已由 evt-c97303094e65 确认执行。仅产生一次新派发 evt-5f2507864afc，使用 Gemini 4 Neon XHigh，仍绑定原冻结版本 767d175。只读检查确认 41 项原读取与 1 项新交接读取共 42 项，交接摘要一致，当前记录授权返回 reader_result_scratch。没有替原验收人提交结果。
- 对照证据在本机操作目录 `~/.local/state/zaofu/kite-managed-20261228/acceptance-20261231-0007/` 的 `handoff-red.log`、`handoff-verify.log`、`handoff/deployment-focus.log`、`handoff/preflight.log`、`handoff/resubmit.log` 和两份进程更新日志。
