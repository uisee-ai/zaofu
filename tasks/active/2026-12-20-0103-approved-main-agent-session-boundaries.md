# Main Agent session continuity
> 状态: active

[Approved scope](../../docs/spec/approved/main-agent-session-boundaries.md) · webchat:01a21ba3-943a-7942-8fcd-2a1208fe2b6e

- P0 — Fail Codex resume and Antigravity load -> verify: restore only eligible history before sending, once.
- P0 — Clear across restart -> verify: retain UI history, prevent old messages and summaries returning.
- P1 — Compact then switch -> verify: preserve the summary and new material without duplicate history.
- P2 — Inspect the Main Agent diagnostics -> verify: source, recovery, payload size and accounting are observable.
- P2 — Rebuild and redeploy on 1220 -> verify: real bidirectional handoffs, isolation and recovery against the recorded baseline.
