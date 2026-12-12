---
name: zf-harness-commit-push
description: "Safe ZaoFu commit, push, merge, and landed-worktree closeout workflow for Claude or Codex. Use for local commits required by an approved batch, or when explicitly asked to commit, push, merge to dev or clean up an already-landed worktree. Inspects git state, separates unrelated dirty files, checks for secrets and risky staging, uses explicit pathspecs, runs the dev pre-merge sentinel gate, and after a verified merge removes only clean inactive worktrees and fully merged local branches. Never force-pushes or force-removes dirty worktrees."
---

# ZaoFu Harness Commit Push

> Absorbs `zf-diff-size-review-fallback`. Worker-side Git ref discipline lives in `zf-yoke-dev-worker-role-context`; this skill owns operator-approved landing, merging, and worktree cleanup.

Default repository-facing reports are Chinese unless asked otherwise; commit subjects and bodies are English (`feat:`, `fix:`, `docs:`, `style:`, `refactor:`, `test:`, `chore:`). Never use `Merge branch ...` or cite source worktree/branch names in merge commits. See [Closeout & Diff-Risk Details](references/closeout-and-risk.md) for archival steps and risk thresholds.

## Hard Preconditions

- An approved implementation batch includes its required local commits. Otherwise require an explicit request for the operation. Never auto-commit unapproved `backlogs/`, unrelated dirty files, or generated runtime state.
- Follow `AGENTS.md` Multi-Driver Git Discipline: if `git log -1 HEAD` moved while solo on `dev`, assume a parallel driver and switch to `wip/<driver>-<utc-date>-<slug>`.
- Forbidden: `git add -A`, `git add .`, `git commit -a`, `--amend`, `--no-verify`, `git push --force`, `+refs`, `git worktree remove --force`, `git branch -D`.

## Landing Procedure

1. **Inspect & Classify**: Check `git status --short --branch`, `git diff --stat`, `git log -1 HEAD`, and `git log --oneline @{u}..HEAD` (if upstream exists). Separate owned paths from unrelated dirty files (leave unrelated files unstaged). If the diff is too broad or hits conflicting staged changes (`operator_confirm`), summarize risks and pause for confirmation.
2. **Secret Scan**: Inspect changed filenames (`.env`, keys, credentials, runtime state) and added lines for API keys, JWTs, PATs, or tokens; defang docs/test examples cleanly.
3. **Verify**: Set `BASE` to the frozen batch start SHA or the actual merge target. Use `HEAD` only for uncommitted changes. Report the reason, resolved merge base and scope. Run `python scripts/dev-verify.py plan --base "$BASE"` and execute the matching `python scripts/dev-verify.py run --base "$BASE"` (supply explicit `--tests <path>` for unmapped `src/` edits). For skill changes, validate `read_skill_metadata(path, expected_name=<dir>)`, sync only mirrors listed in `skills/publication.json` from `skills/`, and run `tests/test_skill_provenance.py`. Record exact reasons if any check cannot run.
4. **Commit**: Stage explicit pathspecs only (`git add -- <path>...`), inspect `git diff --cached --name-only` to confirm no foreign edits, recheck `git log -1` and `git diff --cached --name-only`, stop on foreign paths, then use `git commit -m "<subject>" -- <owned-paths>` with one conventional prefix (`feat:` for TDD test+code). Stop here for `commit_only` requests.
5. **Merge / Push (`merge_to_dev` / `push_only` / `direct_dev`)**:
   - Never infer push or merge from a commit-only request. Push only when explicitly asked (`git push -u origin HEAD` if untracked; never force).
   - Only the designated `dev` merge owner merges from a clean, current `dev` checkout after running `bash scripts/dev-premerge-gate.sh` (red = abort). Merge via `git merge --no-ff -m "<type>: <English summary>" <source_branch>`, rerun post-merge verification + `dev-premerge-gate.sh`, then automatically proceed to worktree closeout unless the user asked to retain the worktree (does not depend on push).
6. **Close Out Landed Worktree**: Archive evidence under `<dev>/reports/worktree-archives/<UTC>-<branch>/`, verify zero dirty/untracked/active users, then remove clean worktree (`git worktree remove`) and merged branch (`git branch -d`). On any blocker, retain both and report `closeout=merged_not_closed`.

## Report Fields

State: commit SHA/message, landing mode & merge/push result (or premerge blocker), staged paths summary, verification results, excluded dirty files, archived evidence location, `worktree_removed` / `branch_deleted`, and `closeout=complete|merged_not_closed|not_applicable`.

How to test: ask "使用 zf-harness-commit-push 提交并 push 当前已批准的 skill 改动。"
