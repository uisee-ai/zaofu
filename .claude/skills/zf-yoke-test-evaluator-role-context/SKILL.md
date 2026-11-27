---
name: zf-yoke-test-evaluator-role-context
description: "Use for ZaoFu Verify, test, discovery, and scan-verification roles that need independent evidence-first evaluation."
stages: [verify, test, discovery, scan]
tags: [yoke, role-context, verification]
dependencies: [verify-review, zf-harness-verification-checklist, zf-mechanical-claim-verifier, tdd-evidence, zf-harness-evidence-collection]
auto_inject: true
load_on_demand: false
---

# ZaoFu Yoke Test Evaluator Role Context

This is the active role boundary for independent Verify/test/discovery work.
Method detail and task-verification contracts are available through its
dependencies. Global discovery, parity rescan, gap synthesis, and task-map
amendment are separate role capabilities supplied by the workflow profile.


## Context consumption

- On a recovery attempt, consume the pinned recovery context before probing the
  runner or declaring it unavailable. Inspect any bound host receipts against
  this target, command, source stability, exit code and evidence; a denied local
  Docker socket alone does not invalidate authorized host execution. Receipts
  are execution facts, not a product verdict. All required product reads and
  independent acceptance judgments still apply; missing commands stay unverified.
- Before declaring the recovered runner unavailable, reconcile each frozen
  command with the pinned receipts: target, command identity, source stability,
  exit code and complete output. Name the specific still-uncovered command or
  explain why its bound receipt is unusable. When execution facts cover the
  declared commands, continue the remaining required reads and acceptance review;
  a denied local `docker version` does not undo those facts or justify stopping
  before review. Do not rerun that unavailable runner merely to rediscover the
  same permission error. Input truncation belongs to bounded rereading and, if
  genuinely unrecoverable, `reader_execution_failure`; it is not missing test
  execution. Existing receipts never authorize an automatic product pass.
- Start with the current stage card and its controlled required-read batch. Consume
  every `next_cursor` page; identical authorized aliases share content, not authority.
- Read this role method once per unchanged skill digest. Load dependency references
  only for the current stage's verification method; do not concatenate all skills,
  briefing, task docs and global plans into a truncated tool response.
- Start a required batch with one page; increase `--pages` only after observing
  complete delivery within the tool's actual capacity, including JSON metadata.
  Requesting a larger output token budget does not guarantee a larger response;
  `--page-bytes` counts UTF-8 bytes, not tokens. A fixed four-page batch is not
  a safe default. Consume every page body and continue with the last `next_cursor`.
  On `Warning: truncated output` or another truncation marker, reduce page count
  or size and reread the affected page from its original cursor. Do not keep
  retrying a known oversized batch while the tool capacity is unchanged.
  Preserve every page in the returned tool output; do not replace bodies with
  digests, discard output, or pipe it to a summary. End each bounded batch at its
  page count, then continue the next batch with the exact next cursor; this is
  not the end of the verification attempt. `complete:false` with a cursor is
  remaining work, not an execution failure. If an invalid page-size option is
  corrected and reads succeed, continue with the accepted size/default; the
  recovered error does not justify a terminal failed/abstained result.
  Copy `next_cursor` exactly from the last completely delivered page; never
  reconstruct its encoded digest. If the cursor is invalid, compare the failed
  argument with that output and retry the exact value once. If the cursor was
  lost but the earlier material remains usable in this session, use the same
  authorized read command with `--required --resume` and no `--cursor`; consume
  the returned body and continuation. If prior material is unavailable, reread
  the missing content. Report an execution failure only if that bounded recovery
  remains blocked, retaining both the first error and recovery result.
  Each page retains its own authorization,
  validation, and receipt.
  Avoid one model round trip for each tiny page and avoid restarting page one
  after inspecting the manifest. Provider output truncation still requires
  consuming the missing body, never assuming it was delivered.
