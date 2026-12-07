---
name: zf-workflow-synthesis
description: "Provider-neutral ZaoFu method for selecting IssueFlow, PrdFlow, RefactorFlow, or a registered Workflow from a confirmed Requirement and returning a short typed FlowSpec. Use only for Workflow Synthesis before Proposal compilation; do not decompose Tasks, edit zf.yaml, approve a Proposal, or start a Run."
---

# ZaoFu Workflow Synthesis

Select one registered flow family or controller from a confirmed Requirement and return a single `workflow-synthesis-result.v1` JSON object (no prose/fences) for Proposal compilation. See [Synthesis Shapes & Stage Teams](references/synthesis-shapes.md) for JSON layout and `stage_teams` / `plan_review` parameters. Never decompose Tasks, edit `zf.yaml`, approve, start, or invent templates.

## Inputs & Allowlists

Consume only the current request revision, immutable Requirement, controller catalog, adapter skill plan, registered roles/skills/profiles, and project constraints (all allowlists closed). Do not guess on `kind=auto` with ambiguous/questionable intent — return blocking `open_questions` (reuse existing valid results when unchanged; never fall back to keywords).

## Selection & Compilation Rules

1. **Clarify missing inputs first**: Emit blocking `open_questions` if objective, target/source root, acceptance criteria, or decision-critical constraint is absent.
2. **Choose one family**: `IssueFlow` (bounded fix), `PrdFlow` (product delivery), `RefactorFlow` (source-to-target parity), or catalog-registered generic `Workflow` (`bounded-agent-v1` supports `intent=bounded_execution`, `artifact_delivery`, distinct `executor_role`/`verifier_role`, disabled native subagents — never source edits).
3. **Controllers vs flow params**:
   - **Generic flow**: Output `lanes`, `strictness`, `pattern_id` (plus optional `task_pipeline: {profile, mode: shadow|blocking, impl_capacity, verify_capacity, max_active_task_pipelines}` with `lanes >= max capacity`).
   - **Full registered controller (e.g. V5)**: Output `parameters.controller_id` + `controller_digest` and `verification_commands` (never set `task_pipeline`, alter lanes, or paste YAML); compiler retains project/state/skills automatically. Accept confirmed chat Requirements backed by valid `task_input_binding` cleanly; explicit source files take priority.
4. **Bind exact registered capabilities**: Use `configured_role_skills` (under selected controllers) or configured allowlists (otherwise `allowed_skills` only means installed, never pre-wired). Note `direct-v1` `access=read_only` still checks `role_kind`/`permission_mode`; never emit unsupported `access=write_*`.
5. **Approval & Completion Fidelity**: On registered controllers, always set `parameters.approval_requirements = {"plan": "required|not_requested", "source_quotes": [...]}` faithfully from Requirement text (config Preview != Plan Approval). Pick `completion_profile` verbatim from `configured_completion_by_family` without softening `software_delivery` or inventing thresholds.
