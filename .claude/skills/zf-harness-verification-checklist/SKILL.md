---
name: zf-harness-verification-checklist
description: "Use before a ZaoFu Verify/test role issues a product verdict; checks target binding, acceptance coverage, reproducibility, and failure classification without owning runtime state."
stages: [verify, test, discovery, scan, refactor_scan]
tags: [verification, evidence, checklist]
auto_inject: false
load_on_demand: true
---

# ZaoFu Verification Checklist

Use this reference at verdict time under
`zf-yoke-test-evaluator-role-context`. It defines verification quality, not the
event schema or recovery state machine.

## Project verification

When selecting project acceptance scenarios, writing a project verification Skill, or filling test coverage gaps, first read
[Project Verification Method](references/project-verification.md). It links original acceptance criteria, scenarios,
assertions, and execution evidence; the project Skill supplies startup instructions, data, and specific test entry points,
while the current Prompt supplies only the target version, scope, and authorized execution level.
For a single known regression, run the corresponding probe directly without regenerating the project-wide map.

## Candidate Acceptance Against Adopted References

When Candidate Verify receives a scenario with an adoption decision, use the assigned acceptance criterion to locate the reference version, applicable behavior, and permitted differences. On the frozen candidate, verify expected versus actual results using the same role, entry point, starting data, and actions, and record evidence against this verification track's assertions. For example, permission checks should observe both the denial result and the actual state after the write. Attribute promotional claims or untested behavior in reference materials to their sources. New differences may be submitted for an independent rescan while retaining the current version of the acceptance criteria. If a registered mandatory scenario lacks execution prerequisites, specify the unverified assertions, who must supply evidence, and the conditions for resuming.

## Parallel Candidate Testing

- In the same resumed session, use the current attempt's `--required --resume` and returned cursor to retrieve missing pages. Use saved work records to identify obligations still unverified; precisely reread original text that has been forgotten or needs review. After an identity change, perform independent acceptance using the newly assigned mandatory reads.
- First distinguish time spent executing tests, Reader reading and verdicts, and waiting for retries. Adding test processes affects only the actual test execution portion.
- Execute the frozen command. If the registered entry point uses `pytest-xdist` (for example, `pytest -n 2`), the command's executor starts the workers. Retain prerequisite steps for tests that depend on builds; parallel workers must isolate shared resources such as databases, ports, and evidence output. If no parallel entry point exists, keep the original command and propose an adjustment for the next freeze if needed.
- Both initial dispatch and resumption start from this attempt's input index. When the contract requires shared host evidence, open `candidate-host-execution` through the mount or authenticated read entry point in the briefing, then locate command receipts, output, and required media for this track's acceptance criteria. Check the source operation, candidate SHA, Plan generation, execution contract, and environment, then assess what each actual assertion covers. Each track cites only applicable `host_execution_receipt_ids` it has read and submits its own independent verdict.
- If index entries are missing, receipts are unavailable, or required attachments are not archived, identify the affected acceptance criteria, commands, candidate SHA, existing receipts, and missing attachments, and hand them to the responsible evidence producer or collector. Continue verifying criteria that can be completed independently. Later receipts are delivered through a new request that binds them; resuming the same frozen request retains its original inputs.
- To assess speed gains, compare serial and parallel wall-clock time, case IDs, and assertion results on the same candidate in the same environment. Check each worker's exit status, output, and required attachments as needed; if shards are missing, execution stops early, or evidence is overwritten, leave the affected criteria unverified.

## Checklist

- The checked worktree/ref is the immutable target named by the briefing.
- The task contract and every mandatory acceptance criterion were read.
- Each criterion has a behavior-specific check; a green generic command alone
  is not coverage.
- Compare each mandatory AC's full statement with the actual probe scope,
  not only its ID, command owner or the author's module summary. If a first
  slice's AC says "both entrypoints" or "final README" but the evidence only
  covers its local entrypoint, do not mark that AC passed. Record the exact
  conflict with the Plan/source and use the configured finding/rework path;
  do not silently narrow an admitted AC or edit the canonical contract.
  A contract conflict is not proof of faulty product behavior, nor permission
  to implement a successor early. Request the authorized contract correction
  while preserving the successor's mandatory verification obligations.
- Required verification tiers have reproducible command or artifact evidence.
- Changed files/artifacts and their evidence belong to the assigned scope.
- Deliverable links and required resources resolve from the clean candidate.
  Runtime-injected PRDs, fixtures or local sidecars are not shipped files;
  their presence in a worker directory cannot prove a product link works.
- Declared implementation checks were independently rerun where applicable.
- Required regression, integration, browser, provider, packaging, or live
  checks were added when the contract calls for them.
- Skipped checks name the reason, risk, and next owner.
- Verifier/environment execution failure is distinct from product failure.
- Rejected and blocked criteria have evidence of the same quality expected for
  passed criteria.

## Verdict Method

