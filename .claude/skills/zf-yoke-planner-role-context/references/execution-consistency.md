# Execution Consistency Check

Before submitting or approving a Plan Package, trace every mandatory behavior end-to-end:
`source/AC -> action -> producer_task_id -> prerequisite path -> command_id -> owner/tier -> earliest execution_stage`.

1. **Producer by real action**: Assign each requirement to the task whose `allowed_paths` actually write its code/tests (`src/a/`, `tests/a/`). Check runtime execution view via `zf plan inspect-execution --config zf.yaml --task-map <final-file> --flow-kind <kind>` when available, inspecting `plan-execution-review.verification.task_requirements`, `required_by_verification_owner`, `initial_readonly_verify`, and `rolling_smoke_policy` (`rolling_smoke=true` / `rolling_smoke_command_ids`).
2. **Permissions carry action + state**: Never write generic "RBAC works" criteria. Bind actor role, concrete action, target resource state, and observable denial/error code.
3. **Separate slice TDD from Candidate Verify**: Slice tests verify owned behavior (`task_verify`) without mocking away the unit under test; cross-task wiring and end-to-end journeys run under `candidate_verify` after integration. Keep `test_matrix` and `plan_ports` / `required_plan_ports` consistent.
4. **Mutations & corrections are atomic transactions**: Reversals, deltas, retries, and idempotent replays must state pre-state, delta calculation, concurrency/uniqueness constraints, and rollback invariants.
5. **Same-version decisions & specs**: Every referenced decision, spec revision, and `semantic_input_refs` entry must match the current package `{logical_name, ref, sha256}`. Reject stale/superseded assumptions or unpinned baselines.
6. **Serialization & evidence handoff**: Validate exact serialized JSON/CLI payloads (not draft prose), explicit `evidence_refs` / `artifact_refs` paths (e.g. `artifacts/verification/<task>/commands.log`), and clean input parsing (e.g. strict numeric parsing vs permissive `Number`/`0x10` coercion when contracts require strict decimals).
7. **Execution stages in the DAG**: Encode real build/schema/interface dependencies in `blocked_by` — never rely on prose ordering or implicit wave timing.

## Minimal Counterexample Checks

- Does any task claim an AC whose implementation lives in another task's `allowed_paths`?
- Does any `task_verify` AC depend solely on a `candidate_verify` command?
- Does any command read an unowned file missing from sibling scopes and top-level `verification_read_paths`?
- Would a retry, invalid input, or unauthorized caller silently mutate state?
