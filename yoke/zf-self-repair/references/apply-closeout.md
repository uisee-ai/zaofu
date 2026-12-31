# Self-Repair Apply Closeout (Operator Gate)

Operator-side apply/cleanup gate after `zf-self-repair` produces a verified
`self-repair/...` branch and `autoresearch.repair.closeout.required`.

## Preconditions

- Explicit operator approval for apply/merge/cherry-pick.
- Clean repair worktree on `self-repair/...` matching `source_commit`, with green verification evidence.
- No unrelated staged work in the target checkout.

## Steps

1. Inspect `autoresearch.repair.closeout.required` (`risk_classification`, `verification_plan`, `restart_strategy`, `safe_boundary`, `continuation`).
2. Verify git state (`git status`, `git diff --stat <target>..<source_commit>`, `git rev-list --cherry-pick --right-only --count`).
3. Merge (`git merge --no-ff <branch>`) or cherry-pick when requested; abort on conflict.
4. Re-run required `verification_plan` steps (or consume green Run Manager pre-validation) + `uv run zf validate --cold-start`.
5. After green verification: `git worktree remove <worktree>`, `git branch -d <branch>`, `git worktree prune`.
6. Record the restart/apply decision via `zf emit` so `blocked_until` clears; never push unless explicitly requested.
