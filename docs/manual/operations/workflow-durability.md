# Rework, restart and independent product acceptance

Use this guide when a PRD Run revisits part of a delivered Candidate, an
automatic recovery stops halfway through, or a live graph shows a failed lane.

## Follow the current version

Use the pair `workflow_run_id` and `task_map_generation`. Only a kernel
`task.pipeline.generation.admitted` advances the current pipeline generation.
A new draft, a worker claim and a retry within a generation leave it unchanged.

For a partial replan, keep the parent Candidate freeze and its exact Plan
package. The successor must declare its predecessor and use the frozen head
as its base. ZaoFu checks each changed writer against the evidence available
at that freeze. Rewriting the same Task in another generation requires another
native verification and integration receipt. A completed Task may also be
replaced by an explicit one-to-one successor in a revision. Keep the entire
replacement chain, including each admission and verification event ID.

The verifier walks the lineage iteratively. It records the immediate parent in
`prior_reverification` and older revisions in `earlier_revisions`, newest first.
Only unaffected work with a provable dependency and integration history can
inherit evidence. A changed current ref, a missing receipt, a reused generation,
an unexplained diff or a conflicting package stops reuse. Inspect those facts
and request fresh verification through the workflow. Existing rework budgets
and final product checks still apply.

## Resume a failed candidate Plan

When a mixed verification failure leads to a scoped PRD replan that also fails,
open the matching Run in **Workflows**. A link from the Main Agent delivery
opens the same request and checks its expected Run ID. Choose **Review recovery**.
Check the frozen commit, original Task Map, blocking decisions, proposed owners
and unresolved paths. The task selection is a planning scope. It grants no write
access to unassigned paths. Recheck computes the evidence again without dispatch.
Hold or decline records the reason and keeps the Run gated. A new review can
replace either decision.

**Approve and resume** requires a reason, the original product owners and at
least one additional owner bound to a finding. The authenticated project action
`candidate-recovery-decision` uses the current review ID and revision. Refresh
after a conflict. A review-only recommendation cannot authorize this operation.
The kernel rechecks admission, budget, pinned evidence, current Git head and
other blockers. A stale or failed attempt keeps the gates available for review.
The Run Manager completes an interrupted publication on its next executing tick.

The request references the failed Plan. Each linked notice gets its own receipt
only after publication. Follow the trigger, fanout and new Task Map in the
review. Recovery requires admission of a distinct pipeline generation linked
to that map. All evidence obligations still apply. Product acceptance and
source merge require separate decisions.

## Review cross-task findings on a frozen Candidate

For an aggregate semantic failure, inspect `candidate_verify.scope_review_options`
in the checkpoint. Each entry links a rejected Reader finding to its source
Task and the unambiguous owners of concrete files in its `allowed_scope`.
The kernel resolves ownership from the pinned Task Map. Leave unowned paths
for Plan review. A path in a report cannot authorize a new write.

If a protected Task needs revalidation, include `scope_reviews` in the same
`return_to_plan` directive as the complete `finding_dispositions`. Each entry
selects a single `finding_id`, a nonempty subset of its offered `task_ids`
and a `rationale`. Only eligible product defects and contract questions can
use this route. Omitting the selection leaves the normal product scope intact.
Inspect the replan marker and its Plan trigger for the reviewed owners.
All obligations, Plan checks, write boundaries and budgets still apply.

For a missing browser receipt, an `execution_unknown` disposition can request
`next_action=reassess_host_evidence`. The original Reader must have opted into
reassessment and the active profile must still allow it. Run Manager can attempt
one missing media command under the existing `runtime.host_verification`
policy, using its approved image, command list, frozen inputs and execution
budget. An unresolved prior effect retains the existing recollection rules.
The Reader has no execution authority. The supplemental review pins only
accessible receipts with matching inputs and media. Neither a successful
capture nor an absent receipt settles the product verdict. Check the policy,
workspace and evidence contract if the evidence remains unavailable.

## Recover after an interrupted tick

Keep the project's configured state directory and resume normal Run Manager
ticks with automatic execution enabled. The lease holder reconciles receipts
from the Event Log. Inspect the chain for one recovery case and checkpoint.

| Last durable fact | Next step |
| --- | --- |
| Plan without a request for worker recovery or semantic replan | Record the interruption and let normal policy recheck eligibility and limits. |
| One matching kernel request | Restore the missing application receipt and verify the existing request. |
| Application receipt | Verify the bound request or a successful controlled action with its matching downstream event. |
| Passed verification with a declared effect | Restore the pending observation for this verification ID. |
| Pending observation | Match scoped progress, including progress between request and acknowledgement for worker recovery and semantic replan. |

A request receipt proves issuance. Wait for the expected outcome before treating
a recovery as successful. Ambiguous, foreign or stale evidence does not permit
a second external action. Check pause state, Run admission, current generation
and the outstanding case before using any controlled recovery action. Missing
state, unobserved external effects and decisions requiring approval still need
operator attention. Do not edit the ledger or Task store to force progress.

