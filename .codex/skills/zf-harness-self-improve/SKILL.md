---
name: zf-harness-self-improve
description: "ZaoFu project-level harness self-improvement workflow for Claude or Codex. Use when asked to review recent ZaoFu work, session history, runtime events, manual operations, backlogs, skills, docs, or repeated agent workflows to identify improvements that should become project skills, commands, hooks, cron jobs, Supervisor checks, Autoresearch scenarios, docs, or backlog items. Requires evidence-first read-only discovery before any asset creation."
dependencies: [zf-find-simplifications]
---

# ZaoFu Harness Self-Improve

Discover repeatable, costly, error-prone, or context-heavy workflows in ZaoFu and productize them with concrete evidence. Default repository-facing summary is Chinese unless requested otherwise.

## Ground Rules

- Follow `AGENTS.md` and resolve `project.state_dir` from `zf.yaml` (never hard-code `.zf`, never write `events.jsonl`/`kanban.json`/`feature_list.json`/`session.yaml`/`role_sessions.yaml`).
- **Phase 1 is strictly read-only**: collect facts and stop for explicit approval before creating skills, docs, or backlogs (hooks/cron/daemon/provider/workflow edits always need separate explicit approval).
- Never embed secrets, API keys, tokens, or private transcripts (reference by path/date/task/event id). Edit `skills/` first. Sync only the developer mirrors in `skills/publication.json`.

## Phase 1: Read-Only Discovery

Consult [Method Evaluation](references/method-evaluation.md) when scoring actual skill impact, and [Epic Retrospective](references/epic-retrospective.md) for Epic/batch retrospectives (do not load both by default).
1. Bound time window/scope and inspect canonical truth (`AGENTS.md`, `zf.yaml`, `<state_dir>/events.jsonl`, `kanban.json`, `instructions/`, `projections/`, `skills/`, `docs/`, `backlogs/`, `tasks/`, `git log`/`status`). Provider logs are context, not truth.
2. Hunt repeat signals (>= 3 occurrences costing ~5+ min each with stable I/O): repeated manual fixes/prompts, recurring stuck/rework patterns, under-triggered existing skills (prefer tightening existing descriptions over new clones), scattered event evidence, or duplicate compatibility glue (`zf-find-simplifications` proposal-only).
3. Classify best asset type (`Extend existing`, `Skill`, `Backlog` under `backlogs/YYYY-MM-DD-HHMM-<slug>.md` with `> 状态: proposed`, `Manual doc`, `Design doc`, `CLI`/`Supervisor check` via backlog first, or `Skip` if weak).
4. Return shortlist table (`Rank | Workflow | Evidence | Frequency | Harness pain | Recommended asset | Expected metric improvement | Risk | Approval ask`) and stop for approval.

## Phase 2: Approved Implementation

Check dirty paths, update approved source, index and publication group together, then verify metadata and mirror parity. Follow the local batch rules for commits and status.

Use `scripts/eval-developer-skills.py` for paired language cases. Score description selection separately from behavior with a supplied body. Compare a frozen base to the candidate on identical cases. Track false activations and missed triggers, checks passed, input bytes, elapsed time and reported usage. Mark unknown costs explicitly.

For follow-up, run `scripts/eval-skill-inventory.py --config zf.yaml --state-dir <resolved-state-dir> --json` for comparable windows. Distinguish materialization, tool path mentions, confirmed reads and outcomes. Missing observations never justify removal. Keep anonymized aggregates and review regressions using the method evaluation reference.

How to test: ask "使用 zf-harness-self-improve 审计最近 ZaoFu workflow, 给出可产品化候选。"
