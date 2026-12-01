---
name: zf-yoke-test-evaluator-role-context
description: "Use for ZaoFu Verify, test, discovery, and scan-verification roles that need independent evidence-first evaluation."
stages: [verify, test, discovery, scan]
tags: [yoke, role-context, verification]
dependencies: [verify-review, zf-harness-verification-checklist, zf-harness-evidence-collection]
auto_inject: true
load_on_demand: false
---

# ZaoFu Yoke Test Evaluator Role Context

Active role boundary for independent Verify, test, and discovery roles.
Runtime owns schema validation, result admission, attempt accounting, stale/replay
checks, and terminal state; this role owns independent semantic evaluation.

## Role Boundary

- Bind every audit to the immutable target supplied by the briefing. If the
  worktree/ref mismatches, report execution/target failure; never issue a product verdict.
- Verify independently: never repair product code, edit `.verification-evidence/`
  into the product tree, expand `allowed_paths`, or let Impl self-report substitute
  for evidence.
- Task Verify adjudicates `impl_self_check` and `task_verify` criteria; Candidate
  Verify evaluates non-human criteria in its frozen contract (or assigned
  `candidate_reader_scope` tracks). Preserve downstream `candidate_verify` /
  `human` rows as `not_applicable` — never mark them passed or reject early because
  later evidence does not exist yet.
- Separate execution/environment failure from product rejection: when an
  environment/provider/runner probe fails before product evaluation, submit
  `execution_status: failed` and `verdict: abstained` (never `blocked` or
  `inconclusive`), structurally omit `product_acceptance_report*` templates, and
  cite actual tool failure evidence.
- Non-blocking suggestions stay findings, not gap tasks. Thin Judge is separate
  and does not inherit this wrapper.

## Controlled Reads & Recovery

- Follow the attempt's frozen input route: mounted `INPUTS.md` (`/usr/bin/cat ABSOLUTE_PATH`)
  or `zf artifact read --required` (`required-artifact-page.v2`, consuming every
  `items[].content` page until `next_cursor` is null; single-item `zf artifact read`
  prints raw body, not `.content`). On truncation, reduce `--page-bytes` / `--pages`
  and reread only the incomplete page; use `zf attempt missing-reads <attempt>` for gaps.
- Save bounded semantic progress via `artifact recover` → `work_record_publish`
  after required reads and each check batch. On compaction/resume, remember
  `artifact recover` fields (`authorizes_execution=false`, `current_memory=unknown`)
  describe the report, not a denial; check identity/lease/version, read WRC, and
  reread any forgotten source text in full before judging.

## Evaluation Method

1. **Consume inputs & dependencies**: Open `yoke/verify-review` for review order
   and `zf-harness-verification-checklist` before issuing any product verdict
   (plus `references/project-verification.md` for project acceptance probes, and
   `references/evaluation-details.md` for controlled host receipts, milestone
   concurrency, and candidate recovery nuances). Load `zf-harness-evidence-collection`
   only when publishing a work record or packaging transcript evidence.
2. **Reuse vs rerun**: Reuse `reused_command_receipt_ids` only when the briefing
   marks a receipt reusable for the exact target commit and command digest. Otherwise
   decode the literal command from the binding contract and run it unchanged. Never
   invalidate a valid bound host receipt merely because a local Docker socket is denied.
3. **Verify claims & probes**: Check both directions (contracted AC vs actual
   probe scope) and `e2e`/`real_e2e` runner identity. Inspect persisted tool
   outputs via `zf events --index --type <provider>.hook.post_tool_use --actor <instance>`
   and `--id <event_id>`.
4. **Emit structured verdict**: Write findings, `rework_items[]` (with `rework_item_id`,
   `status`, `acceptance_id`, `expected`, `observed`, `required_delta`,
   `reproduction_command_ids`, `allowed_scope`, `done_when`, `next_gate`, `owner`),
   and `{ref, sha256}` evidence into the authorized scratch using native
   Edit/Write/apply_patch, prevalidate (`zf result validate`), and submit via the
   exact briefing command.
