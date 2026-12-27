# Approved Task: RSI Worktree & Branch Lifecycle Optimization (Phase 1–3)

> 状态: active

- **Branch**: `wip/agy-20261227-rsi-worktree-lifecycle`
- **Base Commit**: `4dc32361` (`dev_nightly_1225`)
- **Worktree**: `/home/min/workspace/public/zaofu-worktrees/rsi-worktree-lifecycle-20261227`
- **Authorization**: User explicitly approved executing Phases 1–3 (`好，执行phase1 -phase3吧`) to eliminate RSI (`self-repair` and `autoresearch`) worktree/branch proliferation.

## Acceptance Plan (`step -> verify: check`)

1. **Phase 1 — Stop Host Pollution & Close Terminal Self-Repair Leaks**:
   - Add host-repo mutation guard (`assert_safe_harness_target`) in `src/zf/runtime/rsi_worktree_lifecycle.py` wired into `dispatch_pending_self_repairs` so pytest cannot accidentally create real worktrees/branches in the live ZaoFu checkout.
   - Fix `tests/test_repair_disposition.py` to isolate `harness_root` / `tmp_root` during `run_manager_tick` calls.
   - Wire safe terminal reclamation (`reclaim_self_repair_workspace`) into:
     - `self_repair_runner.py` (`failed` / `no_commit` / `blocked` terminal paths),
     - `source_repair_recovery.py` (`boot_verified` after cherry-pick apply using `worktree_cleanup.prove_branch_merged`),
     - `repair_disposition.py` (`discarded` after archive proof).
   - Verify: pytest no longer creates any worktree or branch in host ZaoFu; failed/no-commit/applied/discarded self-repairs cleanly release/remove worktrees and preserve evidence sidecars.
2. **Phase 2 — Detached Worktrees, Lazy Private Refs (`refs/zaofu/...`), & Autoresearch Closeout**:
   - Switch `self-repair` and default `autoresearch` worktree creation to detached HEAD (`--detach`) without creating `refs/heads/self-repair/*` or `refs/heads/experiment/autoresearch-*` branches up front (retaining opt-in legacy branch mode and explicit `cfg.branch` compatibility).
   - Materialize private refs (`refs/zaofu/repairs/<slug>`, `refs/zaofu/autoresearch/<run_id>`) only when commits ahead of baseline are produced (`repair_candidate_publish.py`, `self_repair_runner.py`, `autoresearch/orchestrator.py`).
   - Close CLI `run_autoresearch` worktree leak (auto-cleanup clean non-reused detached worktrees & private refs unless retained/kept) and update `finalize_resident_worktree` to delete associated private refs cleanly.
   - Ensure read-only L0 fast triage never creates a git worktree or branch.
   - Verify: `git branch` stays zero-polluted across full self-repair & autoresearch cycles while commit objects remain reachable via `refs/zaofu/...` until reclaimed.
3. **Phase 3 — Bounded RSI Slot Pool & Unified Safe GC CLI**:
   - Implement `RsiWorktreeSlotPool` (bounded reusable detached worktrees, default `max_slots=2`, cross-process `FileLock` + external lease metadata under `.leases/`, overflow-safe to detached ephemeral worktrees if > `max_slots` concurrent undisposed repairs).
   - Implement unified safe audit & GC (`scan_rsi_workspaces` / `gc_rsi_workspaces`, default `--dry-run`, never blind `--force`, archive-before-prune for unmerged work).
   - Wire into `zf self-repair gc`, `zf cleanup --rsi`, and `scripts/worktree-doctor.py`.
   - Verify: sequential self-repair cycles reuse `slot-0` (constant worktree count & disk usage), concurrent undisposed repairs get distinct slots without collision, `zf self-repair gc --dry-run` / `--apply` safely classifies and cleans zombie host worktrees (~2.2 GB in `/tmp/zf-self-repair`).
4. **Verification, Host Cleanup & Closeout**:
   - Run new comprehensive tests (`tests/test_rsi_worktree_lifecycle.py`), all existing self-repair / autoresearch / worktree / structure-discipline test suites, and `bash scripts/dev-premerge-gate.sh`.
   - Commit implementation, archive task record, merge cleanly into `dev_nightly_1225`, run post-merge checks in a temp detached worktree, close out our worktree, and run `zf self-repair gc --apply` on host `/home/min/workspace/public/zaofu` to reclaim the 2.2 GB zombie test worktrees cleanly.
