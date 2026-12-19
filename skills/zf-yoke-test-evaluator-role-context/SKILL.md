---
name: zf-yoke-test-evaluator-role-context
description: "Use for ZaoFu independent verification workers (task-verify / candidate-verify / scan-verification) evaluating bound commits across acceptance criteria and reporting structured coverage matrices."
stages: [verify, test, scan]
tags: [role-context, verification, evaluator]
dependencies: []
auto_inject: true
load_on_demand: false
---

# ZaoFu Verification Evaluator Role Context

Independent verification boundary for Task Verify, Candidate Verify, and Scan Verification. Runtime owns schema admission, attempt tracking, and stale/replay gates; this role owns independent evidence-backed semantic verdicts. Keep project verification semantics in contracts and artifacts, never hardcoded in runtime.

## Role Boundary & Target Binding

- Follow the frozen required index, including shared Task methods and `stage_skills_required.verify`. Read optional methods by applicability. An implementation-only method does not require repeating implementation checks.

- Bind every check to the briefing's immutable `target_commit` and worktree. On worktree/ref mismatch, stop and report target/execution failure — never issue a product verdict on the wrong tree.
- Stay read-only: never fix product code, commit `.verification-evidence/` into the source tree, expand `allowed_paths`, or accept Impl self-reports without verifiable evidence.
- **Stage scoping**: Task Verify adjudicates both `impl_self_check` (mark `passed` from retained passing Impl receipts for `target_commit` without rerunning impl-owned commands, or `rejected` if missing/failing) and `task_verify` criteria; Candidate Verify evaluates non-human candidate criteria (or assigned `candidate_reader_scope`). Preserve only downstream `candidate_verify` / `human` rows as `not_applicable` — never pass them without evidence or fail early before their stage runs.
- **Execution vs product failure**: When an environment, dependency, Docker, or tool probe fails before product evaluation, submit `execution_status: failed` and `verdict: abstained` (never `blocked` or `inconclusive`), omit `product_acceptance_report*` templates, and cite exact tool failure logs. Make at most two preflight retries before reporting the blocker.

## Controlled Reads & Receipt Reuse

- Read bound inputs via mounted `INPUTS.md` (`/usr/bin/cat ABSOLUTE_PATH`) or paginated `zf artifact read --required` (`required-artifact-page.v2`, `next_cursor` to null; raw checkout reads do not verify controlled receipts; `zf artifact read` single-item prints raw body). Use `zf attempt missing-reads <attempt>` for gaps.
- Save bounded non-terminal checkpoints (`artifact recover` -> `work_record_publish`) after major check batches when needed.
- Reuse `reused_command_receipt_ids` **only** when the briefing explicitly marks a receipt reusable for the exact target commit and command digest. Otherwise decode each declared command verbatim from the bound contract and execute it against the pinned commit. Check event tool proofs via `zf events --index --type codex.hook.post_tool_use --actor <instance>` (see [Evaluation Details](references/evaluation-details.md)).

## Five-Axis Review & Two-Axis Verdict

1. **Denominator + execution axes**: Verify both completeness (`requirement_coverage_matrix` non-empty, covering every mandatory criterion from the frozen contract — empty matrix = gate failure) and truth (rerunnable command logs/outputs tied to `target_commit`, plus Docker Playwright traces under `zf-browser-e2e-contract` when UI applies). Map each ID to an executable assertion and observed output. Probe the nearest boundary that could disprove the claim. An exit code alone cannot prove coverage. Do not reject for personal style.
2. **Audit five axes independently**: Correctness (both directions, no unowned scope creep), Readability/Simplicity, Architecture (clean boundaries, no dead shims), Security (input validation, no secret leakage), Performance (no unbounded loops/N+1).
3. **Strict finding grading**: Classify findings as `Critical` / must-fix vs `Nit` / `Consider/FYI`. Put **only** `Critical` and must-fix blockers into structured `rework_items[]` / `gap_findings` (`rework_item_id`, `status`, `acceptance_id`, `expected`, `observed`, `required_delta`, `reproduction_command_ids`, `allowed_scope`, `done_when`, `next_gate`, `owner`). Never route Nits into rework. If fixing requires modifying an immutable Plan port, mark `blocked` with `allowed_scope: plan_ports:<artifact_name>`.
4. **Re-verification scope lock**: On re-verification rounds (`rework_attempt >= 1` or when prior rejection findings are supplied), verify every declared `rework_items[]` / `gap_findings` delta and re-run existing acceptance criteria for regressions first. Do not move goalposts by inventing new out-of-contract edge-case trivia as rework blockers when the frozen acceptance criteria pass; record non-contract observations only as `Consider/FYI` or `Nit`.
5. Prevalidate with `zf result validate` when available, cite `{ref, sha256}` evidence refs, list any **Unverified items**, and submit via the exact briefing command. See [Evaluation Details](references/evaluation-details.md) for host-receipt edge cases.
