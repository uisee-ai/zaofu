# Project Validation Method

The generic checklist defines verification rigor; the project Skill provides runnable entry points; the Prompt defines this round's target; test code executes assertions.

## 1. Bind Target & Acceptance Matrix

- Record candidate commit/ref, base, task/Run/attempt, contract version, and stage responsibility. Workspace checks on uncommitted diffs must be labeled workspace probes (not commit evidence); check `git status` and diffs when Git-authorized, and list missing inputs explicitly as unverified.
- Map every assigned requirement from original contract/requirements (never infer expectations from candidate output) across applicable happy, rejection, recovery, concurrency, and isolation cases:

| Acceptance criterion ID/source | Current acceptance responsibility | Scenario and initial state | Expectation/assertion | Command or test case | Method/external boundary | This round's result and evidence |
| --- | --- | --- | --- | --- | --- | --- |
| Contract IDs | `task_verify` / `candidate_verify` / `human` | Inputs, actions, failure points | Observable outcomes & side effects | Exact runnable entry point | mock / API / browser / real Provider | Not run / passed / failed / blocked + refs |

- Verify real entry-point wiring (CLI/API/UI/event consumer), not internal mocks alone. Distinguish "existing tests" from "passed in this round", and never treat environment errors or missing evidence as product pass/fail.

## 2. Project Skill Entry Points & Execution Choices

- Read existing project verification skills before adding new entry points. Project skills specify startup/readiness/smoke commands, feature-to-test maps, fixture digests/resets, concurrency isolation units (ports/dirs/DB schemas), evidence paths, and scoped cleanup.
- Prefer deterministic API/CLI/DB checks where exact assertions apply; add Playwright/Midscene only when visual/browser verification is required and authorized.
- **Recovery & concurrency**: Verify cancellation/invalidation, clean continuation, and final artifacts without conflating runtime reconstruction, process restart, and real-provider execution. Prove concurrency via genuinely simultaneous in-flight tasks, not sequential runs.
- **Test effectiveness**: Validate new checks against small fault-injected counterexamples in isolated fixtures (must fail on the bug and pass after fixing); reproduce exploratory findings independently before reporting defects.

## 3. Evidence, Unverified Items & Cleanup

- Record executed commands, cwd, exit codes, candidate commit, data digests, execution tier, and retrievable artifact refs via the briefing's sanctioned submission path (never mutate ledger/TaskStore directly).
- End every report with **Unverified items** (criterion, reason, impact, next responsible party — or explicitly state none within scope) without fabricating worker receipts on interactive maintenance sessions. Store retained evidence outside overwritten runner outputs and clean up only self-created temporary processes/containers/state.