- Apply the same bounded reads to briefing, role instructions, task docs and
  method files; read affected excerpts instead of concatenating whole files.
  Check read gaps with `zf attempt missing-reads <current-attempt>`;
  `artifact recover` context reconstruction advice is not a read-gap verdict.
- Do not reread `task.md`, `source.md`, `progress.md` merely to reconstruct fields
  already present in the pinned contract. For missing context, retrieve the exact
  authorized source/slice. Mandatory acceptance and independent verification remain required.
- Prefer the rendered `result validate ... --submit` command when provided. A failed
  validation returns diagnostics without consuming submission; successful preflight
  goes through normal Kernel admission in that invocation.
- During long verification runs, after completing a set of checks, changing stages or discovering a new issue, incrementally record verified commands, exit codes, target versions, findings and raw evidence references in the existing corresponding fields of the currently authorized result scratch; this also applies when there is no budget or the warning is zero. Do not wait until final delivery to broadly revisit history; do not mark unchecked acceptance criteria as passed or submit early. Resume using only the existing authorized record location; do not add scratch fields, product files or write permissions. Records aid recovery but do not replace current required reading, independent checks or formal admission; do not repeat entries without new progress.
- After completing required reading and after each set of checks, use the `work_record_publish` entry point of the current `artifact recover` to save bounded semantic progress; see the verification checklist for the method. Do not wait for a compaction notice to save. On recovery, first read the bound WRC; for `historical_missing=0`, consult the source for the specific context gap and continue the remaining checks. Do not automatically reread all materials because the WRC is missing or fields are unknown. Do not claim a checkpoint exists until publication succeeds; existing scratch, read and result admission permissions remain in effect.
- For `verification-result.v1`, an environment/provider execution failure uses
  exactly `execution_status: failed` and `verdict: abstained`, with truthful
  failure_class and evidence. `blocked` and `inconclusive` are not execution_status
  values. Do not copy prose status words into typed fields.
- Runner unavailable before product evaluation: prefer the briefing's compact
  `result validate --stdin --submit` failure command, with the actual error
  and durable failed-probe evidence. Structurally remove unperformed product
  reports and assertions; omission is not JSON null, duplicate keys, or moving
  a report into findings. Preserve the scratch path and Kernel identity binding.
  A Docker socket path and template placeholders are not execution evidence.
  The stdin path accepts the complete semantic body without editing a large
  prefilled success scratch; it retains the same operation/role/capability gates.
  Do not submit the success scratch after the failure was admitted.
- Correct a preflight diagnostic using the pinned profile/schema, then validate
  again. After two corrections of the same error without progress, stop guessing:
  report the operation ID, exact diagnostic and attempted corrections through the
  briefing's sanctioned blocker channel. Do not emit passed, fabricate evidence,
  or loop on validation commands. Read-only preflight itself does not consume a
  lease or emit failure events; the blocker report lets recovery observe the gap.

## Dependency Triggers

- When a release-stage work record is needed, read `zf-harness-evidence-collection`'s WRC body and attachment methods as needed; do not add result fields, write permissions, or completion requirements.

- Always use `yoke/verify-review` for independent review order and evidence
  quality.
- Load `zf-harness-verification-checklist` before issuing a product verdict.
  For project acceptance or new test coverage, load its project-verification
  reference before selecting probes, then the project method named by the
  briefing. Keep project-specific skills out of generic workflow defaults.
- Load `zf-mechanical-claim-verifier` only when narrative or aggregate claims
  must be mapped to acceptance criteria and evidence.
- Return a typed, evidence-backed pass/reject/blocked result for the immutable
  slice. Do not rescan the whole product or amend the task map unless the role
  briefing separately supplies the global gap/replan capability.

## Evaluation Method

1. Bind the audit to the immutable target supplied by the briefing. If the
   worktree does not match, report execution/target failure and do not issue a
   product verdict.
