---
name: zf-plan-execution-readiness
description: "Pre-submit readiness check for Planner/Critic: clause-level acceptance responsibility, slice demonstrability, stage integration, and decision registers."
stages: [plan, replan, critic]
tags: [planning, acceptance, slicing]
dependencies: [zf-requirement-reconciliation]
auto_inject: false
load_on_demand: true
---

# Plan Execution Readiness

Convert confirmed requirements into an executable Plan without inventing a new
task schema, mutating runtime state, or replacing Kernel mechanical gates.

## References (load only what matches the current scope)

- **Review scope**: [Review Scope](references/review-scope.md) (first targeted vs full vs incremental review; never expand a targeted review into full-suite rereads).
- **Slice specs & integration**: [Task Spec Slices](references/task-spec-slices.md) · [Execution Route](references/execution-route.md) · [Execution Consistency](references/execution-consistency.md) · [Final Package Review](references/final-package-review.md).
- **Large / complex plans**: [Epic Refinement](references/epic-refinement.md) (`epic-plan-example.json`) · [Bounded Spike](references/bounded-spike.md) · [Cross-Domain Obligations](references/cross-domain-obligations.md) · [Early Feedback](references/early-feedback.md) · [Task Input Continuity](references/task-input-continuity.md).
- **Design, human review & revisions**: [Design Research Handoff](references/design-research-handoff.md) · [Spec Design Readiness](references/spec-design-readiness.md) · [Human Review](references/human-review.md) · [Spec Revision Review](references/spec-revision-review.md) · [Delivery Validation](references/delivery-validation.md) · [Usage & Budget](references/usage-budget.md).

## Core Readiness Checks

1. **Authority reconciliation & clause mapping**: Load `zf-requirement-reconciliation`
   and inspect every mandatory clause (not just top-level headings): trace
   `source -> observable behavior -> owning producer -> verification owner/tier/command -> earliest verifiable stage`.
   Keep `covered` / `explicit_non_goal` / `pending_decision` / `out_of_scope`
   dispositions grounded in section anchors; high-risk flows (auth, atomic writes,
   concurrency, delete/recovery) require concrete failure invariants at plan time.
2. **Vertical slices & stage integration**: Every slice must be independently
   demonstrable through a real entrypoint with single-writer path ownership and
   real `blocked_by` edges (never horizontal code-only or test-only waves, nor
   splitting one atomic transaction across writers).
3. **Executable verification & E2E bindings**: Separate pre-implementation plan
   readiness from future runtime evidence. Bind canonical `validation.commands`
   (repo-root runnable after JSON/YAML decoding; `real_e2e_matrix` wired to real
   CLI/service/browser runners, not unit tests alone). For multi-reader candidates
   or `host_verification_commands`, match `producer_paths`, `candidate_reader_assignments`,
   and `rolling_smoke_command_ids`.
4. **Preflight comparisons & `plan_review_dispositions`**: When `plan-execution-review`
   reports `execution_comparisons` (`before_rework`, `entry_mode`, `initial_readonly_verify`,
   `unbound_candidate_command_ids`), verify each fact against raw authority and
   frozen candidates, emitting typed `execution_assessments` (`no_repair` |
   `repair_required` | `needs_clarification`) bound to `$.execution_comparisons.<name>.facts`.
5. **Counterexample & revision check**: Test high-risk/cross-domain ACs for
   loopholes (*"can a slice pass its local check while violating the requirement?"*)
   against real authority (`tests/fixtures/plan-counterexamples/cases.json`). On
   replan, verify `## 本次变更` diffs, invalidated approvals, preserved completed
   work, and exact `{ref, sha256}` evidence refs (never cite unpersisted stdout).
