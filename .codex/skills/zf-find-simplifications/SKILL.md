---
name: zf-find-simplifications
description: "Use on demand to find evidence-backed simplifications in ZaoFu itself, in applications developed with ZaoFu, or in an Autoresearch simplify audit. Proves consumers and protected seams before proposing deletion, coalescing, demotion, or dependency replacement; output is proposal-only until separately approved."
stages: [impl, fix, discovery, scan, reflection]
tags: [simplification, architecture, autoresearch, maintenance]
dependencies: []
auto_inject: false
load_on_demand: true
---

# ZaoFu Find Simplifications

Reduce real maintenance surface with call-site proof, explicit behavior tradeoffs, and protected-seam compliance — never optimize for clever compression or blind line-count drops. See [Audit Template](references/audit-template.md) for the `simplification_audit.v1` schema and manifest publish command.

## Operating Modes

- **Audit mode (default when ambiguous)**: Read-only architectural/subsystem survey or Autoresearch `autoresearch.loop.requested(mode=simplify)` audit producing `apply_policy: proposal_only` (`simplification_audit.v1` output — never edits or applies directly).
- **Recent-Diff Refinement mode**: Only when the current task already authorizes edits; restrict strictly to owned `git diff -- <explicit paths>`, preserve all public contracts/errors/events/concurrency/defaults, simplify clarity without altering behavior (Fewer lines are not a success metric), and rerun focused tests (no edit is valid if already clear).

## Protected Boundaries & Scope

Read `AGENTS.md`, `CLAUDE.md`, target owner docs, and commit history first (`zf-cr` / `zf-harness-design-impl-game-review` for ZaoFu-wide audits):
- Respect `zf.yaml` as single control plane, Kernel vs `orchestrator` agent separation, and distinct EventLog/Store/Artifact/Projection ownership.
- On target apps, follow the app's owner contract over generic ZaoFu style preferences. Never auto-load on ordinary Impl/Verify runs or hijack an unrelated task into refactoring.

## Evidence-Led Search & Filtering

1. Partition references across runtime/API, dynamic/config dispatch, ops/CLI/compatibility, tests/docs, and unresolved callers before declaring anything dead.
2. Trace ownership/lifecycle edges and incident history (a seeming fallback may guard a real recovery seam).
3. Accept strong candidates: unused public symbols with zero dynamic callers, duplicate writable representations collapsible into projections, expired compatibility shims, over-abstracted local utils replaceable by stdlib, or tests preserving unshipped speculation.
4. Reject/defer weak ideas when net deletion (`removed complexity - replacement glue`) is low, dynamic callers are unverified, or complexity merely shifts into prose. Every candidate requires concrete file/line proof, counterargument, and focused verification (without active task, return report or `backlogs/` only on approval — never invoke `self-repair` for broad refactors).