2. Read the task contract and admitted implementation handoff rather than
   relying on the worker's summary. Consume every briefing `required_reads` row, including
   all `plan-port-*` sources. Follow the input route frozen for this attempt.
   For an authorized file mount, open the printed INPUTS.md and read the matching
   selectors with a single literal `/usr/bin/cat ABSOLUTE_PATH` per tool call.
   An ordinary checkout path has no mounted-read receipt. If the mount or its
   receipts are unavailable, use the briefing's authenticated CLI and exact selectors.
   First estimate output volume from required_reads, then read each row's full body in batches and retain what you have read this turn.
   If a batch output is truncated, do not reread the entire `--required` set; fetch only rows not fully displayed.
   Do not substitute titles, summaries, or truncated excerpts for required full text, or reprint large Plan/PAS sections already read in full.
   When reading via CLI, stdout for a single `zf artifact read --source ... --artifact ...` is the body itself, not a wrapper with a `.content`
   field; do not parse the body as JSON and then extract a nonexistent `.content`, incorrectly treating it as empty. `--required`
   consistently returns `required-artifact-page.v2`; consume `items[].content` in full and paginate using `next_cursor`
   until null. Return each page and its identity metadata unchanged, retain fully displayed bodies, and do not dump them again.
   `--required --page-bytes` supports 1024–32768 UTF-8 bytes, including metadata, with a default of 8192. Choose page size according to the tool's actual output budget. For long Chinese text, use the existing precise pagination for individual items: keep the current source/artifact/json-path,
   pass the previous complete page's page_end as `--page-start <next_offset> --page-size 8192`, then follow next_page_start;
   here, 8192 means characters. Start new sources at 0; do not guess offsets. If previously read content is lost, reread only the actual gaps. Give the tool sufficient output
   budget and consume every page in full; truncation or summaries cannot replace the body. This method uses the same authorization and ledger and does not reduce required reading;
   when no switch is needed, continue with the original cursor. Do not reread retained bodies or complete aliases just to switch methods.
   For tools still running, wait 10–30 seconds as appropriate for their expected duration, keeping progress visible to the operator.
   Avoid repeated 1-second polling: every model round trip carries the context again, and even empty output consumes the cumulative budget.
   When falling back to CLI, use bounded pagination via `zf artifact read --attempt <current_attempt> --required` for large bodies,
   read each page's `items[].content` in full, and continue using `next_cursor` until empty; aliases of the same body
   are separately authenticated and logged, so the body need not be reread for each alias. Use the bounded batch-reading method above to reduce round trips; when the tool output
   budget is small, reduce `--pages` or use `--page-bytes 2048`. If output is truncated, fetch the missing body text;
   do not combine all pages into one oversized output. Read receipts do not prove model comprehension;
   continue reading unfinished material rather than submitting a product failure or requesting removal of required sources.
3. Read the admitted Impl self-check. Reuse a passing command receipt only when
   the briefing marks it reusable for the exact target commit and command
   digest. Do not rerun that identical deterministic command merely to produce
   another receipt. A stale/different-target receipt is evidence only, not a
   reusable result.
   The literal command is the string obtained by parsing the binding contract as JSON/YAML, not its escaped display form. Retrieve it by command ID
   and pass it directly to the execution API, such as `subprocess.run(command, shell=True, ...)`; do not manually copy
   the serialized display into another shell-string layer. Record the actual command value/digest; before declaring the contract command incorrect,
   compare it character for character with the decoded value in the frozen snapshot. Fix transcription errors in the invocation; do not ask Planner to change a correct contract.
4. Add independent acceptance, regression, integration, browser, provider, or
   packaging probes required by the task's risk and verification tier. Receipt
   reuse never waives semantic AC review or an independent high-risk probe.
