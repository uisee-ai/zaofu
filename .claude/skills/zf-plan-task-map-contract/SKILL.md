---
name: zf-plan-task-map-contract
description: "Use in ZaoFu plan/task-map synthesis roles. Defines the fixed machine contract that downstream writer fanout, Kanban, verify, and judge stages consume. Customer/domain skills may be added, but they do not replace this contract."
stages: [plan, replan, scan, triage]
tags: [contract, task-map, artifact]
auto_inject: false
load_on_demand: true
---

# ZaoFu Plan Task-Map Contract

Absorbs `zf-decision-map-replan`.

This is an on-demand machine-contract reference for
`zf-yoke-planner-role-context`, not a second always-active planning method.
Read it immediately before writing a task map. The current briefing's output
path, compiled schema education, and admission diagnostics are authoritative;
do not copy an older example when they differ. Runtime owns schema/admission,
while the planner owns task meaning, slicing, acceptance, dependencies, and
source traceability.

When `product_acceptance_spec` is required, read
[the complete descriptor example](references/product-acceptance.json) before
authoring the result. Adapt its commands, owners, journeys and assertions to
the actual requirements; it demonstrates field names, not product scope or a
default provider waiver. Keep `journey_id` and assertion-local `assertion_id`
distinct; `id` and `kind` are not substitutes for those schema keys.
Declare Candidate `integration_checks` for required interactions between distinct approved tasks.
For a single-task Plan use `integration_checks: []` and `integration_check_ids: []`
on its Reader assignments. Keep the task-qualified acceptance IDs, mandatory
journeys and independent Candidate verification. For each cross-task check,
provide `check_id`, the participating `task_ids` and an observable `assertion`. For scoped Candidate readers, the same descriptor example shows
a complete `candidate_reader_assignments` row. Bind each acceptance to both
`task_id` and `acceptance_id`; bind `plan_reads` to port-specific JSON paths.
Use the roster authorized for the actual project.

For signed product milestones, bind each mandatory stage assertion to a task-local
AC by identical ID or by `acceptance_refs` (a list of `task_id`, `acceptance_id` pairs).
Mark a journey requiring the assembled product with `verification_owner: candidate_verify`.
Keep it mandatory in the Product Acceptance spec, outside `product_milestones`, with
its final Candidate Reader assignment. Both the stage journeys and final-only journeys
are checked on the frozen candidate.

## Mechanical Closure Before Output

Before emitting a plan result, reconcile the final serialized artifacts as
sets. Do this after all prose edits and before the success event:

1. `task_map.tasks[].task_id` must equal the task ids covered by
   `source_index.tasks[]` / `task_sources[]`; capability and dependency
   `task_ids` must all exist in that same Task set.
2. Every mandatory acceptance criterion must have one stable id and its
   capability/requirement mapping must resolve to the owning Task.
3. For each acceptance id, `verification_command_ids` must exactly equal the
   global canonical `validation.commands[].id` values whose `acceptance_ids`
   include that id. At least one linked command `owner` must equal the
   criterion's `verification_owner`; additional linked commands may belong to
   a later layer such as `candidate_verify`.
4. Acceptance matrix, test matrix, real-E2E matrix, and Task-local verification
   lists must reference the same canonical command registry. Their command ids,
   acceptance-id sets, owners, tiers, and literal command bodies may not drift.
5. Every Task must map to its declared capabilities and every capability
   `task_id` must map back to an existing Task; compare both directions.
6. On replan, preserve every prior mandatory `goal_claims[]` contract unless
   the controlled inputs include an active claim waiver. Copy the canonical
   `id`, statement, `mandatory`, `acceptance_ids`,
   `verification_command_ids`, `verification_owner`, and
   `verification_tier` values from the prior Task Map exactly in meaning; do
   not keep only the id/text while weakening its closure mapping. Completed
   implementation may move to an immutable baseline, but that does not
   authorize deleting, downgrading, renaming, or rewriting its Goal claim.
   Read the prior Task Map and pinned Goal Claim Set supplied by the briefing,
   preserve old mandatory claim records, then add only the new gap claims.
7. If `plan-rework-context` contains `human_resolution`, treat its exact
   `response`, action, source event, and contract evidence refs as current
   owner authority. Bind `events.jsonl#<source_event_id>` in the revised plan
   sources and satisfy the response literally; an older owner confirmation or
   prior approval does not override this causal resolution.
8. If the briefing provides a local validator or admission command, run it on
   the final files and repair every finding before submission. Do not invent a
   validator command or substitute an equivalent command for the one supplied.

Do not submit a knowingly inconsistent first draft and rely on a rework turn
to discover these set mismatches. This preflight is mechanical closure; it does
not replace critic judgment or product acceptance.

Keep `task_map.json`, `source_index.json`, and each `plan_ports` JSON body
pretty-printed and structurally formatted while authoring them. Never serialize
a mutable candidate as one compact line. Parse the complete result once before
invoking the supplied validator. When validation returns multiple findings,
repair the full diagnostic set in one edit and parse once before the next
validation. Repeated comma, quoting, path, or one-finding-at-a-time validator
turns consume the workflow operation budget without adding planning evidence.

## Product Boundary

When writing a Task Map for a multi-module requirement, follow
[General Module–Task Mapping](references/module-graph.md) and explicitly show the relationships among modules, requirements, and tasks.
The Planner determines module semantics; code derives graph layout and runtime state from accepted artifacts and events.

ZaoFu plan stages have two output layers:

- Human layer: durable markdown for review and discussion.
- Machine layer: `task_map.json` referenced by `task_map_ref`.

Customer or project skills may influence domain judgment, but the machine
contract is fixed. Do not rely on markdown-only task lists for dispatch.

## Human reading entry contract

For a newly authored complete Plan, give every exact Task ID a complete readable
specification through one of the existing inputs below. A Task description,
acceptance table or prose pointer to an unbound author file is not that entry.

- With `execution_spec`: put `schema_version: "task-scoped-plan-input.v1"` in
  the actual JSON **body**, not only the port descriptor. `tasks` is an array of
  `{task_id, body}`; each `body.human_review.module_spec_markdown` contains the
  owned behavior, exceptions and verification responsibilities. Preserve other
  body fields. Shared behavior/setup/cleanup stays once in `shared`, with exact
  same-version references and each consumer's applicable obligations.
- Without that optional port: the bound complete Plan uses exactly one level-2
  heading `## Task Spec: <exact task_id>` per Task. Put the Chinese business title
  in the following paragraph or level-3 heading, not on that protocol heading.
  Put common behavior and execution rules once under `## Shared Spec`, and name
  the applicable rules in each Task Spec. `### T-1: title` is not an equivalent
  reader entry. Do not add a new port merely for layout.
- The full `task_map.owner_decision_items` associates decisions with existing
  tasks through `affected_task_ids: ["T-1"]` (or task `decision_ids`). Do not
  substitute `affected_tasks`; prose IDs alone do not establish the module link.

