---
name: zf-harness-backlog-synthesis
description: "Use after design.critique.done verdict=approve to accept/merge arch candidate artifacts and synthesize the final task contract or plan/backlog artifacts (with 6 required_backlog_refs). Finalization is the orchestrator's exclusive job at stage backlog."
---

# ZaoFu Backlog Synthesis

Triggered when **orchestrator** observes `design.critique.done` (`verdict=approve`) on stage `design_critique`, transitioning into `backlog` (`workflow.dag.design_to_backlog_owner: orchestrator`). Arch proposals remain `draft`/`proposed` inputs until orchestrator synthesizes final task contracts or plan-only artifacts. See [Synthesis Examples](references/synthesis-examples.md) for JSON templates and commands.

## Rules & Boundaries

- Never write task contracts at `intake` (`user.message`), assume `arch.proposal.done` auto-populates kanban, or dispatch a writer without all **6 `required_backlog_refs`**.
- Never invent a `dev` stage on plan-only `zf.yaml`: validate (`zf spec validate/ingest`) and emit `artifact.manifest.published` (accepted `implementation_plan` + `backlog_plan`) instead of assigning writers or emitting `discriminator.passed`/`task.done`.

## 6 Required Backlog Refs & Inputs

Consume `user.message`, published arch `artifact.manifest.published` refs (`accepted`/`proposed`/`draft`; never `rejected`/`superseded`), `arch.proposal.done` (`summary`, `file_plan`, `test_plan`), `design.critique.done` (`verdict`, `risks`, `fix_items`), and current `kanban.json`. Populate every implementation task contract with:

| Field | Source |
|---|---|
| `spec_ref` | reviewed spec/sdd artifact path or `user.message.payload.spec_refs` |
| `plan_ref` | orchestrator-final plan artifact path |
| `tdd_ref` | reviewed tdd/test_plan path or `arch.proposal.done.payload.test_plan` |
| `critic_event_id` | `design.critique.done.id` |
| `critic_gate_ref` | verdict + key `fix_items` summary |
| `evidence_contract` | `{static, runtime}` checks combining arch `test_plan` and critic recommendations |

## Synthesis Steps

1. Query `arch.proposal.done` and `design.critique.done` for `task_id` via `zf events --type ... --last 50` (or `zf events trace`). Merge fragmented candidate docs into final artifacts and publish a manifest if needed.
2. Resolve `project.state_dir` through the active project context. Create a unique private temporary directory there for this attempt, set `contract_file` to its `contract.json`, and build the payload (`contract`, `source`, `reason`, `expected_authority_revision` from `zf kanban show <task_id>` or `""` for brand-new tasks; never `sprint_contract`).
3. Request CAS transition: `zf emit task.contract.change.requested --task "$task_id" --actor orchestrator --payload-file "$contract_file"`. Clean up only this temporary input after successful submission. Do not assign until `task.contract.revision.applied` lands.
4. Assign writer role(s) (`zf kanban assign`). Keep slices vertical (`behavior + source + tests` per task, disjoint write paths). Only split parallel fanout when >= 2 independent packages justify coordination; never cross-cut code vs tests.

## Multi-Task & Affinity Map Rules

Canonical `task_map.json` rules live in `zf-yoke-planner-role-context`. Additionally for legacy backlog fanout (`R25` / `affinity_stage_slots`):
- Exactly **one** assembly task (`root_owner_class=assembly`) runs root build + boot smoke and holds exclusive write ownership of root `package.json` / workspace manifest / `tsconfig*` / lockfiles (zero root paths in slice tasks) and registers every created `packages/*` package in workspace filters.
- Every task declares `task_id`, `affinity_tag`, `wave`, `depends_on`, `allowed_paths`, `exclusive_files` (disjoint), executable `verification`, `source_refs`, and `zf-yoke-dev-worker-role-context`.
- If `workflow.plan_approval_enabled=True`, emitting `task_map.ready` holds for `plan.approved`; re-emitting the same task set yields `plan.minting.suppressed` — emit a true semantic delta when replanning.
- On `task.contract.invalid`, inspect `errors`, refresh authority token, and re-emit rather than guessing.
