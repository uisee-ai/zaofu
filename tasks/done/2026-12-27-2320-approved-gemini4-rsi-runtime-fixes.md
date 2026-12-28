# Gemini 4 Runtime & RSI Verification Fixes (1–4)

> 状态: done
> 实现 commit: 6d49243d fix: harden tmux provider teardown, pre-delivery hold silence, resident paths, and Gemini 4 pricing

## Approved Scope

Address the 4 runtime and RSI issues surfaced during the live local Main Agent + Gemini 4 (`antigravity` / `gemini-4-neon-high`) PRD + RSI end-to-end verification:

1. **Clean tmux/provider teardown on `zf stop`**:
   - Ensure `TmuxSession.kill_session()` and `terminate_window()` cleanly terminate foreground and descendant process groups (such as SIGHUP-resistant `agy` TUI processes) before destroying panes/sessions so zero orphan worker processes reparent to PID 1, and clearly report when a dedicated resident Run Manager session is preserved (while `zf stop --include-run-manager` / `--force` stops it cleanly including its `agy` process and private tmux socket).
2. **Silence post-`judge.passed` `pre_delivery_human_approval` RSI noise**:
   - Add canonical `has_pending_pre_delivery_approval()` in `src/zf/runtime/delivery_phase.py`.
   - Suppress `worker.drift.detected` (`node_skip`) for finished fanout children and during an active `pre_delivery_human_approval` hold (`src/zf/runtime/lifecycle_observation.py`).
   - Suppress `goal.rescan.requested` from `goal_idle_driver` during an active `pre_delivery_human_approval` hold (`src/zf/runtime/goal_idle_driver.py`).
   - Skip materializing `failure-candidates` / `failure-closeout` artifacts for expected `run.goal.completion.blocked` human delivery holds (`pre_delivery_human_approval`, `post_delivery_human_review`) while keeping real completion-gate blockers materialized (`src/zf/runtime/failure_to_eval.py`).
3. **Expand `${ZF_PROJECT_ROOT}` / `${ZF_STATE_DIR}` for resident Run Manager `--add-dir`**:
   - Resolve `project_root` / `state_dir` in `build_resident_run_manager_role()` when available (`src/zf/runtime/run_manager_resident.py`), pass `project_root` / `state_dir` into the dedicated resident `TmuxTransport` (`src/zf/runtime/transport.py`), and expand `${ZF_PROJECT_ROOT}` / `${ZF_STATE_DIR}` placeholders in `prepare_provider_launch_argv()` before shell quoting (`src/zf/runtime/provider_adapters_extra.py`).
4. **Gemini 4 pricing catalog & provider canonicalization**:
   - Canonicalize provider aliases (e.g. `antigravity` / `agy` -> `google`) in `calculate_usage_cost()` (`src/zf/core/cost/calculator.py`).
   - Add Gemini 4 model pricing entries (`gemini-4-neon-*`, `gemini-4-carbon-*`, `gemini-4-hydrogen-*`, `gemini-helium-*`, `gemini-pro-orchestrator*`) to `src/zf/core/cost/default_pricing_catalog.json` so Gemini 4 runs report estimated USD costs with `unpriced_entries == 0`.

## Acceptance Criteria (`step -> verify`)

1. step: Terminate pane foreground & descendant process groups during `TmuxSession.kill_session()` / `terminate_window()` and clarify preserved resident hint in `zf stop` -> verify: unit tests prove a SIGHUP-ignoring child process inside a session is terminated cleanly (no PID-1 orphan) and live `zf stop --include-run-manager` leaves `STRAY_PROCS=0` and shuts down the private tmux socket.
2. step: Suppress `node_skip` drift, `goal_idle_driver` rescan, and `failure_to_eval` candidate materialization during `pre_delivery_human_approval` holds -> verify: unit tests cover both expected human delivery holds (suppressed) and real completion/worker failures (still emitted/materialized), and live post-`judge.passed` run emits 0 drift / 0 rescan / 0 failure candidates during wait.
3. step: Expand `${ZF_PROJECT_ROOT}` / `${ZF_STATE_DIR}` in resident `run-manager` `allowed_paths` and `prepare_provider_launch_argv()` -> verify: unit tests and live `ps` command line confirm `--add-dir` receives concrete absolute paths with zero literal `${ZF_PROJECT_ROOT}` / `${ZF_STATE_DIR}`.
4. step: Canonicalize `antigravity` -> `google` in `calculate_usage_cost()` and add Gemini 4 rates to `default_pricing_catalog.json` -> verify: unit tests and live Gemini 4 PRD run confirm `unpriced_entries == 0`, `cost_status == "exact"`, and non-zero `estimated_cost_usd` / `total_usd`.
5. step: Run `python scripts/dev-verify.py run --base dev_nightly_1225`, `bash scripts/dev-premerge-gate.sh`, and a fresh real local Main Agent + Gemini 4 PRD + RSI end-to-end run -> verify: all host tests pass, live Gemini 4 PRD + RSI e2e passes with all 4 improvements observed in real artifacts, and host state is clean.

