---
name: zf-harness-done-contract
description: "Use at Impl/Fix completion or recovery to hand the exact committed revision, attributable command receipts, acceptance coverage and unresolved items to independent Verify."
stages: [impl, fix]
tags: [contract, evidence, completion]
dependencies: [zf-harness-evidence-collection]
auto_inject: false
load_on_demand: true
---

# Implementation handoff

Open this method when preparing a completion claim. Read the active briefing, contract snapshot, evidence contract and output profile. Use the submission command and identity issued for this attempt. Kernel binds the run, task, dispatch, operation, attempt, lease, contract digest and expected target. It admits results and owns terminal state.

## Deliver the exact Git target

1. Compare the actual diff from the assigned baseline with the write scope and every declared output. Identify changed files and acceptance owners. Rework retains previously authorized evidence obligations. Report contradictory feedback with the specific output and path.
2. For a lane/worktree writer, inspect `git status --short`, the committed diff and `git rev-parse HEAD` in the bound worktree. Hand off the clean reachable commit as `source_commit`. The harness mints `task_ref` from the working branch. Preserve that ref for Verify's pinned checkout. Candidate integration, final verification and release have separate owners. A shared checkout follows its explicit commit policy.
3. List every mandatory acceptance ID, its owning stage, commands and durable evidence refs. Run current-stage checks exactly as decoded from the contract. Record a separate observed exit and output per command. Correlate the recorded source with the delivered commit. A receipt from a different commit, operation or unproven execution cannot establish a pass. Keep later-stage and human checks pending or blocked as the profile specifies.
4. Submit the required `impl_self_check` for this revision with the actual outcomes, skips, risks and next owner. An Impl self-check is author evidence. Verify reads the handoff, compares the expected and observed targets, and decides the applicable ACs independently. Judge decides final closure.
5. For each rejected item identify the previous target and concrete correction, including evidence-only corrections. Submit once through the current entrypoint. After interruption check the original result before retrying. For an already admitted result, copy its exact event ID or durable ref into the evidence field. Describe what it proves in the summary. If the ID is unavailable, report that gap. Use controlled rework to publish any later change.

## When publication or execution is blocked

If sandbox policy denies Git publication, preserve the delta in place. Report `failure_class: host_publication_required` where supported, observed pre-publication `target_commit`, exact owned `changed_files`, and the failed command/output. A dirty delta is separate from its baseline commit. Remove example rows or mark unexecuted checks honestly. Retain any unrelated changes. Only the configured host publication policy can authorize the effect.

On a successor briefing that binds a host receipt, read the corresponding `runtime.action.attempt.completed` event, `receipt_ref` and `output_ref`. Match digest, run, task, contract, command and exact target, check `source_stable` and inspect the actual output and exit. Cite `execution_origin=operator_authorized_host` where applicable. Keep the predecessor's execution identity on its evidence and the successor identity on the result. A missing receipt, mismatched target or unstable source warrants bounded recovery or a reported evidence gap. An observed product failure on the correct target warrants a finding attributable to the acceptance owner. A host commit or zero exit alone supplies no independent semantic verdict.

A blocked host operation can be submitted through the briefing's blocked channel for operator review via `zf recover host-assist`. Only an authorized operator can apply its exact signed manifest. Preserve current credentials, permissions and attempt ownership.

## Recover command evidence

- Start with `artifact handoff-evidence --operation <current-id>`. `command_preview` is limited to 160 characters. For selected events retrieve the complete command and output with `--event <id>`. Use `previous_operation` and `--source-operation` only for bound predecessors. Preserve pagination digest and the returned durable ref.
- During the current attempt use `zf events --type codex.hook.post_tool_use --actor <role_instance> --last 10 --index --json --state-dir <state_dir>` and read selected event IDs. Claude uses `claude.hook.post_tool_use`. Verify run, dispatch causation, cwd, command and result. A hook may have an empty top-level task ID. Short outputs can reside in the event. Follow `refs.raw_output` and verify its digest when provided. For compound commands preserve evidence for each required exit.
- After compaction or session change, use the bound `artifact recover --attempt`, source index and authorized reads to restore forgotten terms. Preserve the contract revision and accepted identity. For published progress or a predecessor's recorded decisions consult the [work-record method](../zf-harness-evidence-collection/references/work-record.md). Use current credentials for `zf artifact work-record show --operation <id> --predecessor` and follow its numbered evidence refs. Record verified actions, unresolved conditions and the next step.

## Submit the result

If the scratch is outside the workdir, use the authorized edit/write tool on the exact path. Where supported, a standalone literal `apply_patch <<'PATCH'` update of that scratch is also accepted. Keep unrelated shell commands and file operations separate. Use optional `zf result validate` when offered. If it returns `plan_candidate_validation_unavailable`, proceed through ordinary submit admission and record the unavailable precheck. Correct actual validation errors.

Include reproducible checks, declared artifacts and the source ref. For runnable products include contract-required setup, startup, readiness, test identity, acceptance journey and cleanup instructions. If another task owns an artifact or runs the integrated check later, identify the owner and prerequisites. If this task produces the test program, deliver runnable assertions and failure propagation. Report the actual failure, missing capability, unavailable evidence or contradictory ownership through the bound failure route. Keep independent Verify and the final Judge responsible for their verdicts.
