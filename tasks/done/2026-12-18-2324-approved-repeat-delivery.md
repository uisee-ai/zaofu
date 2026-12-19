# 真实交付链修复与回归
> 状态: done
> 实现 commit: 9e9fe716 fix: preflight delivery environments and stabilize parallel approval and review
> 实现 commit: fc761635 fix: identify orchestration checkpoints on the workflow timeline
> 实现 commit: 79d0ec81 fix: submit confined fanout reader results through literal stdin
> 实现 commit: 77fcc5b9 fix: accept signed operation scratch in restricted result commands
> 实现 commit: f834b8dd fix: reconnect restricted workers after a role restart
> 实现 commit: 2c9549b2 fix: distinguish the frozen candidate selector from the initial audit baseline
> 实现 commit: 0d68432c fix: keep a single authorized scratch path in result briefings
> 实现 commit: 728d1692 test: drain live deltas after the publisher signals completion

用户已批准上轮报告的四批实施和完整复测。从 dev_nightly_1217 的 df4fbbc2 开始，限定隔离项目、真实服务和安全审批边界。

- 受控提交、依赖预检及验收选址 -> verify: 受限开发环境可以受控提交，越权被拒，依赖缺失及断言失败单列。
- PRD 审批、编排、计划责任和实时工作流 -> verify: 默认权限可继续送审，保留内核权限校验，并行操作按阶段归属，刷新冲突可恢复。
- 交付摘要和后续计划 -> verify: 展示实际规划路径，分开业务与计划，避免旧草稿串入新需求。
- 专项回归和独立端到端重放 -> verify: 真实提供方讨论、审批、并行开发、独立验收、回传与增量交付分开记录，保留截图及未通过项。

## 验证结果

- 独立工作分支 wip/codex-20261218-repeat-delivery 对比 dev_nightly_1217 的 df4fbbc2。五阶段检查通过，最后三处变更再做增量检查，1,338 项通过。全量并行 23,606 项通过、27 项跳过，串行及主机等 40 项通过、8 项跳过。真实提供方验收单列。
- 四个回归失败已复现并修复。三个长路径的 Judge 简报重复写入模板路径，去重后分别为 12,111、12,086、12,086 字节。SSE 并发测试在最后一次发布前开始读取，发布完才看到空结果。用固定时序复现，确认发布完成后再读，保留每个读者必须收到 120 条的断言。原参数全量复跑无失败。
- 宿主机 bwrap 无权创建网络命名空间。隔离 Linux 虚拟机启用真实 Codex 沙箱检查，重启、只读目标、SSE 等合计 38 项通过。模拟接口浏览器用例 14 + 63 项通过，模拟提供方的两条端到端路径通过。
- 真实流程 prepare-TASK-PRD-5B4963B7-d195086450d94f62。Main Agent 讨论、登记和批准 zf-prd-v5.yaml 5.1.0，授权人通过 Web 复核范围并审批，执行完整扫描和规划。Antigravity CLI 的 Gemini 4 Neon High 在实施前提供编排决定，内核采纳 evt-e021ad60f983。其余主要角色为 Codex GPT-6.2-Sol High。
- 受限角色的签名草稿和单角色重启问题在本轮修复并受控恢复。人工计划审批 evt-85f9b867744d，前后端同时开工。独立复核后集成，解决只读初验基线和冻结候选标记混用。候选 c7239d3 上三位 Reader 首次弃权，内核受控执行，真实浏览器回执 evt-635ccbe80b3a，重派后三路独立验收通过 evt-6297a3c3f5f9。验证后扫描、最终验收和交付完成。evt-e707beb09d59 交付 07c0c1b，evt-067e92e6b0a6 目标闭合，原会话回传 3/3 任务、15/15 目标、0 缺口。
- 小问题 ISSUE-LINK 和小功能 FEAT-MOBILE 在同一会话分别审计划、授权实施。操作员独立验证、按文件和摘要本地提交 40b355b、5d6b215。人工走查发现 360px 时间戳折行，追加布局检查并交付 55296d4。最终 18 个单测及 Agent Browser 35 步通过，原会话只读核对。直办提交未重新声明为标准工作流的验收版本。隔离项目保留原计划副本。
- 独立复杂专项验证 Codex → Antigravity → Codex 接力。首轮范围漏掉旧测试，后续旧式 global-rescan 恢复失败，原运行未关闭。按新范围独立审批并修订测试文件，人工浏览器取证后候选 3953f19 与交付 38b8e96 各 13 步通过。旧式分支的简报变更仅做代码回归。最后一次 Judge 简报去重由代码回归覆盖，本轮真实 Judge 使用去重前版本。
- 39 次技能分发摘要一致，24 次观测到直接正文读取，其余缺少直接证据。部分用量无法归入运行。未测飞书，也未推送到外部环境。
- [验收报告与脱敏证据](http://10.9.100.142:8015/real-validation-plan-20261215/nightly-1217/real-14f44faa/live/repeat-2324/) 包含 261 张工作台截图、241 张业务截图和 12 张回执视图。桌面与窄屏均复核 13 张关键截图入口、前后对照、筛选。离线 ZIP 校验及局域网逐项对比通过。