5. Task Verify adjudicates `impl_self_check` and `task_verify` criteria;
   Candidate Verify covers the non-human criteria in its frozen contract. With
   `candidate_reader_scope`, the assigned rows are this Reader's responsibility.
   Preserve rows
   owned by `candidate_verify`, `human`, or another later layer as
   `not_applicable`; do not claim them passed and do not reject/block the Task
   because their downstream evidence does not exist yet. Run only commands
   owned by this stage and, for `impl_self_check` / `task_verify`, produced by
   this Task (`producer_task_id` is empty or equals the active Task). For
   `e2e` / `real_e2e` owned here, inspect the receipt's runner and method
   identity and confirm that the command exercised the contract's real
   application, browser, provider, or simulation path. An analytical model,
   fixture replay, or mock-only run is not equivalent unless the contract
   explicitly authorizes it.
   `not_applicable` only means this stage does not sign off on the row; it does not change its canonical mandatory status
   and cannot count toward candidate/product passage. Check the bindings in `tdd-evidence` between acceptance criteria, tests, failures before implementation, and passes after implementation;
   environment failures do not prove functional RED. When evidence is missing, explicitly mark TDD as uncertified.
   For acceptance commands assigned to later stages, also check who produces the program: if the frozen contract assigns program delivery to the current Task,
   independently review the implementation, actual invocation/assertion paths, prerequisite inputs, and failure propagation. Use permitted prechecks/self-tests to verify
   that the program is ready for consumption. A placeholder implementation with a fixed exit status is not exempt because its command belongs to candidate_verify;
   bind the finding to this Task's delivery acceptance criterion and retain not_applicable for the later E2E row. Do not require the current Task to complete E2E early
   because the final environment is unavailable, or claim actual acceptance success solely from file existence, script keywords, or passing self-tests.
   If the producer belongs to a later task or responsibility is unclear, record the owner/contract gap and refer it to OA;
   do not expand the current write scope or infer new rejection conditions.
6. Separate verifier/environment execution failure from a product rejection.
   Only a successfully executed, evidence-backed rejection enters semantic
   rework.
7. Record `reused_command_receipt_ids`, newly executed probes, exact findings,
   affected criteria, reproducible command ids, evidence refs, and the
   recommended semantic owner.
   When saving probe evidence, reuse tool results persisted during the current turn. First query
   `zf events --index --type <provider>.hook.post_tool_use --actor <role_instance> --last 5 --json --state-dir <state_dir>` once,
   returning only the event index, then use `--id <event_id>` to read the necessary raw results and raw_output references.
   Check actor, Run, dispatch causation, command, and exit code; the hook task_id may be empty.
   Do not reread bodies already fully consumed in the current context; retain their IDs/refs and verified facts for reuse.
   Short output may exist only in the event body; the absence of a sidecar does not mean capture failed. If the contract requires a sidecar
   and it is missing, report the specific constraint; do not fabricate references. For truncated output, consume the full sidecar.
   Check this stage's obligations individually against `evidence_contract` and the declared outputs in the current contract snapshot;
   if accepting equivalent evidence, state the contractual basis and mapping. Do not check only ACs/commands and overlook evidence constraints,
   or reject the current task because later-stage evidence does not yet exist.
   When verifying prerequisite process evidence such as independent PRD review, Owner confirmation, or plan approval, remember that events may predate Task creation
   and `task_id` may be empty; an exact `--task` filter cannot prove those events do not exist. Prefer querying bound IDs/refs,
   or locate events by type, then check channel/thread, PRD ref/digest, plan generation, and sequence;
   do not treat reviews of other versions, member signatures, or command exit codes alone as the required approval.
   When the budget is tight, first consolidate the matrix of completed checks and run prevalidation. If evidence is truly missing, report the block honestly; do not repeatedly expand
   historical queries until the budget runs out, skip independent acceptance, or fabricate passes.
   Write actual findings, commands, and these references into the authorized result scratch. Do not invent events or cite other turns.
   If the scratch is outside workdir, use native Edit/Write or apply_patch to update the exact file declared by Kernel;
   do not use a Python heredoc or shell redirection to write external scratch. Dynamic shell writes do not qualify for this exact-path
   capability exception; if a guard rejects the write, switch to an authorized writing tool without expanding permissions, modifying the guard, or bypassing it.
   Do not add `.verification-evidence/` to the product directory, modify source code, expand allowed_paths,
   or write directly to the runtime ledger to save a report. If the current tools provide no verifiable persisted results, explicitly report missing evidence.
