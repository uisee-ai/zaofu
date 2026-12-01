---
name: zf-project-adapter-matrix-enrichment
description: "Use in ZaoFu issue, PRD, or refactor workflows when scan, plan, verify, or real E2E agents must enrich portable delivery matrix drafts with project-specific facts, commands, evidence, task slices, and parity/acceptance coverage without hard-coding project semantics in runtime."
stages: [plan, scan, triage, replan, verify]
tags: [planning, matrix, closure]
dependencies: [zf-browser-e2e-contract]
auto_inject: true
load_on_demand: false
---

# ZaoFu Project Adapter Matrix Enrichment

Use when `zf flow intake` provides portable delivery matrix drafts
(`source-inventory.json`, `capability-matrix.json`, `acceptance-matrix.json`,
`test-matrix.json`, `task-map.json`, `real-e2e-matrix.json`).

## Boundary & Source Handoff

- Project semantics belong in matrix artifacts, prompts, and skills — never
  hardcode product names, module names, or domain commands in runtime/kernel code.
- Read attempt sources through `zf artifact read`; return enriched matrices via
  `plan_ports` (or authorized workdir scratch) rather than editing intake dirs or
  widening write scope on permission denial. Preserve original `{ref, sha256}`.
- Complete enrichment before Task Map/Contract admission; Impl and Verify consume
  immutable package ports and never rewrite matrix drafts post-dispatch.

## Enrichment Workflow & One Command Registry

1. Read `metadata.enrichment_contract`, replace portable placeholders with
   source-backed facts, preserve stable IDs, and link blocking capabilities to
   acceptance, test, and task rows (missing facts -> `blocked` / `needs_input`
   with `reason` + `evidence_refs`).
2. Mark completed matrices top-level `status: ready` and
   `metadata.enrichment_contract.status: fulfilled`.
3. `test_matrix.commands[]` is the **only** command registry (matching
   `task_map.tasks[].validation.commands[]` in ID, literal command, and
   `acceptance_ids`). Define each command ID under exactly one `producer_task_id`;
   never duplicate command objects into `test_matrix.tests[]`. See
   [Matrix Schema & Example](references/matrix-examples.md) for the minimal closed JSON shape.

## Mechanical Closure Check (verify against final serialized JSON)

With `T = task_map.tasks[].task_id`, `A = task_map.tasks[].acceptance_criteria[].id`,
`C = task_map.tasks[].validation.commands[].id`:

1. `source_index.tasks[].task_id == T` (non-empty, exact match).
2. `acceptance_matrix.acceptance[].id == A` (exact `task_id`/`task_ids` and `verification_command_ids`).
3. `test_matrix.commands[].id == C` (exact serialized `command` and `acceptance_ids`).
4. `test_matrix.tests[]` only references known command IDs (`commands`/`command_ids`/`command_id`).
5. Every capability links >= 1 known `task_id`, `acceptance_id`, and test/command ID.
6. All IDs exist and are unique; required matrices are `ready` + `fulfilled`.

## Real E2E & Output Quality Rules

- Execute only commands declared in `real-e2e-matrix.json` from project root.
  For Docker Playwright, load `zf-browser-e2e-contract` and specify `bind_host`,
  `service_url`, and `browser_origin`.
- In Plan artifacts, `ready` means producer, paths, command, and runner are
  executable post-implementation — never mark a pre-implementation row blocked
  merely because its future evidence has not been generated yet.
- Never use mock-only commands for release/full-parity validation unless
  explicitly scoped, and never mark a real E2E row passed without output or `evidence_refs`.
- Quality bar: downstream agents must see exact preserved/target behavior, owning
  task, allowed paths, proof commands, and real E2E evidence.
