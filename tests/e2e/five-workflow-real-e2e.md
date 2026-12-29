# Five isolated real-provider checks

Use an authorized local provider account and five disposable Git projects.
Initialize each with its own workspace, state directory and tmux session.
Pin and record the workflow template, role models, reasoning settings, cost
limit and initial commit. Keep credentials outside screenshots and logs.
If any preflight fails, retain the diagnostic and continue with an independent
project. A scripted provider result does not certify a real provider.

For interrupted runs, follow the [workflow recovery checks](workflow-durability.md) before resuming a stage.

## Workflow requirement clarification

Start each conversation with its case tag. Ask the agent to identify the
target project, constraints, acceptance checks and missing decisions. Answer
in the same thread. Preserve the thread, source, proposal and run IDs.

| Case | Request | Evidence to collect |
| --- | --- | --- |
| [FIVE-E2E-P] | Draft a PRD for tenant-scoped ticket export. | Check the human-readable scope and acceptance criteria against the generated task map before approval. |
| [FIVE-E2E-F] | Add a filtered result count. | Verify the feature route, count after filtering and reset. |
| [FIVE-E2E-I] | Reproduce a reserved owner name colliding with an empty owner. | Capture the failing test and the fix across the list and CSV. |
| [FIVE-E2E-R] | Refactor the shared filter predicate. | Compare seeded rows and permissions before and after. |
| [FIVE-E2E-C] | Clarify a missing CSV limit with the owner in a channel. | Check that the response reaches the intended thread and the bound proposal only. |

For a typed `issue-candidate.v1` source, supply a reproducible command in
`repro_command` and a list of permitted files in `allowed_paths`. Explicit
`--verification` and repeated `--scope` flags can supply these values. Verify
that an incomplete contract returns `invalid_payload` before creating a task
or proposal. Check the same input with the missing field restored.

Preview each configured route through the supported UI or CLI. Check the
target and review request before any authorized start. An unavailable route
is a blocked case. Record each browser action with its result, a screenshot
and the corresponding read-only observation. Verify terminal checks, Git
receipt and remaining runtime owners separately.

## Stop one isolated validation runtime

1. Work from the test project root. Resolve `project.state_dir` from its
   `zf.yaml`. Compare the root, project identity, configured tmux session and
   service owner with the launch record. Keep the original workspace and tmux
   environment. Stop if ownership differs or another operator is using the run.
2. Record the run ID, active tasks, logs and any pending approvals. Prefer
   normal shutdown. If the test requires interruption, use `zf stop --fast`
   only for this project. Preserve the state directory and worktrees for replay.
3. Verify the original runtime has stopped and a neighboring project is still
   responsive. A separately launched Web service has its own lifecycle.
   Stop only the unit you started after matching its recorded identity.
4. If cleanup times out, retain the evidence and report the remaining owner.
   Do not use `pkill` or a host-wide tmux shutdown.
   No script should append directly to `events.jsonl`. Resume through the
   documented project commands and verify the original run and task IDs.
