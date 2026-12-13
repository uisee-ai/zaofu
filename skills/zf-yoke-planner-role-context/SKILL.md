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

## References (open ONLY when the current scope triggers them — skip all design/epic/incremental docs on single-wave CLI plans)

- **Always when authoring schemas**: [Task Map Schema](references/task-map-schema.md) (JSON shape, `verify_only`/`external_gate`, command/tier/owner rules) · [Matrix Examples](references/matrix-examples.md) (plan port envelope & minimal closed fixture) · [Product Acceptance Example](references/product-acceptance.json) (`product_milestones`, `user_journeys`, `candidate_reader_assignments` shape)
- **Only for multi-slice specs / human approval**: [Execution Consistency](references/execution-consistency.md) · [Task Spec Slices](references/task-spec-slices.md) · [Human Review](references/human-review.md) · [Review Ports](references/review-ports.md) · [Final Package Review](references/final-package-review.md)
- **Only for scoped replans / epics / UI design handoffs**: [Scoped & Incremental](references/scoped-and-incremental.md) · [Scenario Economy](references/scenario-economy.md) · [Epic Plan Example](references/epic-plan-example.json) · [Product Reading & Evidence](references/product-reading-evidence.md) · [Design Research Handoff](references/design-research-handoff.md) · [Spec Quality Evaluation](references/spec-quality-evaluation.md)

## Controlled Inputs & Vertical Decomposition

- **Controlled reads**: Use mounted `INPUTS.md` (`/usr/bin/cat ABSOLUTE_PATH`) or paginated `zf artifact read --required` (`--page-bytes 2048` when needed, walking `next_cursor` to null; restore gaps via `artifact recover`). Build a coverage ledger classifying every mandatory clause (`covered` | `explicit_non_goal` | `pending_decision` | `out_of_scope`) without silently narrowing owner intent or inventing a custom schema.
- **Clarification & owner decisions**: Preserve ambiguity or scope conflicts as explicit typed `owner_decision_items[]` (`decision_id`, `question`, `options[]`, `blocking: true`, `evidence_refs`) rather than guessing silently.
- **Vertical slices & single-writer ownership**: Every implementation task cuts vertically through production code, fixtures, and its own unit tests (`allowed_paths` covers all owned outputs with zero cross-task write overlap). Use `blocked_by` for real data/interface dependencies; emit one downstream assembly task (`root_owner_class: "assembly"`) only when `> 1` parallel writer bundles must wire one shared entrypoint (or when `refactor_contract.assembly_policy == "declared_task"` / `workspace_root_owner_required: true`).
- **Artifacts**. Default to exactly one Task Map producer. Follow the current briefing. For inline delivery, return one complete `task_map` and one complete `source_index` in top-level `plan_ports` plus Markdown in `report.plan_md`. Omit their file refs so the Kernel can create them. For file delivery, emit workdir-relative `plan_artifact_ref`, `task_map_ref`, and `source_index_ref`. When `task_map_ref` provides the map, do not add a descriptor, summary, or `producer_task_ids` placeholder for it in `plan_ports`. Map every task via `source_key`, `source_ref`, and `source_excerpt`. Leave Kernel-derived ports (`goal_claim_set`, `planning_result`) to the Kernel unless explicitly requested.

## Mechanical Closure Before Output

1. Reconcile sets across `task_map.tasks[].task_id`, `source_index.tasks[]`/`task_sources[]`, capability/matrix IDs, and `validation.commands[]`. Mark enriched matrices `status: ready` and `metadata.enrichment_contract.status: fulfilled`.
2. Every mandatory AC uses observable behavior (not commands) with stable IDs; for each AC ID, `verification_command_ids` must exactly equal the canonical `validation.commands[].id` values listing that AC ID (with at least one command matching its `verification_owner`).
3. Declare `product_milestones` when required by the approved policy. If present, each entry has exactly `milestone_id`, `task_ids`, `journey_ids` and `interfaces` (formal port names to SHA-256 digests, or `{}`). Cover each mandatory stage journey once. Keep final-only journeys with `verification_owner: candidate_verify` outside milestones. Assign both kinds to independent Readers in `candidate_reader_assignments`.
4. Keep acceptance, test, and real-E2E matrices aligned with the same canonical command registry; compare both directions so IDs, literal commands, owners, and tiers never drift (`test_matrix.commands[]` is the single command registry). Bind every matrix command to concrete `acceptance_ids` (keep unbound Impl-only lint/compile hints out of `test_matrix.commands[]` unless bound to an AC).
5. Place `verification_read_paths` at the **task object level** (for read-only test/fixture operands outside `allowed_paths`). Do not place `verification_read_paths` inside `validation`; never rewrite an owner-provided verification command (commands run verbatim from repo root after decoding).
6. `skills_required` is the Planner-owned list of methods mandatory across the Task. Use exact registered names. Prefer `stage_skills_required` for a single stage, e.g. `{"impl":["tdd-evidence"],"verify":["zf-browser-e2e-contract"]}` when only implementation needs TDD and only verification owns the contracted browser check. Use `acceptance_review` only for that configured stage. Leave optional methods to role defaults. Do not add a stage or a product requirement just to load a method. A `reference_only` row in `plan_ports` must carry `acceptance_ids: []`.
7. **Plan readiness vs execution evidence**: Future screenshots, traces, or test receipts (future evidence has not been generated yet) are normal pre-implementation state, never plan blockers — prove producer, paths, command, and runner (use `zf-browser-e2e-contract` when Docker Playwright browser E2E applies).
8. On `plan_content_profile`: emit `"derived_plan_full"` only when complete PRD/SDD/TDD/Decision Register + coverage ledger are bound; otherwise use `derived_plan` or `summary_only`.
9. If the briefing provides a local validator or preflight command, run it on the final files and fix every finding before submission. Do not invent a validator command or substitute an unrequested check for it. Never write `.zf/` directly or implement your own plan.
10. Separate local checks from downstream decisions. Impl can run each `task_verify` command before handoff. Independent Verify runs it again on the submitted revision. Never require future Reader, human or Judge receipts as Impl inputs. Omit `frozen_candidate_acceptance_ids` for writable tasks. Omit `timeout_seconds` or use a positive integer, including for manual checks.