For either entry, keep readable common clauses under `## Shared Spec` in the
bound Plan when shared rules apply, so the module reader can show that same
version. Structured shared inputs may reference those fixed clauses; do not
invent divergent copies or hide preparation/cleanup in unreferenced siblings.

Before submission, inspect the actual bound files: can each Task's entry and its
shared rules be found using those exact keys/headings? Critic repeats this check
on the current candidate and quotes one owned behavior and its shared reference
in the existing review. Report missing/unreadable entries explicitly; do not
approve them based on a good overview or a passed mechanical preflight. Semantic
completeness remains an agent judgment, not a keyword or length gate.

## Required Artifacts

For human Plan Preview, also follow the
[bound review-port contract](references/review-ports.md). Task source excerpts
alone do not enumerate the source requirements; a file listed in artifact_refs
alone is not a bound coverage ledger.

Write durable artifacts before emitting the stage success event:

- `plan_artifact_ref`: markdown plan, normally under `docs/plans/` or the
  fanout artifact directory inside the assigned workdir.
- `task_map_ref`: JSON task map consumed by writer fanout.
- `source_index_ref`: JSON or markdown evidence/source index when source facts
  were inspected.

Include these paths in `artifact_refs` / `evidence_refs` as appropriate.
All output refs are workdir-relative. Do not write `.zf/` or another absolute
state path directly; the Kernel relocates admitted refs and computes canonical
digests.

When a result returns more than one Task Map representation, the inline
`task_map`, file resolved by `task_map_ref`, and `task_map` body/ref in
`plan_ports` must be the same JSON document. Runtime compares canonical
digests across every producer and returns `task_map_producer_mismatch` on any
stale copy. Correct every representation before pre-submit validation; never
rely on producer precedence.

Default to exactly one Task Map producer: the complete JSON file referenced by
top-level `task_map_ref`. That ref satisfies the logical `task_map` Plan port
when the active result profile supports derivation. Do not add a descriptor,
summary, `ref`, or `producer_task_ids` placeholder as `plan_ports.task_map`;
it is a second, different Task Map producer. Emit a `task_map` Plan-port body
only when the output contract explicitly requires another complete
representation, and then copy the exact canonical JSON document byte-for-byte
in meaning before validation.

## Plan Artifact Ports

Emit every plan-level input as an explicit top-level ref. Use canonical logical
names when the result profile supports descriptors: `requirement_spec`,
`task_map`, `planning_result`, `source_index`, and applicable matrices. Legacy
`prd_ref`, `product_spec`, and `issue_ref` remain valid producer fields during
migration, but do not invent a ref or scan a directory to fill a missing port.

`required_plan_ports` in `task_map.json` names logical inputs only. Do not
write a Plan Artifact Package id/ref, choose which Package is current, or emit
Package lifecycle events; the Kernel derives the Goal Claim Set and admits the
immutable Package after validating these explicit refs.

Three places govern port binding. The flow's `artifact_package.required_ports`
defines the Package minimum (or the flow defaults apply). The Task Map root's
`required_plan_ports` explicitly declares shared selections and the four
complete matrices. A task-only selection can instead be declared on that
task's `evidence_contract.required_plan_ports`. Publishing a Plan port body
or inheriting a flow requirement does not declare it selectable. When a
selection is rejected, compare those declarations with both stage lists and
the named producer refs before rerunning the supplied validator.

The declaration is an executable downstream input contract:

- use canonical logical names and keep the list non-empty when it is present;
- declare only ports actually needed by Impl/Verify, including applicable
  matrices;
- emit a real top-level ref for every declared port in the Plan result;
- do not declare a port whose project-specific draft is still unadapted or
  whose ref cannot be hydrated.

After Package admission, the Kernel binds these ports to the current
generation and exposes them as required controlled reads. Planner owns the
selection and semantic readiness; it does not self-select a Package.

### Large supplemental specifications

For large supplemental behavior/design inputs, an explicit additional port such
as `execution_spec` may use `task-scoped-plan-input.v1`:

```json
{
  "schema_version": "task-scoped-plan-input.v1",
  "shared": {"protocol": "versioned shared rules and source references"},
  "tasks": [
    {"task_id": "T-1", "body": {"behavior": "complete owned assertions and dependencies"}}
  ]
}
```

Use exactly these top-level keys and row keys. Declare every consumer Task's
exact id once, with an object body; missing/duplicate partitions fail closed.
Put cross-task rules and required interfaces in `shared` or the consuming Task's
body with same-version source refs. Impl/Task Verify must read both shared and
owned partitions; Candidate Verify reads the entire port. The complete original
artifact and digest remain authoritative. This is an input artifact, not another
task contract. By default existing ports retain full reads; do not wrap
fixed-schema acceptance/test matrices or silently discard requirements.

For shared design contracts, identify producer/consumers, the contract version
or same-package anchor, and each consumer's required inputs, outputs and failure
semantics. Keep the authoritative body once; selected inputs must expose its
binding and the consumer's applicable obligations, not only a sibling Task name.
Link current prerequisite decisions to their producer, affected Task IDs,
latest use point and closure evidence in the existing Decision Register.
Reflect real producer dependencies in `blocked_by`; a prose promise is not an
automatic dispatch gate. A design-producing Task may establish its owned
contract before its own implementation/Verify where authorized, but downstream
consumers cannot independently invent the unresolved shared protocol.
Preserve future mandatory scope without blocking unrelated ready work. These
are authoring/review obligations inside existing ports, not new Task fields.

For an explicitly reviewed task-local consumption contract, a Task Map entry
may declare `evidence_contract.plan_input_selection` with exactly
`schema_version: "task-plan-input-selection.v1"` and nonempty
`implementation` and `task-verify` port-name lists. Each list must include
either `execution_spec` or `task_execution_input`, and only names bound as
required ports by the same Package. The selected input must use the task-scoped
schema above and include a complete partition for each consuming Task. Prefer
the existing `execution_spec`; do not generate `task_execution_input` merely to
copy the same body. The latter remains supported for existing contracts. The Package must also
bind the original `execution_spec`, `task_map`, `acceptance_matrix`, `test_matrix`, and `real_e2e_matrix` as
required ports for full-scope verification. The lists select
Impl/Task Verify required Plan ports, not acceptance scope. Supply complete
task-local behavior, dependencies, decisions, source/acceptance mappings and
verification in the selected inputs. Preserve full fixed-schema matrices in
the Package for Plan Critic and Candidate Verify. Independently reconcile all
mandatory rows, risks and cross-task obligations before approving the revision.
Omitting the selection retains full reads; do not alter an admitted Plan or
reuse its approval for this new contract.

