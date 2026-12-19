---
name: zf-self-repair
description: "ZaoFu AUTHORIZED self-repair playbook for Claude or Codex. Use ONLY when the operator has authorized auto-repair through a verified kernel dispatch, control-plane policy, or explicit environment override and an autoresearch bug_candidate / supervisor attention names a harness self-bug to fix. Turns a detected harness failure into a tracked loop: write a backlog, fix in an isolated worktree, verify with the candidate's success criteria, then hand off a clean candidate and active audit record for independent validation — or, on red verify or over the attempt cap, leave it un-merged and escalate. Never merges an unverified change; the backlog + commit trail is the audit record the operator follows."
---

# ZaoFu Self-Repair (Authorized, Tracked)

Close harness self-bug failures inside an isolated worktree without ever merging unverified code or bypassing operator authorization. Default repository-facing summary is Chinese unless requested otherwise.

## Mandatory Preconditions (Stop if Unproven)

1. **Verified Grant**: Prove at least one active route (`repair_authorization.py`): `ZF_AUTORESEARCH_AUTO_REPAIR=authorized`, parent `zf.yaml` `autoresearch.trigger_policy.repair_mode: bounded_repair`, or exact kernel dispatch (`run.manager.repair.accepted` / `run.manager.source_repair.dispatch_requested` / `autoresearch.repair.dispatch_requested`) matching attempt/fingerprint. Never infer parent grants from the copied checkout or fake global env vars.
2. **Concrete Bug & Scope**: Requires a bounded `bug_candidate` (`hypothesis`, `contract.scope`, `success_criteria`) or supervisor harness failure strictly within `src/zf/**` + `tests/**` (plus authorized governance audit path; never touch runtime stores, credentials, or external repos).
3. **Under Attempt Cap**: Default cap `N=2` or existing `done` backlog for same `fingerprint` -> `human.escalate` instead of retrying.

## Execution Loop

1. **Intake & Repro**: Check existing Tier-2 `diagnosis.completed` conclusions, consult `yoke/debugging-triage` / `yoke/diagnosis` if stall-related, and reproduce the signal against current `HEAD` (check whether the detector itself false-fired!). If it no longer reproduces, mark verified-resolved and stop.
2. **Write Audit Backlog First**: Use the audit path bound by the repair dispatch. If the authorized governance scope permits a new approved task, use `tasks/active/YYYY-MM-DD-HHMM-approved-self-repair-<short-fp>.md` (`> 状态: active`, fingerprint, evidence IDs, hypothesis + repro, scoped fix plan, `step -> verify:` criteria) BEFORE code edits and only within the assigned scope. Report a missing grant rather than creating files outside that scope.
3. **Surgical Isolated Fix**: Execute and verify exclusively inside the assigned repair worktree (never `cd` to source harness to edit/test; keep `git diff --stat` minimal; add failing-then-passing regression test).
4. **Hard Verify Gate**: Run `success_criteria` + focused regressions. **If RED**: leave `> 状态: active`, keep unmerged/uncommitted-to-live, request/emit `human.escalate`, and stop.
5. **Candidate Handoff (Never Merge/Push)**: Keep audit active with exact checks and `pending` closeout obligations (do not claim `done` early). Where Git commits in isolated branch are authorized, apply `zf-harness-commit-push` commit-only rules (stage explicit owned paths, include the fingerprint and candidate ID, leave the tree clean). Do not archive the audit or claim the live fix at candidate handoff. If the sandbox denies Git writes, exit cleanly and hand off delta for kernel publisher. Kernel mints `autoresearch.repair.closeout.required`; operator later follows [Apply Closeout](references/apply-closeout.md) — never run apply-closeout or push/merge from this skill.

## Output Line

`<fingerprint> -> <audit path> -> <candidate_ready|blocked> -> <candidate commit|publisher pending|diagnosis owner>`
