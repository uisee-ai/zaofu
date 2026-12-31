# ZaoFu 5.2 acceptance baseline

Use Python 3.11+ at the checkout root. Run Node 18+ only on trusted disposable
copies. The commands below read local data. The operator sends the requests
through Main and handles approvals in the UI. Keep captures outside the project.

## Before a batch

1. Run `python -m tests.e2e.rc52 plan > "$EVIDENCE/plan.json"`. Record the
   tested build SHA, installed controller versions, host, tool versions,
   provider endpoint identity and effective policies. Check provider access
   from the deployment account before starting parallel trials. A successful
   HTTP 202 only confirms that the UI submitted a request.
2. Read [cases.json](cases.json) in order. Start 02–07, 12 and 13 with a clean
   copy of [Product Pulse](../fixtures/product-pulse/issue-baseline/app)
   under `app/`. Use branch `sample`. Give each trial its own project, state
   directory resolved from `zf.yaml`, browser context, thread and provider session.
   For 14 preserve the CSV seed and tests. For 15 copy the delivered 04 source.
   For drills record the parent snapshot and the exact fault schedule.
3. Send the literal messages in sequence. In 02 replace only `{supplement}`.
   In 12 and 13 send the second message to the specified recipient. Review
   every production controller ID and version against the plan. In 18 only
   inspect availability. Never fall back to another version or route.
4. Keep all attempts, including errors. Repeat each live case at least three
   times under identical conditions. For 03 and 04 capture Ask before granting
   Full Access in the same disposable project. Respect the actual write policy.
   A read-only answer may be appropriate while the requested change remains
   undelivered. For 05 and 07 run clarifications in fresh projects linked to
   the initial attempt. Extra tool hints belong in a diagnostic record.
5. For 05 require report-only completion, zero shipments and an unchanged target.
   For 06 and 07 run the delivery observer on each project separately after its
   normal approvals. Retain the entire ten-minute observation window.

```sh
python tests/e2e/observe_delivery.py "$PROJECT" --branch sample --watch > "$EVIDENCE/delivery.json"
python -m tests.e2e.rc52.product 04 "$PROJECT"
```

The HTTP probe supports 03–07 and 15. It starts ephemeral loopback servers
and varies the frozen seed in memory. For 06 it mutates the same live input.
For 07 it checks server-rendered content. Verify actual visibility, latency and
approval receipts independently. For 15 record the original empty-data failure
as reproduction evidence. Only evaluate the repair after separate approval.
A probe does not establish completion or count as a provider run.

## Import Main captures

Use one folder per attempt, for example `03/1/sent.jsonl`, `03/1/ask/result.json`
and `03/1/ask/app/`. Keep the full app snapshot at each phase. Append the
optional second request and store its files under `full/`. Each sent line has
`phase` (ask or full) and the exact `msg`. Each result has the live identifiers,
model and permissions described below, plus these fields.

- `case`, numeric `attempt`, `phase`, `revision`, `sent_sha256`, `app_tree_before`
- `git_head`, `git_head_after`, cumulative `changed` paths including untracked files
- Boolean `workflow_started`, `task_created`, `turn_completed`, text `reply` and `error`

Scope events to the captured turns. Exclude later work in the same chat.
Review the answer against the case's `answer` requirement. Save the verdict as
`answer.json` alongside the result with boolean `passed` and `reply_sha256`
over the exact UTF-8 reply. Missing answer evidence leaves delivery incomplete.
The importer checks the original test lines remain in order, an added assertion
fails on the original app, and both suites pass on the candidate.

```sh
python -m tests.e2e.rc52 collect-main "$CAPTURE" --environment "$HOST_PROFILE" > "$CAPTURE/batch.json"
python -m tests.e2e.rc52 score "$CAPTURE/batch.json" --case 03 --case 04
python -m tests.e2e.rc52 score "$CURRENT/batch.json" --previous "$PRIOR/batch.json"
```

## Record other observations

Use the same JSON envelope. Supply `protocol` from the generated plan, the
full 40-character tested Git `revision`, a consistent `environment` identifier
for equivalent host and provider setups, and ordered `runs`. Each run contains

- A unique `id`, two-digit `case`, `kind` matching its mode, and `input_tree`
  identifying the initial fixture. Use the plan's app tree for Product Pulse.
  Use `kind: replay` only for historical checks. Keep partial checks explicit.
- `checks` mapping observed assertion names to booleans and `evidence` mapping
  relative file names under the batch directory to SHA-256 digests. For a
  blocked request use an empty checks object and a nonempty `blocker`.
  For a completed Main turn with no changes or side effects set `no_delivery`
  to true and leave checks empty. Do not convert missing receipts to passes.
- For live runs provide `messages`, `model`, `effort`, `permission_profile`,
  `project_id`, `thread_id`, `context_id`, `session_id`, and `turn_id`.
  Record the actual `supplement` for 02. For 03 and 04 include `sandbox_policy`
  and the full `write_policy` snapshot. For 05–07 and 15 include `controller`,
  `workflow_version`, and `branch`. For 05–07 include `worker_model`.
  An intervention must supply `variant` and `after` pointing to the original ID.

The scorer verifies evidence integrity and comparability. Operators still review
the contents of receipts and the meaning of recorded assertions. Protect original
captures and keep credentials out of reports. Exit 2 indicates invalid input.
Scoring exits 1 if the selected original cases lack complete passing trials
or an exploratory probe failed. Exit 0 applies only to the selected scope.
Review assisted runs, unexecuted probes and release gates separately.

A change is compared per assertion. Incomplete historical live cases cannot
establish a baseline. A single prior live result yields at most a possible
regression or recovery. Mixed history stays visible. A recovered check alone
cannot establish a causal fix. For a new probe rerun both archived candidates
with one protocol. Retain the old report and its original verdict. Review
changes to the catalog, fixture, probe, collector or scorer before updating
the pinned digest in [the contract tests](../test_rc52_baseline.py).
