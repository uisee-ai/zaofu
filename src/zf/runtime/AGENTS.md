# 运行时权责

[启动](../cli/start.py) → [EventWatcher](watcher.py) → [调度](orchestrator.py) → [受控动作](control_actions.py)。Product Flow 由内核派发，旧版 safe-team 可启用 Layer 2 决策。

Agent 判断扫描策略、任务切分、等价性和验收质量。内核校验身份、授权、版本、结构、证据绑定、路径、密钥和预算，负责生命周期、重放恢复和外部副作用。

| 内容 | 写入归属 |
| --- | --- |
| 发生、次序、因果、裁决与引用 | `events.jsonl` 只经 [EventWriter](../core/events/writer.py) 或 [EventLog](../core/events/log.py) 追加 |
| 任务、功能 | [TaskStore](../core/task/store.py)、[FeatureStore](../core/feature/store.py) |
| 会话、角色绑定 | [SessionStore](../core/state/session.py)、[RoleSessionRegistry](../core/state/role_sessions.py) |
| 完整语义与大证据 | 制品与 [sidecar](sidecar_refs.py) 用指定写入器原子保存，绑定引用和摘要，禁止当缓存清理 |

看板、Inbox、Trace/Graph/Loop 默认只读。集成禁止耦合调度器内部。飞书出站同步、入站意图及引用经 `EventWriter` 或受控动作。

重放时检查重复派发、重复写入与证据丢失。
