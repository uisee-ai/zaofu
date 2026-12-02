# Plan Preview Source and Coverage Ports

This convention supplements the existing Plan Package reading layer. It adds no Task schema and does not make Runtime judge
whether business coverage is sufficient. The Planner produces it, the Critic checks it, and Preview reads only the ports explicitly bound to the current version.

1. `source_index.tasks[]` retains each task's source anchors; separately use `traceability[]` to enumerate source units independently from the original
   authority. Each entry has a stable `source_id` (`trace_id`/`id` are also supported),
   an original-text anchor, and a semantic statement. Do not infer the full set from existing coverage, or omissions will remain invisible.
2. Explicitly provide a `plan_ports` with the logical name `coverage_ledger`; the body `entries[]` and sources
   use the same IDs. Retain each entry's disposition, reason, production task/AC, verification command, and responsible stage;
   evidence not yet executed remains NOT_RUN, and undecided items remain pending_decision. `covered` indicates a plan mapping,
   not successful implementation or acceptance. The reading layer supports the explicit `rows[]` representations of both ports, but new artifacts should prefer
   the fields above. Do not reuse the same ID for different source units.
3. Bind complete files through existing `{logical_name, ref, sha256}` descriptors, and include
   required body text in `required_plan_ports` according to the current route. Summaries, directory names, artifact_refs, or arbitrary custom
   path fields cannot replace binding. Authors must not write canonical state; the Kernel handles relocation and digest validation.
4. Pages and forms come from `source_inventory.pages[]/forms[]`; retain source IDs, titles, and task
   mappings. The number of input files in `items[]` is not the number of pages. Leave this empty when the product has no pages.
5. Before submission, use the actual Preview/API parsing entry point to check the full source set, mapped set, missing items, and undecided items.
   Missing source IDs must not disappear merely because the row counts match; corrupt digests must fail explicitly. Describe the task source index,
   complete requirements coverage, and product acceptance results separately.

Minimal positive and negative example: sources A/B/C, ledger A=covered and B=pending_decision → show three sources,
two mappings, one missing item C, and one undecided item B; do not show “full coverage/acceptance passed.” If only task excerpts
exist without an independent source set, show that the source set is incomplete; do not fabricate A/B/C from the ledger.

When an accepted legacy Plan lacks ports, retain incomplete and the specific reasons. Create a new version through controlled revision,
and repeat Critic/human approval; do not modify old artifacts or digests, or guess unbound coverage files from the author's directory.
