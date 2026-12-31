# Approved Task: Fix Three Live RSI Gaps & Re-Verify on Real PRD + Self-Repair

- **Status**: done
- **Branch**: `wip/agy-20261218-workflow-recovery-rsi`
- **Worktree**: `/home/min/workspace/public/zaofu-worktrees/workflow-recovery-rsi-20261218`
- **Base HEAD**: `210b2bf8`
- **Implementation Commit**: `006803e2` (`fix: resolve three live RSI gaps and harden worktree/self-repair isolation`)
- **Report URL**: `http://10.9.100.143:8180/rsi-three-gaps-live-reverify-report.html`
- **Authorization**: User explicitly approved (`执行下一步吧，修复三个短板问题`).

## Delivered Fixes (3 Planned Shortcomings + 2 Production Bugs Caught Live)

1. **Shortcoming #1 (P0) — PRD #2 Multi-Round Rework Convergence & Budget Precision**:
   - **1A (`verify-lane-0` re-verify scope discipline)**: Added *Re-verification scope lock* to `skills/zf-yoke-test-evaluator-role-context/SKILL.md` (`zf evolution rsi-audit --surface codex`: `admitted_for_trial=true`, `novel=true`, `risk_level=low`, `net_bytes=456`, `bloat_penalty=0.0`).
   - **1B (Incremental post-verify writer continuation)**: Added `_published_writer_completion_event` and `_published_rework_continuation` in `src/zf/runtime/writer_failure_continuation.py` so post-verify rework (`test.failed`) preserves the writer's verified, kernel-published, clean in-scope HEAD (`handoff_kind: "published_task_rework_continuation"`) instead of resetting `worker/dev-lane-0` back to `dev`.
   - **1C (Fresh non-cache token budget)**: Added first-class fail-closed `non_cache_token_budget` across `src/zf/core/config/schema.py`, `src/zf/core/config/loader.py`, `src/zf/core/config/render.py`, `src/zf/runtime/workflow_budget_guard.py`, and `src/zf/runtime/workflow_budget_status.py` (preserving existing `token_budget` semantics), and set `zf-prd-light-v5.2.yaml` `workflow.run_limits` to `token_budget: 0`, `non_cache_token_budget: 2500000`, `cost_budget_usd: 40`.

2. **Shortcoming #2 (P1) — Fast Deterministic Incident Triage for `autoresearch.loop`**:
   - Added `src/zf/autoresearch/incident_triage.py` (`run_fast_incident_triage`, `deterministic_triage_reflection`, `resolve_fast_triage_runners`) for read-only, SHA-256-verified sidecar + active/archived ledger triage that classifies only explicit structured failure classes and preserves unknown causes with `diagnosis_owner: "run_manager_agent"`.
   - Wired `--fast-incident-triage` into `src/zf/cli/autoresearch.py`, `src/zf/autoresearch/loop_types.py`, `src/zf/autoresearch/resident_commands.py`, and aligned `INCIDENT_REPRODUCTION.timeout_seconds` from `7200` to `1800` in `src/zf/autoresearch/scenarios.py`.

3. **Shortcoming #3 (P1) + BUG-6 — Zero-Trust Self-Repair Sandbox & Kernel Candidate Publishing**:
   - **Empirical correction**: Live Codex v0.178.0 probing confirmed `--sandbox workspace-write` mounts every `.git` directory read-only by design even when `--add-dir <git-common-dir>` is passed (`Read-only file system` on `index.lock`). Kept strict `--sandbox workspace-write` confinement (no `--add-dir` privilege expansion), updated `src/zf/runtime/repair_dispatch.py` briefing to stop retrying read-only `.git` writes and exit cleanly after green verification, and distinguished `repair_process_exited_with_uncommitted_patch_publish_disabled` in `src/zf/runtime/self_repair_runner.py`.
   - **BUG-6 fixed**: `src/zf/runtime/self_repair_runner.py` (`_repair_provider_settings` and `emit_self_repair_closeouts`) previously called `resolve_project_context(explicit_state_dir=state, load_config_with_explicit=True)` without `cwd=state.parent`, causing cross-directory invocations to load the caller cwd's `zf.yaml` instead of the owning project's `zf.yaml` and silently skip `publish_repair_candidate`. Fixed by passing `cwd=state.parent` when `(state.parent / "zf.yaml").exists()`.

