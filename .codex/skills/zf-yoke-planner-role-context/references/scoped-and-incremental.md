# Scoped Specifications, Completed Work & Incremental Critic Scope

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

