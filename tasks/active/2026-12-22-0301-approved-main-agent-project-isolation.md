# Main Agent 项目隔离与额外目录授权
> 状态: active

用户已批准 P0–P2 优化。在本机和 claw02 验证 Codex、Claude Code 的项目边界，更新 HTML 报告。
- step -> verify: 在 A 项目执行，默认禁止读取和写入 B，包括 Full Access、绝对路径及软链接。
- step -> verify: 明示允许额外目录一次或本会话，拒绝、撤销或过期后阻止访问，独立项目和会话互不继承。
- step -> verify: UI 说明边界和授权范围，限制依赖查找，记录两台主机的实际检查与真实模型结果。