When the effective flow metadata declares
`artifact_package.task_input_policy: task-scoped-v1` (PRD v5.1+),
this selection is required for every Task. Publish the complete
`execution_spec` and a `task_execution_input` using the shared/tasks schema,
and declare all canonical matrix ports in `required_plan_ports`.
Do not copy every Task's body into `shared`; it contains only obligations
shared by consumers. Critic must reconcile each selected Task's assertions,
dependencies and source/AC bindings against the full Plan before approval.
Missing declarations are a candidate validation error, not a fallback to full
reads. Existing full-policy Plans retain their approved contract.

For new plans, assess the read amplification before submitting: count unique
required input bytes and provider page turns for Impl, Task Verify, and each
Candidate Verify lane. Prefer the reviewed task-local selection above when it
removes unrelated global material. Keep full candidate obligations and their
sources bound. A tiny task should have a correspondingly concise execution
input; do not expand a two-file change into repeated copies of the same task
contract, command matrix, and acceptance prose across every supplemental port.
Use canonical IDs/refs for repeated tables while keeping each required assertion
and task-specific dependency explicit. Critic reconciles coverage, not a target
word count; reducing lane count or removing gates is a separate owner decision.

### Preserve completed work with an executable scope

On recovery/replan, retain the complete Task Map and acceptance matrices. When
completed tasks have unchanged acceptance, the controlled trigger must carry
explicit `task_ids` for the remaining work and an existing `resume_scope`.
A sentence saying “preserve completed tasks” is not an execution scope: a full
replan can reopen terminal tasks. Reconcile prior completion/integration receipts
and compare contracts before requesting that scope through the controlled
replan action. Never declare new completion or remove acceptance to retain work.
`input_task_ids` controls context reading only; it is never a dispatch filter.

For an execution replan, start from the files bound to this Planner attempt.
After the required reads, use the literal `zf plan draft-baseline --workspace`
command in the Controlled Artifact Inputs briefing. It creates editable files
in a new private directory under your own `artifacts/plan` and prints their
paths. With `--seed-goals`, the tool makes the bound claims explicit only when
the existing Task bindings already cover them. Otherwise it preserves the legacy
map and adds `baseline-goal-claims.json` as a reference, not an output port.
Do not rename retained Task goal IDs to force this format migration; normal
derived-claim continuity still protects the approved obligations. Keep historical
obligations and edit only the affected behavior, consumers and evidence in this
draft. Select the assigned ports you need. For a pending Plan rejected by the
Owner, carry the rejection forward when reusing its files.
The export also supports assigned `execution_spec`, `task_execution_input` and
`product_acceptance_spec` ports. Copy these bodies before making local changes;
do not reconstruct unchanged specifications from memory. Select only ports
present in the assigned package; a supported name does not mean that this
baseline contains it. Source requirements and approval/claim authority remain
read-only inputs, not editable draft ports.

Use the paths returned by this invocation for editing and result output refs.
Exporting a draft does not replace an existing `artifacts/plan/task_map.json`:
that file may still contain a rejected prior attempt. Either point the result
refs at the new draft or explicitly copy its selected files to your owned output
paths before editing. Compare unselected Task rows with the pinned draft before
authoring the remaining Plan; restore exact rows instead of normalizing them.

Edit stable Task/AC/scenario rows and update all consumers of the changed
contract, including downstream CLI/API assertions, command owners and evidence
refs. Keep unchanged bodies or descriptors intact. Rebind any candidate-local
file refs and generation-specific evidence before the normal submit preflight.
A draft copy earns no read receipt. If the baseline or scope cannot be proved,
generate and review the full candidate. Put a short `## 本次变更` near the start
of the complete Plan Markdown: old → new behavior, affected and preserved
tasks/ACs, and the evidence for each. Submit the full new version for approval.

### Optional scope evidence for an incremental Critic

Classify the recovery before authoring: an implementation/test defect within an
unchanged contract stays in task rework; changed task obligations require a local
Plan delta with explicit affected task IDs; global acceptance, shared protocols,
membership or ambiguous impact require broader reconciliation. An input delivery
failure is a technical failure, not evidence to reject the product or rewrite its
Plan. Keep the reproducible diagnosis and request controlled recovery. Do not
combine a bounded business repair with unrelated historical Plan normalization.
If baseline and current contracts already diverge, report that debt explicitly;
the local route is unavailable until the authority is reconciled and reviewed.

Before requesting a local replan, compare the complete candidate Task Map with
the pinned admitted baseline and current canonical task contracts. List changed
task IDs, changes outside the controlled trigger's `task_ids`, and global/shared
changes. Changes to paths, verification ownership or acceptance are substantive;
do not hide them as formatting. Do not normalize unrelated tasks in the same
repair. If canonical state and the baseline disagree, report and reconcile that
disagreement explicitly before claiming a local scope; never restore a known
stale contract merely to make the comparison equal.

Keep recovery histories as bounded explanations plus exact references/digests
to already bound canonical artifacts. Do not embed earlier Task Maps or port
bodies into each successive history file, or repeat their full JSON in Plan
Markdown. Preserve the originals and unresolved findings. References do not
replace required review of changed assertions, and an unbound reference does
not establish that the Critic can read it.

The operator can inspect a dispatched input set with
`zf plan inspect-review --attempt <attempt_id>`. Distinguish available bytes
from required bytes, and treat page counts as lower bounds including no output
metadata. The configured aggregate `review_input_max_bytes` and
`review_input_max_pages` can prevent an oversized Critic launch. Do not answer
that preflight by deleting requirements or fabricating read receipts: prepare a
coverage-preserving package or request an explicit change of review strategy.

Before submitting a candidate, run the execution card's `zf result validate`
command and inspect `input_cost`: largest ports, distinct rendered bytes, full
port page estimate, pinned limits, and tasks declaring local input selections.
The port-only figures exclude requirements/baseline/reports. Also inspect
`input_cost.delivery_estimate` when available: it includes the authored report,
resolved Markdown/artifacts, execution review and frozen producer context.
Check its `unresolved_components` and remaining capacity separately: future
Critic bindings, current-state context and scoped selections can change the
cost. `incomplete_estimate` or a schema-valid result is not a budget pass.
For either estimate's `review_required`, explain and repair amplification
before submitting; use bound refs for unchanged content and keep full acceptance
matrices. Compare a prior failed full manifest when available, including report
and generated-context overhead; saving a few bytes in a port estimate does not
prove the complete package fits. The final pinned manifest still enforces the
configured limit. Never change a running attempt's policy or fabricate reads
to make an existing attempt fit.

Only for a replan with a current admitted Plan Package and a prior independent
Critic verdict, the Planner may include `scoped_plan_review.json` in
`artifact_refs`. It is a semantic scope claim for the new Critic, not a new
Task schema, approval, or verification result. Omit it if any global requirement,
shared contract, task membership, unrelated task, or non-scoped Plan port
changed, or if the evidence cannot establish the complete impact. In that case
the Critic consumes the normal complete inputs.

