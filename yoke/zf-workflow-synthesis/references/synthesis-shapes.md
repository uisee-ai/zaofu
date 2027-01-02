# Workflow Synthesis Shapes & Stage Team Rules

## Output JSON (`workflow-synthesis-result.v1`)

For a live v1 request, copy the supplied request ID, revision and requirement
digest exactly. Omit `requirement_ref` when the contract omits it. The provider
adapter binds this path before admission. Existing stored or explicitly
supplied results still require the full reference. Follow the supplied schema
for other protocols.

Return a single raw JSON object without prose or code fences.

```json
{
  "schema_version": "workflow-synthesis-result.v1",
  "request_id": "current request id",
  "request_revision": 1,
  "requirement_digest": "exact supplied digest",
  "selected_flow_family": "IssueFlow",
  "short_flow_spec": {
    "flow_family": "IssueFlow",
    "purpose": "bounded purpose",
    "parameters": {"lanes": 1, "strictness": "standard"}
  },
  "decision_rationale": "why this family fits",
  "assumptions": [],
  "open_questions": [],
  "requested_roles": [],
  "requested_skills": [],
  "requested_profiles": ["direct-v1"],
  "completion_profile": {"delivery_policy": "report_only", "completion_threshold": "", "required_artifacts": []},
  "risk_hints": []
}
```

## Optional Parameters (`plan_review`, `candidate_verify_width`, `stage_teams`)

- `candidate_verify_width`: `1..lanes` for blocking Task Pipeline (`1` for simple single-task; `>= 2` only with distinct dimensions; never waives acceptance/Judge).
- `plan_review`: `{mode: none|targeted|full, reason: "<source-backed>", focus: ["named concern"]}` (`none` removes `plan-critic` from `requested_roles`; `targeted` needs explicit `focus`; `PrdFlow light` omits `plan_review`; never weaken owner-required review).
- `stage_teams` (OA team mode, listing registered readers in `requested_roles` with per-delegation `selection_reason` + `completion_condition`):
  - `plan`: `{reason, author, members}` (`obligation_id`, `role`, `question`, `input_refs` to files/section anchors — no dirs — optional `input_alternatives`, `expected_output`; `required: false` sets `coverage_owner`). Reserve extra seats in `reserve_roles`.
  - `task_verify`: `{reason, mode: "oa_run_plan"}` (blocks `pre_impl` checkpoint for Run Plan delegation).
  - `candidate_verify`: `{reason, width}` plus optional `integration_checks` (`check_id`, >= 2 `task_ids`, `assertion`) and `members`.
  - `judge`: `author` (`authorized_judges`), required/advisory `members`, `objectives`, and `questions: [{question_id, question}]`. Reassignments keep prior contracts with `disposition: {status: "reassigned", reason, previous_proposal_digest, previous_run_id}`.
