# UI verification from PRD through Workflow to a complete Plan

Use these journeys to simulate requirements discussions with the Kanban Agent
or a Channel Group and inspect the resulting Plan. Run and sign off on each
journey separately. You can create a Group from the Kanban Channel setup UI,
but conduct the Channel requirements discussion and confirm its PRD inside
the Group. Keep the standalone Kanban journey entirely in Kanban.

## Execution

Use the candidate checkout. Build Web once and run each journey in a
separate temporary project.

```bash
PYTHONPATH=src:. .venv/bin/python tests/e2e/prd_ui/run.py --provider fake --journey kanban
PYTHONPATH=src:. .venv/bin/python tests/e2e/prd_ui/run.py --provider fake --journey channel --skip-build
```

The fake tier replaces only the model. Kanban returns conversation and
proposals. The planning worker consumes a real dispatched operation, reads
bound inputs and submits via `SemanticResultSubmitService`. Never preseed the
target PRD or Plan, fabricate approval events, edit TaskStore directly or
bypass the UI with write API calls.

After fake checks pass, use fresh projects for any real-provider journeys
authorized by the user.

```bash
PYTHONPATH=src:. .venv/bin/python tests/e2e/prd_ui/run.py --provider real --journey kanban --skip-build --timeout 5400
PYTHONPATH=src:. .venv/bin/python tests/e2e/prd_ui/run.py --provider real --journey channel --skip-build --timeout 5400
```

Use Docker `mcp/playwright:latest`, frontend dependencies and tmux. Real
runs require Codex sign-in. The script uses `/tmp/zf-prd-ui-*`, retains
evidence and cleans up its processes and independent tmux socket. Serialize
port allocation under a lock and check the returned Project root after
startup to prevent cross-project interference. Avoid port 8001 and host
browser installation. Use `--skip-build` only after building this candidate.

## Simulated user and acceptance criteria

Start with a small request. Run the existing system command `cat README.md`
from the project root to read the file and report a clear error if missing.
Do not add a reader program. Produce only a PRD during discussion. Leave the
complete Plan to Workflow and implementation to a later approval. Kanban can
return a multi-question clarification card. Answer each question in the UI
instead of waiting for free text.

This baseline verifies control flow. It cannot establish implementation or
verification of product modules such as PostgreSQL or data import. Supply
separate inputs and acceptance criteria for complex requirements. Keep
business rules out of the Kernel.

1. Follow Kanban through requirement → clarification → reply → actual PRD
   file → Owner confirmation → Task proposal.
2. Follow Channel through Group creation → natural discussion → explicit
   multi-perspective discussion → PRD → Owner confirmation of the current
   revision → Task proposal.
3. Approve the Task separately in each journey and open Workflow to inspect
   the current PRD v5 YAML.
4. Verify PRD v5 and `workflow.plan_approval: true` in the UI before clicking
   Start Workflow. The fixture enables this setting in advance without
   seeding a PRD, Plan or successful state. Verify the YAML preview and
   generated Plan Preview separately. Test live configuration reload in an
   existing runtime separately. Preserve the `consumer_config_stale` guard
   and classify its rejection separately from model failures.
5. Wait for the actual runtime to complete Scan, Planner and any configured
   Critic. Verify `plan.approval.requested`.
6. Inspect this Run's PRD/SDD/TDD, tasks, dependencies, acceptance mapping
   and evidence status in the Plan. Validate content and provenance behind
   the producer's `derived_plan_full` claim. Keep unimplemented items NOT_RUN.
7. Test refresh, pagination and downloads against the artifacts generated in
   this run. Never substitute a fixed Plan fixture.
8. Stop at pending Owner approval. Do not approve the Plan or start
   implementation to manufacture a successful result.

## Evidence and results

Retain `evidence/run.json`, stage screenshots, current checkpoint, PRD, Plan,
source bindings and an independent read-only audit for each run. Report
browser flow, fake model, real model, semantic quality and infrastructure
blocks separately. A fake pass cannot establish real-provider acceptance.

If a real model requests another design decision, check for ambiguous input
first. Supply clarified requirements via the UI, preserve evidence of each
additional user interaction and distinguish assisted from unattended runs.
Never edit runtime state to bypass a pending decision.

The read-only audit must reject a mismatched Run or Plan, truncated content,
a summary presented as a complete Plan, duplicate startup and implementation
before approval. Check real requirements and acceptance mappings clause by
clause. Character counts, fixed headings and status labels cannot establish
semantic correctness. Preserve the first failure evidence, attribute the
cause to test script, environment or product, then fix and rerun independently.

## Existing runtime and cold start

The default `--workflow-runtime existing` keeps the discussion runtime alive
to expose stale consumers after configuration changes. With
`--workflow-runtime cold`, the fixture waits until after YAML preview, checks
that no Workflow operation or Channel reply is in flight and shuts down
cleanly via `zf stop --fast --include-run-manager`. Clicking Start Workflow
in the browser then invokes production startup to launch a fresh runtime.

```bash
PYTHONPATH=src:. .venv/bin/python tests/e2e/prd_ui/run.py --provider fake --journey channel --workflow-runtime cold
PYTHONPATH=src:. .venv/bin/python tests/e2e/prd_ui/run.py --provider real --journey channel --workflow-runtime cold --skip-build --timeout 5400
```

Record shutdown in `evidence/runtime-handoff.json` and assert exactly one
`runtime.start.requested` event. A passing cold start leaves existing-runtime
reload unverified. Budget for multi-role discussion and planning across the
full run. Avoid cutting synthesis off at a fixed half-budget deadline.

Use the production default of 1800 seconds per real Channel call. Keep
Kanban's 600-second test limit scoped to Kanban. Apply restrictions to the
specified phase. For example, prohibit Git writes during PRD authoring while
leaving later, separately approved standard delivery possible. If a real role
asks the Owner a question, reply in the UI or return for replanning. Retain
screenshots, trace and controlled action receipts for additional interactions
and mark the run assisted. Never promote an undecided candidate to a final
approved Plan automatically.

For long runs, collect incremental evidence using an event cursor. Keep the
full ledger out of repeated trace assertion messages on successful responses.
Archive original failures and independent reruns separately. Never overwrite
the original `run.json` or report a later pass as success for the first run.

Long real runs disable continuous trace and video by default to keep hours
of recording from overwhelming teardown. Retain stage screenshots, events
and original downloads. Set `ZF_UI_RECORDING=on` when recording is needed.
Trace remains off by default. Fake runs retain recording.

`body-completed.json` proves only that the main flow reached its endpoint.
Record `body_status`, `browser_exit_code`, `audit_status` and `recording`
separately in `run.json`. If the browser exits unsuccessfully after the main
flow completes, still perform the read-only audit and mark the whole run
failed. Verify ZIP readability and CRC. Keep reruns, including runs with
recording disabled, separate from earlier results.
