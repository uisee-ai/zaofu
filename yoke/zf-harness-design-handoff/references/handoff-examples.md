# Design Handoff Payload Examples

## Arch Schema (`arch.proposal.done`)

Required: `summary`, `file_plan`, `test_plan` (`framework`, `location`, `cases`, `min_required`) or `verification_command`, `dispatch_id`. Optional: `risks_and_clarifications`, `scope_compliance`, `evidence_refs`, `artifact_manifest_event_id`, `artifact_refs` (string paths only).

```json
{
  "summary": "<one-sentence behavior statement>",
  "file_plan": ["packages/foo/src/bar.ts", "test/unit/foo/bar.test.ts"],
  "test_plan": {"framework": "vitest", "location": "test/unit/foo/bar.test.ts", "cases": ["happy_path"], "min_required": 1},
  "verification_command": "pnpm exec vitest run test/unit/foo/bar.test.ts",
  "evidence_refs": ["packages/foo/package.json"],
  "artifact_manifest_event_id": "evt-...",
  "artifact_refs": ["docs/plans/foo-implementation-plan.md"],
  "dispatch_id": "<from briefing>"
}
```

## Critic Approve / Reject (`design.critique.done` or `gate.failed`)

- Approve: `verdict: "approve"`, `summary`, `risks: []`, `fix_items: []`, `evidence_refs`, `dispatch_id`.
- Reject (`design.critique.done`): `verdict: "reject"`, `summary`, `risks`, `fix_items`, structured `findings` (`[{"axis": "correctness|architecture|...", "severity": "low|medium|high|critical", "issue": "..."}]` when graded schema applies), `evidence_refs`, `next_action`, `dispatch_id`. Use `gate.failed` (`verdict: "REJECT" | "SUSPEND"`) when blocking/escalating (`SUSPEND` for external human blockers). Do not emit legacy `zaofu_gate` wrappers.
