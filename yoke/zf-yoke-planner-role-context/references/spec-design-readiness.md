# Product Spec, Technical Design & Batch Implementation Boundary

Separate three distinct readiness layers when authoring `derived_plan_full` packages:

1. **Product Spec (business-reviewable)**: States users, workflows, rules, edge/failure behavior, in-scope vs explicit non-goals, and acceptance criteria in domain language so a product owner can approve scope independently without reading code internals.
2. **Technical Design (just-in-time contract)**: Details only the schemas, APIs, storage boundaries, state machines, and integration contracts consumed by the current batch — avoid speculative design for unscheduled future waves.
3. **Batch Boundary & Open Items**:
   - Distinguish `blocking: true` owner decisions (must close before affected slice execution) from `blocking: false` / deferred choices (must not stall unrelated ready tasks).
   - `covered` means assigned to an executable task + verification owner; it never proves design approval or test execution.

## Critic Adjudication

- Judge product completeness, technical feasibility, and verification readiness separately with concrete evidence for each.
- Reject for missing mandatory clauses, broken cross-module contracts, or untestable criteria — not because future runtime evidence has not been generated yet.
