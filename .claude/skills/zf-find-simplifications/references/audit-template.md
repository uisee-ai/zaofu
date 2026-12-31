# Simplification Audit Template & Trigger Examples

## Output Shape (`simplification_audit.v1`)

```yaml
schema_version: simplification_audit.v1
mode: audit
target:
  repository: <path/name>
  commit: <sha>
  scope: [<bounded area>]
surveyed_areas: []
protected_seams: []
simplification_candidates:
  - id: SIM-001
    current_surface: []
    consumer_evidence: []
    proposal: <remove|coalesce|demote|replace>
    net_surface_delta: <concrete estimate>
    behavior_given_up: <explicit or none>
    risks: []
    verification_plan: []
rejected_candidates:
  - candidate: <idea>
    reason: <caller/seam/insufficient net deletion>
unknowns: []
apply_policy: proposal_only
```

Under an active ZaoFu task, publish via:
`uv run zf artifact manifest create --task "$TASK_ID" --role "$ROLE" --kind simplification_audit=/abs/path/audit.yaml --skill zf-find-simplifications --emit`

## Trigger Probes

- Audit proposal: `使用 zf-find-simplifications 审计最近反复修复的 runtime 模块，只输出提案。`
- App audit: `对这个由 ZaoFu 开发的 app 做简化审计，保留 PRD 行为。`
- Recent-diff refine: `精简我本轮刚修改的代码，保持行为不变并重跑原测试。`
