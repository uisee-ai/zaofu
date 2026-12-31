---
name: zf-harness-design-impl-game-review
description: "Use for evidence-backed ZaoFu architecture reviews that adjudicate docs/design intent against the current implementation."
---

# ZaoFu Design-Impl Game Review

ZaoFu harness architecture audit comparing `docs/design` intent against current `src/zf` implementation to adjudicate refactor planning, release readiness, and design reconciliation — read-only unless explicitly assigned edits. See [Review Format Template](references/review-template.md) for output tables and fanout shard keys.

## Boundaries & North Star

- Stay read-only (`events.jsonl`, `kanban.json`, `session.yaml`, `feature_list.json`, `role_sessions.yaml` are kernel-owned); keep Web/Channel/Feishu/Kanban Agent as projections + controlled actions (no second control plane, no LLM decisions inside kernel).
- Refresh all facts from the current checkout (file/line, tests, event producers/consumers, config consumers, live run evidence); mark unproven claims `unverified`.
- Strengthen ZaoFu harness invariants (`zf-cli`/kernel determinism, `zf.yaml` single control plane, append-only ledger truth, adversarial verification, bounded L1/L2/L3 autonomy); external products (e.g., Cangjie) count only when fixing general harness failure modes.

## Evidence & Review Game

Accepted verdict evidence classes: `code-test`, `runtime-event`, `config-liveness`, `doc-current`, `incident`, `operator-decision` (disagreements prefer earlier runtime-backed proof over docs; unresolved stays `NEEDS-REPRO` or `NEEDS-OWNER-DECISION`).

For each divergence (`design says X` vs `impl does Y`):
1. Argue strongly for the design (North Star value) and for current code (proven simplicity / stale spec).
2. Adjudicate once using: `DOC-STALE`, `IMPL-DRIFT`, `GENUINE-GAP`, `ACCEPTED-DIVERGENCE`, `OVER-DESIGN`, `DOC-CONFLICT`, `GHOST-IMPL`, `NEEDS-REPRO`, or `NEEDS-OWNER-DECISION`.
3. Apply mandatory lenses before finalizing: Invariant enforcement, Event liveness, Config liveness, No-dead-end recovery, Second control plane, Skill/runtime boundary, Failure-driven scope (reject ideas with no ZaoFu North Star / observed failure anchor under `Rejected as drift`).

## ZaoFu Runtime Reporting

Inside ZaoFu roles, attach `evidence_refs` + replayable artifact paths through the assigned gate event (`zf-harness-gate-evaluator`, `zf-harness-evidence-collection`); produce backlog candidates instead of direct edits or dispatches.
