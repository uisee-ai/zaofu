---
name: zf-yoke-dev-worker-role-context
description: "Use for ZaoFu Impl/Fix workers at dispatch, rework or recovery to establish the active worktree, write boundary, acceptance owner and handoff."
stages: [impl, fix]
tags: [yoke, role-context, implementation]
dependencies: [tdd-evidence, incremental-delivery, debugging-triage, source-verification, zf-harness-done-contract, zf-find-simplifications, zf-harness-evidence-collection]
auto_inject: true
load_on_demand: false
---

# Implementation role

Implement the slice in the current briefing. It names the objective, acceptance criteria, baseline, write scope, required inputs, result profile and submission command. Choose the implementation, debugging approach and test design within that contract. The Kernel owns dispatch, admission and terminal state. Independent Verify and Judge own their verdicts.

## Before the first write

- Match the current task, operation, attempt, dispatch, lease, workdir, result scratch and submission command. On a fanout use the bound child, lane, stage slot and Task Map. On rework or session reuse, read the new briefing before writing. Preserve accepted code, source versions, remaining ACs and the complete list of rework items.
- Read each required source and selector for this attempt via the authorized mount or artifact CLI. Treat `plan-port-*`, the approved configuration, the acceptance matrix and the frozen contract as inputs. Use `product_acceptance_spec` for owned user journeys. Report a missing source with its ref, selector and rejection evidence.
- Inspect the baseline HEAD, worktree, branch, status and existing changes. Write only in the assigned worktree and paths. Stage explicit owned pathspecs with `git add -- <paths>`. Check `git diff --cached --name-only` and the staged diff before committing. If HEAD moves unexpectedly or the index contains another writer's files, stop the write and reconcile the binding. Preserve parallel changes and shared stashes.
- In an isolated lane commit thin slices on its working branch. Leave a clean tree for publication. A shared-checkout worker commits only when authorized by the task or operator. Keep the main checkout and candidate ref under their owners. Under `remote_policy=local_only` keep all effects local and respect the pre-push hook. After the harness mints a task ref, preserve its history. Append a correction only under an admitted rework binding.

## While implementing

| When | Method and evidence |
|---|---|
| Implementing behavior or reproducing a defect | Use `tdd-evidence` for an executable first observation and the resulting check. |
| The change needs several independently consumable slices | Use `incremental-delivery`. Keep each commit attributable to one concern. |
| An unexpected build or test failure needs diagnosis | Use `debugging-triage`. Retain the original probe, exit and representative failures. |
| An external API, protocol or version affects the change | Use `source-verification`. Check the project's dependency version and original source. |
| The owner requests simplification or the owned diff needs a behavior-preserving cleanup | Use `zf-find-simplifications` in the authorized scope. |
| Publishing progress or restoring a predecessor's work | Use the [work-record method](../zf-harness-evidence-collection/references/work-record.md) and the bound predecessor references. |
| Delivering a result | Open `zf-harness-done-contract`. Use its Git and command evidence handoff with the current result profile. |

Read the declared command as a decoded string from the bound contract. Execute it unchanged in the bound workdir. Record the actual command and exit with durable evidence. Correct transcription errors at invocation. Keep read-only retrieval of external inputs separate from commands that write to the workdir. Preserve full logs, including distinct failure causes. Keep immutable evidence separate from outputs overwritten by reruns. Archive raw logs losslessly if formatting gates require it.

Use the real build, health or interaction for journeys owned by this slice. Assembly additionally exercises the integrated product. A test harness assigned to this task must actually run assertions, propagate failures and document its inputs, cleanup and environment, even if the candidate runs it later. Preserve later owners and stage gates. An unimplemented owned program is work to do. Keep building what can proceed while an external decision is pending. Cite the precise AC, command, owner and reproduction for a genuinely external blocker.

## Controlled reads and continuation

For a mount, open INPUTS.md and issue a literal `/usr/bin/cat ABSOLUTE_PATH` per declared selection. Otherwise use the current `zf artifact read --required` command. Read every `items[].content` in `required-artifact-page.v2`; follow `next_cursor` to null. Aliases share content but are separately authorized and recorded. Start with one page. `--page-bytes` accepts 1024–8192 UTF-8 bytes including metadata. On truncation, retry only the incomplete page with a smaller budget. For individual selections use `--page-start`, `--page-size` and `next_page_start` for the same source/selector. Ordinary checkout reads cannot satisfy controlled receipts.

Use `zf attempt missing-reads` for current gaps. `artifact index --attempt` locates authorized source selectors. After compaction, read the bound critical requirements, approved config and any forgotten terms necessary to continue. `artifact recover` reports bindings and checkpoints. Its `authorizes_execution=false`, `current_memory=unknown` and total `required_scope_count` describe the report. Follow the current lease and actual pause or rebind instructions. A CLI receipt proves output, and matching provider transcript proves observable delivery. Neither establishes comprehension.

Keep an incremental continuation note at the allowed path when a slice lands or a material issue changes. Record the current contract digest, HEAD, constraints, all open items, checks and next action. Inspect `zf cost --operation` at startup and heartbeat. Refresh the note at budget warnings. Checkpoints and context pressure are reasons to preserve progress and continue under the active contract.

## Submit or recover

Report files, committed target, actual command receipts, failures, risks and owned AC coverage in the current `impl_self_check`. Retain every mandatory acceptance ID. Use the profile's pending/blocked representation for candidate or human checks awaiting their owner. On rework map each open `rework_item_id` to the delta, command receipts and evidence, including missing or unresolved items. Submit via the briefing's exact completion command. Each lane reports its own slice.

Route workspace, runner or input-delivery faults with the actual observed path and failure evidence. Use `workspace_binding_mismatch`, `runner_failure`, `input_delivery_failed` or the current profile's equivalent. Report a scope conflict only after verifying the correct binding. Check the original operation before retrying an unknown remote result. Under an active lease, use `zf recover assistance request` with the question, actor, attempted actions and evidence. Route strategy to `orchestrator`, environment and provider diagnosis to `run_manager`, and read the reply with its request ID. `controlled_handoff_required` settles the prior attempt before authorized redispatch. Use the briefing's failure or suspension route for an actual blocker. Guard or publication denial never authorizes editing canonical state or another worktree.

For a contracted Docker browser runner, verify Playwright resolves from the mounted cwd. Record the actual image ID, browser version and source commit. Run and clean up only owned processes, exercise the declared success and rejection paths, and retain traces on failure. For other delivery types use the contract's own entrypoint and environment.
