# Human-Reviewable Plan & Scenario Spec

Applies to Planner authoring and Critic review. Agents own semantic judgments; UI projects the same versioned package and Kernel validates identity, digests, partitions, and refs. Always inspect the actual bound source text first (following `zf-document-reading` discipline) before trusting projected review fields.

## Four-Layer Reading Order

1. **Approval Overview**: Users/problem, delivery goal, in-scope vs non-goals, conditional extensions, milestone demos, and open decisions (approving a Plan neither closes open questions nor proves verification).
2. **Module Specs**: Entry points, fields/enums/derived values, actions & permissions, state transitions, happy/failure branches, related resources, and exact source anchors. Never substitute "implement full doc" for explicit criteria or guess unresolved choices.
3. **User Journeys & Acceptance**: Cross-module flows, conditional/rework/failure states, and atomic Given/When/Then scenarios bound to canonical AC IDs, command IDs, source clauses, and earliest verification owner (`task_verify`, named successor, `candidate_verify`, or `human`).
4. **Engineering Appendix**: Task Map, dependency DAG, paths, commands, environment protocol, and review history (keep only current decisions & impact in prose; put revision timelines in appendix). Wrap file paths, commands, and identifiers in backticks (e.g. `` `tests/__init__.py` ``).

## Existing `execution_spec` Authoring Convention

Use either the structured `task-scoped-plan-input.v1` layout below (never add reading fields at top level; `tasks` must be an array, never a `{task_id: ...}` map) or exact `## Shared Spec` + `## Task Spec: <exact task_id>` headings in the Plan Markdown.

```json
{
  "schema_version": "task-scoped-plan-input.v1",
  "shared": {
    "human_review": {
      "overview_markdown": "## 交付目标\n用户、范围、条件扩展与本次审批边界。",
      "journeys_markdown": "## 核心业务流程\n按用户动作描述正常、拒绝、修正与恢复。"
    }
  },
  "tasks": [{
    "task_id": "T-STOCK",
    "body": {
      "human_review": {
        "module_spec_markdown": "## 库存修正\n列出入口、字段、权限、状态及异常；引用来源和既有 AC。",
        "scenarios": [{
          "id": "SC-STOCK-DELTA",
          "title": "修正只结算差额",
          "source_refs": ["docs/prd/product.md#stock-correction"],
          "acceptance_ids": ["AC-STOCK-DELTA"],
          "command_ids": ["VC-STOCK-RUNTIME"],
          "given": "已记录消耗3件，当前可用库存10件，操作者具备修正权限。",
          "when": "将目标消耗改成5件，并使用同一幂等键重试同一请求。",
          "then": "首次库存变为8件、消耗变为5件；重试仍为8件且不新增扣减记录。"
        }]
      }
    }
  }]
}
```

- Keep all existing task `body` fields intact; never move security/integration obligations out of `shared` into unbound UI-only files.
- Reconcile decisions using `affected_task_ids` on decisions or `decision_ids`/`prerequisite_decision_ids` on tasks (`affected_tasks` is not a consumer contract).

## Clause Coverage, TDD & Critic Checks

- Map `source clause -> observable behavior -> AC -> producer task -> command/scenario`. Write concrete Given (actor, permission, state), When (real action), Then (observable UI/API/DB outcome) covering normal, auth-denied, boundary, idempotent retry, and atomic rollback paths.
- Keep planning distinct from execution: declare test cases and earliest verification owners, never fabricate RED/GREEN logs, screenshots, or verdicts at plan time.
- **Critic verification**: Reconcile reading fields directly against frozen inputs and [Review Ports](review-ports.md):
  - Pages/forms retain all producer/integration tasks in `task_ids`; track reference asset ID, design status, impl status, and visual verification status separately.
  - Scenarios resolve `source_ids` uniquely in same-version `source_index` (or carry explicit `source_refs`) and bind valid AC + command IDs; reuse `test_matrix.tests[]` / `formal_acceptance_scenarios` instead of inventing duplicate lists.
  - Every decision mentioned in prose must appear by ID in `task_map.owner_decision_items` (`pending_validation` != authorized; `proposed` != confirmed; reconcile ID sets before comparing statuses).
  - Never report "100% coverage" without field-level inspection; `covered` means assigned, and `NOT_RUN` stays unrun. Admitted artifacts change only via controlled revisions, never in-place edits.
