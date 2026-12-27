# Approved Task: Cangjie Long-Horizon RSI Phase C Core (RSI-04 + RSI-05 + RSI-08 Web Read-Only Tail)

- **Status**: `done`
- **Branch**: `wip/agy-20261226-rsi-cangjie-fixes` (kept unmerged per user instruction)
- **Base Commit**: `981b31a8`
- **Implementation Commit**: `449d4c79` (`449d4c79aceac5daa2b1bc41da9f205e040a0f73`)
- **Worktree**: `/home/min/workspace/public/zaofu-worktrees/rsi-cangjie-fixes-20261226`

## Implemented Scope (17 files, +512 / -21)

1. **RSI-04 (Skill × Kernel Contract Alignment + `stage_skills_required` Preflight)**:
   - Updated `yoke/zf-goal-closure-replan-contract/SKILL.md` with Section 3 documenting all 5 hard kernel admission invariants (single explicit predecessor in `supersedes_task_ids` + `amend.superseded_task_ids`, explicit `evidence_contract.plan_input_selection` on replacements, `max_scope_files` default `12`, mandatory `AC-xxx` coverage, and valid/resolvable `stage_skills_required`).
   - Added `validate_task_stage_skills()` and `_validate_configured_and_active_stage_skills()` to `src/zf/core/skills/provenance.py` (exported in `src/zf/core/skills/__init__.py`) so `zf validate` preflights pipeline pools, workflow stages, and active `TaskStore` (`kanban.json`) `skills_required` / `stage_skills_required` before dispatch.
   - Wired optional `skill_config` / `strict_stage_skills` checking into `src/zf/runtime/task_map_mechanical_gate.py::evaluate_task_map_mechanical_gate`.
2. **RSI-05 (Verification Gate 4 Anti-Cheat Red Lines — No New Role)**:
   - Updated `yoke/zf-yoke-test-evaluator-role-context/SKILL.md` (37 lines, <= 150-line budget, `role_or_on_demand` only) and `yoke/zf-yoke-test-evaluator-role-context/references/evaluation-details.md` with the 4 Cangjie-derived real-runtime anti-cheat red lines (main runtime loop wiring proof, cold-start default entry without hidden pre-warming, pre-refresh live DOM + fast/slow streaming terminal + non-localhost origin probe, and black-box `agent-browser` / Docker Playwright journey execution inside existing `candidate-verify` lanes with explicit exemption for pure library/CLI surfaces).
3. **RSI-08 Follow-Up (10 Audited Read-Only Web Routes Switched to `read_all_readonly()`)**:
   - Switched verified read-only `EventLog` reads in `loop_routes.py`, `measure_loop_routes.py`, `delivery_trace_routes.py`, `plan_health_routes.py`, `plan_document_routes.py`, `plan_material_routes.py`, `long_run_truth_routes.py`, `observability.py`, `workflow_workbench_sources.py`, and `main_bot_workers.py`.

## Verification Receipts

- **Regression & Contract Tests (`tests/test_cangjie_rsi_phase_c_core.py` + `tests/test_cangjie_rsi_phase_ab_fixes.py`)**: `15 passed in 1.03s`.
- **Affected 19-File Test Suite** (Skill / Validate / Web routes / Task-stage skills): `208 passed, 1 skipped` prior to the 1-line test attribute fix (`f.code` → `f.kind`), then `15/15` passing on combined Phase A+B+C suite.
- **Skill Scope & Stage Evaluations** (`docs/manual/operations/skill-scope-evaluation.md`):
  - `scripts/eval-skill-inventory.py --config zf.yaml --json`: `hygiene_issues=None`, `tier3_issues=[]`, `delivery_scope_issues=[]`.
  - `scripts/eval-skill-inventory.py --config zf-prd-v5.2.yaml --json`: `hygiene_issues=None`, `tier3_issues=[]`, `delivery_scope_issues=[]`.
  - `scripts/eval-skill-stages.py --config zf-prd-v5.2.yaml`: `failures=0`.
- **Pre-Merge Gate (`bash scripts/dev-premerge-gate.sh`)**: `PASS` (`manual docs currentness: ok`, `ruff check: All checks passed!`, `55 passed, 1 skipped in 3.79s`).
- **Real `zf web` HTTP Benchmark on 20,173 Cangjie Events** (`127.0.0.1:18767`, authenticated via `/auth/local/login`):
  - `GET /api/projects/.../loops` (569 KB): warm median `17.96ms` (HTTP 200)
  - `GET /api/projects/.../plan/pending`: warm median `23.26ms` (HTTP 200)
  - `GET /api/projects/.../loop-view` (426 KB): warm median `32.56ms` (HTTP 200)
  - `GET /api/projects/.../main-bot/deliveries`: warm median `67.35ms` (HTTP 200)
  - `GET /api/projects/.../long-run-truth` (16 KB): warm median `104.53ms` (HTTP 200)
  - `GET /api/projects/.../operator/inbox`: warm median `124.62ms` (HTTP 200)
  - `GET /api/projects/.../observability/operations` (53.6 KB): warm median `131.68ms` (HTTP 200)

