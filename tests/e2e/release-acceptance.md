# Local release acceptance

Use a disposable clone, remove its remotes and take one clean baseline commit on
`dev`. Keep the application checkout separate. Use distinct project roots, state
directories, workspaces, sessions and browser profiles. Resolve each state
directory from that project's `zf.yaml`. Record the build revision and identify
all retries. Never repair a fixture by editing a ledger or an approval.

For the 5.2-only release track, use the [fixed acceptance plan](rc52/README.md).
It pins the Product Pulse inputs, Main prompts, permissions, workflow variants
and per-assertion comparisons. Follow its branch and delivery rules for those
cases. Keep historical replays separate from independent provider trials.

## Automated checks

Run from the application checkout with its Python 3.11 environment active.

```sh
export PYTHONPATH="$PWD/src:$PWD"
npm --prefix web run build
python -m pytest -q --no-cov tests/test_completion_gate_scope.py tests/test_light_delivery_approval.py tests/e2e/test_stale_contract_handoff_mock_e2e.py tests/e2e/test_observe_delivery.py
python tests/e2e/run_inbox_review_acceptance.py
python tests/e2e/prd_ui/run.py --provider fake --journey kanban --skip-build
python tests/e2e/prd_ui/run.py --provider fake --journey channel --skip-build
bash scripts/dev-premerge-gate.sh
```

The Inbox runner supplies isolated real Web/API fixtures for Plan, Channel,
Kanban and mobile owner questions. Run Playwright in Docker. Test both the
Studio menu and the request receipt after submission. Verify the original
request ID and the submitted lifecycle. Keep host checks, synthetic UI inputs,
real provider evidence and historical replay in distinct report sections.

## Provider matrix

Use agent-browser with a clean browser session per project. Select the intended
model and effort in the UI and confirm them in provider session evidence. Record
the exact Workflow 5.2 controller, verification commands and delivery branch at
preview. Stop at each approval and inspect the pending scope. Capture the
proposal, approval, result and final state after reopening.

| Scenario | Exercise | Required evidence |
| --- | --- | --- |
| Main Agent | Read a unique README label, explain stable sorting, dismiss a proposed task | Correct label and ordering, no task, workflow or source change |
| Feat | Count non-closed tickets, including duplicates | Two allowed files, Light verification, one local approval and matching Git trees |
| Standalone Issue | Repair overdue handling at equality including zero | Demonstrate the defect on the base, pass all before/equal/after cases on candidate and delivery |
| Linked Issue | File the same Issue after the Feat in the same project | Structured parent ID and source, new request and run, preserved Feat behavior, fresh approval |
| PRD | Discuss a stable, ID-only shift handoff in chat, review the draft and Plan, run the approved fanout | All acceptance IDs mapped before dispatch, independent product check, verified candidate and delivery receipt |
| Conversation | Ask for an ordering counterexample, then supply the project rule | Distinguish a provided rule from file access, retain order, exclude closed tickets |
| Clarification | Decide whether to include missing deadlines in a closed 15-minute window | Cover both endpoints, just-outside cases, closed and missing deadlines |
| Multi-lens | Resolve export scope, time and status questions, then synthesize and review | Bound independent signatures, matching digest, no implementation on PRD approval |
| Swarm | Validate import rows and explain line numbers in separate worktrees | Initial combination failure, one owner reworks, independent retest, passing combined tree and final QA |

For the PRD example, include a separate measurable constraint when independent
product acceptance is enabled. A sample fixture uses 1,000 ordered records, at
least three timed function calls, process scope and p95 at most 1,000 ms.
Record any omitted metric as an input gap. Do not derive a latency target from
a record count. For Swarm, keep the original text, including obsolete references.
Open each current record and compare its digest, tree and exact reference with
the latest QA history. Check missing, bare, Markdown, inline, foreign, failed
and superseded citations.

## Terminal evidence

Start the read-only observer after initialization. Use one command per
isolated project. The two-run example is a Feat followed by its linked Issue.
Store reports outside the tested project.

