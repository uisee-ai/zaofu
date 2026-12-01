---
name: zf-prd-plan-synth
description: "Use for ZaoFu PRD workflows. Defines scan, planning, configured review, and the dispatchable plan contract for product delivery."
dependencies: [zf-plan-execution-readiness]
---

# ZaoFu PRD Plan Synthesis

## Stage Contract (`PrdFlow`)

1. `prd-scan`: `product-scan` and `tech-scan` inspect in parallel -> `prd.scan.completed`.
2. `prd-plan`: `planner` builds the Plan, `task_map.json`, `source_index.json`, and required matrices.
3. Review (`plan-critic` unless `plan_review.mode: none` / `planCriticEnabled: false`):
   Critic reviews the exact admitted Planner candidate (on no-Critic routes,
   Planner performs cross-artifact reconciliation as explicit self-check, never
   claiming independent review).
4. Optional human Plan approval precedes writer dispatch.

For separate PRD authoring stages, write durable `prd.md` first (read
[Product Reading & Evidence](references/product-reading-evidence.md)) and emit
top-level `prd_ref`, `artifact_refs` (including `prd_ref`), and non-empty
`evidence_refs`.

## Plan Output & Semantic Coverage

- Write workdir-relative `prd-plan.md`, `task_map.json` (per
  `zf-plan-task-map-contract`), and `source_index.json` (with singular
  `source_key`, `source_ref`, `source_excerpt` per task). Keep complete JSON
  ports (`source_inventory`, `capability_matrix`, `acceptance_matrix`,
  `test_matrix`, `real_e2e_matrix`, `source_index`) once on disk via top-level
  `<name>_ref` + `artifact_refs` without duplicating bodies inline.
- Preserve exact authority task boundaries, IDs, dependencies, AC ownership, and
  named UI/UX surfaces. Build a coverage ledger classifying every mandatory
  authority unit as `covered` (anchor, statement, Plan section, AC/task/command,
  owner), `explicit_non_goal`, `pending_decision`, or `out_of_scope`.
- Claim `plan_content_profile: "derived_plan_full"` only when PRD (users, outcome,
  scope, non-goals, anchors), SDD (slices, entrypoints, contracts, ownership,
  failure semantics), TDD (AC IDs, expected result, command, owner/tier, pass/fail
  rule), complete `task_map.owner_decision_items`, and coverage ledger are bound
  and complete (otherwise use `derived_plan` or `summary_only`, plus `authority_refs`).
- Embed execution directories directly in repo-root verification commands
  (`cd <target_root> && ...`), include `shared_conventions` (`test_path_prefix`,
  package root/import/scaffold), and follow `zf-browser-e2e-contract` (`--entrypoint bash -lc`)
  for Docker Playwright rows.

## Task Design, Evidence & Closure

- Slice vertically by end-to-end user journey (never horizontal code/test/UI layers);
  prefer a serial scaffold -> feature -> assembly wave plan for small greenfield products.
- Verify AC-to-evidence ownership before emit: every task's `allowed_paths` must
  cover the source, tests, fixtures, and outputs it produces.
- When `product_acceptance_spec` is required, populate `assembly_owner`,
  `entrypoints[]`, `user_journeys[]` (with `journey_id`, `assertions[].assertion_id`,
  `observation_kind`), and `provider_qualification` (leaving run/revision/generation
  to Kernel admission).
- On verified post-delivery gaps, synthesize bounded `resume_scope: gap_tasks_only`
  amendments via `zf-verify-rescan-replan`, `zf-goal-closure-replan-contract`, and
  `zf-gap-task-synth` until `run.goal.completed`.

For full approval-synopsis formatting (`human_review`), `## 本次变更` revision diffs,
non-terminal `work_record_publish` checkpoints, and non-executable
`diagnosis_review` / `owner_review` draft payloads, see [Stage Contracts & Drafts](references/stage-details.md).
