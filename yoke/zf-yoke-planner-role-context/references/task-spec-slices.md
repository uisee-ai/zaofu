# From Product Spec to Verifiable Task Slices

## Slice Boundaries & Single Authoritative Body

- Define observable behavior, inputs/outputs, failure invariants, and write boundaries before slicing tasks.
- Put truly shared rules, schemas, and setup/teardown once in `## Shared Spec` (or `execution_spec.shared`); each task cites only the exact applicable clause IDs and states its own slice duties, exceptions, and verification boundary.
- When using `execution_spec` (`task-scoped-plan-input.v1`), put only the slice's spec in `tasks[].body.human_review.module_spec_markdown` — never paste the entire Plan into each task (even for single-task plans). Keep overview/journeys in `shared`; for CLI products, write input -> output/error journeys without inventing UI pages.
- When `execution_spec` is not used, author exact `## Task Spec: <exact task_id>` headings in the Plan Markdown (level-3+ headings belong to that slice). Keep commands, IDs, and paths verbatim in the confirmed requirement's language.

## Task Body Template

```markdown
## Task Spec: <exact task_id>
### Outcome & Boundary
Demonstrable deliverable, bound source clauses, and explicit adjacent non-goals.
### Source & Shared Contracts
Pinned source anchors; shared contract version, applicable clauses, and retrievable refs.
### Behavior & Failures
Pre-state/input -> action -> post-state; denial, failure invariants, and recovery.
### Wiring & Dependencies
Real entrypoint, prerequisite tasks (`blocked_by`), Task Map `allowed_paths`, and consumers.
### Acceptance & Early Feedback
Named scenarios -> slice ACs -> command IDs, verification owner/tier, entrypoint, and evidence path.
Separate independent Verify from downstream Candidate integration responsibilities.
### Decisions & Handoff
Related decision IDs, status, owner, closure point; revision delta and preserved behavior.
```

Compact simple tasks into a concise table/paragraphs while keeping every handoff element explicit. Audit consistency across `contract`, Task Map, and final serialized artifacts before submission.
