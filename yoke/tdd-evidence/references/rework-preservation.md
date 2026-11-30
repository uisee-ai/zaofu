# Preservation Checklist for Rework

When receiving a rework/recovery briefing, first read the current contract it binds, the full feedback, and the evidence.
Describe this round as “fixes + items to preserve + reverification scope” in the existing implementation summary/verification report.
Do not create another task contract, edit frozen requirements in place, or treat old passing results as passing this round.

| Item | Contents |
| --- | --- |
| Fix | Failed AC, reachable trigger, root cause, affected owner/path, minimal change |
| Preserve | Named behaviors that must still hold, source AC, original test/evidence references and versions |
| Reverify | Current target version, fix probes, potentially affected preserved behaviors, commands or receipts already approved for reuse |

Build the preservation checklist from the complete requirement_results, original acceptance criteria, and actual implementation; do not read only
failed_acceptance_ids. The existing rework-feedback.v1 fields summary, required_actions,
requirement_results, and evidence_refs can already carry this information; use fields allowed by the current wrapper.
Bind long-form content through an allowed sidecar; do not write runtime-state files directly as ordinary documents.

For example, when a failed transaction requires rollback, also preserve “the same key and request return the original result” and “permission denial has zero side effects.”
Do not fix the issue by removing idempotency, relaxing permissions, or deleting failing assertions. If fixing only one transaction owner,
do not rewrite unrelated leaves; if the root cause is a shared contract/planning error, submit the affected scope and a controlled replan recommendation.

If old evidence does not match this round's tree/revision/generation, or changes extend beyond its impact boundary, reverify against the current
candidate; reference a valid receipt when the current reuse policy permits. Existing Kernel/acceptance gates check the bindings.
Record missing old evidence as unknown; do not write “it passed before, so verification is unnecessary.”

Retain the erroneous states avoided in each round, the parts verified as correct, and the remaining failures. When existing budget/retry limits are reached,
hand back to the controlled recovery path; do not reset counts or roll back other tasks' work wholesale. Verify checks the preservation checklist item by item,
and Thin Judge consumes only accepted final evidence.