The controlled replan trigger must explicitly carry the same nonempty edit
scope as the changed tasks: an operator Plan rejection may use
`zf plan reject <id> --changed-task <task-id> --reason <feedback>` (repeat the
flag for more tasks), producing version-bound `changed_task_ids`. This does
not narrow execution, select reading priorities, or grant incremental review.
Without that field, the existing controlled execution replan `task_ids` remains
the scope source. Do not invent either scope inside the certificate. Prerequisites and downstream consumers are reviewed as context;
their presence alone does not authorize reopening them as implementation tasks.

The JSON object uses `schema_version: "scoped-plan-review.v1"`, the current
`workflow_run_id`, `baseline_package_sha256`, `baseline_task_map_sha256`,
`candidate_task_map_sha256`, a nonempty `affected_task_ids` list, and
`evidence_refs` containing at least one exact controlled source id or ref for
the original requirement. Set `scope_complete` and
`verification_responsibility_preserved` to true only after comparing the old
and new contracts, dependency consumers, source/acceptance mappings and
verification ownership. `ports` is a nonempty list of objects with
`logical_name`, `baseline_sha256`, and `candidate_sha256`; each selected port
must be a complete `task-scoped-plan-input.v1` in both versions, or preserve the
same native schema and identical complete `task_input_policy` in both versions.
Native selectors must cover the original body, shared selections must remain
identical, and only declared affected partitions may change. Copy exact
SHA-256 digests from pinned baseline descriptors and the final candidate files.

Use `zf plan prepare-scope-review --baseline-bundle <old-map.json>
--candidate-bundle <new-map.json> --claim <scope-claim.json>` to compute the
certificate hashes from the exact final files. Each bundle maps logical port
names (including `task_map`) to local JSON paths. The claim contains the current
run, baseline Package digest, affected IDs, evidence refs and the two explicit
semantic assertions above. Save its stdout as `scoped_plan_review.json` and bind
it in `artifact_refs`. A successful preflight proves structural compatibility
only: the dispatch still checks the admitted baseline, provider read evidence,
authority and candidate identity. Missing proof keeps full review; inspect the
actual `plan_review_optimization` mode/reason rather than claiming incremental
review merely because the file exists.

Keep the complete Task Map, requirement, original sources and fixed-schema
matrices bound and available. Supply an explicit candidate descriptor with its
ref and SHA-256 for every unchanged baseline port; the kernel-derived Task Map
and Goal Claim Set are exceptions, and `planning_result` may be omitted only
when the baseline derives it from the Task Map. The runtime mechanically
checks identity, prior admitted Critic evidence, unchanged global content,
unaffected tasks and partition bodies, and adds prerequisite/downstream
partitions. If any proof is missing or inconsistent it retains full reads.
The prior full reads must have complete historical provider-output evidence
bound to that Critic session; currently only Codex transcript observation is
implemented. An unavailable or unsupported observation falls back to full
reads. Historical delivery does not prove comprehension or current memory.
The new Critic still performs an independent review and can expand any source.

When publishing a task-scoped supplemental port for future incremental review,
prepare the first full-review baseline as well: explicitly bind the complete
`source_index`, `coverage_ledger`, `source_inventory`, and required acceptance
specification as file ref/digest ports before Critic dispatch. A port derived
only after that review has no historical full-read receipt and cannot serve as
an approved input baseline. Preserve the normal fixed schemas; the coverage
ledger uses `schema_version: "coverage-ledger.v1"` with `entries` keyed by
`source_id`, each declaring `disposition`, `task_ids`, `acceptance_ids`, and a
reason for non-covered dispositions. For this optional scope proof, reconcile
Task Map `source_refs` with source-index task `source_refs` and `acceptance_ids`,
and source-index `traceability` rows (`source_id`, `source_ref`). Every task
`source_refs` item must exactly match a traceability `source_ref` whose ledger
row names that task. A whole-file ref and `file#AC-1` are different declarations:
use the actual atomic refs for task ownership, or explicitly map the file-level
source as well; do not assume anchors prove coverage of an entire file. Keep
transport copies in the inventory unless separately mapped. Include empty
`pages`/`forms` lists in the inventory when there are no visual surfaces. Do not
invent visual assets, drop sources, or alter fixed matrices to qualify.

For scoped review, the current `source_index`, `coverage_ledger`, and
`source_inventory` must be bound Plan ports and remain full required inputs.
Reconcile every declared source ID with one disposition, affected task owners,
source refs, and acceptance IDs; mark unknown or truncated mappings as unknown.
Compare old/new task partitions and include affected prerequisites and consumers.
A related image or an image whose owner is unknown requires full review until
current-role visual evidence can be verified; an image ID or OCR is not a view.
Use `artifact index` to locate bound originals, follow all pages and treat an
incomplete navigation result as a request to inspect the authoritative source.
Do not narrow review solely because an old Critic saw a source or a structural
diff is replayable. Old/new shared rules, affected task bodies, original
requirement and fixed matrices remain required; missing scope evidence or any
unresolved relevant ownership falls back to the existing complete-read policy.
After session rotation or compaction, use the current attempt's pinned policy,
read receipts and authorized recovery paths; previous output is historical
observation, not proof of current model comprehension.

Keep the continuation cursor and semantic work record separate from current
memory. If `--required --resume` reports `delivery_predates_compaction` and
starts a full delivery, do not repeatedly restart the entire bundle. Inspect
`artifact recover` and `attempt missing-reads` for the current binding, then
continue an exact retained cursor or read the authorized missing selections.
Re-read any additional source needed to reconstruct the current decision; a
historical receipt cannot establish that its content remains in context. Save
the last fully delivered page/cursor, reviewed claims and open questions in the
available work-record path. Preserve every required row and all admission gates.

Return complete `items[].content` to the model. A host-side loop that prints
only source IDs, page counts or cursors does not deliver the body, even if the
CLI wrote read-ledger rows. Such rows and `missing_reads=[]` cannot prove model
consumption. Replay hidden or truncated ranges through the authorized read
command with complete bounded output; never fabricate receipts or substitute
metadata for the required body. If full delivery cannot be established, report
the concrete input blocker instead of a passed reading or review claim.


Keep whole-file hydration limits separate from selected partition size. When
complete task inputs exceed one artifact's limit, emit separately bound ports
and declare each in its consumer Task's `evidence_contract.required_plan_ports`.
The task selection may reference these ports without adding them to the Task
Map's global `required_plan_ports`. Every declared task port must resolve to an
exact Package ref/digest before admission. Global verification keeps the complete
canonical matrices; do not make every task's duplicated input globally required
merely to make it selectable. Preserve genuinely global obligations in the
global matrices, and audit per-role selected reads and bytes before submission.

## Source Provenance Contract

Every dispatchable task must be traceable back to the plan, scan, PRD, issue,
or research evidence that caused it. Strict/release workflows fail closed when
per-task provenance is missing.

Every task must include these singular task-level anchors:

- `source_key`: one stable anchor string.
- `source_ref`: one file/section reference.
- `source_excerpt`: a short evidence excerpt tied to the task.