4. **BUG-7 (P0, Caught Live) — Isolated `copy_paths: [web/node_modules]` Worktree Provisioning**:
   - In live PRD #2 Runs 1–3, `dev-lane-0` running `npm --prefix web ci` against a shared `web/node_modules` symlink wiped the host project's `web/node_modules`, breaking `candidate-integrator` (`sh: 1: tsc: not found`).
   - Added `copy_paths: [web/node_modules]` to `zf-prd-light-v5.2.yaml` and updated `src/zf/runtime/worktree_env.py` so `copy_paths` isolates per-worktree copies while gracefully falling back to `provision_paths` symlinks when `copy_max_bytes` is exceeded (keeping copy-only paths fail-closed).

## Verification Evidence

### Host / Unit Verification
- `zf evolution rsi-audit --base-file <HEAD:SKILL.md> --candidate-file skills/zf-yoke-test-evaluator-role-context/SKILL.md --surface codex`: `admitted_for_trial=true`, `novel=true`, `risk_level=low`, `bloat_penalty=0.0`.
- `uv run ruff check` on all 19 modified/added Python source & test files: `All checks passed!`.
- `uv run pytest --no-cov -q` across all 16 affected test suites (`test_writer_failure_continuation.py`, `test_workflow_budget_guard.py`, `test_workflow_budget_projection.py`, `test_workflow_budget_status.py`, `test_cost_precision_budget.py`, `test_controller_blocking_rollout.py`, `test_prd_v5_config.py`, `test_autoresearch_incident_triage.py`, `test_autoresearch_diagnostic_context.py`, `test_autoresearch_diagnosis_resource_policy.py`, `test_autoresearch_resident_sidecar.py`, `test_cli_autoresearch_loop.py`, `test_self_repair_runner.py`, `test_candidate_rework.py`, `test_worktree_env.py`, `test_structure_discipline.py`): **281 passed, 1 skipped in 35.56s**.
- `bash scripts/dev-premerge-gate.sh`: **PASS** (`manual docs currentness: ok`, `All checks passed!`, `55 passed, 1 skipped in 4.64s`).

### Real-Provider Live Verification (Real Codex `gpt-6.2-sol` & `gpt-6.2-astra`)
- **Live Check A (`billing-reconciler-v2` via `zf-prd-light-v5.2.yaml`)**:
  - Round 1 `dev-lane-0` delivered `a1e21cd` -> `candidate.quality.passed` -> `verify-lane-0` rejected on genuine ISO `+00:60` offset bug -> kernel dispatched Round 2 via `handoff_kind: "published_task_rework_continuation"` (`continuation_commit: a1e21cd`) -> `dev-lane-0` committed 31-line incremental delta `70297fd` in ~2m -> `candidate.quality.passed` (`520dc28`) -> first semantic re-verify passed (`test.passed`, zero goalpost-moving) -> `judge-prd` passed -> `ship.completed` -> `run.goal.completed` on `dev` (`918d5a2`, tag `pdd/workflow-7ea47b68818a359c-final`).
  - Token ledger: `total_tokens=10,770,039`, `cache_read_tokens=10,241,881` (95.1%), `non_cache_read_tokens=528,158` (21.1% of 2.5M cap), `workflow.budget.exceeded=0`.
  - Independent verification directly on shipped `dev`: `pytest` **24 passed in 3.16s** (`rc=0`), `compileall` `rc=0`, `npm --prefix web run typecheck` `rc=0`.
- **Live Check B (Zero-Trust Self-Repair Sandbox -> Kernel Publish -> Apply -> Boot Probe)**:
  - Real Codex (`gpt-6.2-sol`, 109s) fixed historical `28c64757` `src/zf/cli/prd.py` bug + test inside strict `--sandbox workspace-write` (`.git` read-only) and exited cleanly -> ZaoFu kernel `emit_self_repair_closeouts` / `publish_repair_candidate` auto-committed `7825d871` with **zero host manual commit** -> independent `pytest` **34 passed in 2.39s** -> `apply_verified_checkpoint_repair` `applied` (`7fa53747`) -> `probe_and_rollback_failed_boot` `boot_verified`.
- **Live Check C (Fast Deterministic Incident Triage — CLI & Live Resident)**:
  - Standalone CLI against captured PRD #2 budget incident: completed in **2.492s** (`CLI_EXIT=0`, `budget_guard_trip`, `run_manager_or_operator`, SHA-256 sidecar verified, source state read-only).
  - Live `zf-autoresearch-resident` auto-trigger during Runs 1 & 3: completed in **2.0s** (`12:25:09 -> 12:25:11`, `returncode=0`, `Loop final status: done`) vs 7200s nested `run_mixed`.
- **Cleanup**: Removed all `/tmp/zf-real-prd-v2-reverify-20261219`, `/tmp/zf-self-repair-v2-drill-20261219`, and `/tmp/zf-fast-triage-live-check` artifacts and isolated tmux servers.