## Read activity separately from admission

Use `activity.phase` on the delivery and workflow views. The kernel and Web
consume the same event projection. `activity.admission` retains the Run's
scheduling state. A paused or terminal Run takes precedence over old attempts.

| Phase for an admitted Run | Evidence |
| --- | --- |
| `running` | At least one current execution attempt has started. A failed sibling remains in `blocked_operation_ids`. |
| `waiting_human` | No live attempt is visible and a kernel Run Manager decision blocks this Run. Inspect the Inbox. |
| `recovering` | No live execution is visible and a current recovery or retry is in progress. |
| `blocked` | A current failed or suspended operation remains with no execution or recovery in progress. |
| `waiting` | No current execution, recovery or blocking operation is visible yet. |

Keep the operation-level failure and its retry controls visible until there is
a proven successor. Legacy delivery status may still identify an actionable
failure. Use a graph cursor to inspect the situation before a replacement, then
return to live view to see the latest admission and operation IDs.
Both graph views include recovery actions for the selected Run even when
Run Manager assigns a separate request ID to a diagnostic or a repair.
Moving the cursor before that action shows the original blocker again.

When mixed Candidate verification leads to a failed replan, only a pending
owner decision bound to that failed Plan and freeze protects its unassigned
parent from orphan escalation. Resolving the decision releases the wait and
starts a fresh timeout on the next sweep. An orphan notice cannot hold itself.

After a Reader is redelivered, the original call and the new dispatch can have
different IDs. A completed report may still reject or block the Candidate.
When the kernel binds the same admitted result envelope to the retry, the
attempt ends and its lease stops. The fanout verdict still governs acceptance.

## Recover an Antigravity role

A directory observation can identify a conversation only when no other
unbound Antigravity role shares that workspace. The observer skips conversations
owned by another role. An ambiguous workspace produces
`antigravity_observe_ambiguous` and leaves the conversation unbound.

When restarting one role, ZaoFu checks directory observations against the
provider's conversation index for the launch directory. A missing row, an
unavailable index, a different workspace or an unbound peer leads to a fresh
session. The worker gets the existing recovery briefing. Check the operation ID,
target commit and next heartbeat before taking any further action.

## Configure the PRD 5.2 product Reader

The PRD 5.2 preset selects `discoveryRole: product-acceptance` and
`postVerifyDiscovery: product_completeness`. Its on-demand Reader runs in
`prd-post-verify-discovery` after Candidate Verify and before goal judgment.
It uses the workflow root Task, frozen Candidate, admitted package and the
existing blocking `workflow-read` submission path. Older profiles keep their
existing discovery policy. Use a new Run to pick up a changed preset.

During planning, declare `independent_checks` inside `product_acceptance_spec`.
The values below illustrate one product. Use the actual approved entrypoint,
mandatory journey, user-visible result, module order and performance budget.

```json
{
  "entrypoint_id": "web",
  "journey_id": "send-message",
  "browser_url": "https://app.example.test/chat",
  "visible_result": "Answer 42",
  "resource_scope": "tenant",
  "modules": ["web", "gateway", "worker"],
  "metric": "first_visible_reply",
  "p95_budget_ms": 1000,
  "min_samples": 3
}
```

Use `tenant` or `process` as the resource scope. For a non-browser product,
omit the URL and provide `browser_not_applicable` with a concrete reason.
This exception requires a spec without DOM, interaction or visual assertions.
Provide test principals, a permitted environment and a reachable product
entrypoint before dispatch. Keep credentials out of evidence.

1. Read all required inputs and use the generated result scratch for this
   attempt. Run the assembled Candidate. Use `agent-browser` at the declared
   URL and observe the final visible result after interaction, before reload.
2. Exercise two principals with distinct resources. Check owner access and
   denied cross-access. Observe the resource count at baseline, while both
   are live and after normal idle cleanup. The count must increase by at
   least two and return to baseline.
3. Record all positive raw latency samples in milliseconds. ZaoFu computes
   nearest-rank p95 and checks it against the approved budget. Capture a
   trace with the same ID and a concrete result at every declared boundary.
4. Fill `product_acceptance_report.independent_checks` in the supplied shape.
   Use the Reader's `zf artifact recover` instructions to publish a work
   record with `zf artifact work-record publish`. Set `report_draft` to the
   JSON string of these exact measurements before the derived `p95_ms`.
   Include commands and redacted results in `completed_actions`, use empty
   arrays for `pending` and `evidence_files`, and set `next_step` to submission.
5. Cite the returned `work_record_ref` in `evidence_refs` of the selected
   journey and each assertion. Validate and submit through the operation's
   supplied commands. A new transport dispatch requires a fresh record.
   Report unavailable dependencies as blocked and product defects as gaps
   with reproduction steps and affected modules.

The gate checks the authenticated publication, current lease, operation,
attempt, frozen target, measurements and references. The observations remain
Reader reports. A matching record cannot independently attest that a tool was
run or that a remote service told the truth. Preserve redacted tool output
for review. Provider qualification remains a separate requirement.