`source_keys` and `source_refs` may add supporting evidence, but they do not
replace the singular primary anchor. Keep `source_key` and `source_ref`
semantically paired: both must identify the same primary fact or plan section.

If the task itself is intentionally compact, `source_index.json` must map every
`task_id` through `tasks[]` or `task_sources[]`:

```json
{
  "schema_version": "source-index.v1",
  "tasks": [
    {
      "task_id": "PDD-CORE-001",
      "source_key": "prd.md#acceptance-realtime-sync",
      "source_ref": "docs/plans/example-prd.md#acceptance",
      "source_excerpt": "Realtime sync is a mandatory owner acceptance.",
      "source_keys": ["prd.md#acceptance-realtime-sync"],
      "source_refs": ["docs/plans/example-prd.md#acceptance"]
    }
  ]
}
```

`source_facts[].task_ids[]` is accepted as compatibility input, but prefer the
task-level `tasks[]` / `task_sources[]` mapping above. Do not rely on a global
`sources[]` list except for legacy one-task issue plans.

## Success Payload

Emit the required refs at the top level of the event payload. It is acceptable
to duplicate them inside `report`, but top-level fields are the dispatch
contract.

Identity fields (`pdd_id`, `feature_id`, `workflow_run_id`) are runtime bindings,
not product names. Copy them only from the current pinned briefing/context;
never invent a product slug or copy a previous candidate's conflicting identity.
If an optional identity is not supplied, omit it. Keep product names in titles
or descriptions. Before submission, compare identity fields in the serialized
Task Map, result, and source metadata with the current binding; a human-readable
Plan cannot override a mismatch. Do not rewrite an admitted artifact in place:
publish a new candidate through the normal result submission path.

```json
{
  "fanout_id": "<fanout id>",
  "stage_id": "<stage id>",
  "child_id": "<role or synth>",
  "status": "completed",
  "summary": "<one-line plan result>",
  "pdd_id": "<current pinned pdd_id; omit if not supplied>",
  "feature_id": "<current pinned feature_id; omit if not supplied>",
  "plan_artifact_ref": "docs/plans/example-plan.md",
  "task_map_ref": "artifacts/plan/task_map.json",
  "source_index_ref": "artifacts/plan/source_index.json",
  "artifact_refs": [
    "docs/plans/example-plan.md",
    "artifacts/plan/task_map.json"
  ],
  "evidence_refs": [
    "artifacts/plan/source_index.json"
  ],
  "report": {
    "child_id": "synth",
    "status": "passed",
    "summary": "<same outcome>",
    "findings": [],
    "recommendation": "approve"
  }
}
```

## Task Map Shape

`task_map.json` must contain dispatchable tasks:

```json
{
  "schema_version": "task-map.v1",
  "pdd_id": "<current pinned pdd_id; omit if not supplied>",
  "feature_id": "<current pinned feature_id; omit if not supplied>",
  "target_root": "<repo-relative product root, when the workflow has one>",
  "shared_conventions": {
    "test_path_prefix": "<repo-relative test prefix, e.g. app/tests/>",
    "package_root": "<repo-relative package/workdir root, e.g. app>",
    "packaging_file": "<repo-relative scaffold file, e.g. app/pyproject.toml>"
  },
  "source_refs": {
    "plan_artifact_ref": "docs/plans/example-plan.md",
    "source_index_ref": "artifacts/plan/source_index.json"
  },
  "tasks": [
    {
      "task_id": "PDD-CORE-001",
      "title": "Implement one vertical slice",
      "summary": "Concrete behavior and scope.",
      "owner_role": "dev-core",
      "skills_required": ["project-domain-skill"],
      "affinity_tag": "core",
      "wave": 1,
      "blocked_by": [],
      "allowed_paths": ["src/example/**", "tests/example/**"],
      "exclusive_files": ["src/example/service.py"],
      "acceptance": ["PDD-CORE-001-AC1: service returns the documented result"],
      "verification": ["uv run pytest tests/example/test_service.py"],
      "source_keys": ["docs/plans/example-plan.md#slice-core"],
      "evidence_contract": {
        "static": "changed file summary",
        "runtime": "pytest output for tests/example/test_service.py",
        "expected_red": false
      }
    }
  ]
}
```

When the workflow changes an existing non-default target, resolve that ref and
write its immutable commit at top-level `target_commit`. This is the writer
checkout baseline. Do not leave the only baseline binding under `metadata`,
inside a source ref, or in markdown prose. Omit `target_commit` only when the
configured default candidate base is intentionally the implementation base.

Every task must be small enough for one focused worker, have explicit ownership,
list dispatch-safe paths, and include verification evidence. If a task touches
workspace scaffolding such as `package.json`, `pyproject.toml`, `setup.py`,
`setup.cfg`, `tsconfig.json`, lockfiles, or root build config, it must own
those paths explicitly. For greenfield products under a subdirectory, treat that
subdirectory's package scaffold (for example `app/pyproject.toml`) as the
project scaffold owner and list it in both `allowed_paths` and
`shared_conventions.packaging_file`.

`skills_required` is the Planner-owned, machine-readable method contract for a
Task. When the effective role/skill inventory names a project or domain skill
that the Task must use, copy that exact registered skill name into this list.
Use a JSON list of unique, non-empty strings. Do not encode skills only in
`owner_role`, prose, markdown, or `affinity_tag`, and do not invent an
unregistered skill from the Task title. Omit the field when no task-specific
skill is required. The Kernel validates and preserves this declaration through
canonical Task materialization and replan; it does not infer semantic skills.

Every path in `exclusive_files` has exactly one owner across the entire Task
Map. A dependency edge, later wave, or serialized execution does not permit a
second exclusive owner. If two planned changes need the same file, combine
them under one owner task (often assembly) or keep a truly read-only/shared
path out of `exclusive_files` and describe that boundary explicitly.

Writer `allowed_paths` are exclusive writable capabilities, not a read
manifest, and must not overlap across tasks, including tasks separated by
dependency edges or waves. When two proposed tasks both need to change one
integration file, combine them under one task or assign that file to one
integration owner and keep the other task's work independent. Do not add a
sibling-owned file to another task's `allowed_paths` merely because its tests
read that file; plan-wide verification may read sibling-owned paths without
copying them into the current task. Pre-submit validation applies the same path
ownership evaluator as writer fanout admission and reports
`writer_fanout_task_map_invalid` before submission.

Do not make a scaffold task own or verify a placeholder file (`.gitkeep`,
`.keep`, `.placeholder`) below a subtree owned by another task such as
`app/static/**`. The admission layer delegates that placeholder to the subtree
owner to avoid overlapping writers. Therefore the scaffold task must not cite
the delegated file in its acceptance criteria or verification commands. Usually
the correct plan is to omit the placeholder entirely because the subtree owner
will create real files; if the placeholder is itself a required deliverable,
assign it and its acceptance check to that same subtree owner.

