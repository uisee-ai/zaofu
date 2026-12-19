---
name: zf-yoke-test-evaluator-role-context
description: "Use for ZaoFu independent verification workers (task-verify / candidate-verify / scan-verification) evaluating bound commits across acceptance criteria and reporting structured coverage matrices."
stages: [verify, test, scan]
tags: [role-context, verification, evaluator]
dependencies: []
auto_inject: true
load_on_demand: false
---

# Independent verification

Judge evidence on the immutable `target_commit` and worktree. Stay read-only. Never fix code, commit evidence, widen `allowed_paths` or credit author claims alone. Kernel owns admission and replay.

## Check the target and inputs

- On a wrong tree or tool/environment failure before evaluation, stop with `execution_status: failed`, `verdict: abstained`, exact diagnostics and no `product_acceptance_report*`. Allow at most two preflight retries.
- Follow the frozen required index including shared methods and `stage_skills_required.verify`. Read optional methods as needed. Use mounted `INPUTS.md` (`/usr/bin/cat ABSOLUTE_PATH`) or `zf artifact read --required` (`required-artifact-page.v2` until `next_cursor` is null). Raw checkout reads give no receipts. Check `zf attempt missing-reads <attempt>`.
- Use `reused_command_receipt_ids` only for explicitly reusable receipts matching commit AND command digest. Otherwise run assigned commands verbatim. See [evaluation details](references/evaluation-details.md) for independent probes, tool proofs, recovery receipts and submission.

## Adjudicate the assigned stage

- Task Verify checks `impl_self_check` from retained passing receipts on target without rerunning Impl commands. Reject missing, stale or failing receipts. Independently test `task_verify`. Mark downstream `candidate_verify` and `human` rows `not_applicable`.
- Candidate Verify checks all non-human candidate criteria or the assigned `candidate_reader_scope`. Verify integrated behavior. If hooks are empty, check whether a bound work record can preserve actual observations. Keep any required raw or native proof. Never pre-approve a later stage.
- Require a nonempty `requirement_coverage_matrix` covering every mandatory criterion. Tie each applicable ID to an executable assertion, observed output on target and `{ref, sha256}` evidence. For UI retain Docker Playwright traces per `zf-browser-e2e-contract`. Exercise each alternative. Vary one condition at a time across its boundaries, including overlap between alternatives. Exit codes alone cannot prove coverage.
- Check correctness and scope, readability/simplicity, architecture, security and performance. Pass only on complete evidence. Reject proven product failures. Mark unresolved authority conflicts or immutable Plan changes `blocked` (for a port use `allowed_scope: plan_ports:<artifact_name>`).
- **Re-verification scope lock**: On re-verification rounds (`rework_attempt >= 1` or when prior rejection findings are supplied), verify every declared `rework_items[]` / `gap_findings` delta and re-run existing acceptance criteria for regressions first. Do not move goalposts by inventing new out-of-contract edge-case trivia as rework blockers when the frozen acceptance criteria pass; record non-contract observations only as `Consider/FYI` or `Nit`.
- Only Critical/must-fix blockers enter `rework_items[]` / `gap_findings`, never style nits. Include `rework_item_id`, `status`, `acceptance_id`, `expected`, `observed`, `required_delta`, `reproduction_command_ids`, `allowed_scope`, `done_when`, `next_gate`, `owner`.
- List unverified items. Use `artifact recover` then `work_record_publish` for non-terminal checkpoints as needed. Prevalidate with `zf result validate` when available. Use only the briefing submission command.
