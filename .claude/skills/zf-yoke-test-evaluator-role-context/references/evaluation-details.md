# Evaluation Details (Host Receipts, Candidate Passes & Scratch Mechanics)

Reference material for `zf-yoke-test-evaluator-role-context` when handling
recovery attempts, controlled host test receipts, Candidate passes, or legacy
completion templates.

## Recovery & Controlled Host Test Receipts

- On a recovery attempt, reconcile each frozen command against pinned receipts
  (`runtime.action.attempt.completed`, receipt/output digests, Run/Task/contract,
  target commit, command, `source_stable`, exit code). A denied local `docker version`
  does not undo valid host execution facts; name still-uncovered commands or
  unusable receipts before declaring runner unavailability.
- Set `execution_origin` to `operator_authorized_host` for operator-authorized
  execution or `preauthorized_container` for preauthorized containers. Preserve
  original execution identity while using the current dispatch identity for results.
- `reusable=false` blocks credit from Impl's command cache, not independent host
  facts on the current candidate's recovery chain; each Reader still independently
  evaluates assertions against the candidate and contract.
- Retain historical missing-evidence findings alongside new receipts; refer
  contract/scope conflicts to OA rather than expanding acceptance scope locally.

## Candidate Verification & Product Acceptance Passes

- Before scheduling Candidate probes, check frozen commands, reusable receipts,
  and `candidate_reader_scope`. With no admitted `product_acceptance_report.v1`
  for the current generation, execute all mandatory journeys against the pinned
  target; on semantic rework in the same generation, verify prior failures,
  implementation delta, impacted journeys, and minimal regression closure.
- When verifying scheduling or concurrency clauses, read `$.summary` from this
  Candidate's `milestone-task-lifecycles`, then each member's `$.tasks[i]`. Tool
  receipts alone do not prove concurrency without matching time boundaries.
- For pre-existing process evidence (PRD review, owner confirmation, plan
  approval), query by bound ID/ref or event type + channel/PRD digest rather than
  only `--task` (events may predate task creation).

## Scratch, Legacy Envelopes & Preflight Retries

- Keep `completion-payloads/<kind>/<digest>.json` immutable: for legacy
  `zf emit --payload-file`, copy to workdir and edit the copy; for
  `completion-drafts` or `zf result submit`, edit the authorized scratch in place.
- For `zf result validate --stdin --submit` on pre-evaluation runner failure,
  submit the failure payload via stdin rather than editing a success template.
- After two failed preflight corrections of the same error without progress,
  stop and report the operation ID, diagnostic, and attempted corrections via the
  briefing's blocker channel.
