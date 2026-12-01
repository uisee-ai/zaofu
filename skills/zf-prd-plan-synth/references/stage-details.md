# PRD Plan Stage Details, Work Records & Non-Executable Drafts

Reference material for `zf-prd-plan-synth`.

## Human Review Presentation & Package Deduplication

- Populate `shared.human_review` and `tasks[].body.human_review` when `execution_spec`
  is enabled (or keep equivalent sections in accepted Plan Markdown). Store atomic
  Given/When/Then cases in `test_matrix.tests[]` and the complete register in
  `task_map.owner_decision_items` (explicit `[]` if none; never omit).
- On every resubmission, include `## 本次变更` per
  `zf-plan-execution-readiness/references/spec-revision-review.md`.
- Write complete JSON ports (`source_inventory`, `capability_matrix`,
  `acceptance_matrix`, `test_matrix`, `real_e2e_matrix`, `source_index`) once to
  disk via `<name>_ref` + `artifact_refs`; do not duplicate them inline in
  `plan_ports[].body`.

## Non-Terminal Work Records on Preflight Blockers

- When repeated preflight errors block submission and useful analysis exists,
  call `artifact recover` and publish via `work_record_publish --stdin`
  (`completed_actions`, `pending` with exact error codes/fields, `next_step`,
  `evidence_files: []`, optional `report_draft` with `{ref, sha256}`).
- On resume, read `work_record_read` via `artifact recover` and verify current
  bindings before continuing.

## Non-Executable Drafts (`diagnosis_review` & `owner_review`)

- **`candidate_diagnosis_only`** (when contract + owner reply suffice for diagnosis
  without writer authority): submit `candidate_kind="diagnosis_review"`,
  `execution_status="completed"`, `result_semantics="artifact_production"`,
  `recommendation="abstain"`, `owner_decision_items=[]`, Markdown diagnosis +
  `source_index` ref/sha256, preserved `operator_feedback`, and per-`finding_id`
  `finding_results` (`supported|refuted|unknown`).
- **True unresolvable business conflict** (never use for provider/transport faults):
  submit `candidate_kind="owner_review"` with `plan_artifact_ref/sha256`,
  `source_index_ref/sha256`, and blocking `owner_decision_items[]` so Critic can
  route the choice to the owner checkpoint.