```sh
python tests/e2e/observe_delivery.py "$ISSUE_PROJECT" --watch > "$EVIDENCE/issue.json"
python tests/e2e/observe_delivery.py "$LINKED_PROJECT" --runs 2 --watch > "$EVIDENCE/linked.json"
python tests/e2e/observe_delivery.py "$PRD_PROJECT" --watch > "$EVIDENCE/prd.json"
```

The release profile expects human approval before Light delivery and a Plan
approval for fanout. Examine all recorded alerts separately, including startup
and provider issues. The observer polls for at least ten minutes after it
first sees all expected terminal receipts. Require a single delivery per run,
matching candidate and delivered trees, causal parent receipts, no late
dispatch, no recorded completion alarm and no replayed unmatched move.
A later commit may advance the target branch.

Replay the December 25 automatic Light and December 27 reviewed Light and
fanout scenarios when those ledgers are available. Omit `--watch` for replay.
Compare the recorded alarms with `replayed_moves`. Legacy automatic deliveries
will also fail today's explicit approval requirement. Preserve that difference.
The deterministic matrix exercises both Judge/Goal orders, both parent move
sources, missing receipts, stale candidates, foreign runs and reused proofs.

Also inspect `goal.dossier.inconsistent` on the same run separately from
`runtime.attention.needed`. Use the read-only `build_goal_dossier` projection
with the recorded events to check source freshness and delivery readiness.
Keep any recorded inconsistency in the live result even if a later projection
successfully replays the same evidence.

## Check the execution environment before a live run

Run as the Web and workflow service user in the trusted test project.
The combined check is for Main and Codex scenarios. Use the second command
when the scenario requires a protected container browser checker.

```sh
zf doctor execution --path ./zf.yaml --json
zf doctor execution --path ./zf.yaml --require-browser --json
```

Record each component and the exit code. A missing project shell blocks
project commands even when Codex is installed. A failed Codex workspace
probe blocks provider tasks even if the project shell can start. Check both
without relaxing isolation. A failed browser requirement blocks that
acceptance run. Check the owner approval, image, checker digest and budget
before starting again. The diagnostic runs bounded probes without invoking
the model or running a project command. It supplies no delivery evidence.

Review any `browser_execution_unconfirmed` warning alongside the Plan.
Confirm the preview owner and the execution path. A local Reader browser
and an authorized container command have separate permissions. Include
every required command for each Reader using the container-only route.

## Preflight a custom Chromium checker

For a browser-specific host command, configure the project's `zf.yaml` before
starting a new workflow. Review the entry script and the pinned image first.
Merge this fragment into the existing `ZfConfig` document, replacing the approval and both
digests. Keep the existing fields under `spec.runtime`.

```yaml
spec:
  runtime:
    host_verification:
      enabled: true
      network: none
      approval_ref: "<owner approval>"
      image: "sha256:<local image digest>"
      commands: ["node qa/screen.cjs"]
      browser_commands: ["node qa/screen.cjs"]
      protected_files:
        qa/screen.cjs: "<script SHA-256>"
      max_executions_per_run: 1
    execution_preflight:
      container_commands: ["node qa/screen.cjs"]
```

Use `execution_preflight.container_commands` for a container-only check so
the Reader can hand it off to Run Manager. It does not grant permission.
The browser preflight also runs without that routing hint.

`browser_commands` selects a subset of the exact authorized commands. Use a
single UTF-8 Node entry script ending in `.js`, `.cjs` or `.mjs`. Set
`chromiumSandbox: true` explicitly on the Playwright Chromium launch. Keep the
browser sandbox enabled and check the live browser's PID namespace and
Seccomp-BPF status in the checker. Static validation catches common option
mistakes. An approved script and its dependencies still require independent
review. Existing commands without this opt-in retain their original policy.

