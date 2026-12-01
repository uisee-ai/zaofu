---
name: zf-plan-task-map-contract
description: "Use in ZaoFu plan/task-map synthesis roles. Defines the fixed machine contract that downstream writer fanout, Kanban, verify, and judge stages consume. Customer/domain skills may be added, but they do not replace this contract."
stages: [plan, replan, scan, triage]
tags: [contract, task-map, artifact]
auto_inject: false
load_on_demand: true
---

# ZaoFu Plan Task-Map Contract

On-demand machine-contract reference for `zf-yoke-planner-role-context`. Read
immediately before writing `task_map.json`. The current briefing's output path,
compiled schema education, and admission diagnostics override older examples.
Runtime owns schema/admission; Planner owns slicing, dependencies, acceptance,
and source traceability.

## References (load only what this Plan uses)

- [Task Map Schema & Success Payload](references/task-map-schema.md) — full `task-map.v1` JSON schema, `shared_conventions`, and verify-only examples.
- [Scoped & Incremental Planning](references/scoped-and-incremental.md) — large supplemental specs (`task_input_policy`), preserving completed work, incremental Critic scope, and `source_index` provenance.
- [Product Acceptance Example](references/product-acceptance.json) — complete `product_acceptance_spec.v1` descriptor (`journey_id` vs `assertion_id`, `integration_checks`, `candidate_reader_assignments`).
- [Decision Map & Input Slices](references/decision-map-and-slices.md) — optional `decision_map` sidecar, slice preflight, and local acceptance sources.
- [Review Ports](references/review-ports.md) · [Module Graph](references/module-graph.md) · [Scenario Economy](references/scenario-economy.md) · [Task Input Production](references/task-input-production.md).

## Mechanical Closure Before Output

After all prose edits and before emitting the success event, reconcile the
serialized files as sets:

1. `task_map.tasks[].task_id` matches `source_index.tasks[]` / `task_sources[]`
   and all capability/dependency `task_ids`.
2. Every mandatory AC has a stable ID and maps to its owning Task.
3. For each AC ID, `verification_command_ids` must exactly equal the global
   canonical `validation.commands[].id` values listing that AC ID (at least one
   command `owner` equals the AC's `verification_owner`).
4. Acceptance, test, and real-E2E matrices and Task verification lists must
   reference the same canonical command registry; compare both directions so IDs,
   AC sets, owners, tiers, and literal command bodies never drift.
5. On replan, preserve every prior mandatory `goal_claims[]` contract (unless
   an active waiver exists) and bind `plan-rework-context.human_resolution` via
   `events.jsonl#<source_event_id>`.
6. If the briefing provides a local validator or admission command, run it on
   the final files and fix every finding before submission. Do not invent a
   validator command or substitute an equivalent command for the one supplied.
7. Keep candidate JSON pretty-printed; fix multiple diagnostics in one batch.

## Required Artifacts & Human Entry

- Emit workdir-relative durable artifacts (never write `.zf/` or root state
  directly): `plan_artifact_ref`, `task_map_ref`, and `source_index_ref`.
- Default to exactly one Task Map producer: the complete JSON file referenced by
  top-level `task_map_ref` (which derives the `task_map` Plan port). Do not add a descriptor,
  summary, or `producer_task_ids` placeholder as `plan_ports.task_map`.
- A `reference_only` row in `plan_ports` must carry `acceptance_ids: []`.
- Place `verification_read_paths` at the **task object level**. Do not place
  `verification_read_paths` inside `validation`; never rewrite an owner-provided verification command.
- `skills_required` is the Planner-owned, machine-readable method contract for a
  Task (list unique exact registered skill names rather than prose hints).
- Human reading entry: provide complete module specs via `execution_spec`
  (`schema_version: "task-scoped-plan-input.v1"` in body, `tasks[].body.human_review.module_spec_markdown`,
  shared rules in `shared`) or `## Shared Spec` + `## Task Spec: <task_id>` in
  the bound Plan Markdown; link decisions via `affected_task_ids`.

## Decomposition, Assembly & Fail Closed

- **Vertical slices only**: every implementation task owns its production code
  and unit tests (`allowed_paths` covers both); never split code vs tests into
  separate writer lanes.
- **Assembly contract**: obey `refactor_contract.assembly_policy` (`declared_task`
  vs `none`). Whenever a plan has `> 1` parallel writer bundle (write-free
  `verify_only` audits do not count as bundles), emit one final assembly task
  (`root_owner_class: "assembly"`, distinct `owner_role`, `blocked_by` all
  required bundles, owning shared root/entrypoint wiring). Single-bundle serial
  plans need no separate assembly task.
- **Product acceptance milestones**: bind stage assertions to task ACs (by ID or
  `acceptance_refs`) and mark assembled-product journeys `candidate_verify`.
- **Fail closed**: never emit `task_map.ready` if `task_map_ref` is missing/unreadable
  or lacks source anchors; respect `plan.minting.suppressed` (produce real delta or
  wait) and `candidate.rework.quarantined`.