## Verification Evidence

### Host / Deterministic Suite (`wip/agy-2026-12-27-gemini4-rsi-fixes @ 6d49243d`)
- Focused regression suite (`21` test files including `tests/test_gemini4_rsi_runtime_fixes.py` and `tests/test_structure_discipline.py`): **253 passed, 1 skipped, 0 failed** (`12.75s`).
- `ruff check` on all 12 modified/added Python files: **All checks passed!**
- `scripts/dev-verify.py run --base dev_nightly_1225`: **11,251 passed, 12 skipped** (3 pre-existing unrelated base-branch failures: `test_cli_autoresearch.py::test_autoresearch_resident_sigterm_finishes_current_tick`, `test_stale_contract_handoff_mock_e2e.py::test_stale_contract_results_cannot_advance_current_generation`, `test_controller_native_usage.py::test_server_without_baseline_capability_cannot_ack_history` missing `httpx2` + 5 controller import errors).
- `bash scripts/dev-premerge-gate.sh`: **55 passed, 1 skipped**, `manual docs currentness: ok`, `ruff: All checks passed!`

### Real-Provider End-to-End Verification (`agy 1.6.4` / `gemini-4-neon-high`, `tasks-cli` isolated repo)
- **Main Agent PRD launch**: Main Agent (`antigravity-headless` ACP + `gemini-4-neon-high`) drafted & registered PRD v1 (`11,677 B`, `turn_id=cf270b2b-c42d-410c-bf9f-54b67103928f`) in `76.46s`; approved (`TASK-PRD-ADDC77C7`) -> `workflow-preview` (`ready`) -> `workflow-request` -> `workflow-submit` (HTTP 202).
- **Full Gemini 4 blind run (`worker.reply=0`, `rework=0`)**: `dev-lane-0` -> `candidate.ready` -> `verify-lane-0` (`test.passed`, `flow.goal.closed`) -> `judge-prd` (`goal.closure.synthesized`, `judge.passed`) completed in **11m 26s** (`23:32:59` -> `23:44:25`); delivered candidate strictly modified 3 allowed files (`17/17 pytest passed in 0.07s`).
- **Fix #1 proven live**: Stage 1 `zf stop` terminated all 4 main-session `agy` processes + `autoresearch-resident` with zero PID-1 orphans while printing the dedicated `run-manager` preserve note; Stage 2 `zf stop --include-run-manager` terminated the dedicated `run-manager` `agy` process and shut down/unlinked the private tmux socket (`STRAY_WORKER_PROCS=0`).
- **Fix #2 proven live (120s post-`judge.passed` soak)**: `worker.drift.detected=0`, `goal.rescan.requested=0`, `failure.candidates.materialized=0`, `failure.closeout.materialized=0`.
- **Fix #3 proven live**: `run-manager` resident `agy` process launched with `--add-dir /tmp/zf-gemini4-post-fix-e2e/app --add-dir /tmp/zf-gemini4-post-fix-e2e/app/.zf` (zero unexpanded `${ZF_PROJECT_ROOT}` / `${ZF_STATE_DIR}` literals).
- **Fix #4 proven live**: `71/71` `cost.jsonl` entries recorded `provider="google"`, `cost_status="exact"`, `pricing_rate_key="google:gemini-4-neon:standard"`, `unpriced_entries=0`, `partial_entries=0`, `total_usd=$2.313550` (`dev-lane-0`: `$1.280594`, `verify-lane-0`: `$0.532230`, `judge-prd`: `$0.500726`); `workflow.budget.warning` reported `total_usd=$0.981069, unpriced=0`.
