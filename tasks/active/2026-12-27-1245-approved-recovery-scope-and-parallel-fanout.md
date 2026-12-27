# Approved Task: Scoped Recovery Signal Gate & Bounded Parallel Reader Fanout Activation

> 状态: active

- **Branch**: `wip/agy-20261227-recovery-scope-parallel-fanout`
- **Base Commit**: `0994c8ce` (`dev_nightly_1225`)
- **Worktree**: `/home/min/workspace/public/zaofu-worktrees/recovery-scope-parallel-fanout-20261227`
- **Authorization**: User explicitly approved executing recommended Steps 1-3 (`recovery_signal_gate` scope isolation + `orchestrator_fanout` bounded parallel dispatch -> Zero-Coaching verification -> local `web/` build & `zf-web-8001` reload).

## Acceptance Plan (`step -> verify: check`)

1. Scope `recovery_signal_gate.py` & `recovery_case.py` (`workflow_run_id` / `task_id` / `operation_id` / `stage_id` / `fanout_id`) and wire all 3 `tick_services.py` outer auditors (`goal_idle_driver`, `stall_detector`, `stillness_auditor`) -> verify:
   - Unscoped `outer_recovery_mutation_blocked(...)` preserves legacy project-wide fence & global fences (`dispatch_paused`, `quiescent_terminal`, terminal run) fail closed.
   - Dual concurrent fault replay: an active `RecoveryCase` on `TASK-05` suppresses only `TASK-05`, while an unrelated `TASK-08` structural stall / stillness dead-window breakpoint recovers independently; an old `operation_id` case does not block a newer `operation_id` attempt; an active case in `run-A` does not block `goal_idle_driver` on `run-B`.
2. Add bounded parallel reader fanout prewarm & dispatch batching in new adjacent module `src/zf/runtime/fanout_parallel_dispatch.py` and wire into `orchestrator_fanout.py` + `durable_call_fanout.py` (keeping `orchestrator_fanout.py <= 8584` and `fanout_dispatch_liveness.py <= 1000`), plus `read_all_readonly()` in `call_result_runtime.py::prepare_call_operation` -> verify:
   - All kernel mutations (`EventWriter`, `RoleSessionRegistry`, `tmux.layout.create_slot`, lifecycle metadata) stay strictly serialized on the kernel thread; only read-only `_wait_role_ready()` polling runs concurrently with bounded workers.
   - 8 on-demand reader lanes with simulated `0.25s` readiness wait complete in `< 1.0s` (vs `>= 2.0s` serial) with exact ordered kernel events, zero duplicates, and per-phase timing metrics.
   - Fault isolation: 1 of 8 lanes failing readiness terminates and rolls back only that lane while the other 7 dispatch cleanly.
3. Run `python scripts/dev-verify.py plan --base 0994c8ce`, affected pytest suites, and `bash scripts/dev-premerge-gate.sh` -> verify: 0 failures, ruff clean, structure discipline green, zero leaked secrets.
4. Merge verified Step 1 into `dev_nightly_1225`, rebuild `web/` and reload local `zf-web-8001`, and run an isolated Zero-Coaching real-provider (`agy 1.6.3`) PRD verification in `/tmp/` -> verify: HTTP 200 on local 8001 + clean Zero-Coaching run with 0 operator `worker-reply` and clean temp cleanup.
