# Minimal Complete Scenario Set

## Establish a Single Canonical Body Before Generation

Avoid combinatorial bloat in `test_matrix.tests[]` and `source_index.traceability[]` while preserving full semantic coverage:

1. **Deduplicate canonical text**: Define each requirement/AC statement once in the authoritative spec/matrix and reference it by ID across `tasks[]`, `test_matrix.tests[]`, and `stage_projections` — never copy full AC prose into every parameterized scenario.
2. **Cover distinct failure classes first**: Prioritize unique behavioral outcomes, boundaries, auth denials (e.g. `HTTP 403`, `nonzero CLI exit`), empty/missing inputs (e.g. `body: []`), concurrency/idempotency, and verification responsibilities (`given`/`when`/`then`, `expected_result`).
3. **Collapse equivalent parameters**: Merge inputs proven behaviorally equivalent into one representative scenario with a compact `parameter_coverage` summary (never drop an edge case that triggers a different branch or failure mode).
4. **Avoid artificial padding or shrinkage**: Never add redundant scenarios to inflate counts or omit distinct negative paths to hit a word-count target.
5. **Inspect bloat when present**: Use `scripts/inspect_representation.py <test_matrix.json> --source-index <source_index.json>` (if available) to flag duplicated prose or bloated `extra` projections before submission.