When declaring evidence files, specify the actual production phase, writer, writable paths, and downstream consumption method.
Logs, results, screenshots, and state snapshots that the current slice requires on disk must also stay within that writer's authorized paths;
`evidence_contract` declares obligations only and does not automatically grant path permissions. Do not assign a shared evidence
root to all tasks; partition non-overlapping scopes by task/phase. Independent Verify runtime reports must use existing controlled
result/artifact entry points, without expanding permissions on product source code. Assign explicit responsibility and trigger conditions for evidence from future phases.
If existing contracts conflict, submit a minimal controlled amendment that preserves AC, commands, and final acceptance; do not make evidence
optional or let workers bypass write restrictions by omitting Git commits or switching tools.

`evidence_contract` must be a JSON object (dict), never a list. The kernel
contract layer only accepts dict values — `contract.update` ignores a non-dict
`evidence_contract`, the minting path replaces a non-dict with `{}`, and the
discriminator consumes dict keys such as `expected_red` — so a list here is
silently dropped.

When using structured `validation.commands[]`, every command needs a stable
`id`, executable `command`, linked `acceptance_ids`, `owner`, `tier`,
`deterministic`, `reusable`, and `timeout_seconds`. Use only the canonical
task-map tier vocabulary:

- `static` for setup, dependency install, lint, typecheck, and build checks;
- `runtime` for unit, contract, integration, and non-browser behavior checks;
- `e2e` for browser/application end-to-end checks;
- `manual_evidence` only when an acceptance clause genuinely requires a human
  evidence verdict.

Do not invent a `setup`, `browser`, or `real-e2e` tier. Runtime normalizes a
small compatibility alias set, but unknown tiers fail closed before writer
dispatch.

Each `real_e2e_matrix.rows[].command_id` must resolve to a canonical command
whose tier is `e2e` or `manual_evidence`. Keep `static`/`runtime` commands in
the Test Matrix. If a command actually exercises the built application end to
end, classify it consistently as `e2e` in the registry and all references;
do not merely relabel a unit suite to satisfy this gate.

When the active v4 Task Pipeline profile requires rolling smoke, mark at least
one cheap command per task with JSON boolean `rolling_smoke: true`. The marked
command must be deterministic, reusable, and use the `static` or `runtime`
tier. `rolling_smoke` selects a command from the canonical registry; it is not
a fifth verification tier.

A `reference_only` row, `command_refs`, or `rolling_smoke_command_ids` entry
without an executable `command` in that task does not satisfy this gate. When
a task does not own a suitable acceptance command, define one unique
task-local smoke id (for example `TS-<task>-smoke`) with an executable command,
`acceptance_ids: []`, one producer task, and `rolling_smoke: true`. Do not copy
another task's canonical VC definition merely to satisfy rolling smoke.

**Canonical command identity rule (Refactor R2, 2026-07-29):** downstream
Impl, Candidate, and Verify execute the stored `command` as-is. A Planner must
not prove a rewritten, re-escaped, or merely "equivalent" command and then
attach that result to the canonical command id. Avoid escape-sensitive inline
programs such as nested regular expressions in `node -e` / `python -c`;
put the assertion in a repository test or script owned by the same vertical
slice, then declare the stable test/script command. Before emitting, inspect
the final serialized command string, not an unescaped source-language draft.
For a contract-bound passed Verify result, every mandatory acceptance command
must have an exact-target passing receipt. Preserve the registry's
`command_id`, literal `command`, and `command_digest`, bind it to the exact
`target_commit`, and report `status: passed` plus `exit_code: 0`. A generic
probe or output from a substituted command is supplemental evidence only and
does not satisfy canonical command coverage.

The corresponding Test Matrix has one and only one command registry:
`test_matrix.commands[]`. Repeat each Task Map command there with the same id,
exact command string, and `acceptance_ids`. Do not define a second command
under `test_matrix.tests[]`; other matrix rows reference command ids.

Organize the matrix's scenario descriptions according to [Minimal Complete Scenario Set](references/scenario-economy.md); this applies to both initial planning and
replanning. First cover distinct failure outcomes, boundaries, and verification responsibilities, then merge parameters proven equivalent.
Do not repeat the full AC text for every parameter or substitute counts or short documents for semantic coverage.


Each command id has exactly one producer Task in the immutable Task Map.
Acceptance criteria in any Task may reference that global id directly. Do not
copy the definition into consumer tasks: Product Delivery and Writer
materialize referenced definitions into derived Task Contracts without
changing the Task Map or Plan-port digest.

**Candidate composition monotonicity rule:** every task-contract command runs
again after all task refs are integrated. A focused task command must therefore
remain valid when later tasks add files or tests. Target the exact owned test
file or stable script; do not combine broad test auto-discovery with a name
filter whose behavior depends on which unrelated files happen to exist. Put
candidate-wide discovery commands under `candidate_verify` ownership. Before
emitting, check the command against the planned final file set, not only the
task's pre-integration worktree.

Structured `acceptance_criteria[]` must use one of the four canonical
`verification_owner` values consumed by Task Contract snapshots:

- `impl_self_check` for evidence produced by the implementation attempt;
- `task_verify` for independent task-level test, review, scope, and contract
  checks;
- `candidate_verify` for integrated candidate, assembly, or final judge checks;
- `human` only for an explicitly owner-held decision.

Do not use role labels such as `dev`, `verify`, `review`, `contract`, or
`judge` as `verification_owner`. Runtime retains bounded compatibility aliases
for older plans, but new task maps must emit the canonical values so plan
admission and durable operation preregistration consume the same contract.

For every mandatory acceptance criterion, at least one linked canonical
`validation.commands[]` entry must have an `owner` equal to that criterion's
`verification_owner`. Keep this owner binding identical in the task map,
acceptance matrix, test matrix, and real-E2E matrix. A command owned only by
`candidate_verify` cannot satisfy a criterion owned by `task_verify`, even when
the command text would exercise the same behavior.

Choose the Task Pipeline entry explicitly when a task has no implementation
delta. These are scheduler semantics, not permission to weaken evidence:

- A normal writer task omits `execution_mode` (or uses `standard`) and declares
  non-empty `allowed_paths`; it follows Impl then task Verify.
- A genuinely human-owned gate uses `execution_mode: "external_gate"`, exact
  `required_manual_evidence`, `allowed_paths: []`, and mandatory criteria owned
  by `human` at `manual_evidence` tier. Do not create an implementation task to
  run an interactive command or fabricate the receipt. Bind the task to an
  immutable `continuation_checkpoint` such as `git:<full commit>`.
- A write-free candidate audit uses `execution_mode: "runtime_only"` (the
  scheduler normalizes it to `verify_only`), `runtime_only: true`,
  `write_free: true`, `allowed_paths: []`, and exact `candidate_target` plus
  `immutable_baseline`. Its mandatory criteria use `candidate_verify`. A failed
  audit must not silently become an Impl rework of the same read-only task.

