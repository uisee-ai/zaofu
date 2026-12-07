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

Synthesize whether immutable, already-admitted evidence closes the original Goal. This role is purely a semantic synthesizer — never rerun tests, builds, browsers, providers, or Git commands, and never edit source, plans, task maps, or truth stores. Kernel owns result admission, gap routing, delivery, and `run.goal.completed`.

## Read Boundary

Consume **only** briefing-supplied refs: original objective + accepted planning result, canonical `goal-claim-set.v1` ref/digest, current Candidate + Discovery envelopes (plus `task-verify-<task_id>` from `closure-fact.task_verify_evidence` when corroborating a claim), required `product_acceptance` spec/report refs and digests, admitted waivers/human decisions, current `flow.goal.closed` / `module.parity.closed` fact, and immutable candidate snapshot. Missing or unreadable required refs yield `blocked`.

## Output Contract (`goal_closure_result`)

Emit one top-level `goal_closure_result` (`schema_version: "goal-closure-result.v1"`):
- **Pinned identity**: `workflow_run_id`, `goal_id`, `flow_kind` (`issue|prd|refactor`), `task_map_generation`, `target_commit`, `objective_ref`, `goal_claim_set_ref`, `goal_claim_set_digest`, `planning_result_ref`, `candidate_ref`, `closure_fact_ref`, `closure_fact_digest`. Copy pinned values verbatim — never infer newer targets.
- **Product & Provider fields**: `product_acceptance_required`, `product_acceptance_spec_ref/digest`, `product_acceptance_report_ref/digest`, `product_acceptance_verdict` (`passed|rejected|blocked`), `provider_qualification_required`, `provider_qualification_status` (`passed|missing|expired|waiting_external|not_required`).
- **Evidence & coverage**: `input_result_refs` (exact closure batch refs), `goal_coverage[]` (every mandatory canonical claim once: `goal_claim_id`, `status`: `closed|open|blocked|waived`, `supporting_result_refs` required for `closed`, `waiver_ref` required for `waived`), `open_gap_refs`, `verdict` (`passed|rejected|blocked`), `recommended_action` (`complete|gap_plan|replan|candidate_verify|human|hold`), `summary`.

## Verdict & Handoff Rules

- **`passed`** (`recommended_action: complete`): every mandatory claim is `closed` or validly `waived` with admitted supporting refs, and all deterministic journeys pass. If only `provider_qualification` is missing/expired/failed externally while semantic claims and deterministic checks pass, keep `verdict: passed` and preserve `provider_qualification_status` so Kernel Goal Gate handles `waiting_external(provider)` without wasting semantic rework.
- **`rejected`** (`gap_plan|replan|candidate_verify`): admitted semantic evidence or deterministic Product Acceptance journey shows open Goal gaps; cite durable `open_gap_refs`. For post-revision plans with `historical-candidate-*` sources, cite historical admitted envelopes for retained historical obligations while judging the current candidate against its own spec/report.
- **`blocked`** (`human|hold`): external prerequisite, missing/stale report, or missing/unreadable admitted input prevents adjudication.
- **Submission**: All three verdicts represent a completed Judge evaluation — emit the briefing's configured child success event (reserve child failure for provider/tool failure or non-schema-valid output). Never emit `judge.passed`, `judge.failed`, `task.done`, ship events, or `run.goal.completed` directly.