Preview checks the protected file and its declared options. Submission runs
a fixed probe in the locally pinned image as a non-root user, without the
checkout. Provision Node, Playwright and its matching full Chromium channel
in that image. The probe checks sandbox status and two distinct renders.
On a failure, check the image and user namespace support before resubmitting.
This probe consumes no candidate execution and produces no acceptance receipt.
The frozen checker must still run under its own authorization, provide the
required output and media, and be reviewed against the candidate criteria.

Run `python -m pytest tests/test_browser_verification_container.py -m host -q --no-cov`
for an isolated real render. Keep a non-browser delivery and a rejected
checker as controls. Confirm a blocked submission never invokes a workflow.

## Cross-module acceptance and owner waits

Run `bash scripts/dev-premerge-gate.sh` first. It includes the filtered-test,
Python quoting, stage routing, snapshot and scoped waiting regressions.
On the Docker host also run
`python -m pytest tests/test_host_verification.py -m host -q --no-cov`.
Keep the standard optional dependency list for the authorized browser run.

| Journey | Independent release evidence |
| --- | --- |
| Handover list | Split filtering and rendering. Include both endpoints of a 15-minute window. Compare HTML and downloaded CSV, including empty rows, quotes, duplicate IDs and absence of private fields. The assembly must select a test owned by a producer or a declared existing file. |
| Order and inventory | Assign demand and shortage to separate tasks. Verify the combined result on one frozen commit. Reject a broken nested Python command before approving the Plan. |
| Browser receipt | Use independent projects with collection disabled and authorized. Require zero unauthorized executions, one authorized receipt, the original reviewer's reassessment and a separate product verdict. |
| Owner handoff | Observe the same pending event in the Inbox, originating conversation and workflow. Check the owner, next step and operator rejection reason. No action can be inferred from a notice. Verify a different thread cannot read that feedback. |
| Timeouts | Hold an assigned failed discovery child through its timeout. Release the hold and observe a fresh timeout. Check a separate dispatch and a different generation remain eligible for orphan detection. |

A fresh run that does not enter a negative branch cannot prove recovery from that
branch. Report recorded-event replay, simulated process interruption, browser
fixtures and real-model delivery separately. Keep the original blocked runs.

## PRD review and delivery recovery

1. Replay a Plan with a container-only browser command and bound task checks
   outside the host allowlist for the same Candidate Reader. Expect
   `candidate_container_coverage_incomplete` before approval. Check that the
   response names the Reader and missing command IDs. Retest with complete
   authorization and with a valid split across independent Readers. If a
   short-lived container also backs an independent local preview, check for
   `independent_preview_owner_unconfirmed` until the entrypoint identifies
   its approved `start_owner`. This warning grants no permission to start
   services.
2. Freeze the candidate. Replay a diagnosis-only Plan with one admitted
   Planner and no Critic twice. Expect a single diagnostic aggregate, no
   Writer dispatch, and a live independent reassessment. Reject an unbound
   trigger or changed admission. Keep the ordinary Plan and Critic paths.
3. Use a declared loopback browser URL for the independent product check.
   After dispatch, test both a stopped preview and a delayed QA-owned service.
   Run the bounded listener check from the Reader card. Inspect the actual
   interaction and downloaded output with agent-browser even when the port
   responds. A blocked dependency requires evidence. Restore the service and
   request an authenticated child rebuild on the same frozen target. Reject
   a stale attempt, changed Plan package or unresolved product finding.
4. In Workflow Studio, check an active planning root with a matching operation
   before any child starts. Check supersession and dead-letter terminals with
   distinct outcomes. A causal failure followed by a matching kernel
   dead-letter escalation should display one failure. Preserve the
   incomplete-data warning on conflicting
   leases, reused terminals or an unproven pending root.

## Verify the 5.2 approval and evidence boundaries

- Submit an edit containing U+3000 for review. Verify the exact text survives
  confirmation. Exercise an unchanged proposal and an unavailable diff separately.
- Hold a Plan with one approved browser command and six uncovered checks. Inspect
  the same Reader and check IDs in both Inbox and Studio. Use the last authorized
  preflight for the failed attempt. Older records without structured coverage
  should retain their generic owner wait.