- Recovery attempts: read the current recovery context before probing a runner.
  Inspect any supplied execution receipts against the exact target, command,
  source stability, exit code and required evidence. An unavailable local Docker
  socket does not invalidate a bound host execution receipt. Receipt availability
  alone does not establish product acceptance. If the recovery input itself is
  unreadable, report an input failure with the actual diagnostic evidence.
- Host execution provenance: use the briefing's `host_execution_receipt_ids`
  route for bound host facts. Ordinary `probe_receipts` describe checks this
  Reader actually executed with their own evidence, not copied host observations.
  An unavailable host fact cannot become a passing probe by changing its label
  or downgrading its finding. Preserve the original source and consumption status.
- For a candidate-owned command with `reusable: false`, check the current
  contract and input index. When it authorizes a local check and supplies no
  applicable shared host receipt, run the exact command on the frozen candidate.
  Capture its native exit code and output together. Use the
  [fresh probe evidence procedure](references/fresh-candidate-probe.md) to
  bind the actual command evidence to this dispatch and the relevant criteria.
- Historical process evidence: a publication or reassessment attempt may contain
  only GREEN while the original implementation's RED remains in pinned predecessor
  handoffs. Before claiming it is absent, use known command event IDs as lookup
  leads with `artifact handoff-evidence --event`; use `previous_operation` and
  `--source-operation` to reach the relevant original attempt when needed. Search
  indexes only for unknown locations, and read the selected output completely.
  Check its actual baseline, assertion, execution order and applicability to the
  current contract. Keep its original identity; do not borrow old credentials or
  damage working code to manufacture RED. If the authorized chain cannot supply
  it, report the specific missing evidence and diagnosis owner, not an inferred
  product defect. Current target verification remains independently required.
- `passed`: all mandatory criteria are covered; no blocking finding remains.
- `rejected`: verification executed successfully and evidence proves one or
  more product criteria failed.
- `blocked`: evidence proves an external prerequisite or decision prevents a
  product verdict.
- verifier execution failure: do not manufacture a product verdict; report the
  failed execution/target condition through the configured result profile.

When an external authoritative version changes, an Owner decision is missing, or the current Plan disallows a required revision, first distinguish defects in the approved
implementation from contract blockers. If the fix requires changing an immutable Plan port, use the existing `blocked`
result and corresponding blocked requirement, and state
`plan_ports:<actual port name>` in the structured rework item's `allowed_scope`, attaching evidence of the old/new authorities, version conflict, current implementation, and approval gap.
For example, enter `plan_ports:task_map` when the task contract actually requires revision. `plan_ports` alone lacks an artifact name.
This hands revision to Planner; it does not authorize Verify to modify the Plan. Do not merely write “replan” in summary/owner/next_gate
while specifying the entire scope as source-code paths; do not misreport ordinary product bugs as contract blockers.
Keep mixed defects separate, and do not use a replanning request to conceal proven implementation errors.

When a command has run but required media are unavailable, compare the frozen `producer_paths`, the script actually executed,
the evidence collection root, and the media index to identify where the gap occurred. If evidence establishes that artifact paths or namespace conventions need revision,
use the scoped Plan-port handoff above to identify the actual source, rather than generically assigning a rerun to the runner; if the collector
missed files or files are corrupt, assign diagnosis to the execution/evidence collection owner. If the cause is undetermined, retain unknown and assign diagnostic responsibility.
Without new input or evidence of a fix, do not substitute repeated identical commands for diagnosis; exit 0 does not authorize ignoring the required-media contract.

The current runtime-provided `verification-result`/child report profile is the
authoritative output shape. Fill it exactly and cite durable evidence refs.
Do not copy field lists from old examples, emit a different terminal event, or
move task truth directly.

Every claim in the verdict must map to a current acceptance criterion, an actual trigger entry point, expected/observed results, and reviewable evidence; a passing command proves only
behavior actually covered. State the inspection scope even when there are no blocking findings. At the end of the report body/summary, list “Unverified items”
with reasons, impact, and the next responsible party; lack of a local runner does not invalidate applicable host receipts, and the existence of receipts
does not replace semantic judgment. If these mappings need completion, check against [Project Verification Method](references/project-verification.md);
do not add fields, permissions, rerun requirements, or a second verdict.

## Gap Handoff

Only blocking product/parity gaps become gap work. Load
`zf-verify-gap-producer-contract` to produce the canonical gap handoff; load
`zf-goal-closure-replan-contract` only when that handoff requires task-map
amendment. Suggestions and nits stay in the verification report.

## Boundary

When a retry changes the algorithm, data order, or representation, select an input covered by the original contract that distinguishes the old and new behavior.
Derive the expected result independently and run it against this submission. Record the input, expected result, and observation; leave preferences outside the contract to the Owner.
Even if all existing examples pass, check whether they cover this change.

