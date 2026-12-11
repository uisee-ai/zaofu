# Thin Epic, Task Refinement & Dependency Review

Use when refining a large multi-wave Epic before emitting executable tasks (see [Epic Plan Example](epic-plan-example.json)):

1. **Preserve future scope while refining ready tasks**: Keep deferred or unclarified clauses visible in `shared` (`unfulfilled_acceptance_ids`, `open_questions`) inside `task-scoped-plan-input.v1` (`execution_spec`) without turning partial epic drafts into a dispatchable `task-map.v1` or silently dropping `requirement_spec` obligations.
2. **Justify every split, edge, and parallel branch**: Split tasks only along clean single-writer vertical slices; justify every `blocked_by` edge by a real data/schema/interface dependency (avoid artificial serialization or unowned shared files).
3. **Inspect graph structure**: Review `plan-execution-review.graph` (`tasks_by_level`, `direct_dependencies`, `direct_dependents`, `longest_dependency_path`) and `planning_result` before submission so critical-path bottlenecks and circular/redundant dependencies are caught early.
