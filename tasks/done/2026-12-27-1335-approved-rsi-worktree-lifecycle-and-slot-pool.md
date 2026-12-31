# Approved Task: RSI Worktree & Branch Lifecycle Optimization (Phase 1–3)

> 状态: done

- **Branch**: `wip/agy-20261227-rsi-worktree-lifecycle`
- **Base Commit**: `4dc32361` (`dev_nightly_1225`)
- **Implementation Commit**: `76457de02feaa4d7a3da0c5f4a6cda3bb768db88` (`76457de0`)
- **Worktree**: `/home/min/workspace/public/zaofu-worktrees/rsi-worktree-lifecycle-20261227`
- **Authorization**: User explicitly approved executing Phases 1–3 (`好，执行phase1 -phase3吧`) to eliminate RSI (`self-repair` and `autoresearch`) worktree/branch proliferation.

## Acceptance Plan (`step -> verify: check`)

1. **Phase 1 — Stop Host Pollution & Close Terminal Self-Repair Leaks**:
   - Host-repo mutation guard (`assert_safe_harness_target`) in `src/zf/runtime/rsi_worktree_lifecycle.py` wired into `dispatch_pending_self_repairs` blocks real git mutations against the live ZaoFu checkout during pytest (while allowing explicit `unittest.mock` runners and isolated temp repos); pytest default temp root also isolated under `state_dir / ".tmp-rsi"`.
   - Fixed `tests/test_repair_disposition.py` (`run_manager_tick` calls isolated to `root` and `tmp_path / "tmp"`).
   - Wired safe terminal reclamation (`reclaim_self_repair_workspace`) into `self_repair_runner.py` (`failed`/`no_commit`/`blocked`), `source_repair_apply.py` + `source_repair_recovery.py` (`boot_verified` with `worktree_cleanup.prove_branch_merged`), and `repair_disposition.py` (`discarded` after archive proof).
2. **Phase 2 — Detached Worktrees, Lazy Private Refs (`refs/zaofu/...`), & Autoresearch Closeout**:
   - `self-repair` and default `autoresearch` worktree creation switched to detached HEAD (`--detach`) without creating `refs/heads/self-repair/*` or `refs/heads/experiment/autoresearch-*` branches up front (retaining opt-in `ZF_SELF_REPAIR_WORKSPACE_MODE=legacy_branch` and explicit `cfg.branch`).
   - Materializes private refs (`refs/zaofu/repairs/<slug>`, `refs/zaofu/autoresearch/<run_id>`) only when real commits ahead of baseline exist (`repair_candidate_publish.py`, `self_repair_runner.py`, `autoresearch/runtime_cleanup.py`).
   - Closed CLI `cleanup_autoresearch_run` worktree leak for clean non-reused worktrees with external `output_dir` and wired private ref cleanup/pinning in `finalize_resident_worktree`.
3. **Phase 3 — Bounded RSI Slot Pool & Unified Safe GC CLI**:
   - Implemented bounded reusable detached slot pool (`max_slots=2` default, external `.leases/` + `.locks/` metadata, overflow-safe to ephemeral detached worktrees) in `src/zf/runtime/rsi_worktree_lifecycle.py`.
   - Implemented unified read-only scanner & fail-closed GC (`scan_rsi_workspaces` / `gc_rsi_workspaces` with strict orphan `.git` ownership verification, active tmux/PID protection, dry-run default, archive-before-prune) in `src/zf/runtime/rsi_worktree_gc.py`.
   - Wired into `zf self-repair gc`, `zf cleanup --rsi`, and `scripts/worktree-doctor.py`; regenerated CLI reference docs (`docs/manual/reference/cli-command-index*.md`).

## Verification Evidence (Host)

- `pytest tests/test_rsi_worktree_lifecycle.py`: **9 passed in 2.21s** (host guard, failed/no-commit archive+slot release, detached publish+private ref+cherry-pick apply+boot_verified reclaim, discarded patch archive+reclaim, slot pool reuse+burst overflow, autoresearch detached cleanup+committed retention, RSI GC classification/active protection/archive-before-prune, CLI `zf self-repair gc` + `zf cleanup --rsi`, and orphan `.git` ownership boundary).
- `pytest tests/test_run_manager.py tests/test_rsi_worktree_lifecycle.py tests/test_repair_disposition.py tests/e2e/test_refactor_pipeline_smoke.py`: **202 passed in 25.46s**.
- 70 affected RSI/repair/autoresearch/worktree/cleanup/structure test files: **716 passed, 1 skipped** (only pre-existing unrelated `test_cli_autoresearch.py::test_autoresearch_resident_sigterm_finishes_current_tick` from `39ac8a3a`, plus `test_refactor_pipeline_smoke.py` updated to new detached-slot contract and re-verified passing).
- `ruff check` on all 16 modified/added Python files: **All checks passed!**
- `bash scripts/dev-premerge-gate.sh`: **manual docs currentness: ok**, **ruff All checks passed!**, **55 passed, 1 skipped in 5.50s**.
- Structure caps verified: `src/zf/runtime/rsi_worktree_lifecycle.py` = 870 / 1000, `src/zf/runtime/rsi_worktree_gc.py` = 499 / 1000, `src/zf/runtime/self_repair_runner.py` = 883 / 1000.
