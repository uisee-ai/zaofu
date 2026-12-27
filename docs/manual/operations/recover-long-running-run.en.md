# Recover A Long-Running Run

[中文](recover-long-running-run.md) · [Operations index](README.en.md)

> Recovery does not guarantee every Run succeeds. It makes the Run produce
> material progress again or converge within bounded attempts to completed,
> blocked, failed, or cancelled with evidence.

## Four Responsibilities

| Component | Responsibility | It must not... |
|---|---|---|
| Supervisor | Observe and correlate failures/stalls, then raise attention | Kill, retry, or mutate state directly |
| Run Manager | Select at most one bounded recovery action from current facts | Execute conflicting actions from an old snapshot |
| ControlledActionService | Validate and apply an authorized deterministic action | Accept requests without currentness or authority |
| Autoresearch | Reproduce repeated fingerprints and produce diagnosis or an isolated repair proposal | Apply mainline changes directly or claim false success |

Agents may report findings and recommend replan. They cannot write the
continuation projection or Run terminal directly.

## Candidate registration after a gap amendment

For a frozen Candidate cancelled before the first Reader dispatch, use
`zf recover candidate-registration --failure EVENT_ID` to preview the original
roster. A direct one-to-one replacement of a cancelled Task can raise dependency
waves. The kernel replays the amendment against both pinned packages and checks
the dependency adoption before the affected Task's Verify.

If the replacement also changed retained inputs, registration requires a
verified, scope-bound patch with the same tree as its integrated commit. Inspect
`child_authorities[].retained_task_evidence.candidate_reverification` in the
Reader contract for the successor receipt and the frozen target. The original
Task result remains historical. Mandatory commands run against the frozen
Candidate. Unexplained changes, missing receipts and other Plan edits still
require refresh. Never edit the freeze or TaskStore to force a retry.

### Partial replan based on a frozen Candidate

When a Task reopens under the same ID, the Modules view follows the
current TaskStore record. The archived completion remains available for
audit. If the revised Task returns to `done`, its own admission and
completion receipts must match. A receipt from the old generation cannot
clear `Evidence Missing`. For a Task rebound to another Run, inspect
explicitly bound events in the original Run.

For a failed-child retry that repeats the same map reference, digest
and generation, check the Kernel's `prd.plan.failed` event. If it rejects
that exact retry at admission, the graph retains the admitted execution
and lists the rejected draft in version history. Inspect the failure
event identified in the graph diagnostics before attempting a new plan.

When a Candidate repair reaches its two-repair limit, trace each
`task_map.ready.rework_of` to the original failure. A retry that points
to a rejected map needs the same Run, requirement, planning stage,
resume scope and admission incident. The Kernel checks the preceding
failure's cause, trigger and map reference. Unknown sources still count.
Use `zf recover candidate-repair --decision EVENT_ID` with the original
submitted decision to preview the frozen commit, Tasks and attempt.
Check these values before applying with an operator approval reference.
If the original row uses both `task_id` and a matching `id` alias,
the replacement must update both to the same successor ID. Keep all
approved scope and verification declarations intact.

When the correction keeps the same Task IDs, check that the successor Plan
names the same Task IDs, including previously superseded Tasks in the frozen
roster. Only the selected writers may revise their rows. The run contract,
requirements, retained acceptance criteria and commands must still match.
The execution brief can change to describe the correction.

For successive corrections with distinct writers, follow each retained
Task's `candidate_reverification` through its `prior_reverification` entries.
Each step records its prior freeze, the new target and the verified writer
patches in integration order. The kernel checks the original dependency
adoption against its own freeze and compares each integrated change to the
patch verified from that baseline. If a writer was revised again, its
current proof cannot certify its earlier patch. The kernel requires fresh
Candidate probes for the final target. Investigate
any unexplained change, missing receipt, or changed retained obligation
before retrying registration.

If a later correction replaces a completed Task, inspect the new freeze's
`completed_task_replacements` entry. A direct replacement can preserve
earlier corrections when its single new Task copies the original contract
and starts at the preceding frozen commit. Check that the predecessor is
still in the historical roster and that only its successor is in the
completed roster. The admission must match the supersession ledger and the
new writer's Verify must match the integration proof. Only the corresponding
dependency and matrix owner IDs may move. Changed checks, missing evidence,
and ambiguous edges require a new review.

