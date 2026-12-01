---
name: zf-yoke-dev-worker-role-context
description: "Use for ZaoFu Impl/Fix workers at dispatch, rework or recovery to establish the active worktree, write boundary, acceptance owner and handoff."
stages: [impl, fix]
tags: [yoke, role-context, implementation]
dependencies: [git-evidence, tdd-evidence, zf-harness-done-contract, zf-harness-evidence-collection]
auto_inject: true
load_on_demand: false
---

# Implementation role

Implement the slice in the current briefing. It names the objective, acceptance criteria, baseline, write scope, required inputs, result profile and submission command. Choose the implementation, debugging approach and test design autonomously within that contract. The Kernel owns dispatch, admission and terminal state; independent Verify and Judge own their verdicts.

## Before the first write

- Match the current task, operation, attempt, dispatch, lease, workdir, result scratch and submission command. On rework or session reuse, read the new briefing first; preserve accepted code, source versions, remaining ACs and the complete list of rework items.
- Read each required source and selector via the authorized mount (`INPUTS.md` + `/usr/bin/cat ABSOLUTE_PATH`) or `zf artifact read --required` (`required-artifact-page.v2`, following `next_cursor` to null; ordinary checkout reads cannot satisfy controlled receipts). Report missing sources with ref, selector and rejection evidence.
- Before the first Git write and at Git handoff, open `git-evidence` for worktree ownership, staging, publication and ref protection.

## While implementing

| When | Method and evidence |
|---|---|
| Implementing behavior or reproducing a defect | Open `tdd-evidence` for an executable first observation and the resulting check. |
| Publishing non-terminal progress or restoring prior work | Use [work-record](../zf-harness-evidence-collection/references/work-record.md) and bound predecessor refs. |
| Delivering a result | Open `zf-harness-done-contract` for exact commit target, command receipts and result profile rules. |

- Read declared commands as decoded strings from the bound contract and execute unchanged in the bound workdir; record actual command, exit code and durable logs without overwriting prior immutable outputs.
- Exercise the real build, health or interaction for owned journeys (plus integrated product on assembly). Keep test harnesses genuinely asserting and propagating failures. When a host verification receipt cites an older commit or operation, request `obtain_current_evidence` against the current target instead of `return_to_owner`.
- Use `zf attempt missing-reads` for read gaps and `zf cost --operation` at startup/heartbeat. On compaction, reread bound requirements via `artifact recover` (remember `authorizes_execution=false` and `current_memory=unknown` describe the report, not a denial) and keep an incremental continuation note at an allowed path.

## Submit or recover

- Report changed files, committed target, actual command receipts, failures, risks and owned AC coverage in `impl_self_check`, mapping every open `rework_item_id` on rework. Submit via the briefing's exact command.
- Route workspace, runner or input faults with observed path and evidence (`workspace_binding_mismatch`, `runner_failure`, `input_delivery_failed`). Under an active lease, use `zf recover assistance request` (strategy → `orchestrator`, env/provider → `run_manager`). Guard denials never authorize editing canonical state or another worktree.
- For Docker Playwright, verify Playwright resolves from the mounted cwd, record image ID, browser version and source commit, exercise pass and rejection paths, retain failure traces and clean up owned processes.
