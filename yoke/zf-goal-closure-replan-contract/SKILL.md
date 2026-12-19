---
name: zf-goal-closure-replan-contract
description: "Use for ZaoFu post-verify discovery, module parity rescan, and incremental goal-gap replanning to either certify zero-gap closure evidence or synthesize bounded gap_tasks without reopening completed work."
stages: [verify, discovery, replan]
tags: [contract, discovery, replan, gap-closure]
dependencies: []
auto_inject: true
load_on_demand: false
---

# ZaoFu Discovery Rescan & Goal Closure Replan

Unified contract for post-verify `flow-discovery`, `refactor-verify-bridge`, and `module-parity-scan`. Bind the frozen candidate target commit first, audit complete product/parity closure across admitted Verify shards and original Goal clauses, and either emit zero-gap closure evidence or produce bounded delta `gap_tasks` (`goal-gap-plan.v1`) without reopening unrelated completed work. Never load this in Thin Judge or ordinary single-task Verify.

## 1. Bind Target & Reconcile Full Product Completeness

- **Pin commit first**: Verify workdir `HEAD` equals the briefing's `target_commit` / `candidate_head_commit` (reject with `fanout.child.workdir_mismatch` if mismatched). Never audit an older baseline tree.
- **Check admitted shard + global receipts**: Read frozen `plan_ports` and admitted Verify envelopes/outcomes (`workflow_run_id`, `task_map_generation`, `candidate_head_commit`, `command` digests). Task-level passes do not prove assembled product closure: verify bidirectional goal coverage per [Product Convergence](references/product-convergence.md).
- **Required `product_acceptance_report`**: When Plan declares `product_acceptance_spec`, confirm every mandatory journey and assertion has current candidate evidence (`zf-browser-e2e-contract` for UI journeys). Distinguish missing/stale sources (`execution_status: completed`, `verdict: blocked`, never fabricate passes) from real tool/provider errors (`execution_status: failed`, `verdict: abstained`). On `critical-continuation-context`, verify continuation historical lineage separately without treating prior-generation runs as current zero-intervention proof.
- **No-Gap Closure**: If zero blocking P0/P1 product or parity gaps remain, submit explicit closure refs (`evidence_refs` plus `test_refs` / `e2e_refs` / `regression_refs` / `parity_refs`), deferring remaining optional items explicitly as findings.

## 2. Incremental Gap-Plan Synthesis (When Blocking Gaps Remain)

Only when admitted evidence proves open blocking gaps require code/test changes (`gap_tasks`):
1. **Preserve completed work**: Keep accepted tasks/commits as baseline inputs (`source_refs`, never `blocked_by`). Translate only must-fix findings (never Nits) into the smallest delta `gap_tasks` (`goal-gap-plan.v1` / `zf-gap-task-synth` fields: `task_id`, `owner_role`, `affinity_tag`, `allowed_paths`, explicit `verification_read_paths`, structured ACs, `validation.commands[]`, `goal_kind`, `gap_category`, `gap_kind`).
2. **Task-local vs map amendment**: For task-local defects where the frozen contract still holds, route directly to the implementation owner (`parent_task_id`); synthesize replacement tasks only when scope/commands/ownership changed.
3. **Replacement & continuation bindings**: Replacement/retry tasks must declare `base_commit` = verified `source_commit` containing preserved accepted work (`"git:" + base_commit` in `source_refs`), `supersedes_task_ids <= current_task_ids` (only terminal node in a multi-task subgraph carries `supersedes_task_ids`), and valid `evidence_contract.plan_input_selection` + `task_input_policy`. Never inherit candidate commit hashes verbatim inside verification commands (`candidate` cherry-picks rewrite SHAs).
4. **Reconcile paths & convergence gates**: Put stable read-only scripts/tests in `verification_read_paths` (never widen `allowed_paths`). Re-emitting an identical task set triggers `plan.minting.suppressed`, and re-verifying the same `target_commit` without a new commit delta triggers `fanout.retrigger.suppressed`.
5. Persist artifacts at the briefing's exact path and submit once via the current runtime output profile (`global-rescan` / gap bridge) — never hand-build amended full task maps or mutate `events.jsonl` / `kanban.json`.