## Direct Plan output on a retry

When a single admitted planner returns an inline Task Map after rework, check
that the new `task_map.ready` points into that fanout's artifact directory.
The prior package and its map are inputs to the revision. The new map, inline
source index and Plan text get their own locations. Explicitly pinned output
references still undergo content checks. If an earlier attempt reused its
input references, preserve both results and examine the admitted child before
retrying. A rejected package does not start implementation.

## Resident planner waiting for its own checkout

A resident planner may keep a shared environment lock after its call settles.
For automatic read-only planning, a repeat dispatch can use its managed worktree
under a shared lock when the last admitted call belongs to the same Run, stage,
child, role and target. The live process must be idle in that worktree. The
detached HEAD, resolved target and recorded commit must agree. A dirty tree,
active call, conflicting lock, untrusted input or declared environment setup
keeps the normal wait in place.

After a pre-delivery timeout, inspect the current failure and its original
wait before requesting a controlled child rebuild. The Web `child-rebuild`
action requires an explicit operator token, an idempotency key, a reason,
`workflow_run_id`, `fanout_id`, `fanout_child_id`, `active_attempt_id` and
`source_event_id` from the current failure. Specify exactly one additional ID.
Use `target_operation_id` for a prepared call. Use `first_wait_event_id` only
when the Reader exhausted its environment wait before any call was prepared.
The kernel checks the original wait on admission and again before execution.
Check for a new dispatch bound to the failed attempt. Leave provider processes
and lock files intact.

## Diagnose Before Retrying

```bash
zf status --workers
zf task trace TASK-ID
zf events --last 120
zf recover workflow --dry-run --json
zf projection doctor --projection all --json
```

Dry-run appends no recovery event and changes no canonical Task or Run state.
It still writes a rebuildable workflow-resume projection for Web readback and a
later apply.

Determine:

- provider/transport failure versus semantic verification failure;
- whether Task, Run, generation, attempt, and dispatch identities are current;
- whether a pending handoff is truly missing rather than settled or replayed;
- whether the blocker is setup, artifact, gate, lane, dependency, budget, or product semantics;
- whether a higher-priority replan, repair, or terminal decision already exists;
- whether stale projection state affects presentation only.

## Continuation Model

Each active Run's `run-continuation.v1` selects zero or one `next_operation`:

```text
events + stores + artifacts
  -> deterministic continuation reducer
  -> zero or one current next_operation
  -> ControlledAction
  -> outcome/progress evidence
  -> replay
```

Operation identity binds run, generation, scope, checkpoint, and failure
fingerprint. Replay reuses that identity; material progress or a new generation
creates a new operation.

The `playgroud` animation follows one Run from blocker, recovery planned, and
action applied to a passed post-verification check. Delivery then continues into
Verify; recovery success is not presented as completion of the whole Goal.

![Controlled recovery and post-recovery verification for a long-running playgroud Run](../assets/recover-long-running-run.webp)

## Recover A Pending Handoff Manually

After the canonical-read-only preview, an operator may idempotently recover an exact checkpoint:

```bash
zf recover workflow \
  --resume-pending \
  --checkpoint-id CHECKPOINT-ID \
  --json
```

Provide `--task-map-ref` only for an operator-reviewed replacement Task Map.
`--force-gate-dispatch` is an explicit override of the normal gate dispatcher;
it requires separate rationale and audit and is not a normal retry button.

## When To Replan

If a discovery amendment fails writer admission, check the original run and
the recovery trace separately. A task-scoped retry retains the source
operation, the admitted plan and the candidate head. The rejected task IDs
do not authorize access to additional plan inputs.

Writer admission checks the complete task map. A rejection can park only
tasks in the dispatch selection. A later task that depends on a replacement
stays in the backlog until its dependencies pass. For older runs, check the
original selection and the admitted replacement before clearing a stale
`fanout_affinity_cancelled:task_map_policy_failed` block through `update-task`.
Preserve the adopted dependencies and verification contract.

