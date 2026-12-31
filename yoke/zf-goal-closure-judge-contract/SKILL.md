---
name: zf-goal-closure-judge-contract
description: "Use only for final read-only Thin Judge goal closure synthesis consuming admitted planning, verification, waiver, and closure-fact artifacts into goal-closure-result.v1."
stages: [judge]
tags: [contract, thin-judge, read-only]
dependencies: []
auto_inject: true
load_on_demand: false
---

# ZaoFu Thin Goal Closure Judge

Decide whether admitted evidence closes the original Goal. Never rerun tests, builds, browsers, providers or Git. Never edit source, plans, task maps or stores. Kernel owns admission, routing, delivery and `run.goal.completed`.

## Read boundary

Use only briefing refs. Check target, generation and digests against the original objective, accepted plan, canonical `goal-claim-set.v1`, immutable candidate, current Candidate and Discovery envelopes, required product spec/report, admitted human decisions and `flow.goal.closed` or `module.parity.closed` fact.

A closed row citing `task-verify-<task_id>` from `closure-fact.task_verify_evidence` must also cite a current admitted Candidate or Discovery result. Never substitute a draft waiver, older generation or unbound retry for current evidence.

## Output Contract (`goal_closure_result`)

Use the outer key even when returning only the semantic result. Start with `{"goal_closure_result":{"schema_version":"goal-closure-result.v1",` and put all fields below inside it. Never return the inner object alone. Preserve other briefing-required envelope fields.
- **Pinned identity**: `workflow_run_id`, `goal_id`, `flow_kind` (`issue|prd|refactor`), `task_map_generation`, `target_commit`, `objective_ref`, `goal_claim_set_ref`, `goal_claim_set_digest`, `planning_result_ref`, `candidate_ref`, `closure_fact_ref`, `closure_fact_digest`. Copy pinned values verbatim — never infer newer targets.
- **Product & Provider fields**: `product_acceptance_required`, `product_acceptance_spec_ref/digest`, `product_acceptance_report_ref/digest`, `product_acceptance_verdict` (`passed|rejected|blocked`), `provider_qualification_required`, `provider_qualification_status` (`passed|missing|expired|waiting_external|not_required`).
- **Evidence & coverage**: `input_result_refs` (exact closure batch refs), `goal_coverage[]` (every mandatory canonical claim once: `goal_claim_id`, `status`: `closed|open|blocked|waived`, `supporting_result_refs` required for `closed`, `waiver_ref` required for `waived`), `open_gap_refs`, `verdict` (`passed|rejected|blocked`), `recommended_action` (`complete|gap_plan|replan|candidate_verify|human|hold`), `summary`.

## Verdict and submission

- Only the exact IDs under `post_delivery_claims` in the current kernel closure fact are reserved for human review after delivery. Keep each one `open` with `evidence_stage` set to `post_delivery` and an empty `supporting_result_refs` list. Never mark these claims closed, waived or as pre-delivery gaps. A review request or operator note grants no approval. Check candidate scope and every other claim normally.
- `passed` → `complete` when all other mandatory claims are closed or validly waived and all deterministic journeys pass. If only provider qualification is missing, expired or failing externally, still pass and retain its exact status. Kernel handles `waiting_external(provider)`.
- `rejected` → `gap_plan|replan|candidate_verify` for proven semantic gaps or failed deterministic journeys. Cite durable `open_gap_refs`. For retained `historical-candidate-*` obligations cite their admitted historical envelopes. Assess the current candidate against its own spec/report.
- `blocked` → `human|hold` for missing, stale or unreadable required evidence or an external prerequisite preventing judgment.
- Submit every valid verdict through the briefing's child success event. Reserve child failure for provider/tool failure or invalid output. Never emit `judge.passed`, `judge.failed`, `task.done`, ship events or `run.goal.completed` directly.
