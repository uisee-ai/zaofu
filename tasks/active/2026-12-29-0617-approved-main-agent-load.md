> 状态: active

# ZaoFu 会话加载性能

用户批准修复 ZaoFu Main Agent 打开 Kite 项目缓慢的问题，并分析和修复 Channel、Swarm、Team 的同类瓶颈。基线为 1f9fe8cb。仅使用隔离环境，不切换在线服务。

- 复现主会话打开和刷新 -> verify: 对照正确的历史内容、请求次数及耗时。
- 排查 Channel、Swarm 和 Team -> verify: 定位共享和独立开销，验证有影响的入口。
- 修复前端与后端读取 -> verify: 保留权限、会话隔离、未读与事件更新语义，运行聚焦测试及项目验证。
- 同条件复测 -> verify: 记录前后耗时、请求数量、验证范围及限制。
