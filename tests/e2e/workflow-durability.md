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

When a fanout and its archived Plan use different JSON encodings, each
descriptor must verify against its own digest. The decoded Task Maps must
match, including intermediate amendments. A later workspace can start at a
verified prefix of the Candidate integration history. Every step up to that
base needs its own native Verify and an integration receipt on the same
branch. A dependency from a later gap requires an admitted descendant Plan
and a kernel adoption record before the retained Task's Verify.

A Plan may keep an old ID as an unselected, read-only dependency of a
verified replacement. Its empty write scope and single successor must match
the amendment. The old ID remains superseded. Its assigned checks run
against the new Candidate without adding another completed writer. A higher
scheduling wave alone leaves a retained Task's contract intact.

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

## Select workflow budgets

The production PRD, PRD Light, Issue, general and refactor templates have
no default Run or operation spending, time, token or usage-sample ceiling.
This includes non-cache tokens. Usage accounting continues. Shared research
roles have no default USD allocation. Omit a role or global USD allocation
to leave it unlimited. A **role or global value of zero blocks spending**.

To opt in, set positive values in the project's workflow run limits or
execution profile limits before admission. Zero disables the corresponding
workflow dimension. A named bounded workflow, explicit project limits,
provider controls, approval gates, concurrency and liveness rules retain
their own policies. Existing projects retain their copied settings.

To remove the per-operation USD ceiling on an already running Run, obtain
owner approval and use the exact Run ID.

```sh
zf goal set --run-id "$RUN_ID" --all-run-operations --operation-cost-budget-usd 0 --reason "$APPROVAL"
```

The audited amendment applies to current and subsequent operations in that
admission. A later positive value restores a ceiling against the original
usage baseline. The change leaves Run limits, status and dispatch untouched.
The running kernel must support this amendment. For an operation already
blocked on cost, use `zf goal set --operation "$OPERATION_ID" --status active
--operation-cost-budget-usd 0 --reason "$APPROVAL"` and review the recovery
checkpoint before applying it. Additional exceeded dimensions must be
covered separately.

## Resume Task stages after a Run budget stop

Check `zf goal show --json` against the intended Run. A Run-scoped
`workflow.budget.exceeded` can cancel in-flight Task stages. Inspect any
unfinished worktrees and the measured usage before changing a limit. A
single-operation budget stop requires its own operation amendment.

After explicit owner authorization, set every exceeded Run limit with
`zf goal set --status active --cost-budget-usd <approved-limit> --reason "<approval reason>"`
for a USD stop. A zero limit disables that dimension for this Run. Other
limits, usage already recorded and independent approval gates remain in
effect. Changing the project default does not amend a pinned Run.

Use `zf recover workflow --json` to review the current operation checkpoints.
Confirm the Run, Task, operation and decision event. Preview each selected
checkpoint with `zf recover workflow --resume-pending --checkpoint-id <id> --dry-run --json`.
Apply the same command without `--dry-run` only for the reviewed stage.
If the scheduler already consumed the checkpoint, check the new attempt.
A requested stage awaiting dispatch has no stale cancellation action.
Verify a new dispatch and heartbeat before reporting resumed work.

## Check required Skills before dispatch

Plan validation checks `skills_required` and `stage_skills_required` on the
selected Tasks using the operation's pinned Skill sources and strictness.
Writer admission checks the selected Tasks again against the current project
configuration. With `runtime.skills.strict` enabled, a missing Skill stops
the Plan before Critic dispatch or rejects the Task Map before Writer
materialization. Inspect `writer_task_skill_missing` for the Task, stage and
Skill name. Restore the Skill in an approved source and validate again.
Non-strict projects receive a preflight warning. A partial replan can still
use completed Tasks as dependency evidence when their Skills have retired.

## Read activity separately from admission

Use `activity.phase` on the delivery and workflow views. The kernel and Web
consume the same event projection. `activity.admission` retains the Run's
scheduling state. A paused or terminal Run takes precedence over old attempts.

