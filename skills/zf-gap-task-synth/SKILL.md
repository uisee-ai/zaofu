---
name: zf-gap-task-synth
description: "Use to synthesize bounded gap tasks from a failed verify/rescan result without duplicating the original task-map schema or reopening unrelated completed work."
---

# ZaoFu Gap Task Synthesis

## Triggers & Task Shape

Valid triggers: failed verify/rescan results (`gap_findings` + uncovered/partial
`requirement_coverage_matrix` rows) and Tier-2 `diagnosis.completed`
(`next_action: route_to_lane`, honoring `target_lane` affinity).

Each gap task requires: stable `task_id`, `owner_role`, `affinity_tag`,
`parent_task_id` (if patching), `allowed_paths`, `verification_read_paths`
(for `repo_paths(verify_commands) - writable_scope - live_sibling_scope`; never
widen `allowed_paths` just to read tests/fixtures), structured ACs, focused
commands, structured `source_refs`, and `goal_kind` / `gap_category` / `gap_kind`
matching `goal-gap-plan.v1`.

## Preflight & Replacement Closure

- **Split quality**: obey `workflow.work_units.split_quality.max_acceptance_criteria`
  without dropping requirements; declare `evidence_contract.plan_input_selection`
  and `task_input_policy` partitions for every new `task_id`; include
  `rolling_smoke: true` deterministic local checks when v4 requires rolling smoke.
- **Candidate-safe delta**: completed work in the pinned target is baseline input
  (cite via `source_refs`, not `blocked_by`). For replacement tasks, verify:
  - `set(supersedes_task_ids) <= set(current_task_map_task_ids)`
  - `replacement_task_id not in set(current_task_map_task_ids)`
  - `base_commit` = verified `source_commit` containing preserved accepted work
    (never an older comparison baseline), with `"git:" + base_commit` in `source_refs`.
- **Multi-task replacement subgraph**: only the single terminal node carries
  `supersedes_task_ids`, `base_commit`, and `git:<base_commit>`.
- **Simulate `resume_scope=gap_tasks_only`**: every `blocked_by` edge must target
  either another task in the gap batch or an already completed task.
- **Candidate-safe Git & delta**: never hardcode candidate commit hashes in worker
  commands; ensure the gap task produces a real `target_commit` delta so
  re-verification is not suppressed by `fanout.retrigger.suppressed` (`no_delta_since_failure`).
- Persist artifacts first and submit via the `goal-gap-plan.v1` task-map amend
  path — never mutate `events.jsonl` / `kanban.json` directly.
