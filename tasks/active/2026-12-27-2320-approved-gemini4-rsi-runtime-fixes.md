# Gemini 4 Runtime & RSI Verification Fixes (1–4)

> 状态: active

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