## Reconnecting after a single-role restart

If a role still has a live process but the controller reports a missing pane,
use `zf attach <instance>` from the project to resolve its binding. Check the
session, role labels and process IDs before replacing a worker. A replacement
can create a new shared window while the controller still remembers the old
one. The pane grid reuses a surviving labelled window and preserves newer
bindings. When rediscovering a lost binding across duplicate windows, a
duplicate role label prevents automatic selection. Check ownership before
retrying. Attaching a pane does not settle a dispatch or a product verdict.

## Long product acceptance turns

A quiet Reader can be collecting browser and container evidence. For providers
whose turn is identified by the kernel dispatch, the fanout idle check uses
the heartbeat sweep's bounded turn grace for that exact live Reader operation.
The clock starts at dispatch. The grace does not extend an explicit stage
deadline or write a heartbeat. A shadow lease expiry is still observable.

If an older kernel already closed Discovery with an infrastructure timeout,
verify that no successor has started and retry the failed Reader stage through
the authenticated operator action. Bind the retry to the failed publication,
the same frozen candidate and the original successful Verify publication.
The new attempt needs a fresh work record. Never promote a late report from
the failed attempt or clear the earlier timeout.

For a Reader using a dispatch-based provider turn, an authenticated CLI read
can set the transport lease to cover the same bounded turn. The floor starts
at the original send. Normal activity still renews the regular lease. Silence
alone never renews it. Checkpoint publication still requires the current sent
attempt and an unexpired lease. An operation that already lost its lease needs
a controlled retry with fresh evidence.

### Retry Discovery after another infrastructure failure

Use the authenticated `stage-replan-new-generation` action with the latest
failed Discovery event, an approval reference and a reason. For a verified
Candidate, check the new kernel request against the original Verify event ID,
commit, ref, Task Map generation and Plan package digest. A new verification
or a replacement Candidate invalidates this path.

A previous Web request may lack a kernel origin. Explicit Web recovery can
replay one such failed dispatch from its earlier native inputs, the original
authorization and the applied action receipt. Both failed fanouts must be
bound and the replay must reproduce the prior request. Missing or conflicting
records block recovery. Only the new dispatch can produce fresh evidence.
Historical events remain unchanged.

### Check a Reader receipt before declaring a timeout

A worker can finish between the watcher's event snapshot and the fanout
timeout check. The kernel checks the latest admitted call and replays the
matching source through ordinary report validation before retrying or
recording a timeout. A rejection remains a rejection. When only the admission
has arrived, the wait for its source is bounded by the idle interval and the
existing stage deadline. A missing source cannot approve a result. An already
terminal failed aggregate still requires the controlled recovery action.

### Reconcile a legacy escalation

Review runtime decisions on the Operations page. The approval inbox has a
separate scope. A legacy escalation without an explicit decision token uses
the same causal identity as Run Manager. Acknowledgement puts the decision
in processing. Once applied, it and directly linked notices for the same Run
and Task appear in history. Unrelated alerts remain open. Legacy alerts
without a controlled action still require verification at their source.

## Inspect a blocked workflow

Check **Workflow blockers** in the Inbox or the progress panel of the original
conversation. Open the linked workflow and match the run, task and rejection
feedback. A notice can require attention without carrying approval authority.
Use the original review action only when it is available. For an unresolved
verification probe, inspect the retained execution and its evidence before
authorizing another attempt. A return reason remains available on the processed
Plan. The local Main Agent can use its read-only `workflow_status` tool for runs
accepted from this project and thread. It cannot use this tool to retry or approve.

A pending discovery failure pauses the orphan timer for its specific failed child
only when the current generation, fanout, task and failed attempt agree. Other
tasks retain their own clocks. A released wait starts a fresh timeout interval.
Active work takes precedence in the execution phase, even with outstanding notices.

## Check acceptance commands before approving

Prefer a test file with a named owner to nested shell quoting. Name the test in
the writing task when a read-only assembly selects a specific unittest method.
List a pre-existing test file under `verification_read_paths`. Review the reported
test count. Selecting zero tests provides no evidence even when the process exits
successfully. Both local and container probes retain the original exit code.
Use a project script as the entry point. The container starts with an empty
`ZF_EVIDENCE_DIR` for outputs. Scripts in Plan text are not installed there.

A missing optional `provision_paths` entry stays absent from the reviewed
snapshot. Required paths must exist. Any change in the reviewed dependency digest
requires a new review.

A Planner bound to a signed zero-Writer diagnosis can submit an `owner_review`
or `diagnosis_review` draft in the existing result scratch file. Use
`review_draft.markdown` and `review_draft.source_index` together when the
review inputs are unavailable as files. The index uses `source-index.v1`.
Leave executable work, alternative artifact references and their hashes out
of that submission. Validation checks the contents without persisting them.
Authenticated submission binds the two documents by digest for independent
Critic review. The draft cannot approve a Plan or authorize a Writer.
