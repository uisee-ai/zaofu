# Backlog Synthesis Examples & Procedures

## Reading Events & Building `contract.json`

```bash
pick() { zf events --type "$1" --last 50 | python3 -c "
import sys, json
for l in reversed(sys.stdin.readlines()):
    if l.strip() and json.loads(l).get('task_id') == '$task_id':
        print(l.rstrip()); break"; }
arch_event=$(pick arch.proposal.done)
critic_event=$(pick design.critique.done)
```

```python
import json
contract = {
    "contract": {
        "behavior": "<arch.summary>",
        "scope": ["packages/state/src/run-state-machine.ts", "test/unit/state/run-state-machine.test.ts"],
        "verification": "pnpm exec vitest run test/unit/state/run-state-machine.test.ts && pnpm tsc -b --noEmit",
        "verification_tiers": ["static", "runtime"],
        "acceptance": "1) ... (critic fixes applied)",
        "exclusions": ["do not modify pnpm-lock.yaml"],
        "owner_role": "<implementation-role-from-zf.yaml>",
        "handoff_artifacts": ["packages/state/src/run-state-machine.ts"],
        "spec_ref": "docs/specs/phase-1/runtime-foundation.md",
        "plan_ref": "docs/plans/run-state-machine-plan.md",
        "tdd_ref": "docs/plans/run-state-machine-tdd.md",
        "critic_event_id": "evt-5f58a46b90c3",
        "critic_gate_ref": "approve: fixes applied",
        "evidence_contract": {"static": "pnpm tsc -b --noEmit", "runtime": "pnpm vitest run ..."},
    },
    "expected_authority_revision": "",  # empty only on new Task; else from `zf kanban show <task_id>`
    "source": "orchestrator_backlog_synthesis",
    "reason": "critic-approved backlog synthesis",
}
open(".zf/tmp/contract.json", "w", encoding="utf-8").write(json.dumps(contract, ensure_ascii=False))
```

Emit via:
`zf emit task.contract.change.requested --task "$task_id" --actor orchestrator --payload-file .zf/tmp/contract.json`

## Plan-Only Topology Manifest

```bash
zf spec validate --strict "$backlog_path"
zf spec ingest --dry-run "$backlog_path"
zf artifact manifest create --task "$task_id" --role orchestrator --status accepted \
  --kind implementation_plan="$plan_path" --kind backlog_plan="$backlog_path" \
  --output .zf/tmp/final-manifest.json
zf emit artifact.manifest.published --task "$task_id" --payload-file .zf/tmp/final-manifest.json
```

## Fanout Sub-Task Procedure

Only fanout if touching >= 2 independent packages (shared files unblocked) and expected work >= 30 min/slice:

```bash
sub_task_1=$(zf kanban add "$feature_id" "Subtask: package-A stub" --id-only)
sub_task_2=$(zf kanban add "$feature_id" "Subtask: package-B stub" --id-only)
zf kanban assign "$sub_task_1" <implementation-role-from-zf.yaml>
zf kanban assign "$sub_task_2" <implementation-role-from-zf.yaml>
```
