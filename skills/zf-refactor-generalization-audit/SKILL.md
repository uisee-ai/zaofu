---
name: zf-refactor-generalization-audit
description: "ZaoFu refactor portability audit for Claude or Codex. Use before starting or restarting a Hermes/xx-agent/project refactor, or when asked whether recent refactor bugs, fixes, backlogs, or commits are generic enough to reuse in another agent/project refactor. Reviews completed backlogs, commits, tests, zf.yaml, and target project constraints to decide reusable harness capabilities and required preflight adaptations."
---

# ZaoFu Refactor Generalization Audit

Assess whether fixes from a prior refactor belong in reusable ZaoFu harness infrastructure or target-project adapters, and output a launch preflight checklist. Default repository-facing report is Chinese unless requested otherwise.

## Ground Rules & Inputs

- Read-only audit (`AGENTS.md`, `zf.yaml`, `project.state_dir`; never mutate runtime truth or turn proposed runtime fixes into unapproved code edits).
- Rely on committed evidence (`tasks/done/*.md`, commit hashes/diffs, `git show --stat`, focused tests, runtime events); dirty trees are context only.

## Audit Workflow

1. **Bound Scope & Evidence**: Record target repo/config/branch/`state_dir`/backend; audit recent `tasks/done/*.md` (bug class, fix commit, test proof) and commit stats before opening full diffs.
2. **Classify Genericity**:
   - **Generic harness** (`src/zf/core|runtime|cli|autoresearch|web`): config-driven with repo-neutral tests.
   - **Needs adaptation**: differs by event name (`dev.build.done` vs controller `impl.child.completed` — both accepted cleanly via `_requires_task_ref_for_progress_event`/`TERMINAL_SUCCESS_EVENTS`), dirty policy, provider, stage names, or validation commands.
   - **Project-specific**: repo-specific paths, manual state repairs, or one-off fixes.
3. **Target Preflight Checklist (`zf.yaml` + launch readiness)**:
   - `zf validate --cold-start` passes on isolated `state_dir`; artifacts (`scan`, `plan`, `task_map`, `verify`, `judge`) persist to disk.
   - Root scaffold ownership (`workspace_root_owner_required=true`) declared ONLY when modifying/testing root config (`package.json`, `pyproject.toml`, etc.) — omit on local patches without inventing root ownership.
   - `diagnostician` + `diagnosis.requested` reader wired when stalled convergence loops require Tier-2 `diagnosis.completed` (`no-dead-end`).
   - Verify/Judge reader stages bind explicit `target_ref` (avoid baseline-tree audits & `fanout.child.workdir_mismatch`) and account for `fanout.retrigger.suppressed` (`no_delta_since_failure`).
   - Unattended continuation spines verified (`run.goal.*` + `quiescent.*` + `task.attempt.*` / `task.rework.continuation_injected`), `autoresearch` budget/repair policy explicit, Web projections read-only.
4. **Output Decision**: Lead with `GO | GO_WITH_ADAPTATION | STOP`, table (`Bug/fix class | Evidence | Genericity | Target adaptation needed | Next action`), preflight checklist, risks, backlog/skill proposals, and exact commands run.

How to test: ask "使用 zf-refactor-generalization-audit 审核最近两天 refactor bug，判断能否复用到新的 xx-agent 重构，并给出 preflight 检查。"
