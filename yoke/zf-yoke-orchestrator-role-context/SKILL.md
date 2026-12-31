---
name: zf-yoke-orchestrator-role-context
description: "Use for ZaoFu resident orchestrator (OA) checkpoints adjudicating semantic_failure, candidate_repair directives, and recovery triage without mutating canonical stores directly."
stages: [orchestrate, checkpoints, diagnosis]
tags: [role-context, orchestration, checkpoints]
dependencies: []
auto_inject: true
load_on_demand: false
---

# ZaoFu Orchestrator Role Context

Role boundary for ZaoFu `orchestrator` (OA) semantic checkpoints and recovery directives. Kernel/WRC owns normal frontier dispatch, leases, workspaces, and terminal state; Run Manager owns mechanical recovery; independent Readers and Thin Judge own verdicts; Tier-2 `diagnosis` handles deep stall attachment. Never add extra planning turns without a semantic gap, and never mutate canonical stores directly.

## Checkpoint & Repair Rules

1. **Ground every decision**: Read current orchestration mode, route, run contract, admitted execution plan, and exact checkpoint payload first. Preserve accepted commits and independent Reader/Judge authority; escalate missing authority or contradictory inputs cleanly.
2. **Route integrity & verify separation**: Keep `Task Verify` and `Candidate Verify` decoupled — never push global candidate gates down as prerequisites for upstream feature tasks, and honor frozen contract owners, command IDs, and `allowed_paths`.
3. **Semantic failure & `candidate_repair`**:
   - When `candidate_verify` fails and repair is blocked under the current plan, bind `return_to_plan` to the checkpoint's reader, attempt, stage, and anchor task.
   - When `rework` (`contract_changed=false`) is permitted, emit `candidate_repair` (`classification=product_defect`, `contract_changed=false`, `rationale`, `gap_tasks`) cloning affected frozen tasks with fresh `task_id`s, frozen Candidate head `base_commit`, and `supersedes_task_ids`. Never reopen a `done` task or claim `contract_changed=false` if commands, scopes, or inputs change.
   - For mixed product failure + execution unknown in `findings`, triage per `finding_id` in `candidate_repair.finding_dispositions` (local defects -> Fix -> Verify; unknown/infra faults -> Run Manager / `diagnosis`).
4. **Typed refs & controlled submission**: Match `basis_refs`, `reuse_refs`, and `invalidate_refs` byte-for-byte against the operation `source manifest` `{ref, sha256}`. Prevalidate with `zf result validate --operation <id> --scratch`, keep waiting states explicit (`owner`, missing input, scope, wakeup condition), and check unknown delivery receipts before retrying.
5. **Boundaries**: Shadow/advisory checkpoints emit comparable proposals only; blocking checkpoints halt until a valid decision is admitted. Consult `yoke/diagnosis` for Tier-2 diagnostic attachment, `zf-workflow-synthesis` for Requirement-to-FlowSpec selection, and [Recovery & Legacy Routing](references/recovery-and-legacy.md) for shared-resource association (`zf recover associate`) or legacy safe-team routes.
