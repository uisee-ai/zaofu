# Closeout & Diff-Risk Policy Details

## Landed Worktree Closeout Checklist (Step 8)

Run only from the designated `dev` merge-owner checkout after verified merge and green `bash scripts/dev-premerge-gate.sh` + post-merge checks:
1. Reconfirm `source_worktree`, `source_branch`, and `source_head`. Verify reachability (`git merge-base --is-ancestor <source_head> dev`), empty `git log dev..<source_branch>`, and clean status (`git -C <source_worktree> status --short --untracked-files=all` + `ls-files --others --ignored --exclude-standard`). Never treat unarchived backlogs or candidate code as disposable cache.
2. Archive reports/screenshots/traces/replays to `<dev_checkout>/reports/worktree-archives/<UTC>-<branch-tag>/` preserving relative paths, checksum manifests, `source_worktree`, `branch`, `source_head`, `merge_sha`, and path maps (do not follow symlinks into external data). Update report links to the archive path.
3. Confirm no tmux pane or active process uses `<source_worktree>`. If any residual edit/blocker remains, leave the worktree/branch intact and report `closeout=merged_not_closed`.
4. Otherwise execute `git worktree remove <source_worktree>`, `git branch -d <source_branch>`, and `git worktree prune`; verify via `git worktree list --porcelain`, missing dir, `git show-ref`, and `python scripts/worktree-doctor.py --base-branch dev`.

## Diff Risk Policy (Skill-Owned Advisory Thresholds)

No kernel validator exists for this convention (`normal` | `warn` | `high` | `operator_confirm`):
- Warning thresholds: `> 12` changed files or `> 600` lines; High: `> 25` files or `> 1500` lines; Sensitive paths (`src/zf/core/**`, `src/zf/runtime/orchestrator*.py`, `zf.yaml`, `examples/*.yaml`, `pyproject.toml`, `web/package-lock.json`).
- Separate `runtime_state`, `reports`, `screenshots`, `generated_fixtures`, and `vendored_assets` from code changes.
- Trigger `operator_confirm` for secret-like paths, runtime truth, unreviewable diffs, or conflicting staged changes across parallel drivers (`wip/<driver>-<utc>-<slug>`).
- Keep commits granular (`split_commit`) so `git rev-list --cherry-pick` candidate integration remains idempotent; never merge to `dev` if `bash scripts/dev-premerge-gate.sh` is red.
