# Decision Map Sidecar, Input Slice Reconciliation & Local Sources

## Decision Map Sidecar (Optional)

Absorbed from `zf-decision-map-replan`. During plan and replan, optionally
capture fog-of-war in a decision map: why the plan is shaped the way it is,
what remains unknown, and which probes or replan triggers matter. It is
evidence/context for humans and the orchestrator, never the dispatch
contract — `task_map.json` (this skill) stays the only dispatch contract.

Hard rules:

- Do not create a second task schema.
- Do not set kanban status from a decision map; kanban transitions flow from
  events and kernel APIs only.
- Do not treat provider transcript as decision truth.
- Do not erase rejected options without source refs; repeated debate is a
  long-horizon cost.
- If a blocker changes task dependencies, route the change through the
  canonical replan channel below rather than encoding dependencies only in
  this artifact.

Write a markdown artifact for human review (it belongs to this skill's Human
layer output) and, when useful, a JSON sidecar. `zf.decision_map.v1` and
`decision_map_ref` are skill-owned conventions — no kernel component validates
or consumes them:

```json
{
  "schema_version": "zf.decision_map.v1",
  "work_id": "cangjie-agent-plan",
  "source_refs": ["docs/research/openclaw.md", "docs/research/hermes.md"],
  "knowns": [
    {
      "id": "K-001",
      "statement": "The product requires a GA core plus vertical data-agent capabilities.",
      "source_refs": ["docs/research/product-baseline.md"]
    }
  ],
  "unknowns": [
    {
      "id": "U-001",
      "question": "Which plugin boundary is stable enough for phase 1?",
      "owner_hint": "arch|research|operator",
      "resolution_path": "research|prototype|user_decision"
    }
  ],
  "decisions": [
    {
      "id": "D-001",
      "decision": "Use a thin kernel and skill-driven artifact contracts first.",
      "rationale": "Keeps runtime deterministic while improving agent output quality.",
      "source_refs": ["docs/design/62-plan-artifact-adapter-task-map-synthesis.md"]
    }
  ],
  "rejected_options": [
    {
      "id": "R-001",
      "option": "Put all claim reasoning into kernel enforcement immediately.",
      "reason": "Too thick for the current kernel boundary.",
      "source_refs": ["docs/design/23-kanban-runtime-projection-boundary.md"]
    }
  ],
  "blockers": [
    {
      "id": "B-001",
      "description": "Need source freshness before finalizing competitive assumptions.",
      "owner_hint": "research",
      "severity": "low|medium|high|blocking"
    }
  ],
  "probes": [
    {
      "id": "P-001",
      "question": "Can the current task-map be split into independent vertical slices?",
      "expected_evidence": ["task_map.json", "source_index.json"]
    }
  ],
  "replan_triggers": [
    {
      "trigger": "critical unknown resolved differently than assumed",
      "expected_action": "file a goal-gap-plan.v1 amendment via the canonical replan channel"
    }
  ]
}
```

Canonical replan channel: a decision map explains a replan; it does not
execute one. The productized path is a `goal-gap-plan.v1` artifact plus the
`task_map.amend.requested` / `task_map.amended` / `task_map.amend.failed`
events (see `zf-goal-closure-replan-contract`). Fingerprint dedupe applies to
the resulting plan (see Fail Closed): a replan that keeps the same task set
while a plan is pending is suppressed via `plan.minting.suppressed`. Tier-2
diagnosis already machine-generates part of this "why the plan changed"
evidence — a `diagnosis.completed` report with `next_action: "route_to_lane"`
flows back into the lane as replan feedback — so link that report in
`source_refs` instead of re-deriving the rationale by hand.

Use with the task map:

- before task-map synthesis: record decisions and unknowns;
- during replan: explain what changed, and reference the amendment artifact;
- include `decision_map_ref` in plan/replan summaries when available;
- keep dependencies and dispatch constraints in `task_map.json`.

## Semantic Reconciliation of Task Input Slices (Design 198)

Before approving `plan_input_selection`, map the original clauses, source versions/locations, AC, commands, and verification responsibilities
to the shared context or this Task partition. Check shared interfaces and prerequisites, exception and
permission rules, boundary values, and cross-task counterexamples. Do not merely list section headings or move unfavorable constraints to another Task.
Record selection rationale and excluded scope in the existing rationale/input body; if no suitable field exists, use the artifact's
description without adding to the Task schema. Review Impl and Verify consumption needs separately; independent Verify
must check targets and evidence itself. The full Plan/Candidate/Goal coverage policy remains unchanged.

