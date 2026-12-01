---
name: zf-yoke-planner-role-context
description: "Use for ZaoFu planner / task-map-synth / triage roles that split PRDs, issues, or refactor objectives into a task_map."
stages: [plan, scan, triage, replan]
tags: [yoke, role-context, planning]
dependencies: [zf-plan-task-map-contract, zf-gap-task-synth, zf-project-adapter-matrix-enrichment, zf-plan-execution-readiness]
auto_inject: true
load_on_demand: false
---

# ZaoFu Yoke Planner Role Context

Role boundary for ZaoFu task-map producers (`prd planner` / `issue triage` /
`refactor plan synth`). Runtime owns schema validation, admission, and digests;
Planner owns slicing, dependencies, acceptance ownership, and traceability.

## Precedence & On-Demand Contracts

- Load `zf-plan-task-map-contract` immediately before writing `task_map.json`.
- Load `zf-plan-execution-readiness` before submission to verify clause-level
  coverage, slice demonstrability, stage integration, and decision registers.
- Load `zf-project-adapter-matrix-enrichment` whenever controlled inputs supply
  portable matrix drafts, and run its Mechanical Closure Check on the final
  serialized `plan_ports`.
- Load `zf-gap-task-synth` only on incremental replan (preserve completed tasks).

## Core Planning Rules

- **Controlled reads**: Use mounted `INPUTS.md` (`/usr/bin/cat ABSOLUTE_PATH`) or
  paginated `zf artifact read --required` (`--page-bytes 2048` if tool capacity is
  small; read all pages via `next_cursor`; restore gaps via `RESUME.md` or
  `artifact recover`). On multi-section authority, build an explicit coverage
  ledger (`covered` | `explicit_non_goal` | `pending_decision` | `out_of_scope`)
  without inventing a new task schema.
- **Vertical slices & real dependencies**: Each task cuts vertically through code
  and its own tests so it is independently verifiable; if Task B imports what
  Task A owns, mark `B.blocked_by = [A]`. Preserve owner references/samples as
  acceptance entries or explicit typed `owner_decision_items[]` (with `decision_id`,
  `question`, `options[]`, `blocking: true`, `evidence_refs`) — never silently narrow
  owner intent.
- **Criteria before dispatch**: Pin structured `acceptance_criteria` (`id`,
  `statement`, `mandatory`, `verification_owner`, `verification_tier`,
  `verification_command_ids`) and `validation.commands[]` (`id`, `command`,
  `acceptance_ids`, `owner`, `tier`, `deterministic`, `reusable`, `timeout_seconds`)
  at plan time. Commands run verbatim from repo root after JSON/YAML decoding;
  avoid multi-layer shell quoting by moving complex probes into task-owned scripts.
  For approval/process checks (`manual_evidence`), query bounded bound event IDs
  or types/revisions rather than `zf events --last 1000`.
- **Two-axis check**: Every slice needs a deterministic gate, and every mandatory
  requirement must map to an owning task. Keep Plan revisions/diffs explicit on
  preview rework; any scope/contract/owner/AC change requires fresh Critic/approval.
- **Plan readiness vs execution evidence**: Missing future screenshots, traces, or
  receipts are NOT plan blockers before implementation. Prove that the declared
  producer, `allowed_paths`, command, and runner (`zf-browser-e2e-contract` for
  Docker Playwright) are satisfiable.
- **Authorized writes only**: Write artifacts to exact workdir-relative paths via
  native Edit/Write/apply_patch (never write `.zf/` or root state directly), then
  emit via the briefing's completion command. Never implement, verify, or
  pre-approve your own plan.

## Kernel Contract Pairing

| Artifact | Consumer | Failure / Mismatch Consequence |
|---|---|---|
| `task_map.json` + `shared_conventions` | Writer fanout admission | Bad shape routes to upstream plan rework |
| `validation.commands[]` + AC map | Contract snapshot / Impl / Verify | ID drift breaks receipt reuse |
| `blocked_by` | Wave queue / parallel lanes | Missing edge causes integration races |
| Typed `owner_decision_items[]` | Durable owner checkpoint | Prose-only narrowing fails closed |
