# Project Validation Method

The Skill codifies the method, the project Skill provides the actual entry points, the Prompt specifies this round's target, and test code executes the assertions.
This method applies to ZaoFu itself and products developed by ZaoFu; retain the current contract and result profile.

## Establish the Acceptance Target First

Record the candidate commit/ref, base, task/Run/attempt (if any), contract version, and acceptance responsibility.
Take responsibility only for the acceptance criteria assigned to the current stage. Ordinary interactive sessions do not create task identities or send completion events.
If checks include uncommitted changes, record a diff summary and label them as workspace probes; they cannot be accepted as evidence for the commit alone.
Proceed under existing authorization; check this round's scope before choosing a real Provider, deployment environment, or external write.

When reviewing changes, verify the author's description against the actual artifacts. Roles authorized to read Git must also check status, unstaged and staged diffs, and review each untracked file within scope; compare committed changes using this round's fixed base/target. Tests run in a worktree cannot prove an index/commit with different content. A read-only Reader verifies the same information through authorized artifact/source entry points; this method does not expand read or execution permissions. Explicitly list missing inputs as unverified.

Build the map from the original requirements and current contract, then supplement it with routes, code, and existing tests. Unimplemented requirements remain gaps even if no page or test exists. Independent expectations for an acceptance criterion must not be inferred from candidate output.

| Acceptance criterion ID/source | Current acceptance responsibility | Scenario and initial state | Expectation/assertion | Command or test case | Method/external boundary | This round's result and evidence |
| --- | --- | --- | --- | --- | --- | --- |
| Use existing contract IDs | Original values such as task/candidate/human | Inputs, actions, failure points | Observable results and side effects | Exact runnable entry point | mock/API/browser/real Provider | Not run/passed/failed/blocked, with refs |

This table is an artifact of the method, not a new task schema; statuses such as “not run” do not directly replace the runtime verdict.
Record “existing tests” and “passed in this round” separately. Map only applicable normal, rejection, recovery, concurrency, and isolation scenarios; do not require every feature to cover every dimension. Environment errors or missing evidence must not count as product passes or product failures.

For each behavior, specify the actual triggering entry point and necessary prerequisites: where the user enters, or which public API, CLI, library call, or event consumer triggers it. Accessing an internal address directly, bypassing the actual caller, or testing only a mock cannot prove entry-point wiring.
Unit tests can still prove rules within their public boundaries; this does not require converting them all to browser or end-to-end tests.
For a local fix, select one adjacent behavior that could regress based on the actual impact, and check its original expectation and current evidence. If there is no adjacent impact, explain the boundary without inventing scenarios. Introducing this method does not require rerunning work covered by receipts that remain valid and are authorized for reuse.

## What the Project Method Provides

Read the existing project method first, then add necessary information to avoid creating conflicting validation entry points for the same project.
The project's source rules determine the Skill's location and distribution method. The project method should specify:

- Startup command, readiness signal, dependencies, authorized accounts, and a minimal smoke test that uses no model.
- Test entry points and feature map; APIs, CLIs, libraries, and batch jobs likewise use validation tools appropriate to them.
- Fixture initialization and reset, data version/digest, and the source of expected results.
- Isolation units for concurrent resources: ports, working directories, accounts, databases/schemas, or tenants.
- Evidence locations for commands, exit codes, screenshots, API responses, and actual side effects.
- Failure reproduction and cleanup methods: clean up only resources created in this run, and retain acceptance evidence.

For data products using PostgreSQL, use the project's existing Compose setup to start dependencies; allocate a separate data space to each concurrent validation instance. For import/processing/export, check the API, persisted records, and output content together.
When using project datasets, save digests; when adding public data, pin the source and version, and label synthetic or external samples.
This method does not mandate installing a database for every project or put any product's directories into the shared runtime.

## Choose execution methods and assertions

- Use existing tests and the impact closure; add assertions for actual gaps. When APIs/databases/files permit precise judgments, use deterministic checks; supplement visual operations and semantic judgments with canvas, chart, feedback, and usability scenarios.
- Playwright, Midscene, and e2e are optional executors. Keep the project's existing runner; add an adapter when visual capabilities are needed. Loading this method alone does not warrant installing tools, migrating suites, or changing the control plane.
- After the executor finishes, assess acceptance against fresh observations and the original acceptance criteria; do not substitute the executor's summary for results. Preserve uncertainty when evidence is insufficient for AI judgment. Different models or sessions alone do not prove independent judgment.
- Actions may be cached, and command receipts may be reused if they meet the current contract's binding conditions; record live/replay and model provenance. A cache hit, redispatch, HTTP 202, or a page showing completion does not by itself prove that this delivery meets requirements.
- For recovery scenarios, check cancellation/invalidation, termination or isolation of old operations, new execution, result admission, and final artifacts. Distinguish runtime reconstruction, OS process restart, and real Provider execution; do not present segmented tests as a single real end-to-end cycle.
- Concurrency cases must demonstrate that at least two tasks eligible for scheduling are in flight simultaneously, then check their independent artifacts and aggregate results. Completing two tasks sequentially does not prove concurrency; waiting may also be correct when valid dependencies exist.

## Check test effectiveness

Use small counterexamples for new acceptance methods: incorrect content, missing records, duplicate side effects, stale targets, etc.
Inject a specified error into an isolated fixture or separate candidate, and require the assertion to fail because of that error.
A missing command, unavailable model, or unrelated timeout does not count as detecting a product defect. After fixing the defect, rerun the same assertion.
Independently reproduce exploratory findings before reporting them as defects; record unreproduced findings, environment limitations, and product defects separately.

## Evidence and results

Record the commands actually executed, cwd, exit codes, candidate commit, configuration/data digests, case IDs, execution level, and applicable Run/attempt/generation and attachment refs. Bind results to the tested subject to avoid mixing in other runs.
ZaoFu workers must continue using the current briefing's evidence-writing and `result` submission paths; persist large bodies and bind their digests. Do not invent a separate verification schema or directly modify the ledger, TaskStore, or terminal state.
For ordinary maintenance sessions, command logs and reports suffice; do not fabricate worker receipts.

Output a coverage table, actual results, uncovered items, and the next responsible party; distinguish product, verifier, and environment issues.
If no blocking issues are found, state the acceptance criteria, entry points, versions, and evidence actually checked; do not substitute “zero findings” for a coverage description. End with an “Unverified items” section: list each criterion/behavior, why it was not executed or its evidence is inapplicable, its impact, and the next responsible party. If nothing is missing, explicitly state that there are no unverified items within this run's scope. Put this section in the existing report body/summary; do not extend a strict result schema, turn later-stage acceptance checks into current blockers, or mark mandatory gaps green.
The next run may overwrite the runner's default output, so store evidence that must be retained in a separate directory.
At completion, clean up processes, containers, and test data you created; retain evidence when deleting the temporary environment.