A partial replan can leave several Task Map versions in flight.
`activity.task_map_generation` identifies the latest map admitted for the Run.
Each Task Pipeline stage follows the latest admission for its own Task.
For example, if a new map replaces A while B is verifying, the graph shows
both the replacement and B. When the replacement finishes, B keeps the
phase at `running`. A superseded attempt cannot restore an earlier attempt.
A budget stop leaves the Run `blocked` even if a Task still says
`in_progress`. Check the Run's budget event before considering a retry.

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

A delivered diagnosis can leave its case open for a controlled successor.
The case retains `diagnosis_delivered_event_id` in the recovery projection.
It leaves `activity.recovery_case_ids` once the kernel records the successful
diagnosis effect. A fresh inquiry, planned action or pending effect makes the
case active again. Elapsed time alone cannot close a case.

## Check Antigravity usage after a handoff

When a new worker uses the previous worker's directory, check that the first
worker was suspended before launch. An unidentified active peer blocks
directory-only observation. For a suspended, unbound peer, the observer needs one eligible
conversation and a fresh initial input referencing the new role's instruction
file. A delayed transcript can be observed during the polling window. The
registry checks ownership again when binding. If the evidence is missing or
ambiguous, treat missing usage as unknown. Never assign a cost by directory
or recency alone.

Parallel fanout readers can share a candidate directory. A fresh Antigravity
launch retires the previous session handle or rotation placeholder. The kernel
checks the delivered briefing path against the dispatch ID and role. Each
blocking reader retry keeps its own `-retry-<attempt>.md` briefing so the
original delivery remains available. Exactly one eligible conversation must
reference both the current briefing and the role's
instruction file in its first user input after launch. If the binding changes
during the lookup, the observer discards the result. When another reader is
still unbound, a cached observer handle also needs its original role instructions
and an existing fanout briefing for that role in its initial input to resume.

## Recover a browser verification environment

Run Manager can repeat a settled candidate Reader that could not execute an
Agent Browser check. The retry uses the original frozen command and candidate.
The browser probe only establishes that two sessions can coexist. Only the
Reader can supply a new verification result. A rejected product check remains
with its existing recovery owner, including any failed performance threshold.

### Provision an isolated runner

Install `scripts/agent-browser-recovery` as the executable `agent-browser` under
`~/.local/share/zaofu/browser/recovery` on a Linux host with Docker. Use a
private directory owned by the service user (mode 0700), regular files only,
and an immutable locally available Chromium image. The companion files are

| File | Content |
| --- | --- |
| `image` | Local Docker image ID including the `sha256:` prefix |
| `chromium-path` | Absolute path of Chrome inside that image |
| `chrome` | Executable sandbox-preserving launcher that uses `ZF_CHROME` |
| `seccomp.json` | Reviewed browser sandbox policy for the image |
| `agent-browser.native` | Executable Linux Agent Browser binary |

Check the complete bundle before approving its digest. Use the service user's
ZaoFu environment and keep the bundle outside all worker checkouts.

```bash
python -c 'from zf.runtime.browser_runner import probe_browser, runner_digest
value = runner_digest()
print(value)
raise SystemExit(0 if probe_browser(value) else 1)'
```

Each named session gets a separate short-lived container with its own PID,
memory and CPU limits. The launcher uses host networking for loopback tests,
restricts browser origins to loopback, and mounts only its tools and the
retry's output directory. A session close stops only the labelled container
bound to that session. Abandoned containers expire after 20 minutes.
The kernel never runs project test commands in this preflight.

### Use the sandbox on the first attempt

Every verification and product-acceptance Reader gets a fresh private
`ZF_EVIDENCE_DIR` on process launch. Keep temporary storage outside the
project and candidate. Save screenshots there and submit the required files
through the existing evidence protocol. A directory alone cannot prove a check.

To bind the reviewed runner to these Readers, provision the bundle above.
Use the executable from this checkout, Linux Python 3 and Docker. Check the
bundle digest, then test both Chromium sandboxes as the service user.

