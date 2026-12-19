# ZaoFu development guide

ZaoFu is a multi-agent engineering framework. Use `ZaoFu`, `zf`, and `zf-cli` as product names.
Codex and Claude Code share these rules. Briefings may narrow scope but cannot relax ownership, safety, verification, or Git constraints.

## Language

- Write repository instructions, developer docs, code comments, docstrings, and Skill descriptions, bodies, and reference guides in English. Translate existing guidance when revising it. Leave unrelated text alone.
- Preserve protocol literals, commands, identifiers, quoted evidence, and localized UI copy. Follow the user's language preference. Default to Chinese for reports, task records, and command summaries.

## Scope

- Follow the user's authorization. Only a dispatch briefing starting with `Active task: <task_id>` activates the Worker Protocol. Quoted examples do not.
  Without that marker, do not emit task/workflow events or heartbeats.
- For external delivery, follow the target project's conventions and authorized contract. Do not impose ZaoFu's branches, task archive, or code layout.

State material assumptions. Clarify consequential ambiguity if no safe default exists. For complex, ambiguous work, start with `step -> verify`. Keep changes minimal and verifiable.

## Read all applicable rules first

- Code, configuration, UI, Skills, tests, or verification → [Development](.claude/rules/code.md)
- Dispatch, runtime state, artifacts, recovery, integrations, or their callers → [Runtime ownership](src/zf/runtime/AGENTS.md)
- Candidates, approved batches, archival, or audits → [Task lifecycle](.claude/rules/backlogs.md)
- Docs, specs, architecture, runtime, configuration, Web/API, security, or external behavior → [Documentation](.claude/rules/docs.md)

## Authority

- Use current code and tests. Kernel `Orchestrator` owns [dispatch](src/zf/runtime/orchestrator.py) and mechanical transitions. A configured `orchestrator` role agent may advise when enabled. For conflicts, consult `docs/design/142-layered-runtime-authority-and-orchestration-modes.md` if available.
- `zf.yaml` is the sole control plane configuration. Resolve `project.state_dir` per project. Never hardcode `.zf` or treat runtime state as source. Use `contract`, never `sprint_contract`.
- Submit judgments via artifacts, events, or controlled actions. Never edit authoritative state directly. Web/API and integration projections default to read-only. Writes require deterministic, token-authenticated kernel actions.
- Prompts supply goals and context. Skills and profiles supply methods. Edit first-party Skills only in `skills/`. Sync mirrors per the [manifest](skills/publication.json). Resolve independent `yoke/` methods as declared.
- Follow required and explicitly requested skills within your authorized scope. You may skip all optional skills. For read-only ZaoFu review use `zf-cr` when helpful. For change or recovery verification consider `zf-verify-zaofu`. `zf-workflow-start-planner` only proposes routes for tracked tasks.

## Verification and delivery

- Compare against the batch start or target branch. Use `--base HEAD` only for uncommitted changes. Report coverage and gaps. Separate host and real-provider results.
- Test behavior for configuration, runtime, schema, and Web/API changes. Wire new orchestration into a real entry point or registered service and test its caller.
- On macOS, prefer the Codex in-app browser for interactive checks. Run Playwright automation in Docker.
- [Evaluate instruction changes](docs/manual/operations/skill-scope-evaluation.md) with positive and negative cases. Distinguish visibility, reads, and behavior.
- Analysis alone does not authorize commits. Keep unapproved candidates local in `backlogs/`. Start approved tasks at `tasks/active/YYYY-MM-DD-HHMM-approved-<slug>.md`. Before replying, verify and commit the implementation. Record the commit and evidence, move the file to `tasks/done/` without renaming it, and commit the status separately.

## Git and concurrency

- Use only your exact paths with `git add -- <paths>` and `git commit -m "<subject>" -- <paths>`. Check `git diff --cached --name-only` and `git log -1` first. Stop if others have staged changes. Preserve their index. Push only on explicit request.
- Write commits in English. Use `feat:` for features including single-feature TDD, `fix:` for fixes, `docs:` for plans, `chore:` for tooling, or `style:`, `refactor:`, `test:` as applicable. Give merges descriptive prefixed subjects. Report branch and worktree separately.
- Concurrent sessions use `wip/<driver>-<utc-date>-<slug>`. Only the designated session merges into `dev`. Direct commits there require exclusive access. Switch to a work branch if HEAD moves unexpectedly. If another checkout moves `dev`, confirm a clean, synchronized checkout before using Web or tools.
- Require a passing `bash scripts/dev-premerge-gate.sh` before merging into `dev`. Rerun affected checks after merging. Unless asked to retain the checkout, the merger follows [closeout](skills/zf-harness-commit-push/SKILL.md) after verification, regardless of push. Archive evidence and check handoffs and active users before removing only this worktree and its fully merged branch. Report `merged_not_closed` if blocked. Never force removal or clean up other sessions or runtime workers.

<!-- ZF:START -->
## Worker Protocol (managed by ZaoFu — do not edit between markers)

Regenerate this block with `zf update agents-md --write`.

### Scope guard

This protocol applies only when the current ZaoFu dispatch briefing begins
with `Active task: <task_id>`. In an ordinary interactive development, review,
or operator session without that marker, do not emit task/workflow events or
heartbeats merely because this block is present.

### Active task pin

Every worker event MUST reference the task ID on the first line of the
briefing. Never substitute a user-supplied ID. If the ID is missing or
mismatched, stop dispatch work.

See `src/zf/runtime/injection.py::generate_task_briefing`.

### Event emission channel

Workers report state-change intent through
`zf emit <event-type> --task <task_id>`. Do NOT write directly to
`kanban.json` / `feature_list.json` / `progress.md` / `memory/`. Use sanctioned
`zf` CLI commands or kernel actions.

### Self-declared completion prohibition

Workers MUST NOT emit terminal completion events (`*.passed`, `*.approved`,
`task.done`) on their own role's behalf without supporting gate evidence.
The kernel verifies evidence and routes rejections to bounded rework.

### Sub-agent recursion guard

Under `## Recursion Guard (强制)`, follow only the parent briefing. Do NOT
dispatch same-role sub-tasks. Changes to `tasks/`, `feature_list.json` or
`kanban.json` require an explicit parent request. The prohibition on direct
state writes still applies. See `src/zf/runtime/injection.py::_render_recursion_guard`.

### Inline-override audit

When `workflow.inline_overrides.enabled` is true, only a matching human
`user.message` qualifies. The kernel records the audit event. Workers MUST NOT
invent an override, emit its audit event, or treat a phrase as permission
to skip a stage. See `src/zf/runtime/inline_overrides.py::scan_inline_overrides`
and `Orchestrator._scan_inline_overrides`.

### Heartbeat

Only while an active task marker is present and the task is `in_progress`,
follow the exact `worker.heartbeat` command and cadence rendered in that task's
briefing. Never invent or reuse a task id, and never emit a heartbeat from an
ordinary repo-maintenance session.
<!-- ZF:END -->