- Assign a browser journey to a Candidate Reader with an external QA service
  reserved for product acceptance. Check that the Reader still verifies the
  candidate and the independent reviewer performs the later browser interaction.
- In product discovery, compare the admitted Candidate result and envelope with
  the original fanout. Verify module results against the frozen child authorities.
  Compare consumed host receipts, output, media index and files by digest. Repeat
  on an authenticated retry. Change the run, attempt, source digest and role scope
  independently in isolated fixtures and check that no extra access is granted.
- On the same entrypoint, separate mandatory frozen observations from a later
  live interaction using explicit assertion stages or a dedicated later journey.
  Require the frozen DOM, visual or interaction check in the Candidate report
  and both phases in the independent report. A prose-only stage description,
  mismatched preview or missing mandatory frozen check cannot defer an assertion.
- Review U+3000 on the edited line and on an adjacent line in separate projects.
  Turn on whitespace visualization. Reject the first edit and verify an empty Git
  diff, then approve a new request once and compare the exact changed line.
- For a binary host attachment in the independent Reader manifest, concatenate
  every required page, decode the data URL and compare all bytes and the source
  digest against the frozen attachment. Denied scopes, partial reads and image
  navigation alone must never satisfy the required read.
- Split a staged live journey and its frozen observation across two Readers.
  Plan preflight must reject the split. On a corrected assignment, waiving a
  mandatory frozen journey or assertion must not permit a passing Reader result.
- Replan with a reviewed, retained module. Check that the current frozen
  candidate still carries its original Verify report, and that the same
  report is excluded without the exact retained completion proof.

## 5.2 approval, accounting and collaboration regression checks

- Start Issue Light from Main with a local target and approval before delivery.
  Confirm Main and Inbox each show one decision for the same run and candidate.
  Disconnect and reconnect before approving. Check the count clears on both
  after approval and that an unrelated thread cannot sign for the run.
- Force a retryable start failure and a final refusal separately. Check the
  owner, reason and recovery destination on the proposal and work item. Only
  the retryable case should offer another start.
- Inspect usage while Writer, Verify and Judge are active. Compare the native
  turn with the registered session, kernel dispatch and physical send. Include
  a reader rotation, a conflicting hook and simultaneous attempts. Ambiguous
  usage must remain unattributed. Replay the blackout watchdog without writing
  to the source log, including a control with a real usage gap.
- Open a saved Loop stage after another observation changes its status. Check
  the stage follows the same run and a fixed Trace link keeps its original
  sequence. Compare proven recovery, missing admission and a real failure
  on both cold and cached reads.
- In Multi Lens, exercise a complete round with no open questions. Reject a
  stale signature and a cross-review with missing sources. Verify that an
  explicit restart retires only that thread's rejected review and that a
  current, complete consensus does not start implementation.
- In Swarm, open relative, absolute and inline line references in Files. Check
  the project, line and checkout. Exercise a denied path and stale running
  history. Fenced examples should stay inert.

## Frozen 5.2 release candidate

- Pin the integrated Git tree, production Web assets and fixture revision.
  Separate real provider results from synthetic errors, host checks and
  automated test coverage. Track elapsed time for the eight-hour soak.
- Reject an incomplete proposal and revise it on the same request. Check the
  new proposal requires fresh approval. For an explicitly ordered probe set,
  check real invocation order and deny a stale or contradictory receipt.
- Follow a delivered change with a linked Issue. Compare the evidence contract
  and live graph on the same request, revision, digest and run.
- Reject string-valued risk acceptance. Confirm a document, revise it, replay
  the old approval, and check that execution needs its own authorization.
- Interrupt planning, development, review and integration separately. Compare
  attempt IDs, candidate trees, delivery receipts and branch heads before and
  after recovery. Observe the terminal run for another 600 seconds.
- Compare settled-turn usage with raw cost deltas. Count a late sample only
  with a matching registered native turn, dispatch, anchor and settlement.
  Keep its event unbound and verify the attempt did not become live again.
  Check ambiguous histories and absent provider billing separately.