```bash
python -c 'from zf.runtime.browser_runner import probe_browser, runner_digest
value = runner_digest()
print(value)
raise SystemExit(0 if probe_browser(value, require_sandbox=True) else 1)'
```

Set the following policy under the project's runtime configuration in `zf.yaml`.
This policy is independent of automatic recovery and grants no retry authority.

```yaml
reader_browser:
  enabled: true
  approval_ref: "<operator approval reference>"
  runner_sha256: "<reviewed bundle digest>"
```

On launch the kernel checks the pin, two concurrent sessions, PID namespaces
and the Seccomp-BPF sandbox. A failed check blocks launch. The Reader receives
`AGENT_BROWSER_BIN`, an isolated output area and the runner first on its PATH.
Keep init scripts in the candidate or in a private temporary directory. Use a
new filename for each screenshot. Do not pass alternative browser binaries
or sandbox overrides. The host launcher can enforce these constraints on
calls through that tool. Continue to apply the provider's own process isolation
and review actual session evidence.

For a current candidate infrastructure failure, open its Workflow detail.
Review the frozen version and failure, resolve the prerequisite, then confirm
the retry with an explanation. The authenticated action rechecks the current
failure and preserves the frozen candidate. A rejected product check needs
the normal repair path.

### Authorize future runs

In the runtime section of `zf.yaml`, opt in to exact command strings approved
for the isolated runner. For example, a project whose contract contains
`bash scripts/verify-ui` can use the following settings after replacing both
placeholders.

```yaml
browser_recovery:
  enabled: true
  approval_ref: "<operator approval reference>"
  runner_sha256: "<reviewed bundle digest>"
  commands:
    - "bash scripts/verify-ui"
```

The policy defaults to disabled. After a browser execution abstention with
evidence, Run Manager waits for live siblings, probes the approved runner,
then requests one controlled `child-rebuild`. Subsequent ticks serialize the
remaining eligible Readers to protect fixed ports. The original result, the
probe, the request and the new operation remain separate. A failed probe,
changed bundle, stale inputs, a pending human gate or a narrower admission
grant prevents dispatch. An interrupted handoff reuses the probe and request.
One browser recovery per child per fanout prevents retry loops.

### Recover an existing supervised incident

For a Run with a pinned configuration, inspect an open, review-only Run
Manager escalation using `zf recover browser --escalation EVENT --command-id ID`.
Check the Run, candidate commit, isolated runner digest and exact list of
failed Readers. An authorized operator can repeat the command with
`--approve --preview-digest DIGEST` and supply the current decision token
on standard input. The command probes the runner and records a grant for
those failure IDs only. Acknowledge the same review in the operator Inbox
after validating that receipt. A dismissal by itself grants no retry.
The original human-decision consumer must apply the acknowledgment before
Run Manager can begin. Keep source and system changes under separate review.

## Check remaining recovery obligations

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
  "min_samples": 3,
  "boundary_cases": [{
    "case_id": "reply-isolated",
    "acceptance_refs": [{"task_id": "TASK-CHAT", "acceptance_id": "AC-1"}],
    "input": "Two users submit different messages concurrently. Read user A's reply.",
    "expected": "Answer 42"
  }]
}
```

New independent product plans require a nonempty list of boundary cases
covering each mandatory Task Map criterion. Use short unique case IDs. Group
criteria only if the same probe actually tests them. Freeze concrete inputs
and compact single-line expected observations before implementation. Test
distinct surfaces separately. For ordering, include reversed inputs, true ties
and adjacent values at the supported precision. For timestamps with fractional
seconds, include different microseconds in the same millisecond. Previously
admitted Plans retain their original contract.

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
4. Run every planned counterexample independently. Record one
   `{"case_id":"reply-isolated","actual":"Answer 42"}` per case in
   `product_acceptance_report.independent_checks.boundary_results`. Report
   observed values, including failures. For each case include exactly one
   redacted completed action line ending with `[reply-isolated] Answer 42`
   (substitute the actual case ID and result). Keep inputs and expected values
   in the Plan. A mismatch is a product gap. Missing observations block a pass.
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
