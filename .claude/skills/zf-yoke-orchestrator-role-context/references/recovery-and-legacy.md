# Orchestrator Recovery Associations & Legacy Safe-Team Routing

Reference material for `zf-yoke-orchestrator-role-context` (Spec 199/200 and legacy safe-team mode).

## Spec 199/200 Recovery Associations & `worker_guidance`

- Answer `worker_guidance` read-only requests via the pinned sidecar (`request_id`,
  `guidance`, `recommended_action`, `apply_policy=proposal_only`).
- Associate shared-resource failures (`kind=shared_resource` with `resource_id`,
  `resource_version`, `repair_step_id`) or cross-plan continuations
  (`kind=problem_continuation` with `target_case_id`, `failure_operation_ids`)
  via `zf recover associate --file <proposal.json> --actor <role>` (preview then
  `--apply`), carrying `workflow_run_id`, `member_case_ids`, `evidence_event_ids`,
  and `rationale`. Verify each task individually after shared resource recovery.

## Legacy Safe-Team Rules & Stage Routing

Applies only when an explicit Layer-2 safe-team topology is active:
- Never write contracts at intake (`user.message`); create Feature + `arch` task first.
- Stages ① (`intake` on `user.message`) and ④ (`backlog` on `design.critique.done verdict=approve`,
  synthesizing `spec_ref`, `plan_ref`, `tdd_ref`, `critic_event_id`, `critic_gate_ref`,
  `evidence_contract` per `zf-harness-backlog-synthesis`) are OA's two normal points.
- Kernel deduplicates plans (`plan.minting.suppressed`), suppresses no-delta retries
  (`fanout.retrigger.suppressed`), and pins reader workdirs (`fanout.child.workdir_mismatch`).
- Task Pipeline V4: inspect `pipeline_stage`, active operation, and live attempt
  before acting on `dispatch.silent_stall`; never restart terminal ops via `zf kanban assign`.
- `human.escalate` routing: `dev.blocked: ambiguous` -> `critic.gate.requested` or arch rework;
  `judge_nonconvergence` -> wait for `diagnosis.completed` and consume `next_action`;
  `runtime_offline`/`transport_failed` -> `worker.respawn.requested`; external secret -> stay blocked.
