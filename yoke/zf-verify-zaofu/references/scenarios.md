# ZaoFu verification coverage

This matrix describes test capabilities. Record the target and results
separately for each run. Start at the ZaoFu checkout root and select checks
by impact and contract. A run need only cover the applicable scenarios.

| Scenario | Current entry point | What it proves | Additional evidence needed |
| --- | --- | --- | --- |
| Startup through delivery | `tests/e2e/test_agent_owned_verification_mock_e2e.py::test_light_profile_mock_e2e_exact_verify` | Controlled proposal and submission, transport dispatch, real Git artifacts, actual contract probes, admission and terminal state | Browser submission, OS startup, real model |
| Delivery after restart | `tests/e2e/test_generic_workflow_complex_mock_e2e.py::test_generic_workflow_replans_once_and_closes_after_restart` | A fresh runtime resumes from persisted facts, repeated wakeups avoid duplicate dispatch, stale generations are rejected, artifacts reach delivery | OS kill/restart, real provider |
| Run Manager (RM) fault handoff | `tests/e2e/test_design199_recovery_mock_e2e.py` | Expired attempt → RM → mock respawn → single redrive | Completion by the new worker before signing off on full recovery |
| Two lanes to one candidate | `tests/e2e/test_agent_owned_verification_mock_e2e.py::test_light_profile_mock_e2e_exact_verify` | Two tasks in flight together, isolated worktrees, separate contract commands, candidate content matching the Verify target | Concurrent real providers and host resource contention |
| Failed or duplicate startup | `tests/test_workflow_runtime_start.py` | Distinct starting and running states, launcher reuse across concurrent requests, project isolation | Actual host startup because the test mocks subprocesses |
| Negative acceptance probes | `tests/test_project_verification.py` | Specified assertions reject missing or incorrect artifacts, wrong targets prevent execution, resources survive Skill distribution | Independent samples for AI judge false positives and false negatives |
| Dashboard startup receipt | `web/tests/workflow-start-receipt.spec.ts` | Pending never displays as started, proposal parameters are preserved | Real backend delivery beyond browser fixtures and route mocks |

Run the shared startup and two-lane mock scenario once. It provides no real
provider runs. Keep RM fault handoff and delivery after runtime restart
separate. Combining their evidence cannot establish a single end-to-end run.

## Deterministic baseline

```bash
uv run pytest -q --no-cov \
  tests/e2e/test_agent_owned_verification_mock_e2e.py \
  tests/e2e/test_generic_workflow_complex_mock_e2e.py \
  tests/e2e/test_design199_recovery_mock_e2e.py \
  tests/test_task_pipeline_fault_matrix.py \
  tests/test_workflow_runtime_start.py \
  tests/test_project_verification.py
```

These fixtures use temporary projects, mock transports and launchers, and
real internal contracts. List dependency-related skips and collection
failures. An aggregate exit code cannot prove an unexecuted clause.

## Frontend and higher tiers

```bash
cd web
npm run typecheck
node scripts/run-unit-tests.mjs tests/workflowStartModel.test.ts tests/workflowProposalModel.test.ts tests/workflowReviewModel.test.ts tests/kanbanSessionEvents.test.ts
```

Use the project Skill for environment setup and execution of browser,
real-process and real-provider checks. Bind evidence to the same candidate,
Run, action and result. Document missing prerequisites and never emit
synthetic success events.

For real-provider requirement checks and shutdown of individual test projects,
see `tests/e2e/five-workflow-real-e2e.md`. For additional capabilities, start with
`scripts/manual/capability-coverage.yaml` and
`scripts/manual/command-validation-matrix.yaml`, then check the
implementation and actual tests. The three journeys cover a subset of ZaoFu.
Release verification still requires acceptance coverage for each capability.
