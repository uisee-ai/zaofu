# Shared Modules and Task Associations

When the input includes product capabilities, business modules, or shared technical boundaries that need separate explanation, output `modules` within the existing
`task-map.v1`. The Planner determines module boundaries based on confirmed requirements, design, and repository
facts; do not mechanically group by Agent, Provider, Workflow stage, or directory name.

```json
{
  "modules": [
    {
      "module_id": "MOD-ACCOUNT",
      "title": "Accounts and Permissions",
      "parent_module_id": "",
      "goal_claim_ids": ["REQ-ACCOUNT"],
      "task_ids": ["TASK-SHARED", "TASK-ACCOUNT"],
      "source_refs": ["docs/prd.md#account"],
      "design_refs": ["docs/design.md#account"]
    }
  ]
}
```

- `module_id` remains stable across plan revisions; `parent_module_id` is optional, and the hierarchy must be acyclic.
- `task_ids` references tasks in the current Task Map; shared tasks may be referenced by multiple modules but are defined only once.
- `goal_claim_ids` references requirement clauses; `source_refs`/`design_refs` bind to actual sources. Do not fabricate documents.
- For both initial planning and replanning, first read the bound requirements / Goal Claim Set and reuse its stable clause IDs and complete clauses; do not replace the original requirements denominator with self-named synonymous goals. New subclauses must retain explicit relationships to the original clauses.
- Check module / Task coverage of the original clauses; retain clauses with no assigned tasks and explicitly identify the gaps.
- Preserve the original semantics of existing Tasks' `phase`, `plan_section`, and `blocked_by`; modules do not change dispatch.
- Simple tasks may omit modules when no reasonable decomposition exists. The graph must explicitly show that modules were not provided and must not imply complete coverage.
- Provide the readable body text of the PRD, design, and plan through existing Plan Artifact Ports for full preview,
  referenced discussion, and controlled revision; accepted documents in an active run must not be overwritten in place.

Graph generation requires explicit relationships and verifiable artifacts; Agents need not output Mermaid, coordinates, or frontend components.
Shared code handles graph layout, status projection, and live refresh.
