# Final Package Reconciliation

Produce one reproducible review verdict on the complete serialized package instead of piecemeal fixes.

## Reconciliation Order

1. **Identity & ports**: Match package refs/digests, `plan_artifact_ref`, `task_map_ref`, `source_index_ref`, and declared `plan_ports` against bound inputs.
2. **Coverage & decisions**: Reconcile `coverage_ledger`, `source_index`, `task_map.owner_decision_items` (checking `id`, `affected_task_ids`, blocking status), and `product_milestones` <-> `user_journeys`.
3. **Task/Matrix closure**: Cross-check `task_map`, `acceptance_matrix`, `test_matrix`, and `real_e2e_matrix` in both directions (IDs, verbatim commands, owners, tiers, `allowed_paths`, `verification_read_paths`).
4. **Final reading entry**: Verify human-facing specs (`tasks[].body.human_review.module_spec_markdown` or exact `## Task Spec: <task_id>` sections) have non-empty `content` matching the Task Map without hiding unresolved blockers.

## Single-Registration & Targeted Review

- **Register each root cause once**: Group cascading symptoms (e.g., one missing command ID causing 5 matrix mismatches) into a single finding in `plan_review` / `plan-rejected-review` with exact affected IDs and minimal repair delta.
- **Scoped vs full review (`full` | `targeted` | `none`)**: State `focus` and `reason` explicitly. On rework, verify every previously rejected finding and check downstream/shared-rule blast radius; never narrow `e2e` or full-package coverage without verified unchanged bindings.
- **Handoff test**: Confirm a fresh Impl or Verify worker with only the bound package can implement and verify every task without consulting Planner chat history.