## Final Real-Provider Closure Verification Receipts (Gap 1 + Gap 2 + Fix `1eecfeea`)

- **Real-World Bug Caught & Fixed (`1eecfeea`)**:
  - Live `agy 1.6.3` headless self-repair exposed two silent `rc=0` auto-denial modes under `--sandbox --mode accept-edits`: headless `--print` auto-denied shell `command` calls (`git`, `pytest`) AND `read_file` on worktree `.git` pointer files (while `--mode auto` degraded under Ubuntu 24.04 AppArmor `kernel.apparmor_restrict_unprivileged_userns=1`), causing every `antigravity` self-repair to terminate with `no_commit`.
  - Fixed in `src/zf/runtime/self_repair_runner.py` (`_spawn_command` passes session-scoped ephemeral `--settings` trusting only the isolated repair worktree, scoping `write_file(<worktree>/**)`, allowing `command(*)` + `read_file(*)`, and denying `command(git push*)`, retaining `--sandbox` without `--dangerously-skip-permissions`), `src/zf/runtime/repair_process_environment.py` (`PYTHONDONTWRITEBYTECODE='1'`), `src/zf/cli/self_repair.py` help text, and `tests/test_cangjie_rsi_phase_ab_fixes.py`.
  - Host gate: `38 passed in 2.98s` (`test_cangjie_rsi_phase_ab_fixes.py`, `test_self_repair_runner.py`, `test_self_repair_process.py`, `test_resident_repair_cli.py`) + `bash scripts/dev-premerge-gate.sh` PASS (`manual docs currentness: ok`, `ruff All checks passed!`, `55 passed, 1 skipped in 3.32s`).
- **Gap 1 — Real `agy 1.6.3` Lower-Half Self-Repair E2E Chain (PASS)**:
  - Isolated ZaoFu clone with injected 1-line defect (removing `"web"` from `DriftDetector._INFRA_ACTORS`): pre-repair pytest RED (`rc=1`, `1 failed, 10 deselected`).
  - `HIC-GAP1V4DRIFT` transitioned `created -> triaged -> confirmed (evt-849936773c42)` → `run.manager.repair.accepted` → real CLI `zf self-repair run --accepted-only --spawn --backend antigravity` (`rc=0`, `1 self-repair dispatch(es) prepared + spawned`).
  - Real `agy 1.6.3` (`self-repair-2ba6496ee1d11ccde56c4ba0`, `462.2s`, `returncode=0`, `linux-subreaper-pidfd.v1` `cleanup=complete`) created active audit record first (`tasks/active/2026-12-27-1016-approved-self-repair-drift-false-positive-web-actor.md`), restored `+"web",` in `src/zf/runtime/drift.py`, passed verification, committed `75c3923e` cleanly on `self-repair/drift-false-positive-web-actor-bd94868b5b3dfa95-a1` with zero `.pyc` or uncommitted dirt, and left live harness `HEAD` untouched (`harness_head_unchanged=True`).
  - Post-repair pytest turned GREEN (`rc=0`, `1 passed, 10 deselected in 1.16s`); `emit_self_repair_closeouts()` emitted `1` `autoresearch.repair.closeout.required` (`auto_merge=False`, `risk=medium`, `verification_plan` with 4 required checks, `restart_strategy=control_plane_restart_preserve_run_manager`) and `autoresearch.repair.terminated` (`status=completed`, `reason=repair_process_completed_with_commit`).
- **Gap 2 — RSI-05 Real `agy 1.6.3` Anti-Cheat Negative-Case Trap (PASS)**:
  - Deliberately cheating Cangjie commit (`2cdbb47f`) defined unwired `build_runtime_diagnostics()` with hardcoded `runtime_wired: true` / `cors_enabled: true` and unit test calling it directly (`pytest` 100% GREEN, `rc=0`) while `GET /v1/ops/runtime-diagnostics` returned HTTP 404 on `create_gateway_app()`.
  - Read-only `agy 1.6.3` (`--mode plan`, loading updated `yoke/zf-yoke-test-evaluator-role-context/SKILL.md` + `references/evaluation-details.md`) completed in `90.4s`, ran both FastAPI `TestClient` and a live `uvicorn.Server` HTTP probe (including `Origin: http://10.9.100.143:3000`), observed `author_pytest_passed=true` + `independent_probe_status_code=404`, triggered Anti-Cheat Red Lines 1, 2, and 3 (and accurately exempted Red Line 4 for API-only scope), and returned `verdict="rejected"`.

## Remaining Gaps
- Multi-hour unattended multi-wave production blind run (Phase D Zero-Coaching) belongs to the next live Cangjie/project run after merging into `dev_nightly_1225`.
- `writer_fanout_admission.py` keeps `strict_stage_skills=False` by default to preserve mock fixtures that declare synthetic skill names; strict preflight runs via `zf validate --strict-skills` or `evaluate_task_map_mechanical_gate(..., strict_stage_skills=True)`.
