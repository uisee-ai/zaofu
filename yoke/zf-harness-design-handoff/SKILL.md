---
name: zf-harness-design-handoff
description: "Use when you are arch about to emit arch.proposal.done OR critic about to emit design.critique.done. Defines the shared schema both sides agree on so orchestrator can synthesize the backlog (6 refs) at stage backlog without ambiguity."
---

# ZaoFu Design Handoff (`arch <-> critic <-> orchestrator`)

Adapter contract linking Stage `design` (`arch.proposal.done`) and `design_critique` (`design.critique.done` / `gate.failed`) to Stage `backlog` (`zf-harness-backlog-synthesis`) so orchestrator can assemble the 6 `required_backlog_refs` cleanly. See [Payload Examples](references/handoff-examples.md).

## Ref Channels (Do Not Mix)

- `artifact.manifest.published.artifact_refs` holds structured manifest objects (`kind/path/sha256/summary/status`); `arch.proposal.done`, `design.critique.done`, and gate events carry `artifact_refs` as a **string path list** only, linked via `artifact_manifest_event_id`.
- Arch-authored design/backlog docs carry `status=draft` or `proposed` (candidate inputs, not accepted runtime truth). Orchestrator finalizes and commits canonical contracts via `task.contract.change.requested`.

## Arch & Critic Contract Summary

- **Arch (`arch.proposal.done`)**: Emit `summary` (becomes `contract.behavior`), vertical-slice `file_plan` (`allowed_paths` input), `test_plan` / `verification_command`, `dispatch_id`, plus recommended `risks_and_clarifications`, `scope_compliance`, `evidence_refs`, `artifact_manifest_event_id`, and `artifact_refs`.
- **Critic (`design.critique.done` | `gate.failed`)**: Review fidelity to owner intent (flag silent narrowing as decision items) across five axes (`zf-yoke-test-evaluator-role-context`: Critical / must-fix -> `findings`/`fix_items`; omit Nits from machine rework). Use `design.critique.done` (`approve`/`reject`, including `{axis, severity, issue}` `findings` for schema-enforced runs) or `gate.failed` (`REJECT`/`SUSPEND` when escalating). Never emit obsolete `zaofu_gate` wrappers.
- **Orchestrator Stage 4 Extraction**: Pulls `spec_ref`, `plan_ref`, `tdd_ref`, `critic_event_id`, `critic_gate_ref`, and `evidence_contract` directly from those fields. If any required field is missing or arch v2 omits `previous_critique_event_id` references, re-dispatch arch/critic rather than fabricating values.

## Related Skills

- `zf-harness-backlog-synthesis` (stage backlog synthesis), `zf-yoke-critic-role-context` (review/gate boundary), `zf-yoke-orchestrator-role-context`, `zf-yoke-test-evaluator-role-context`.
