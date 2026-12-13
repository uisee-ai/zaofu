# Scoped Specifications, Completed Work & Incremental Critic Scope

### Large supplemental specifications

For large supplemental inputs, bind a port such as `execution_spec` using `task-scoped-plan-input.v1`:

```json
{
  "schema_version": "task-scoped-plan-input.v1",
  "shared": {"protocol": "versioned shared rules and source references"},
  "tasks": [
    {"task_id": "T-1", "body": {"behavior": "complete owned assertions and dependencies"}}
  ]
}
```

- Declare each consumer `task_id` exactly once with an object `body`; missing/duplicate partitions fail closed. Impl/Task Verify read `shared` + owned partition; Candidate Verify reads the entire port (`$`). Keep full original matrices bound for Critic and Candidate Verify.
- **Task-local selection (`evidence_contract.plan_input_selection`)**: `schema_version: "task-plan-input-selection.v1"` with nonempty `implementation` and `task-verify` port lists (each including `execution_spec` or `task_execution_input`, referencing only ports bound by the same Package). Prefer existing `execution_spec`; do not duplicate it into `task_execution_input` unless required by `task_input_policy: task-scoped-v1` (PRD v5.1+).
- **Read-amplification discipline**: Keep `shared` limited to genuinely shared rules; never copy the full plan or command matrix into every task partition. When a task's input exceeds one artifact's hydration limit, bind a dedicated port in `evidence_contract.required_plan_ports` instead of adding it to global `required_plan_ports`.
- **Shared design contracts**: Name producer, consumers, version/anchor, inputs/outputs, and failure semantics once; reflect real producer ordering in `blocked_by` and track unresolved prerequisites in `owner_decision_items`.

### Preserve completed work with an executable scope

- On recovery/replan, keep the full Task Map and matrices. Preserve unchanged completed tasks via an explicit controlled trigger carrying remaining `task_ids` and an existing `resume_scope` (prose saying "preserve completed tasks" is never an execution scope; `input_task_ids` controls reads only).
- Start execution replans from bound files via the briefing's literal `zf plan draft-baseline --workspace` command (`--seed-goals` makes bound claims explicit only when existing bindings cover them; never rename retained Task goal IDs to force migration).
- Reconcile prior completion/integration receipts before requesting scoped replan; never fabricate completion or drop mandatory ACs to preserve work.

### Optional scope evidence for an incremental Critic

- Incremental Critic review requires bound full `source_index`, `coverage_ledger`, and `source_inventory` ports (with empty `pages`/`forms` lists if non-visual). Map atomic refs explicitly — a file-level ref and `file#AC-1` are distinct declarations.
- Compare old/new `shared` rules, affected task bodies, prerequisites, and consumers. Any unresolved ownership, visual asset without current-role inspection, or missing scope evidence falls back to full complete-read review.
- After compaction or session rotation, check `artifact recover` and `attempt missing-reads` and continue from the retained cursor rather than restarting the full bundle blindly. Always return complete `items[].content` to the model — host scripts printing only IDs/cursors do not prove model comprehension.

## Source Provenance Contract

Every dispatchable task must carry singular primary anchors traceable to the originating plan, PRD, issue, or scan evidence (strict/release workflows fail closed if missing):

- `source_key`: stable anchor string paired semantically with `source_ref`.
- `source_ref`: file/section reference.
- `source_excerpt`: short evidence excerpt tied to the task (`source_keys`/`source_refs` may add supporting links).

`source_index.json` must map every `task_id` via `tasks[]` (or `task_sources[]`):

```json
{
  "schema_version": "source-index.v1",
  "tasks": [
    {
      "task_id": "PDD-CORE-001",
      "source_key": "prd.md#acceptance-realtime-sync",
      "source_ref": "docs/plans/example-prd.md#acceptance",
      "source_excerpt": "Realtime sync is a mandatory owner acceptance.",
      "source_keys": ["prd.md#acceptance-realtime-sync"],
      "source_refs": ["docs/plans/example-prd.md#acceptance"]
    }
  ]
}
```

Prefer `tasks[]`/`task_sources[]` over legacy `source_facts[].task_ids[]` or global `sources[]`.