### Input Slice Production and Counterexample Preflight

Use [Task Input Production Method](references/task-input-production.md) to produce shared/owned content, sources,
AC, image status, and dependency obligations. Before submission, use `zf plan inspect-inputs --bundle <local-mapping.json>`
to check declarations task by task; Critic must independently review the original materials for semantic omissions. Offline evaluation answer keys must not enter
Reviewer context; real Provider qualification must be recorded separately and cannot be replaced by structural checks.

## Source AC and Task Acceptance Granularity

`max_acceptance_criteria` limits the number of acceptance items in a single Task, not the number of AC in the source PRD.
First list all source AC and atomic scenarios, then group them by shared responsibility, behavior, and verification entry point. Task AC may reference
multiple source AC through `source_refs`, but each atomic scenario must still have its own row in the acceptance/test matrix, retaining its source number,
input, expected result, verification responsibility, command, and Task mapping. Do not replace assertions with “and similar scenarios” or “overall pass.”
For example, the source cases of normal text, an empty file, and non-UTF-8 content may be grouped under “byte-for-byte reading,” but the three inputs and their byte assertions must remain distinct.
10 source AC do not automatically require 10 Task AC or automatically conflict with a limit of 8.
Do not merge unrelated behaviors to meet a count, delete mandatory/P1 requirements, raise configuration limits without authorization, or add non-product tasks.
First try justified grouping and permitted task slicing; only if genuinely incompatible conditions remain should you request an Owner decision backed by evidence from the original text.

For each Task, check that its matrix consumes only outputs from the current slice and completed prerequisite slices. The first reading Task is not responsible for results such as
7/0/4 from later counting commands; those rows belong to the counting Task. Cross-slice integration assertions belong to final integration responsibility and cannot become prerequisites for delivering the first slice.
Graph-wide exclusive file ownership rules still apply; sequential dependencies do not authorize duplicate `allowed_paths`. Distinguish the source requirement to “deliver usage instructions with each slice”
from “modify the same README in each slice”: the former allows each slice to own a separate usage document, with the final responsible party delivering the complete entry point
in the root README; preserve the required timing of each slice's actual entry point, usage instructions, and tests. If the source explicitly requires each slice to modify the same file, do not
change the timing yourself; explain the conflict with configuration capabilities and escalate to the Owner. Do not introduce stronger constraints in the PRD/Plan than the source contains.


### Human Review Overview and Changes in This Revision (207)

When using the existing execution_spec.shared.human_review, begin overview_markdown with user outcomes,
scope, and non-goals; use changes_markdown for concrete changes relative to the bound baseline, retained obligations, and affected tasks;
use risks_markdown for known risks, current pending decisions, and future conditions. Do not use SHAs, event chains, or file lists
as the business summary; place them in the source/engineering audit body. If no reliable baseline exists, state that it is unknown rather than writing
“no changes.” These are optional human-readable bodies; they add no canonical Task schema or approval state.

For small requirements, prioritize a short overview and Task Specs expanded as needed; keep one authoritative source for identical global constraints,
and hand off tasks through explicit references and slice-specific differences instead of copying the same full passage into multiple bodies. Retain all original obligations,
acceptance responsibilities, and complete artifacts; do not truncate to a fixed word count. Follow
the execution-route method in zf-plan-execution-readiness for dependency and incremental-reading tradeoffs; do not claim cost savings through narrative alone.


Both the full `prd-plan.md` and `human_review` follow
[Body Reading and Review](../zf-requirement-reconciliation/references/document-reading.md):
state business goals, the approach, acceptance, and pending conditions first, then expand into tasks and source audits; do not optimize only the optional overview.


## Local Acceptance Sources and Review Scope

For each AC, use the existing `source_ref` / `source_refs`, or explicitly use `source_acceptance_ids` / `source_ids`
to link to a unique source_id in source_index.traceability of the same version; precise links may also be established through coverage_ledger.entries
using task_ids + acceptance_ids. Do not treat all module sources as sources for every AC,
or infer links solely from similar AC names. Leave gaps unresolved for unknown or duplicate source IDs.

Describe the actual review method based on the compiled planning execution facts. `plan_review.mode=none` means
there is no dedicated independent Critic; it does not mean an independent review passed. The focus of targeted review is the review questions, not
cuts to product scope. Authors must not alter control results to grant themselves a batch review exemption. Format engineering identifiers in the body (such as `tests/__init__.py`)
as code, put GIVEN/WHEN/THEN on separate lines, and avoid repeating entire shared specifications in the traceability table.
