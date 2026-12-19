# Plan Preview Source and Coverage Ports

Bind review and preview artifacts through canonical `plan_ports` (`{logical_name, ref, sha256}`) and list every consumer-required port in `required_plan_ports`:

- **`source_index`**: Maps `source_index.tasks[]` (and optional `traceability[]` with stable `trace_id` / `source_id`) to exact source anchors and excerpts.
- **`coverage_ledger`**: Records every mandatory source item (`entries[]` / `rows[]` / `items[]` keyed by `id` / `source_id`) with explicit disposition (`covered` | `explicit_non_goal` | `pending_decision` | `out_of_scope`), mapped task/AC IDs, and rationale.
- **`source_inventory`**: Lists all bound inputs and visual assets (`source_inventory.pages[]/forms[]`, empty lists `[]` when non-visual) so Preview and Critic verify the full source universe against the same frozen snapshot.

Never mark an unmapped source as `covered` or rely on local unreferenced files outside bound `plan_ports`.
