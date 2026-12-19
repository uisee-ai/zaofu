---
name: zf-verify-zaofu
description: "Verify a ZaoFu candidate, release or recovery against a baseline. Use for a verification request, not routine edits, CI diagnosis or review."
dependencies: [zf-harness-verification-checklist]
---

# Verify ZaoFu

Use for an explicit verification task or a requested delivery assessment. Ordinary
edits still require the applicable repository checks. A worker's frozen contract
and required methods always apply. This skill grants no execution permissions.

## Scope and evidence

Record the checkout, target SHA, dirty paths and authorized tiers. Compare the
whole batch to its start SHA or the actual merge target. Use HEAD only for
uncommitted changes. If unclear, recover the start from history and dispatch.
Use the same base for both commands.

~~~bash
python scripts/dev-verify.py plan --base "${BASE:?choose the batch start or merge target}"
python scripts/dev-verify.py run --base "$BASE"
~~~

Add explicit `--tests` for uncovered callers or shared boundaries. Use scenario
commands directly for an unchanged checkout. Follow the repository's release
and premerge tiers. Separate environment failures from product failures.

For a verdict, apply `skills/zf-harness-verification-checklist/SKILL.md` to the
original criteria. Report the target, commands, exit codes, evidence and gaps.
Do not infer delivery from a green subset or emit events in maintenance sessions.

## Select the relevant path

- For startup, recovery, parallel lanes or release coverage, use the [scenario matrix](references/scenarios.md).
  Distinguish logical replay from process death, mock dispatch from real providers,
  and concurrent tasks from inclusion in the same verified candidate.
- For Kanban, Channel, PRD or Plan preview acceptance, follow the [UI journeys](references/prd-ui-journeys.md).
  Exercise business assertions. Route fixtures cover only the exercised UI.
  Use Docker for Playwright and follow the browser rules in `.claude/rules/code.md`.
- For a live workflow, use `tests/e2e/five_workflow_terminal_runner.py --help`.
  Bind observations to the actual run and check artifacts independently. Never
  backfill events or create tasks from the observer.
- Use the [request template](references/prompt.md) when preparing a handoff.
