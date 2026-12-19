---
name: zaofu-bug-fix-cycle
description: "Manual operator recovery after zaofu.bug.detected in a managed project, only when automatic repair has not taken ownership."
---

# zaofu-bug-fix-cycle

Operator-mediated fix playbook when an external project's `events.jsonl` emits `zaofu.bug.detected` and automated `zf-self-repair` has **not** taken ownership (`zf` never patches itself in-flight).

## Escalation Boundaries (Never Overlap Tiers 3 & 4)

1. `yoke/debugging-triage` — task-local worker Stop-the-Line triage.
2. `yoke/diagnosis` — Tier-2 `diagnosis.requested/completed` stall diagnosis inside target project.
3. `zf-self-repair` — authorized automated harness self-bug loop (`ZF_AUTORESEARCH_AUTO_REPAIR=authorized`).
4. **`zaofu-bug-fix-cycle` (this playbook)** — manual operator intervention on `zaofu.bug.detected` (mutually exclusive with Tier 3 for the same bug).

## Signal Payload (`zaofu.bug.detected`)

Registered in `KNOWN_EVENT_TYPES` (`wake_pattern`), emitted by `orchestrator.py`: `signature` (`ship_block_loop | respawn_failure_cascade | judge_failure_loop`), `confidence`, `evidence_event_ids`, `suggested_fix_area`, and `run_state_snapshot` (`pdd_id`/`blockers` for `ship_block_loop`, `instance_id` for `respawn_failure_cascade`, `task_id`/`rejection_summaries` for `judge_failure_loop`; `occurrence_count`).

## Procedure (Step 0 Read-Only CLI + 4 Manual Steps)

- **0. Diagnose**: Inside target repo run `zf bug-fix-cycle [--state-dir DIR] [--signature NAME] [--json]` (strictly read-only; reads snapshot, evidence IDs, and prints the 4 manual steps).
- **1. Bookmark the target**: Recheck repair ownership. Stop if another repair owns this incident. Resolve the target project's `project.state_dir` from its project context. In an approved, unique temporary directory under that state directory record the target, signature, branch, HEAD and working tree status. Never sweep unrelated changes into a stash. Pause if pending work needs a separate handoff.
- **2. Patch ZaoFu**: Reproduce against the assigned ZaoFu checkout. Add a regression test, run affected checks, and commit only authorized paths in that checkout. Push only on explicit request.
- **3. Restart the target watcher**: Only with operator approval, verify the intended project and process, use its documented restart command and confirm fresh `session.started` and `loop.started` events.
- **4. Resume**: Confirm the bookmarked checkout and preserved edits, then verify the original blocker is cleared. An authorized operator may record `zaofu.bug.fix_applied` through `zf emit` with the signature, verified fix commit and evidence IDs. This audit event alone does not resume work.
