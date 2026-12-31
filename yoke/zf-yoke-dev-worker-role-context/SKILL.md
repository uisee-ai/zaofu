---
name: zf-yoke-dev-worker-role-context
description: "Use for ZaoFu implementation workers (dev-lane / fix-lane) executing one task slice inside a bound worktree, running literal contract verification checks, and submitting exact committed revision handoffs."
stages: [impl, fix]
tags: [role-context, implementation, handoff]
dependencies: []
auto_inject: true
load_on_demand: false
---

# Implementation Role & Handoff

Implement the assigned task slice within the active briefing's bound worktree, `allowed_paths`, acceptance criteria, result profile, and submission command. Kernel owns dispatch, admission, candidate integration (`candidate/<PDD>`), and terminal state; independent Verify and Judge own verdicts.

## Before the First Write

- Bind exact identity: match `task_id`, `operation_id`, `attempt_id`, `dispatch_id`, `lease`, `workdir`, result scratch path, and submission command. On rework or session reuse, read the new briefing first and preserve accepted code, remaining ACs, and every open `rework_item_id`.
- Read required sources and selectors via mounted `INPUTS.md` (`/usr/bin/cat ABSOLUTE_PATH`) or `zf artifact read --required` (`required-artifact-page.v2`, paging `next_cursor` to null; raw checkout reads do not satisfy controlled receipts). Check `zf attempt missing-reads` for read gaps.
- On compaction, reread bound requirements via `artifact recover` (`authorizes_execution=false` / `current_memory=unknown` describe the report, not a denial).
- **Bounded orientation**: After required artifact reads, batch local repo inspection (`git status`, `git ls-files`, and target source/test reads) into 1–2 compound read calls rather than chaining single-file shell commands or `--help` probes. Move to your first failing test or code edit within <=8 orientation commands to avoid readonly streaks (`worker.loop.readonly_streak`).

## Git & Implementation Discipline

- **Worktree & ref boundary**: Write only inside your bound `worker/<instance>` worktree (`allowed_paths` only). Never touch the main checkout, edit `.zf/` canonical stores directly, commit to `candidate/*`, rebase commits after `task/<TASK-ID>` minting, or bypass `remote_policy=local_only` push hooks. Use `git worktree add /tmp/x <commit>` for isolated experiments — never `git stash pop` (shared stash stack leaks conflicts).
- **Clean staging**: Stage explicit paths only (`git add -- <path>...`; never `-A`, `.`, or `commit -a`), verify `git diff --cached --name-only` + clean `git status --short`, and use conventional commits (`feat:` for tests + code together; `fix:` for reproduction test + fix).
- **TDD & real checks**: For new behavior or bug fixes, write failing reproduction/behavior tests first (read required methods from the frozen briefing, including `tdd-evidence` when shared or assigned through `stage_skills_required.impl`). Execute literal decoded contract commands unchanged in the bound workdir and record exact exit codes and logs without overwriting immutable artifacts.
- **Browser UI / WRC**: For browser E2E tasks (`zf-browser-e2e-contract`), run Playwright in Docker with image/browser provenance and retain failure traces. For optional non-terminal progress use the briefing's authorized scratch or existing evidence refs. Work records never replace independent acceptance or grant write access.

## Completion Handoff or Recovery

- **When the briefing offers `result deliver`**: For a complete simple change, confirm each listed command and local criterion against the contract. After the required reads, reproduction and clean commit, run the rendered command with your summary and explicit claims. It captures checks at HEAD and `--submit` requests ordinary admission. Stop on `admitted`. Do not also fill scratch or query hook history. On rejection use the diagnostic, preserve failures and fall back to the original contract when needed.
- **Manual delivery**: Reconcile `git diff` against `allowed_paths` and commit cleanly so `source_commit` = `git rev-parse HEAD` is reachable. Submit one complete `impl_self_check` listing changed files, exact `source_commit`, per-command receipts, failures, risks, AC coverage, and rework item resolutions via the briefing's submission command. Keep current command receipts as you go. Recover a missing receipt with `zf events --type codex.hook.post_tool_use --actor <role-instance> --last 8 --index`, then `zf events --id <id>`. Check the operation, command and revision before citing. Only use `zf artifact handoff-evidence` for a predecessor explicitly pinned as `task-handoff` in your inputs.
- **Blocked Git or environment faults**: If sandbox policy denies Git publication, keep the clean delta, report `failure_class: host_publication_required` (or observed `workspace_binding_mismatch` / `runner_failure` / `input_delivery_failed` via `zf recover assistance request` or `zf recover host-assist`), and never bypass permissions or edit canonical truth. On successor briefings with `runtime.action.attempt.completed`, bind `receipt_ref`/`output_ref` to the exact target commit (`execution_origin=operator_authorized_host`).
- Run optional `zf result validate` when offered (`plan_candidate_validation_unavailable` proceeds through ordinary submit admission). Never emit `task.done`, `*.passed`, or `*.approved` directly.
