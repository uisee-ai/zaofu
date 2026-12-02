---
name: zaofu-bug-fix-cycle
description: "Operator playbook for resuming cangjie work after zaofu.bug.detected — stash, fix in ZaoFu repo, restart watcher, resume."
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
- **1. Stash & Bookmark Target Tree**: `cd /path/to/project && git stash push -u -m "zaofu-fix-pause-<sig>"` and save branch/HEAD in `.zf/tmp/fix-cycle-bookmark`.
- **2. Patch ZaoFu Repo**: Read referenced events, reproduce against current ZaoFu `HEAD` first, add a TDD regression test replaying those events (`yoke/tdd-evidence`), verify focused + `pytest --no-cov -q`, commit to `dev` (or work branch; never `master`, never force-push/amend pushed commits), and push per operator policy.
- **3. Restart Target Watcher**: `cd /path/to/project`, stop old process and restart `zaofu/.venv/bin/python -m zf.cli.main start &`; confirm `session.started` + `loop.started`.
- **4. Resume Target Task**: Run `git stash pop` in target repo, then emit skill-owned audit marker:
  ```bash
  zf emit zaofu.bug.fix_applied --payload '{"bug_signature":"<sig>","fix_commit":"<sha>","evidence_event_ids":[...]}'
  ```
  Note: `zaofu.bug.fix_applied` is audit-only (`KNOWN_EVENT_TYPES` does not route it); watcher restart + popped tree drive orchestrator's normal tick/wakeup resumption (`ship-block-loop` may need one manual ship retry). Note: automated β-3 CLI stash/restart remains unimplemented — keep running manual steps 1–4 after Step 0 CLI output.
