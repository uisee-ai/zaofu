---
name: zf-workflow-start-planner
description: "Use when a ZaoFu operator, Kanban Agent, Channel member, or Coding Agent must classify a tracked Task, clarify missing workflow inputs, recommend one active workflow route, or create a durable workflow-start proposal through zf CLI. Do not use to bypass approval, invent workflow stages, or write runtime truth."
---

# ZaoFu Workflow Start Planner

Turn one tracked ZaoFu Task into an evidence-backed workflow route proposal. Semantic recommendation lives here; ZaoFu runtime owns route availability, catalog identity, approval, and execution. Consult [Start Planning Details](references/start-details.md) for intake/budget/controller nuances and [Routing Evaluation](references/routing-evaluation.md) only when evaluating this method.

## Hard Boundaries

- Read routes exclusively via `zf.yaml` / `zf workflow routes --task TASK-ID --format json`; use catalog `route_id` (never invent topologies, arbitrary `pattern_id`, or `workflow.yaml` files directly).
- Never mutate `events.jsonl`, `kanban.json`, session stores, or projections directly.
- A proposal is not execution authorization: never run `--apply` or access `ZF_WORKFLOW_ACTION_TOKEN` inside a provider session; only an authorized external operator applies the approved `proposal_event_id`.
- On `create-task` delivery proposals, use `execution_mode=workflow`, `prepare_workflow=true` (omitting legacy `workflow_plan`); bind explicit source constraints in `contract.constraints`, non-goals in `explicit_non_goals`, and acceptance in `acceptance_criteria`. Never fabricate answers or narrow PRD scope to match a template.

## 5-Dimension Workflow Launch Scale (L1 / L2 / L3 Routing)

Before proposing a workflow, evaluate all 5 objective dimensions so L1/L2 light work stays in Agent Threads (`webchat_thread`, never polluting `kanban.json`) and L3 chooses the right track:

1. **Interaction & Attendance**: interactive human-in-the-loop (seconds–minutes) -> stay **L1 Direct Solve**; multi-lens clarification/PRD -> **L2 Clarify**; unattended background or webhook/issue batch -> **L3 Workflow**.
2. **Independent Gate Need**: trivial/visual check in session -> **L1**; core logic needing independent Verify/Judge + `TESTED_SHA` -> **L3 Track 1 (`IssueFlow`)**; plan gate + milestone acceptance -> **L3 Track 3 (`PrdFlow`)**.
3. **Scope & Decomposition**: 1–2 files inline -> **L1**; single-module 1–3 files (bugfix or small `feat`) -> **L3 Track 1 (`IssueFlow`)**; cross-module >=3 dependent subtasks -> **L3 Track 3 (`PrdFlow`)**.
4. **Trunk Contention**: low contention -> **L1**; concurrent edits needing Landing Queue / conflict triage -> **L3**.
5. **Recovery & Metrics**: thread Checkpoint/Rewind sufficient -> **L1**; event-ledger resume, budget fuse, and per-PR metrics needed -> **L3**.

When an active L1 thread crosses into L3 mid-flight, escalate via `task-escalate-from-l1` so uncommitted edits snapshot cleanly and the L1 thread switches to read-only observer mode.

## Planning Steps

1. **Verify Task & Catalog**: Confirm tracked Task exists (propose `create-task` first if requested without one), then run `zf workflow routes --task TASK-ID --format json`. Already-selected explicit routes skip re-classification.
2. **Classify Semantically**: Map to `delivery` (issue/PRD/feature/refactor), `research` (evidence needed before decision), `review`, `planning`, or explicitly registered `general` routes (`Research` first when evidence is missing; `Delivery` when acceptance + verification are concrete; track-only needs no workflow options).
3. **Validate Parameters & Roots**: Populate `required_parameters` from confirmed facts (a doc `source_ref` never replaces repo `source_root`; Refactor requires disjoint frozen source copy vs target root). Ask at most 1 concise multiple-choice question (recommended first, no secrets) if a missing fact changes route or params.
4. **Select & Rank Capabilities**: Compare answer/track, single executor, and registered workflows using real scope, shared writes, independent verify responsibility, and budget feasibility (`direct-v1` `access=read_only` still checks `role_kind`/`permission_mode`; E0 shadow or un-qualified native delegation cannot be claimed ready). Prefer single-lane (`light` when catalog offers it cleanly) for bounded single-writer scopes; multi-lane only when independent surfaces justify coordination. Preserve owner-required `plan_review` (`none|targeted|full`) and `plan_approval`. When the PRD was already aligned in Channel/Kanban Agent and approved at PRD Preview with numbered `AC-xxx` criteria, `Non-Goals`, and `change_surface` (`library|api|ui|fullstack`), prefer `prd_readiness="approved"` (`plan_mode="task_map_only"`, `skip_scan=true`, `plan_review="none"`) so OA compiles `task_map` directly under Kernel mechanical gates and skips unnecessary UI `flow-discovery` on `library` surfaces.
5. **Propose & Report**:
   ```bash
   zf workflow start --task TASK-ID --route ROUTE-ID --objective "TASK-SPECIFIC OBJECTIVE" \
     --parameters-json '{"expected_output":"..."}' --propose --format json
   ```
   Report `task_id`, `route_id`, catalog topology/roles/expected outputs, rationale/tradeoffs, missing params/blockers, and `proposal_event_id` (never claim workflow started). Interactive preparation flows use `zf workflow prepare` / `zf workflow preview`.

How to test: create a temporary Task, run `zf workflow routes`, propose `research:fixed`, confirm zero `workflow.invoke.requested` events before operator `--apply`.
