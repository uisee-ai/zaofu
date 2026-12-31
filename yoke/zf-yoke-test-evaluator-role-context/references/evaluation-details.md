# Evaluation Details (Host Receipts, Independent Probes & Candidate Passes)

Reference material for `zf-yoke-test-evaluator-role-context` when handling independent discovery, cross-task regressions, fresh probes, recovery host receipts, or scratch envelopes.

## Independent Discovery & Actionable Regressions

- Read bound requirements, ACs, target revision, and code/tests to form your own failure hypotheses before reading the author's summary (author claims never alter the acceptance denominator; disclose exposure if the briefing includes author conclusions).
- Record each candidate finding with a local ID, source/AC, entry point, reachability check (`confirmed` | `refuted` | `unresolved` + probe evidence), and single-occurrence harm (`Critical`/must-fix vs `Nit`/`Consider`). Merge same-root-cause findings before emitting `gap_findings` / `rework_items[]`.
- Make test-gap findings actionable: cite AC, affected entry point/owner, minimal realistic regression, why current tests miss it, and required behavioral assertion (optional fault injection in an isolated copy must be reverted and labeled as fault injection, never presented as a product bug).
- On Candidate Verify, verify every mandatory Goal AC across integrated code: compatible producer/consumer interfaces (not isolated mocks), shared transactions/permissions/idempotency, and fresh receipts matching the exact candidate SHA. Leave Goal closure decisions to Thin Judge and state transitions to Kernel.
- For the four real-runtime anti-cheat red lines on Candidate Verify: (a) cite the exact main-loop/entrypoint registration and live invocation receipt for background tasks/reapers; (b) capture cold-start boot + first request logs through the default entrypoint without hidden pre-warming; (c) on interactive UI/SSE/WebSocket flows, record pre-refresh DOM assertions, short/fast-reply terminal receipt assertions, and a non-`localhost` LAN/explicit-origin probe; (d) on UI/fullstack candidates, bind the black-box `agent-browser` or Docker Playwright journey receipt (`ref` + `sha256`) to the coverage matrix (exempting pure library/CLI surfaces that declare no Web/UI scope).

## Fresh Candidate Probe & Hook Evidence

1. Verify `git rev-parse HEAD` matches `target_commit`, execute each non-reusable contract command verbatim from repo root (preserving native exit code and full stdout/stderr — never infer exit status from outer wrapper success).
2. Where available, query PostToolUse through the dispatched CLI and state directory.
   ```text
   zf events --actor <role-instance> --type codex.hook.post_tool_use --last 20 --index --json --state-dir <state-dir>
   zf events --id <hook-event-id> --json --state-dir <state-dir>
   zf events --id <dispatch-event-id> --json --state-dir <state-dir>
   ```
   Verify `causation_id` -> current dispatch (`operation_id`, `attempt_id`, target, cwd) and follow inline output or `refs.raw_output` (`task_id` may be empty). Keep separate stdout/stderr proofs distinct when raw stream bytes are asserted.
3. An empty hook index leaves that source unknown. Check the active contract for other permitted evidence. If observed results suffice, cite an existing bound receipt or use `zf artifact work-record publish --help` and `--stdin` on this operation. Record the target, command, exit code, actual outputs, tool IDs and assertion IDs. For read-only work use `evidence_files: []`. Bind each supported assertion to the returned `work_record_ref` with its exact `ref` and `sha256`.
4. The record preserves observations only. It cannot confer acceptance, replace required raw bytes or native receipts, or prove an unexecuted check. Report any remaining gap under the assigned result contract. Never invent a digest or submit another dispatch's evidence.

## Recovery & Controlled Host Test Receipts

- On recovery, reconcile each frozen command against pinned receipts (`runtime.action.attempt.completed`, digests, target commit, `source_stable`, exit code). A denied local `docker version` does not undo valid host execution facts; name uncovered commands before claiming runner unavailability.
- Use `execution_origin`: `operator_authorized_host` or `preauthorized_container`, preserving original execution identity while submitting under the current dispatch identity. `reusable=false` blocks Impl cache credit, not valid host facts on the current candidate's recovery chain.
- Retain historical missing-evidence findings alongside new receipts; escalate contract/scope conflicts to OA rather than widening scope locally.

## Candidate Passes & Scratch Mechanics

- With no admitted `product_acceptance_report.v1` for the current generation, execute all mandatory journeys in `candidate_reader_scope`; on same-generation rework, verify prior failures, delta, impacted journeys, and regression closure.
- For concurrency/scheduling clauses, inspect `$.summary` and `$.tasks[i]` in `milestone-task-lifecycles`; for pre-task process evidence (PRD review, owner approval), query by bound ref/digest/event type rather than `--task`.
- Keep `completion-payloads/<kind>/<digest>.json` immutable (copy to workdir for legacy `zf emit --payload-file`; edit authorized `completion-drafts` in place for `zf result submit`; send pre-evaluation failure payloads via `zf result validate --stdin --submit`). Stop after two failed preflight retries of the same error and report via the blocker channel.