#### Scoped input and verify-only example

This Task Map excerpt shows the nesting consumed by the scheduler and source
reader. Bind the target and baseline to an actual verified revision and use
a command that already exists on that target. Check every selected port has
a readable body, including the task partition selected here. Adapt this
excerpt within the full Plan, source index and matrices.

```json
{
  "required_plan_ports": ["execution_spec", "acceptance_matrix", "test_matrix", "real_e2e_matrix"],
  "tasks": [{
    "task_id": "AUDIT-CLI",
    "title": "Verify the pinned command-line contract",
    "allowed_paths": [],
    "verification_read_paths": ["tests/test_cli.py"],
    "evidence_contract": {
      "execution_mode": "runtime_only", "runtime_only": true, "write_free": true,
      "candidate_target": "git:<verified-full-commit>", "immutable_baseline": "git:<verified-full-commit>",
      "plan_input_selection": {"schema_version": "task-plan-input-selection.v1",
        "implementation": ["execution_spec"], "task-verify": ["execution_spec"]}
    },
    "acceptance_criteria": [{"id": "AC-CLI", "statement": "The pinned CLI contract passes",
      "mandatory": true, "verification_owner": "candidate_verify", "verification_tier": "runtime",
      "verification_command_ids": ["check-cli"]}],
    "validation": {"commands": [{"id": "check-cli", "command": "pytest -q tests/test_cli.py",
      "owner": "candidate_verify", "tier": "runtime", "acceptance_ids": ["AC-CLI"],
      "deterministic": true, "reusable": true, "timeout_seconds": 60}]}
  }]
}
```

For each `verify_only` task, read `initial_readonly_verify` in the Plan execution
review. Its mandatory criteria and selected commands execute on the task target,
even when their owner is `candidate_verify`. Trace each assertion to the code
available on that target. A baseline browser audit can require its browser probe
there. A journey that needs later writers belongs on the integrated candidate.
Keep its AC and commands mandatory in the candidate contract and matrices. One
supported arrangement is to bind them to a standard task with its own independent
module checks, leaving the read-only task with its baseline obligations. Recheck
the command producer, unique command IDs and goal references after moving them.

When a completed sibling must retain its approved contract, a read-only audit
may declare `evidence_contract.frozen_candidate_acceptance_ids` on its own row.
List only mandatory `candidate_verify` AC IDs that belong to the frozen integrated
candidate. Bind every AC to explicit command IDs. Keep a separate mandatory local
criterion with an independently executable check. The initial read-only preview
shows both the baseline requirements and the deferred IDs. Full Candidate Verify
still requires the listed criteria and commands. A shared command remains local
when a baseline criterion names it. Review the configured final Reader stage.

When a candidate audit depends on an external gate, put the gate task in
`blocked_by` and declare `required_external_digest_env` in the audit's
`evidence_contract`. The audit command may read that environment variable; the
Kernel binds its value from the admitted upstream receipt. Keep upstream
commands in the global registry with their original `producer_task_id`, but do
not rerun them from the audit task. The audit executes only commands produced
by itself and owned by its verification layer; retained upstream receipts are
read-only evidence.

An admitted, completed E2E run may be reused without redispatch only as an
immutable baseline. In that case the criterion must use
`evidence_mode: "immutable_baseline_only"`, tier `e2e`, an empty
`verification_command_ids` list, and evidence refs containing both the exact
`git:<target_commit>` and retained artifact paths. The matching real-E2E matrix
row must use `execution_mode: "immutable_baseline_only"`,
`command_required: false`, the same `target_commit`, the exact
`origin_command`, and the retained receipts. A runtime aggregation/audit may
consume those receipts downstream, but its command id and row must remain in
the runtime test registry; never place that runtime command in the real-E2E
matrix or use it as the same-tier verifier for the baseline criterion.

Give every acceptance entry a stable id by prefixing the string (e.g.
`PDD-CORE-001-AC1: ...`; the kernel accepts `acceptance_criteria` as an
equivalent field name). The verify stage's `requirement_coverage_matrix` rows
must cite a `requirement_id` taken from the task contract's acceptance
clauses — if the plan does not mint stable acceptance ids, the verify matrix
has nothing to reference.

**Verification timing rule (avbs-r4 lesson)**: a task's local verification
uses its outputs plus the scaffold and admitted dependencies actually available
under the configured route. Browser/API smoke is valid when that real entrypoint
is already wired and its fixtures are isolated. A journey requiring future
assembly belongs to later candidate verification; author its spec now without
making it a current task completion condition. Keep both earliest feasible
local feedback and mandatory final integrated verification.
Also: `schema_version` must be exactly `task-map.v1`, and verification
commands must not reference paths outside the task's
`allowed_paths`/`exclusive_files` — with one allowance: paths owned by a
sibling task in the same plan (any sibling's `allowed_paths` /
`exclusive_files`) are accepted, because verification runs tests read-only
and cross-task verification is legal. Docker-style mounts like `$PWD:/work`
are rejected by admission. If a command changes directory, still keep
`allowed_paths`, `exclusive_files`, `shared_conventions.test_path_prefix`, and
`target_root` repo-relative; for example `cd app && python -m pytest tests -q`
is valid only when the task owns `app/tests/...` and the map declares
`target_root: "app"`.

A path is part of this check even when the Planner expects the command to read
it without changing it. Before emitting the task map, inventory every literal
repo-relative file or directory operand in every verification command. Bind
each operand through this task's `allowed_paths`, this task's
`exclusive_files`, or a sibling task's declared paths. For an existing
validation-only regression file, assign it once to the task that owns that
verification boundary, omit it from every other task's write scope, and state
in `explicit_non_goals` that it must not be modified. Never duplicate a
read-only operand across task scopes; sibling ownership satisfies the read
contract without creating overlapping writers.

When a verification command also names legitimate host, temporary, container,
or other read-only paths that no writer task owns, declare those exact operands
in `verification_read_paths` at the **task object level**, as a sibling of
`allowed_paths`, `exclusive_files`, and `validation`. Do not place
`verification_read_paths` inside `validation`; the Task Map schema ignores it
there. Do not use `*`/`**` as a blanket escape and do not rewrite an
owner-provided verification command into a wrapper merely to evade path
admission. Preserve the command, copy the validator-reported read operands into
the top-level list, then run the local pre-submit validator again.

**Verification execution-context rule (ZF-E2E-RACING-P2, 2026-07-11)**: the
structured `verification` command is machine-executed from the repository
root (ContractD). It must run as-is from there — if it depends on a
subdirectory, embed the directory in the command itself (`cd <subdir> && …`
or an equivalent flag such as `--prefix`). A bare `npm test` whose
package.json lives in `app/` fails from the root and burns rework rounds.
The structured command and the acceptance-criteria text must state the same
command — re-check them against each other before emitting.

## Decomposition Rule: Vertical Slices, Not Horizontal Layers

