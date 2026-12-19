# Approved Task: Fix Three Live RSI Gaps & Re-Verify on Real PRD + Self-Repair

- **Status**: active
- **Branch**: `wip/agy-20261218-workflow-recovery-rsi`
- **Worktree**: `/home/min/workspace/public/zaofu-worktrees/workflow-recovery-rsi-20261218`
- **Base HEAD**: `210b2bf8`
- **Authorization**: User explicitly approved (`执行下一步吧，修复三个短板问题`).

## Goals

Fix the 3 concrete shortcomings exposed during the live `zf-prd-light-v5.2.yaml` evaluation on `billing-reconciler` (`tasks/done/2026-12-19-0933-approved-real-prd-light-v52-rsi-live-eval.md`):

1. **Shortcoming #1 (P0) — PRD #2 Multi-Round Rework Convergence & Budget Precision**:
   - **1A (`verify-lane-0` re-verify scope discipline)**: Evolve `skills/zf-yoke-test-evaluator-role-context/SKILL.md` (audited via `zf evolution rsi-audit`) so re-verify rounds focus on declared `rework_items[]` and existing acceptance-criteria regressions without inventing new out-of-PRD trivia blockers.
   - **1B (Incremental post-verify writer continuation)**: Extend `src/zf/runtime/writer_failure_continuation.py` so when independent Verify rejects a writer's cleanly completed, kernel-published, in-scope commit (`fanout.child.completed` + `task.ref.updated`), rework continues incrementally from that verified commit (`published_task_rework_continuation`) instead of resetting `worker/dev-lane-0` back to `dev` and discarding Round-1 work.
   - **1C (Fresh non-cache token budget accounting)**: Add first-class `non_cache_token_budget` to `ExecutionProfileLimitsConfig`, `WorkflowRunLimitsConfig`, `src/zf/core/config/loader.py`, `src/zf/runtime/workflow_budget_guard.py`, and `src/zf/runtime/workflow_budget_status.py` (preserving existing `token_budget` semantics and fail-closed guarantees), and configure `zf-prd-light-v5.2.yaml` (`token_budget: 0`, `non_cache_token_budget: 2500000`, `cost_budget_usd: 40`) so high Codex prompt-cache reads do not trigger false budget halts while real runaway spend remains strictly bounded.

2. **Shortcoming #2 (P1) — Fast Deterministic Incident Triage Path for `autoresearch.loop`**:
   - Add `src/zf/autoresearch/incident_triage.py` for bounded, read-only, digest-verified incident triage from `RunManager` diagnostic handoffs (`context_ref`, `read_set_ref`, `source_event_ids`), preserving unknown outcomes (`status: "unknown"`, explicit `diagnosis_owner`) and emitting structured reports + optional bounded repair proposals without blindly spinning a 7200s nested `tests.e2e.run_mixed` cluster.
   - Wire `--fast-incident-triage` into `zf autoresearch loop`, `LoopConfig`, `resident_commands.py`, and align `INCIDENT_REPRODUCTION.timeout_seconds` with the 30-minute debug cap (`1800s`).

3. **Shortcoming #3 (P1) — `self_repair_runner.py` Linked-Worktree Sandbox `git commit` Permission Boundary**:
   - Update `src/zf/runtime/self_repair_runner.py::_spawn_command` to resolve `--git-common-dir` for linked repair worktrees and pass `--add-dir <git-common-dir>` to `codex exec --sandbox workspace-write`, allowing real Codex self-repair sessions to run `git add` & `git commit` cleanly inside the isolated repair worktree while keeping sandbox confinement intact.

## Step -> Verify Plan

1. **Fix #1 (1A + 1B + 1C)** -> Verify with `zf evolution rsi-audit`, `pytest tests/test_writer_failure_continuation.py tests/test_workflow_budget_guard.py tests/test_workflow_budget_projection.py tests/test_workflow_budget_status.py tests/test_controller_blocking_rollout.py tests/test_prd_v5_config.py`.
2. **Fix #2 (Fast Incident Triage)** -> Verify with new `tests/test_autoresearch_incident_triage.py` + `tests/test_autoresearch_diagnostic_context.py tests/test_autoresearch_diagnosis_resource_policy.py tests/test_autoresearch_resident_sidecar.py tests/test_cli_autoresearch_loop.py`.
3. **Fix #3 (Self-Repair Linked-Worktree Sandbox)** -> Verify with updated `tests/test_self_repair_runner.py`.
4. **Repo Gate** -> Verify with `uv run ruff check` on all modified/added files + `bash scripts/dev-premerge-gate.sh`.
5. **Real-Provider Live Re-Verification (Real Codex `gpt-6.2-sol` / `gpt-6.2-astra`)**:
   - **Live Check A**: Run `billing-reconciler-v2` end-to-end with `zf-prd-light-v5.2.yaml` (`zf prd run docs/prd/billing-reconciler-v2.md --apply`), confirming convergence + `ship` to `dev` (`run.goal.completed`, zero false token-budget halt, incremental continuation if Verify rejects).
   - **Live Check B**: Run real-Codex `self_repair_runner` (`spawn=True, backend="codex"`) on an isolated ZaoFu clone worktree, proving `codex exec --sandbox workspace-write --add-dir <git-common-dir>` natively executes tests AND `git commit`s inside the repair worktree with zero host manual commit.
   - **Live Check C**: Run fast deterministic incident triage on a captured incident state dir and confirm sub-second structured output + digest verification.
6. **Report & Closeout** -> Clean up `/tmp/zf-*`, publish HTML report at `http://10.9.100.143:8180/rsi-three-gaps-live-reverify-report.html`, commit implementation + tests, then archive this task to `tasks/done/` in a separate commit.
