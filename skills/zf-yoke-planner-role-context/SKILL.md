---
name: zf-yoke-planner-role-context
description: "Use for ZaoFu PRD, issue, or refactor task-map producers converting confirmed scope and portable matrix drafts into executable vertical task_map.json, source_index.json, and acceptance/test ports."
stages: [plan, triage, replan]
tags: [role-context, planning, task-map]
dependencies: []
auto_inject: true
load_on_demand: false
---

# ZaoFu Planner Role Context

Single planning contract for ZaoFu (`prd` planner / `issue` triage / `refactor` plan synth). Runtime owns schema admission, digests, and Kernel-derived ports (`goal_claim_set`, `planning_result`, `task_map` derivation); Planner owns vertical slicing, dependencies, acceptance/command bindings, matrix enrichment, and explicit source traceability. Keep project semantics in plan/matrix artifacts — never expect hardcoded project logic in runtime.

## References (load only when the current scope uses them)

- **Schema & examples**: [Task Map Schema](references/task-map-schema.md) · [Matrix Examples](references/matrix-examples.md) · [Product Acceptance Example](references/product-acceptance.json) · [Epic Plan Example](references/epic-plan-example.json)
- **Readiness, specs & slicing**: [Execution Consistency](references/execution-consistency.md) · [Task Spec Slices](references/task-spec-slices.md) · [Human Review](references/human-review.md) · [Review Ports](references/review-ports.md) · [Product Reading & Evidence](references/product-reading-evidence.md)
- **Scoped / complex / design plans**: [Scoped & Incremental](references/scoped-and-incremental.md) · [Scenario Economy](references/scenario-economy.md) · [Design Research Handoff](references/design-research-handoff.md) · [Spec Quality Evaluation](references/spec-quality-evaluation.md)

## Controlled Inputs & Vertical Decomposition

- **Controlled reads**: Use mounted `INPUTS.md` (`/usr/bin/cat ABSOLUTE_PATH`) or paginated `zf artifact read --required` (`--page-bytes 2048` when needed, walking `next_cursor` to null; restore gaps via `artifact recover`). Build a coverage ledger classifying every mandatory clause (`covered` | `explicit_non_goal` | `pending_decision` | `out_of_scope`) without silently narrowing owner intent or inventing a custom schema.
- **Clarification & owner decisions**: Preserve ambiguity or scope conflicts as explicit typed `owner_decision_items[]` (`decision_id`, `question`, `options[]`, `blocking: true`, `evidence_refs`) rather than guessing silently.
- **Vertical slices & single-writer ownership**: Every implementation task cuts vertically through production code, fixtures, and its own unit tests (`allowed_paths` covers all owned outputs with zero cross-task write overlap). Use `blocked_by` for real data/interface dependencies; emit one downstream assembly task (`root_owner_class: "assembly"`) only when `> 1` parallel writer bundles must wire one shared entrypoint (or when `refactor_contract.assembly_policy == "declared_task"` / `workspace_root_owner_required: true`).
- **Artifacts**: Emit workdir-relative `plan_artifact_ref`, `task_map_ref`, and `source_index_ref` (every task mapped via `source_key`, `source_ref`, `source_excerpt`). Default to exactly one Task Map producer (`task_map_ref`); do not add a descriptor, summary, or `producer_task_ids` placeholder as `plan_ports.task_map`. Do not redeclare Kernel-derived ports (`goal_claim_set`, `planning_result`, `task_map`) unless explicitly emitted.

## Mechanical Closure Before Output

1. Reconcile sets across `task_map.tasks[].task_id`, `source_index.tasks[]`/`task_sources[]`, capability/matrix IDs, and `validation.commands[]`. Mark enriched matrices `status: ready` and `metadata.enrichment_contract.status: fulfilled`.
2. Every mandatory AC uses observable behavior (not commands) with stable IDs; for each AC ID, `verification_command_ids` must exactly equal the canonical `validation.commands[].id` values listing that AC ID (with at least one command matching its `verification_owner`).
3. Keep acceptance, test, and real-E2E matrices aligned with the same canonical command registry; compare both directions so IDs, literal commands, owners, and tiers never drift (`test_matrix.commands[]` is the single command registry). Bind every matrix command to concrete `acceptance_ids` (keep unbound Impl-only lint/compile hints out of `test_matrix.commands[]` unless bound to an AC).
4. Place `verification_read_paths` at the **task object level** (for read-only test/fixture operands outside `allowed_paths`). Do not place `verification_read_paths` inside `validation`; never rewrite an owner-provided verification command (commands run verbatim from repo root after decoding).
5. `skills_required` is the Planner-owned, machine-readable method contract for a Task (list exact registered skill names such as `tdd-evidence` or `zf-browser-e2e-contract` only when required by the slice). A `reference_only` row in `plan_ports` must carry `acceptance_ids: []`.
6. **Plan readiness vs execution evidence**: Future screenshots, traces, or test receipts (future evidence has not been generated yet) are normal pre-implementation state, never plan blockers — prove producer, paths, command, and runner (use `zf-browser-e2e-contract` when Docker Playwright browser E2E applies).
7. On `plan_content_profile`: emit `"derived_plan_full"` only when complete PRD/SDD/TDD/Decision Register + coverage ledger are bound; otherwise use `derived_plan` or `summary_only`.
8. If the briefing provides a local validator or preflight command, run it on the final files and fix every finding before submission. Do not invent a validator command or substitute an unrequested check for it. Never write `.zf/` directly or implement your own plan.
