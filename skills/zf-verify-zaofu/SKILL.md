---
name: zf-verify-zaofu
description: "Verify a ZaoFu change, release or recovery. Select the comparison base and test tiers, then report evidence and limitations."
dependencies: [zf-harness-verification-checklist]
---

# Verify ZaoFu

Read the general method from the repository path `skills/zf-harness-verification-checklist/SKILL.md` when verifying a verdict. This package identifies ZaoFu entry points and evidence limits. Keep Verify, Judge and Kernel responsibilities intact.

## Select the comparison and scope

1. Read `AGENTS.md` and the applicable rules. Record checkout, candidate SHA and dirty paths. Protect other sessions' changes. Resolve runtime state from the target project's `zf.yaml` via `project.state_dir`.
2. Map requirements to scenarios and negative checks in the [coverage matrix](references/scenarios.md). Use the [request template](references/prompt.md) if needed. Reuse dependencies or run `uv sync --extra dev --extra web` and, if needed, `npm ci` under `web/`. Classify missing dependencies separately.
3. Set `BASE` to the frozen batch start SHA for ongoing development, or the actual destination ref for a merge. Use `HEAD` only to check uncommitted changes. If the start is unknown, inspect Git history and the dispatch before deciding. Report the chosen reason, resolved merge base, path count and test scope. Use the same base for both commands.

   ```bash
   python scripts/dev-verify.py plan --base "${BASE:?choose the batch start or merge target}"
   python scripts/dev-verify.py run --base "$BASE"
   ```

   Add explicit `--tests` for missed callers or boundaries. With no diff, select the relevant scenario commands directly. Run `bash scripts/dev-premerge-gate.sh` before merging into dev. Follow the full regression policy for release validation. Keep focused and full claims separate.

## Acceptance boundaries

- Startup requires controlled submission of the frozen proposal, transport dispatch and artifact admission. Accepted or pending requests alone do not prove execution.
- For recovery, rebuild the runtime from persisted facts. Check new dispatch, delivery and replay idempotence. Verify Run Manager handoff to redrive separately. OS process death and real providers need their own evidence.
- For concurrent lanes, show overlapping eligible tasks in isolated worktrees. Verify both outputs, their inclusion in the final candidate and identical Verify/Judge targets.
- A scripted worker is a mock even when Git, Store, events and artifact admission are real. See the matrix for gaps.

## Dashboard and live behavior

For Kanban or Channel Group discussions, PRD creation, PRD v5 Workflow startup and full Plan preview, follow the [two UI journeys](references/prd-ui-journeys.md). Use the fake provider first. Run real providers only within explicit authorization. Keep origins and evidence separate.

For UI changes, run the frontend tier. On macOS, prefer the Codex in-app browser for interactive acceptance on loopback. Record the checkout, URL, actions and visible outcomes. This path requires neither Docker nor Playwright. Report automated coverage separately.

For Playwright automation use Docker `mcp/playwright:latest`, host networking, API/UI bound to `0.0.0.0`, explicit `ZF_WEB_BASE_URL` and temporary ports 8002 or higher. Reserve 8001 for dev. Treat browser version mismatches as infrastructure issues. Never install a host browser as a workaround.

Label route fixtures (`page.route`) separately from live API journeys. A fixture proves only the exercised UI behavior. When needed, confirm facts for the same run via the controlled API. Keep deterministic assertions and candidate bindings when using Midscene. Mark missing models or tooling as unexecuted. Loading this skill grants no project, paid provider or release permission.

For a live workflow, see `tests/e2e/five_workflow_terminal_runner.py --help`. Bind the manifest to the chosen project and run. The observer must not create tasks or backfill events. Use an independent product oracle to check artifacts.

## Handoff

Report tier, commands, exit codes, JUnit or logs, artifacts and gaps per requirement. Follow the dispatch result profile only for an active worker. Ordinary maintenance emits no task events. Isolate simulations under `/tmp/zf-<purpose>-<utc>/` and clean up owned resources.
