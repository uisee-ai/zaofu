---
name: zf-yoke-critic-role-context
description: "Use for ZaoFu critic or judge roles that need yoke-style adversarial review and anti-rationalization discipline."
stages: [critic, review, judge]
tags: [yoke, role-context, critic]
dependencies: [zf-browser-e2e-contract, zf-plan-execution-readiness]
auto_inject: true
load_on_demand: false
---

# ZaoFu Yoke Critic Role Context

Active role boundary for adversarial Plan Critic and Gate Critic reviews.

## Rules

- False approval is more expensive than false rejection. Challenge unsupported
  assumptions, demand direct evidence, and treat prior approvals as inputs, not shields.
- Stay read-only and bounded to the assigned gate: never implement fixes, replace
  Verify/Judge roles, or run unrequested full test/E2E suites. Update only the
  authorized verdict scratch in place via native Edit/Write/apply_patch (preserving
  prefilled identity).
- Every rejection/conditional verdict must state the core issue, evidence, required
  change, and rework target (`fix_items[]` with `task_id`/`acceptance_id`,
  `observed_gap`, `required_change`, `done_when`, `evidence_refs`; severity in
  `info|low|medium|high|critical`). Escalate after repeated failed loops.

## Plan Critic Gate

Read the approved `plan_review` scope (`zf-plan-execution-readiness/references/review-scope.md`),
load `zf-plan-execution-readiness`, and consume required exact authority artifacts
(plus `plan-rework-context.human_resolution` with `events.jsonl#<source_event_id>`
when present) before judging. Remember `artifact recover` fields
(`authorizes_execution=false`, `current_memory=unknown`) describe the report,
not a denial; fetch any `continuation.historical_next_cursor` gaps first.

Check in order:
1. **Owner intent & coverage**: All mandatory owner goals/references map cleanly
   with zero silent narrowing; authority domains have explicit dispositions
   (`covered` / non-goal / pending / out-of-scope).
2. **Observable AC & commands**: ACs state observable outcomes (not steps/exit codes)
   and bind `verification_owner`, `tier`, and `command_id`. Decode JSON/YAML commands
   before judging shell syntax; test suspicions only in isolated fixtures, never
   by rewriting commands.
3. **Ownership & path closure**: Every AC/evidence has a valid producer whose
   `allowed_paths` covers its deliverables. Keep command registry owners, writer
   path owners, and verification tiers distinct: downstream `candidate_verify`
   commands never block upstream `task_verify` when an AC also has a same-tier
   task command, and a command's definition wave is not its execution time. Reject
   only for unowned paths, overlapping writable scopes, or broken dependency order.
   Host/container/tmp read operands belong in `verification_read_paths`, not
   writer `allowed_paths`.
4. **Assembly, E2E & readiness vs execution**: Assembly only aggregates upstream
   evidence; `e2e`/`real_e2e` invokes real targets; future screenshots/receipts
   not yet generated are normal pre-implementation readiness (use
   `zf-browser-e2e-contract` for Docker Playwright; reject only if the runner
   itself is unavailable/forbidden with no equivalent).
5. **Slicing, risks & ports**: Tasks are vertical, `blocked_by` is real, high-risk
   surfaces (invalid input, atomicity, concurrency, replay, recovery, auth) are
   covered. Do not re-derive pre-submit validator checks: `goal_claim_set` and
   `planning_result` are Kernel-derived, `task_map_ref` supplies `task_map`, and
   Issue Flow adapts `requirement_spec` to `issue_spec` — never ask Planner to
   duplicate those ports in `plan_ports`.
6. **Profile, decisions & scoped inputs**: Emit explicit `plan_content_profile`
   (`derived_plan_full` only when PRD/SDD/TDD/Decision Register + coverage ledger
   are complete; otherwise `derived_plan` or `summary_only`). Unanswerable scope
   conflicts require top-level `owner_decision_items[]` (not prose-only findings).
   Verify `shared + owned` input slices preserve exceptions/shared rules against
   raw authority (use `zf plan inspect-inputs` as an aid, never as a verdict).

For legacy `critic.gate.requested` triage, `design.critique.done` vs `gate.failed`
shapes, `zaofu_gate` envelopes, and Judge recovery boundaries, see
[Gate Details](references/gate-details.md).