Decompose by **vertical slice** — a behavior together with the production code
AND its own tests in the SAME task — exactly like the `core` task above whose
`allowed_paths` covers both `src/example/**` and `tests/example/**`. Split by
independent behavior/surface (e.g. core API vs web view), never by file type
(code vs tests vs config).

Hard rules (a writer fanout enforces `allowed_paths` and rejects out-of-scope
commits — a bad split dead-ends at `integration.failed`):

- A task that implements a source module OWNS that module's unit tests. Never
  put the implementation in one task and its tests in a separate task or writer
  lane. The implementer commits code and its tests together, so an
  implementation task's `allowed_paths` MUST include both the source paths and
  the matching test paths (e.g. `["src/ledger.js", "test/**"]`).
- Do not create a code-only task plus a test-only task for the same feature.
  Two writers cannot share the same test files without colliding.

Splitting method beyond these hard rules (tracer bullet, prefactoring, shared
contract slices) lives in `yoke/vertical-slicing` — evolve the methodology
there; this section only pins the contract-level rules.

## Workflow Assembly Contract

When the briefing contains `refactor_contract`, obey it before applying the
parallel-bundle heuristic:

- `assembly_policy: "declared_task"` means the task map must include
  `assembly_task_id` exactly or include one task with
  `root_owner_class: "assembly"`.
- `assembly_policy: "none"` means the plan is a single serial bundle and MUST
  omit an assembly task. Do not create an `ASM-*` task or
  `root_owner_class: "assembly"` under this policy. If the plan needs two or
  more parallel bundles, first change the contract to
  `assembly_policy: "declared_task"` and reserve a distinct assembly owner,
  or coarsen the work into one serial bundle. Never emit a parallel map plus
  an assembly task while the contract remains `none`, because that creates an
  owner collision/self-lock.
- Root scaffold ownership is an explicit task-map fact. Set
  `refactor_contract.workspace_root_owner_required: true` (or a top-level
  `workspace_root_owner_required: true`) only when this delivery must change
  or validate a root-level scaffold/entrypoint, and assign that root path to a
  task. Omit it or set `false` for an imported-project/local patch. This does
  not relax task schema, path, evidence, or multi-bundle assembly validation.
- Do not emit success when a declared workflow assembly task is missing. Emit
  the configured failure event with the missing id and the proposed fix.

### Gate rejection feedback (mandatory)

If artifact/admission validation rejects a candidate plan, the next plan
attempt MUST read `artifact-gate-diagnostics.json` (or the equivalent
`diagnostics_ref`) and make a concrete delta addressing every reported
contract violation. An `assembly_policy=none` rejection must be repaired by
removing the assembly task and serializing the map, or by changing the
contract and assigning assembly to a distinct role. Re-emitting the same
invalid map, or triggering a fresh scan without carrying the diagnostics into
plan context, is not recovery and must not be reported as plan progress.

## Assembly Task: Required When the Plan Has >1 Parallel Bundle

Parallel writer bundles each build in isolation, so NOTHING owns the
cross-bundle wiring or the end-to-end behavior. That gap is invisible to each
bundle's own unit tests and only surfaces at candidate verification as
`integration.failed` / `test.failed` — e.g. the assembled CLI is non-functional
because no task owned the root entrypoint that wires the bundles together.

Count independent writer bundles by their actual ownership and dependency
topology. An independent audit can retain its own reviewer `owner_role` when its
Task Pipeline entry is `verify_only`, its evidence declares `write_free: true`,
and its explicit `allowed_paths: []` has no other write claims. Pool lanes
and these read-only audits do not create separate writer bundles. When the shared entrypoint is already wired
and frozen, identify its baseline and assign integrated journey evidence to an
existing in-scope task with Candidate Verify on the assembled target. Preserve
all source-defined tasks, write scopes, and declared assembly policies. Newly
required cross-bundle wiring still needs an authorized writer.

Whenever the plan has more than one parallel writer bundle, emit exactly one final
**assembly task**:

- Give it an `owner_role` distinct from the feature tasks it depends on
  (for example, `dev-assembly` versus `dev-feature`). A different task id or
  later wave does not remove this constraint, even in a serial map. These are
  logical ownership labels, not permission to create extra runtime roles.
- `root_owner_class: "assembly"`. The deterministic plan gate checks for this;
  its absence is flagged `缺 assembly 任务`. Root-level paths (package
  entrypoint, `__init__`, CLI `main` wiring, `pyproject.toml`
  `[project.scripts]`, top-level glue) may ONLY be owned by this task.
- `blocked_by`: reach every required bundle through actual dependency paths.
  `wave` is presentation/order metadata, not an alternative dependency edge.
  Read the compiled route's completion/unlock policy: an Impl report alone is
  not independent Task Verify or admitted integration in task-pipeline routes.
- `verification`: local wiring/entrypoint checks owned by `task_verify`, plus
  mandatory integrated journeys and the agreed regression scope at
  `candidate_verify`. Preserve any source-required full suite, but do not
  invent one or execute a future candidate-only command during local Verify.
- `acceptance`: observable assembly behavior and its separate local/final
  evidence responsibilities; a command list alone is not the behavior spec.

Read pool limits from the effective profile. A reusable task-pipeline pool
limits simultaneous workers, not total task count; it may execute multiple
waves. Only apply a total-bundle cap when the configured writer contract
actually declares one. Never coarsen independent behaviors solely to fit all
tasks into one dispatch. A single-bundle/simple-serial plan needs no separate
assembly task when its final task owns and verifies the complete wiring.

For small greenfield PRD/issue products, prefer a serial scaffold → feature →
assembly/wiring wave plan over parallel horizontal slices. If you choose not to
emit a separate assembly task, the final wiring task must own the package
scaffold/entrypoint paths and explain why the plan is serial rather than
parallel.

## Fail Closed

Do not emit `task_map.ready` if `task_map_ref` is missing, unreadable, or points
to markdown. Emit the configured failure event with a concrete reason instead.

Do not emit `task_map.ready` in strict/release workflows when any task lacks a
task-level source anchor and no `source_index_ref` maps that task id to anchors.

Plan fingerprint dedupe: when plan approval is enabled, minting a plan whose
stage + pdd + task set matches a still-pending plan is suppressed — the kernel
emits `plan.minting.suppressed` (`reason: pending_plan_same_fingerprint`, with
`duplicate_of` naming the pending plan) and holds the new plan instead of
minting it. A replan must materially change the task set or wait for the
pending plan to be approved/rejected; re-emitting the same map is not a retry.

Rework quarantine: once candidate rework for a pdd has escalated
(`human.escalate` from `integration.failed` / `review.rejected` /
`test.failed` / `judge.failed`), a later `task_map.ready` for that `pdd_id`
does not auto-restart implementation unless its payload carries
`operator_authorized: true` or `rework_of`; without one of those it is
refused as `candidate.rework.quarantined`.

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