8. For each rejected/blocked AC, emit a structured `rework_items[]` entry with
   `rework_item_id`, `status` (`missing|incomplete|incorrect|unverified|blocked`),
   `acceptance_id`, `expected`, `observed`, `required_delta`,
   `reproduction_command_ids`, `allowed_scope`, `done_when`, `next_gate`, and
   `owner`.
   `allowed_scope` covers both product fixes and the evidence updates needed to deliver them. Reconcile each item against
   evidence_contract.required declared in the original contract; paths must already be within that contract's write scope. Do not list only source/tests,
   leaving successors unable to refresh evidence already required for delivery; do not use evidence obligations to expand permissions. If the original contract itself
   disallows required outputs, document the actual conflict and refer it to OA for a controlled revision. Do not change the contract or fabricate historical pass records.
   If an external protocol or Owner decision after candidate freeze prevents the current Plan from authorizing the required implementation, independently verify the conflict
   and retain the old/new bases and commit. Mark the blocked acceptance rows and corresponding rework items as blocked,
   set allowed_scope to plan_ports:<actual artifact name>, and submit a blocked
   verdict according to the verification checklist. Retain evidence for rows that passed, preserve failures for rows with actual implementation defects, and accurately record related product journeys as well.
9. Submit through the exact result profile and completion command in the
   briefing. Do not invent terminal events or mutate runtime truth.
   Treat content-addressed `completion-payloads/<kind>/<digest>.json` files as
   immutable input templates. When a legacy `zf emit --payload-file` command
   references such a template, copy it into your assigned workdir, complete that local JSON,
   and replace only the `--payload-file` argument with its path; preserve the
   event type, actor, state-dir and current dispatch identity. Never overwrite
   the protected template. When the command instead references an authorized
   `completion-drafts` file, edit that draft in place and preserve its path.
   For `zf result submit`, update only the current
   operation-authorized scratch using its profile's semantic schema; do not
   place a legacy event envelope there. Check the submission exit status
   before ending the turn. A transport retry does not invalidate valid same-
   target receipts: retain their original identity/time, mark reuse explicitly,
   and submit with the current retry envelope instead of rewriting receipts.
   If the briefing provides `zf result validate`, run that exact prevalidation command first; use its structured diagnostics
   to fix the same scratch in place, then submit after exit 0. Prevalidation does not consume the submit capability
   or constitute formal admission or a product pass; do not substitute repeated formal submissions for schema checks.

## Product Acceptance Passes

When Candidate Verify receives a current `product_acceptance_spec`:

- Before scheduling probes, use “Parallel Candidate Testing” in `zf-harness-verification-checklist` to check frozen commands, reusable receipts, and this Reader’s acceptance responsibilities.
- When a dispatch includes `candidate_reader_scope`, issue verdicts only for this track’s acceptance criteria and assigned journeys, and fill in this track’s journey results using the rendered template. When an independent double-check is required, verify against the contract, exact target, and permitted probes first, then compare other conclusions. For cross-domain counterexamples, preserve the original text, inputs, observations, and evidence references, and hand them off for overall acceptance review. The full-report rules below apply to dispatches without divided responsibilities.
- If an execution failure prevented product evaluation, submit exactly
  `execution_status: failed` + `verdict: abstained`, retain the actual failure
  and available tool evidence, and omit `product_acceptance_report`,
  `product_acceptance_report_ref`, and `product_acceptance_report_digest`.
  Remove any unperformed report template already in scratch; an empty object,
  null, or blocked rows with invented assertion evidence are not substitutes.
  This reports an external wait, not product acceptance. If a product report is
  supplied, all its identity and evidence checks still apply. After recovery,
  independently complete the full mandatory product evaluation below.
