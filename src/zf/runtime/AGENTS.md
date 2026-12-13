# Runtime ownership

Trace [startup](../cli/start.py) → [EventWatcher](watcher.py) → [dispatch](orchestrator.py) → [controlled actions](control_actions.py).
Product Flow keeps dispatch in the kernel. Legacy safe-team may enable Layer 2 decisions.

Agents choose scan strategies, decompose tasks, and judge equivalence and acceptance quality.
The kernel checks identity, authorization, versions, structure, evidence bindings, paths, secrets, and budgets. It owns lifecycle transitions, replay, recovery, and external side effects.

| Data | Owner and write path |
| --- | --- |
| Occurrences, order, causality, decisions, and references | Append to `events.jsonl` only through [EventWriter](../core/events/writer.py) or [EventLog](../core/events/log.py). |
| Current task and feature state | [TaskStore](../core/task/store.py) and [FeatureStore](../core/feature/store.py) |
| Sessions and role bindings | [SessionStore](../core/state/session.py) and [RoleSessionRegistry](../core/state/role_sessions.py) |
| Full payloads and large evidence | Use the designated artifact and [sidecar](sidecar_refs.py) writers for atomic persistence. Bind references to digests. Never discard these files as cache. |

Kanban, Inbox, Trace, Graph, and Loop are read-only projections by default. Keep integrations independent of scheduler internals. Route outbound Feishu projection sync, inbound intents, and references through `EventWriter` or controlled actions.

On replay, check for duplicate dispatches, repeated writes, and lost evidence.