After recovery, revalidate against the original requirements and approved contract: list proven product defects, contract disputes, and unknown execution results separately.
Do not retroactively turn preferred boundary behavior into blocking ACs; each blocker must cite the original clause, the actual trigger, and failure evidence.
When reusing execution facts, check the target, contract, source, environment, and patch impact; a change in reviewer identity alone does not justify rerunning all commands.
Historical receipts from controlled delivery still require independent assessment; they do not establish a pass for the current consumer.
For a Candidate carried across versions, first use the frozen clauses and execution spec to determine what is measured and who is responsible for acceptance.
If the entire Run is measured, you may verify the complete evidence from one original execution group within that Run; cite the Run, original Plan package and generation, members, and start/end events separately. Preserve the separate identity of any supplemental execution group. If the clauses specify the current generation or target, provide matching records. Peaks from different groups cannot be added to prove simultaneity.
Assess currently observable facts separately from attachments that later roles must deliver. Check each attachment's producer, consumption stage, and formal delivery entry point; leave attachments awaiting production for the responsible stage to track. If a current mandatory clause also requires downstream actions that have not yet occurred, submit the contract conflict, original wording, and responsible party, preserve the obligation, and route it through controlled revision.

When the Candidate contract includes `candidate_recovery_obligations`, final approval also requires submitting `recovery_obligation_results` for each item, specifying finding_id, resolved, rationale, and real evidence_refs.
evidence_refs must use ref/sha256 objects from the current input index; do not submit if read permissions or content do not match.
A contract_question may cite the currently frozen, originally approved requirements and an interpretation of specific clauses; new approval is not mandatory. If claiming that the owner changed the contract, resolution_event_id must be bound to a real approval request, trigger, and the current admitted generation. Regardless of wording, do not change the current contract, commands, scope, or permissions; conflicts between the formal contract and PRD must follow the existing scoped Plan correction process.
A host unknown with original_start_event_id must cite completion of the exact original effect, authorized independent supplemental evidence collection, or independent facts from the current target for the original frozen command, explaining their applicability; a known nonzero exit can resolve the unknown, but product acceptance still fails. Do not rewrite the original unknown. RM recommendations, decisions from other Runs, and unrelated probes cannot serve as authorization or facts.
A local fix cannot resolve an unknown execution result; requirement decisions remain with the authorized owner and cannot be replaced by a Reader's unilateral waiver.

Runtime validates schema, identity, evidence presence, result admission,
attempt/cap, affinity, stale/replay, and terminal state. This checklist decides
whether the selected checks and evidence meaningfully prove the project
contract.

## Reader Semantic Progress and Handoff

Reading materials, evaluating clauses, writing a report, and admitting results are four different things.
After completing required reading, completing a set of acceptance checks, or finding a specific issue that changes subsequent actions, save a record for the current operation using the `work_record_publish` command returned by `artifact recover`.
Do not wait until compaction, interruption, or handoff to save; do not publish again without new progress or expand read-only permissions:

- completed_actions: Stable IDs of evaluated clauses, conclusions, actual evidence references, and applicable inputs;
  if only reading is complete, record sources/summaries and constraints, without claiming acceptance passed.
- pending: Unevaluated clauses, conflicting evidence, unresolved decisions, and external waits; do not write a vague “continue.”
- next_step: The first executable action after taking over.
- evidence_files: Always empty for Reader; cite evidence through existing authorized refs, without reading arbitrary files.
- Optional report_draft: The current report body; a draft cannot stand in for an independent pass.

Follow the briefing's size limits and same-ID idempotency constraints. Do not remove acceptance obligations to fit a checkpoint;
keep large materials at their original immutable references. In a new session, run recover first, then reread records page by page using work_record_read and the summary, independently assessing source, version, and applicability. Explicitly report corrupt or invalid records; do not fall back to old records and present them as current. Records do not prove model memory, waive required reading, reset retry budgets, or authorize extra turns.
After completing the remaining evaluation, submit using the original formal result command; checkpoints must not become an outlet for endless progress reports.
For the same input identity, `historical_missing=0` proves only that this consumer completed reading, not current understanding.
First use work records and retained context to identify specific forgotten clauses, then retrieve the corresponding original text through the index;
a missing WRC, compaction, or `current_memory=unknown` is not a default reason to reread everything.
If the body text is genuinely missing, reread it in full; initial required reading, independent verification across roles, and current evidence gates still apply.
If `artifact read --required --resume` returns `context_recovery`, historical complete delivery has been verified, but current memory remains unknown; use the work-record entry point bound in `artifact recover`, list specific context gaps, then locate and reread the exact sources. This notice does not establish acceptance or authorize skipping initial required reading or other roles' independent evaluations.
When a full review is needed, you may explicitly remove `--resume`; do not repeatedly restart the same complete bundle.

If a controlled retry creates a new operation, recover may return predecessor_work_record_read.
Use the current operation's command to read the frozen predecessor draft, checking each item's evidence and unresolved responsibilities for continued applicability;
do not reuse the predecessor's submission commands, credential bindings, or required-reading receipts. If this entry point is unavailable, explicitly report that history is unavailable;
do not search other children’s or roles' run directories to fill context gaps.
