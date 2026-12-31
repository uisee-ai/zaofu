# Approved Task: Scoped Recovery Signal Gate & Bounded Parallel Reader Fanout Activation

> 状态: done

- **Branch**: `wip/agy-20261227-recovery-scope-parallel-fanout`
- **Base Commit**: `0994c8ce` (`dev_nightly_1225`)
- **Implementation Commit**: `51df0dc160da20615707912d8a4a1138f1cc6d66` (`51df0dc1`)
- **Worktree**: `/home/min/workspace/public/zaofu-worktrees/recovery-scope-parallel-fanout-20261227`
- **Authorization**: User explicitly approved executing recommended Steps 1-3 (`recovery_signal_gate` scope isolation + `orchestrator_fanout` bounded parallel dispatch -> Zero-Coaching verification -> local `web/` build & `zf-web-8001` reload).

## Acceptance Plan (`step -> verify: check`)

1. Scope `recovery_signal_gate.py` & `recovery_case.py` (`workflow_run_id` / `task_id` / `operation_id` / `stage_id` / `fanout_id`) and wire all 3 `tick_services.py` outer auditors (`goal_idle_driver`, `stall_detector`, `stillness_auditor`) -> verify:
   - Unscoped `outer_recovery_mutation_blocked(...)` preserves legacy project-wide fence & global fences (`dispatch_paused`, `quiescent_terminal`, terminal run) fail closed.
   - Dual concurrent fault replay: an active `RecoveryCase` on `TASK-05` suppresses only `TASK-05`, while an unrelated `TASK-08` structural stall / stillness dead-window breakpoint recovers independently; an old `operation_id` case does not block a newer `operation_id` attempt; an active case in `run-A` does not block `goal_idle_driver` on `run-B`.
2. Add bounded parallel reader fanout prewarm & dispatch batching in new adjacent module `src/zf/runtime/fanout_parallel_dispatch.py` and wire into `orchestrator_fanout.py` + `durable_call_fanout.py` (keeping `orchestrator_fanout.py <= 8584` and `fanout_dispatch_liveness.py <= 1000`), defer on-demand skill provenance in `_prepare_reader_fanout_child_operation` so preregistration stays quiescent, and use `read_all_readonly()` in `call_result_runtime.py::prepare_call_operation` -> verify:
   - All kernel mutations (`EventWriter`, `RoleSessionRegistry`, `tmux.layout.create_slot`, lifecycle metadata) stay strictly serialized on the kernel thread; only read-only `_wait_role_ready()` polling runs concurrently with bounded workers.
   - 8 on-demand reader lanes with simulated readiness wait overlap concurrently (`max_concurrent_ready >= 4`, wall time `< 2.5s` vs serial) with exact ordered kernel events, zero duplicates, and per-phase timing metrics (`projections/fanout-dispatch-timing.json`).
   - Fault isolation: 1 of 8 lanes failing readiness terminates and rolls back only that lane while the other 7 dispatch cleanly.
3. Run `python scripts/dev-verify.py plan/run --base 0994c8ce`, affected pytest suites, and `bash scripts/dev-premerge-gate.sh` -> verify: 0 regressions, ruff clean, structure discipline green, zero leaked secrets.
4. Merge verified Step 1 into `dev_nightly_1225`, rebuild `web/` and reload local `zf-web-8001`, and run an isolated Zero-Coaching real-provider (`agy 1.6.3`) PRD verification in `/tmp/` -> verify: HTTP 200 on local 8001 + clean Zero-Coaching run with 0 operator `worker-reply` and clean temp cleanup.

## Verification Evidence (Host)

- `pytest tests/test_recovery_scope_and_parallel_fanout.py`: **7 passed in 6.63s**.
- 21 affected host suites (including `test_reader_fanout_runtime.py`, `test_role_lifecycle_runtime.py`, `test_skill_dispatch_treatment.py`, `test_dispatch_baseline.py`, `test_structure_discipline.py`, `test_tick_services.py`, `test_stall_detector.py`, `test_stillness_auditor.py`, `test_workflow_recovery_p1.py`, `test_recovery_replay.py`, `test_goal_idle_resident_diagnosis.py`, `test_reader_context_boundary.py`): **462 passed, 1 skipped in 87.61s**.
- 5 mock E2E suites (`test_verification_eight_slots_mock_e2e.py`, `test_recovery_control_loop_serial.py`, `test_doc152_dynamic_continuation_mock_e2e.py`, `test_candidate_recovery_closeout_mock_e2e.py`, `test_design199_recovery_mock_e2e.py`): **13 passed in 22.93s**.
- `bash scripts/dev-premerge-gate.sh`: **manual docs currentness: ok**, **ruff All checks passed!**, **55 passed, 1 skipped in 3.17s**.
- `bash scripts/run-flow-smoke.sh`: **10 passed in 2.45s**.
- `python scripts/dev-verify.py run --base 0994c8ce` (585 impacted files): **8,206 passed, 9 skipped**, 3 pre-existing base (`0994c8ce` / `e00e4ec8`) or worktree-venv failures unrelated to this diff (`test_prd_ui_prepare_strips_host_tmux_vars` missing `.venv` in worktree; `test_wake_list_changes_are_explicit` 205 vs 204 from `e00e4ec8`; `test_stale_contract_results_cannot_advance_current_generation` delivery approval gate from `e00e4ec8`).
- Structure caps verified: `orchestrator_fanout.py` = 8581 / 8584, `fanout_parallel_dispatch.py` = 626 / 1000, `recovery_signal_gate.py` = 458 / 1000.