For a current `needs_stage_replan` checkpoint, an authenticated operator
using the Web `workflow-batch-resume` action can include `operator_feedback`
as a list of nonempty strings alongside `checkpoint_id` and
`safe_resume_action`. The retry records the request ID and appends the
feedback to the original findings. Feedback cannot change the checkpoint,
task scope, acceptance gates or retry budget.

If the reader reached its retry limit and the task has no owner decision,
look for `handoff_exhausted_task_replan`. Check its Run, task and failure
event against the rejected writer admission. Apply that checkpoint through
`workflow-batch-resume` to restore the missing operator decision. The
kernel checks the original task operation again and leaves the candidate
and retry count unchanged. Starting a new generation requires a separate
`stage-replan-new-generation` approval tied to the resulting escalation.

Do not blindly retry the old action when:

- file, API, dependency, or environment assumptions are false;
- acceptance or its evidence producer is unsatisfiable;
- repeated identical fingerprints indicate a planning defect;
- scope, Tasks, ACs, dependencies, or topology must change;
- a stale-generation result or handoff cannot become current.

An Agent or Planner produces a semantic replan artifact/proposal. The Kernel
then validates identity, currentness, authority, and admission before
materialization. Completed Tasks are not silently rewritten; replacement or
correction Tasks preserve lineage.

## No Progress And Terminal State

Repeated resume is not progress. When the same scope/action reaches the
no-progress cap without a positive Task, fanout, verify, judge, or delivery
milestone, the system should:

1. record one no-progress break;
2. stop consuming the old recovery action;
3. record one `run.goal.blocked` with fingerprint and evidence ids;
4. stop selecting operations for the terminal Run.

This is more correct than indefinite active state and continued spend. A valid
new generation or human approval may begin another controlled continuation but
does not erase the old terminal evidence.

## Common Failure Classes

| Class | Direction |
|---|---|
| queued lane wait | Diagnose scheduler/lane state; do not consume a provider semantic attempt |
| transport/start failure | Repair provider/session/transport and redeliver idempotently |
| implementation failure | Return to the current implementation owner with the original finding |
| verification failure | Negative handoff or semantic replan, not a transport retry |
| candidate setup/gate | Repair setup or contract in the correct candidate worktree |
| artifact/currentness | Repair ref/digest/generation/read; never adopt a stale result |
| repeated harness fingerprint | Diagnose with Autoresearch instead of patching the same Run forever |

## Definition Of Done

Recovery is complete through one of these outcomes:

- the Run produces a new material progress milestone;
- a replan/replacement owns the issue and the old attempt is explicitly superseded;
- the Run converges to terminal with blocker, evidence, owner, and next action;
- a recurring harness problem becomes an isolated, verifiable Autoresearch result.

“The worker is alive” and “the command ran again” are not recovery completion.

## Related

- [Observe a delivery](observe-delivery.en.md)
- [Troubleshooting](../07-troubleshooting.en.md)
- [Autoresearch](../10-autoresearch-usage.en.md)

## Review a blocked Light candidate

Use `zf recover goal-evidence --blocked-event EVENT_ID` to preview new evidence for the same candidate. Check the commit and admitted verification results before adding `--apply`. The action requests a fresh judgment. A changed candidate, a missing result, or a requirement for an external decision still needs its own resolution. A Judge rejection requesting a gap plan can instead reopen the single Light task under the existing retry budget when the project has no admission replanner.

If a Channel reply has unknown delivery, check for a provider abort receipt before retrying the original request. Restarting the discussion starts a new headless session. The original request retains its status. Cancellation without a provider thread is available only for a queued or pending request that has never started.

## Recover chat text after relocating a backup

In the restored local project, with its original conversation database and configuration in place, run the preview using the original absolute project path.

```sh
zf workspace restore-chat --from-root /original/project
```

Check both project identities and the message count. Add `--apply` to copy visible user and assistant text to separate local threads. Repeating the command skips previously imported messages. Archived threads, hidden messages, attachments, approvals and provider sessions stay out of the import. The command requires an unmanaged workspace.
