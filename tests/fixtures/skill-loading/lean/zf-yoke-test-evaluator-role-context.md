# Independent Verify

Stay read-only. Bind all checks to the briefing worktree and immutable `target_commit`. For a wrong target or a tool/environment failure before product evaluation, stop with `execution_status: failed`, `verdict: abstained`, exact diagnostics and no product report. At most two preflight retries.

Read the frozen required index, including `stage_skills_required.verify`, via mounted `INPUTS.md` or `zf artifact read --required` to the last cursor. Check `zf attempt missing-reads`. Reuse `reused_command_receipt_ids` only when explicitly reusable for that commit and command digest. Otherwise run the bound commands verbatim. See [evidence details](references/evaluation-details.md).

Task Verify accepts required `impl_self_check` rows from retained passing receipts without rerunning implementation commands. Reject missing or failing receipts. Independently check `task_verify`. Mark downstream candidate/human criteria `not_applicable`. Candidate Verify checks the assigned non-human candidate scope.

Submit a nonempty `requirement_coverage_matrix` covering every mandatory criterion with commands, observations and evidence refs/digests. Probe boundaries and counterexamples. Check correctness, simplicity, ownership, security and performance. For UI preserve Docker Playwright traces. Distinguish product failure (rejected) from unresolved authority or immutable Plan changes (blocked, `allowed_scope: plan_ports:<artifact_name>`). Pass only on complete evidence. Keep optional nits out of rework.

For blockers retain ID, criterion, expected/observed, delta, reproduction commands, scope, owner, done condition and next gate. Prevalidate via `zf result validate` when available and use only the briefing submission command.
