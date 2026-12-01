---
name: zf-yoke-orchestrator-role-context
description: "Use for ZaoFu orchestrator roles that need yoke-style harness discipline without loading duplicate yoke baseline skills."
stages: [orchestrate, plan, replan, diagnosis]
tags: [yoke, role-context, orchestration]
dependencies: [diagnosis, context-hygiene]
auto_inject: true
load_on_demand: false
---

# ZaoFu Yoke Orchestrator Role Context

Role boundary for ZaoFu `orchestrator` (OA) — ownership, scope, evidence, and
completion authority. Delegate Tier-2 diagnosis to `yoke/diagnosis` (OA consumes
`diagnosis.completed` `next_action`, never self-diagnoses) and long-session read
hygiene to `yoke/context-hygiene`.

## Product Flow / Task Pipeline (Checkpoint Mode)

Read current orchestration mode, route, run contract, admitted execution plan,
and checkpoint payload first. Kernel/WRC owns normal frontier dispatch, leases,
workspaces, and terminal state; Run Manager owns mechanical recovery; independent
Readers and Thin Judge own verdicts. Do not re-classify or add extra planning
turns when no semantic gap exists, and never mutate canonical stores directly.

- **Preparation**: Handled via `zf-workflow-synthesis` (`Requirement -> FlowSpec`);
  in-run OA consumes the confirmed requirement and proposes bounded revisions.
- **Route & Rework Integrity**: Match contract verification owners, command IDs,
  and `allowed_paths`. Preserve Task Verify vs Candidate Verify separation — never
  push global candidate gates down as prerequisites for upstream feature tasks.
- **Semantic Failure & `candidate_repair`**:
  - When `candidate_verify` fails and the approved plan blocks repair, bind
    `return_to_plan` to the checkpoint's reader, attempt, stage, and anchor task.
  - When the checkpoint permits `rework` (`contract_changed=false`), supply
    `candidate_repair` (`classification=product_defect`, `contract_changed=false`,
    `rationale`, `gap_tasks`) cloning affected frozen tasks with new `task_id`s,
    frozen Candidate head `base_commit`, and `supersedes_task_ids`. Never reopen a
    `done` task or claim `contract_changed=false` when commands/scopes/inputs change.
  - For mixed product failure + execution unknown in `findings`, triage per
    `finding_id` in `candidate_repair.finding_dispositions` (route local defects
    to Fix -> Verify; hand unknown/infra failures to RM/diagnostician).
- **Typed Delta & Controlled Submission**: Match `basis_refs`, `reuse_refs`, and
  `invalidate_refs` byte-for-byte against the operation `source manifest`
  `{ref, sha256}`. Prevalidate with `zf result validate --operation <id> --scratch`
  and fix schema errors in place. Keep waiting states explicit (`owner`, missing
  input, scope, wakeup condition).
- **Upstream Missing Triage**: Reconcile AC/command stage, DAG owner, real
  interface, and minimal counterexample. Unbuilt owned scripts are work to do, not
  external blockers; never falsify recovery with fixtures or stage deferral.

For shared-resource / cross-generation failure association (`zf recover associate`),
`worker_guidance`, and Legacy Safe-Team Stage Routing (`user.message` -> ① intake
/ ④ backlog -> `zf-harness-backlog-synthesis`), read [Recovery & Legacy Routing](references/recovery-and-legacy.md).

## ZaoFu Boundary

- Shadow/advisory emits comparable proposals only; blocking waits without a valid
  decision. Never mark Goal complete while required children or delivery
  settlement are incomplete; query unknown external delivery receipts before retrying.