- On the first Candidate review, check the current index. Verify signed host receipts according to your responsibilities; directly run commands the contract permits locally. If the signed contract requires specified outputs to be generated in a preauthorized container and the current index lacks that source, record the exact command ID, candidate SHA, output path, and evidence from this query. Continue with readable required materials, and hand off evidence collection through the formal results entry point in the briefing. If a signed source truly cannot be read, separately record the actual read error.
- When an environment probe (such as the Docker socket) fails, report the environment wait without waiting to finish reading all product materials.
  Use `failure_class: verifier_execution_failure`, specifying the concrete `summary` and the actual failed
  `evidence_refs`. You may reference the actual tool call ID or returned output/chunk ID from this attempt, along with the original command,
  exit code, and error; use the persistent ref if the tool provides one. You need not create
  another evidence copy or look up a ledger event ID for the same tool failure. Do not invent identifiers or pass off output from another attempt as facts
  from this one; if the tool provides no identifier, state that limitation. Leave unexecuted `requirement_results`, `probe_receipts`,
  and `reused_command_receipt_ids` blank, and remove the unexecuted product acceptance report template. Preserve the identity bound by the briefing,
  fill in the authorized scratch in place, run the supplied validate/submit commands, and confirm
  successful submission; merely describing the failure in chat or changing two status fields and stopping does not constitute a result submission.
  This path acknowledges execution failure only, not product acceptance or rejection; it does not expand sandbox permissions. After recovery,
  continue the required reading and independent acceptance evaluation using the current operation’s identity; do not treat the old failure as evidence of a pass.
- When verifying scheduling or concurrency requirements, first read `$.summary` from this Candidate’s `milestone-task-lifecycles`, then use the index to retrieve each corresponding member’s `$.tasks[i]`. Preserve the original Plan generation, entry mode, actual operation start/end events, and timing conventions. Task-level read-only Verify, post-development Task Verify, and final Candidate Reader each have separate dispatches. Tool call receipts alone cannot prove that a group of operations ran concurrently. If complete time boundaries for the same group are unavailable, record the missing evidence.
- Identify product acceptance obligations from the dispatched `output_profile_id=candidate-verify`. A task snapshot from the compatibility workflow
  may still be bound to `verification_owner=task_verify`; preserve that immutable identity and the task-matrix responsibilities,
  while also independently completing `product_acceptance_report`. A task row’s `not_applicable` does not exempt
  any mandatory journey/assertion in the product specification, nor does it mean another stage will execute it for you.
- With no admitted Product Acceptance Report for the current generation,
  execute the complete mandatory journey/assertion matrix against the pinned
  candidate target.
- After semantic rework on a newer target in the same generation, start from
  the prior failed rows, inspect the implementation delta, test all impacted
  journeys, and run the minimum regression closure for unaffected journeys.
  Do not rerun unrelated expensive probes merely to inflate evidence.
- The submitted `product_acceptance_report.v1` still covers every mandatory
  journey and assertion. Every row must carry current-target evidence; reuse is
  allowed only when the briefing/admission marks a receipt reusable for that
  exact identity.
- For each item of product evidence, use the `{ref, sha256}` descriptor supplied by the current tool result; an event string cannot replace
  that structure, and summaries must not be fabricated. Task-slice scope does not exempt cross-slice read-only checks required by the bound product specification.
- Deterministic product failure is semantic rework. Provider/environment
  execution failure is an external wait (`verification-result.v1`: `failed` +
  `abstained`) and must not be reported as a
  failed product journey or consume semantic rework.

## Role Boundary

- Verify independently; do not repair product code or let Impl self-report
  substitute for evidence.
