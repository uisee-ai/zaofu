# 主对话 Codex 默认使用 GPT-6.3 Astra

> 状态: done
> 实现 commit: ea3e1f65 fix: default local Main Agent Codex chats to GPT-6.3 Astra

- 按用户要求调整主对话的 Codex 默认模型 -> verify: 仅核对配置和改动范围，不运行测试或模型请求。
- 保留显式选择、既有会话和托管配置 -> verify: 静态核对选择顺序。

已静态核对本机 Codex 配置及主对话的默认值、模型选择和缓存作用域。默认模型为 `gpt-6.3-astra`，已有会话及用户选择优先，未改动托管模型清单。按用户要求未运行测试或发起模型调用。
