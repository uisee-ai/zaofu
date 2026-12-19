# Swarm Coordinator P0–P2 与 Main Agent 对比测试

> 状态: active

用户批准实施上一轮 P0–P2，并通过 agent-browser 从 Main Agent 唤起 Swarm，与 Channel 同题对照，交付 HTML 报告。基线 f2c9dbe9。

- P0 成员向协调者求助 -> verify: 协调者能中途澄清、处理阻塞、重新分配，慢成员不阻止无关成员前进。
- P1 认领、协商和转交 -> verify: 只有当前成员能接单，保留文件和版本授权、独立复核、防重复和预算上限，协调者获得进度与异常。
- P1 转入 Workflow -> verify: 经用户确认后使用已有 Workflow 受控入口，保留来源，不自动验收或交付。
- P2 过程可视化和回放 -> verify: 可从 Main Agent 查看协作、进度、预算，按历史顺序回看，重载或回放不会重派。
- 同题对照 -> verify: 先验证模拟调用与前端，再在隔离项目通过 agent-browser 从 Main Agent 启动 Swarm 和 Channel 对照，HTML 留存原文、过程、质量判断、耗时、限制及证据。