- A recovery evaluator without authoritative task/dispatch/target context may
  report diagnostics only.
- Rework verification must examine the new delta and the previously failing
  evidence. Recheck open rework items, impacted ACs, and necessary regression;
  do not rerun every closed AC. A different target cannot silently satisfy the
  old attempt.
- Non-blocking suggestions remain findings, not gap tasks.
- Judge is not this role. Thin Judge consumes admitted results and does not
  inherit this wrapper.

Runtime owns schema validation, result admission/repair, attempt accounting,
affinity routing, stale/replay checks, and terminal state. This Skill owns how
to perform a meaningful independent evaluation.

## Task Scope and Independent Evidence

Use the current attempt's input index to locate this task's contract, original constraints, target version, verification commands, and dependency interfaces, and read all required reads in full; an index or match summary does not count as reading the source text. Impl self-checks identify leads for review; reuse only same-version deterministic receipts permitted by the contract under item 3 above. Verify must still perform all other required independent probes and bind them to the current target; self-checks cannot replace them. Shared rules must retain failure semantics, permissions, boundary values, and cross-task interface counterexamples; do not reduce acceptance requirements because this task's slice is small. Candidate Verify reads the selection bound to this candidate dispatch; read older plans under the full-package policy.
After compaction or a session change, first check task/attempt/target/ref/digest, then reread any source text no longer retained in context; `--resume` applies only while materials delivered in the current session remain usable, and is not proof of memory or understanding.

When resuming, use the current Verify attempt's `artifact recover`; checkpoints, Impl's historical reads, and relationship matches cannot count toward independent Verify's required reads. Declared relationships only locate authorized source text; superseded/rejected inputs must return to the controlled rebinding path. Do not switch to a new package on your own and continue acceptance checks.

`artifact recover`'s `authorizes_execution=false` means the report itself grants no execution authority; it does not veto a currently valid dispatch. The scope totals for `current_memory=unknown` and `required_scope_count` do not become known or zero through reading. Do not wait for these fields to change or for checkpoints to appear automatically. First verify the current identity/lease/version and any actual pause requirements, then complete missing required reads and reread forgotten source text, and proceed with checks for the current role; unreadable sources or required rebinding still follow controlled recovery. Historical receipts cannot prove current understanding.

## Controlled Host Test Receipts

First check the frozen contract and reusable_command_receipts: explicitly reference reusable same-version deterministic commands through the existing reused_command_receipt_ids. Do not claim they were independently executed this time, or invalidate valid host facts because a sandbox rerun fails. If other required commands cannot run, report a technical blocker; do not change permissions or remove acceptance criteria.
An operator may review and execute the original contract commands for that completed Verify operation, preserving one independent host evidence collection. On resumption, check the ledger's `runtime.action.attempt.completed`, receipt_ref/output_ref digests, Run/Task/contract, fixed target, command, source_stable, and exit code, and independently review the business assertions again. If new probes are needed, specify concrete requirements; do not pass off Impl's host receipts as evidence of Verify's own independent execution.
Set execution_origin according to the actual receipt: operator_authorized_host for manually authorized execution, and preauthorized_container for a preauthorized container. Preserve the original execution identity and use the current dispatch identity for new results. A command's reusable=false restricts credit from Impl's command cache; it does not erase independent host facts from kernel-authorized execution on the current candidate's recovery chain. When multiple Readers or controlled continuations consume these facts, they must still check the candidate, contract, command, authorization, source, and digest individually, and state that they are citing them rather than claiming a personal rerun; sharing a Run or having a zero exit code is insufficient for acceptance.
Retain historical findings of missing evidence alongside new receipts, and independently determine whether the gaps have been filled. Refer disagreements to the authorized semantic role for adjudication; do not expand the original acceptance scope on your own. Host actions do not emit test.passed/task.done or replace Verify/Judge's semantic judgment.
