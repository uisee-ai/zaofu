---
name: zf-backlog-batch-closeout
description: "ZaoFu backlog/task batch closeout workflow for Codex or Claude. Use when the user asks to implement approved backlogs, finish a backlog batch, check whether a batch is done, commit completed backlog work, or archive completed tasks according to AGENTS.md/CLAUDE.md. Moves approved backlog candidates into tasks, verifies implementation, commits without pushing, records the implementation commit before archiving done tasks, and produces a clean worktree handoff for later merge."
---

# ZaoFu Backlog Batch Closeout

Turn an approved backlog batch into verified commits, archived `tasks/done/` records, and an auditable merge-ready worktree handoff without pushing or sweeping unrelated work. Default repository-facing summary is Chinese unless asked otherwise.

## Hard Rules

- Follow `AGENTS.md` / `.claude/rules/` (backlog, commit, verification, multi-driver `wip/<driver>-<utc>-<slug>`, and `bash scripts/dev-premerge-gate.sh` before any `dev` merge).
- Act **only** on explicitly approved backlog/task items (leave unapproved proposals in gitignored `backlogs/`; never stage unrelated dirty files, push, run `git add -A`/`--amend`/`--no-verify`, or delete/remove worktrees here).
- Do not archive or mark `done` without passing verification; reproduce stale backlog bugs against `HEAD` first (mark verified-resolved if gone) and verify runtime caller wiring for new orchestration modules.
- Sync published skills according to `skills/publication.json`.

## Workflow (`backlogs -> tasks/active -> impl commit -> tasks/done -> archive commit -> handoff`)

1. **Activate Scope**: List approved items and design docs. Move untracked `backlogs/<item>.md` to `tasks/active/YYYY-MM-DD-HHMM-approved-<slug>.md` via `mv` and `git add -- <exact-path>` (`git mv` only for tracked sources). Preserve UTC timestamp and content. Link the approved Spec and task in both directions.
2. **Implement & Update Docs**: Apply scoped edits (`runtime state` stays untracked); update affected `docs/design/` or `docs/impl/` and user manuals where applicable.
3. **Verify**: Set `BASE` to the frozen batch start SHA or the actual merge target. Use `HEAD` only for uncommitted changes. Report the reason, resolved merge base and scope. Run `python scripts/dev-verify.py plan --base "$BASE"` then matching `python scripts/dev-verify.py run --base "$BASE"` (pass exact `--tests <path>` for unmapped `src/` changes; run `read_skill_metadata` + `tests/test_skill_provenance.py` on skill changes).
4. **Implementation Commit**: Inspect `git status --short --branch` & `git diff --stat`, stage explicit owned paths + active tasks only, recheck `git log -1` and `git diff --cached --name-only`, stop on foreign paths, then use `git commit -m "<subject>" -- <owned-paths>` with one English conventional prefix (`feat:` for TDD test+code; do not push).
5. **Completeness Audit & Archive**: Verify `git status --short --untracked-files=all` has zero remaining approved work. Capture `git log -1 --oneline`, update each completed task's `> 状态: done` with verification notes and a separate `> 实现 commit: <short-sha> <subject>` line, `git mv` to `tasks/done/`, update Spec status and links, and make a separate archive commit (combine only for docs/task-only batches).
6. **Merge Handoff**: Re-verify clean `git status --short --untracked-files=all`, record `worktree`, `branch`, `source_head`, `merge_ready=true|false|not_applicable`, and archiveable evidence paths (`reports/worktree-archives/`). If the user already authorized merging, pass `(worktree, branch, source_head)` to `zf-harness-commit-push`; otherwise hold worktree intact cleanly.

## Stop Conditions & Output

Stop if approved scope is ambiguous, unrelated dirty edits collide with owned paths, verification requires unapproved secrets/real-provider runs, or acceptance is contradictory. Report in Chinese: impl commit, archive commit, archived `tasks/done/` paths, verification results, `worktree`/`branch`/`source_head`, `merge_ready`, residual paths, and `未 push`.

How to test: ask "使用 zf-backlog-batch-closeout 关闭这批已批准 backlog，完成后只 commit 不 push。"
