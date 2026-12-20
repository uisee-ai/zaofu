# Main Agent session continuity
> 状态: done
> 实现 commit: dba37dc7 feat: enforce Main Agent context boundaries and recover native sessions

[Approved scope](../../docs/spec/approved/main-agent-session-boundaries.md) · webchat:01a21ba3-943a-7942-8fcd-2a1208fe2b6e

- P0 — Fail Codex resume and Antigravity load -> verify: restore only eligible history before sending, once.
- P0 — Clear across restart -> verify: retain UI history, prevent old messages and summaries returning.
- P1 — Compact then switch -> verify: preserve the summary and new material without duplicate history.
- P2 — Inspect the Main Agent diagnostics -> verify: source, recovery, payload size and accounting are observable.
- P2 — Rebuild and redeploy on 1220 -> verify: real bidirectional handoffs, isolation and recovery against the recorded baseline.

## Verified on dev_nightly_1220

- Main Agent and isolation suite, 184 passed. The Linux-only restart mock requires procfs and was skipped on macOS. Premerge checks passed with 55 tests and one skip.
- Redeployed the matching build on localhost port 8001. Readiness and the dashboard both returned HTTP 200. The temporary case-sensitive APFS build passed type checking, translation checks, bundle limits and Web units.
- Repeated 21 live calls on isolated fixtures with authenticated Codex 0.154.0 and Antigravity 1.6.1. Both native session losses recovered the original assistant code on one submission each. Clear returned UNKNOWN in both scenarios. Compaction retained the intended code, omitted the transient suffix, and sent no covered raw turns.
- Confirmed both recovery labels and character counts in the in-app browser. The opt-in integration test also passed independently. Run with ZF_REAL_MAIN_HANDOFF=1 and python -m pytest -m real_provider -q --no-cov tests/integration/test_main_agent_handoff.py on a logged-in host with supported model selections.
- Expanded verification against 9409fc2c had 2,748 passes, 11 failures and one skip. All 11 failures reproduced on both revisions in isolated reruns. They cover host probes, project integrations and snapshot setup. The existing PrdBrief.tsx and prdBrief.ts case conflict produced the same three TypeScript errors on both revisions on the default volume. No Linux container runtime was available.
