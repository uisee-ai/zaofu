# Approved Task: Cangjie Long-Horizon RSI Phase A+B Fixes & Local Verification

- **Status**: `done`
- **Branch**: `wip/agy-20261226-rsi-cangjie-fixes`
- **Base Commit**: `633a381f` (`dev_nightly_1225`)
- **Implementation Commits**: `39ac8a3a`, `4c7ef834` (`AntigravityAdapter.capabilities.context_usage_reader=True`)
- **Worktree**: `/home/min/workspace/public/zaofu-worktrees/rsi-cangjie-fixes-20261226`
- **Authorized Scope**: Phase A + Phase B RSI core fixes on `dev_nightly_1225` + L1 replay verification on real Cangjie 20,173-event slice + L2 live `agy 1.6.3` verification on clean local Cangjie copy (no merge into `dev_nightly_1225`, no push, no mutation to `10.9.100.142`).

## Implemented Changes (18 files, +1443 / -57)

1. **RSI-02 (`AntigravitySessionReader` + `self_repair_runner` Antigravity backend)**:
   - Added `src/zf/runtime/antigravity_session_reader.py` (`AntigravitySessionReader`, `antigravity_transcript_mtime_age_s`), registered in `src/zf/runtime/backend_session_reader.py` with `("gemini-", 1_000_000)` context window, and removed the `is_configured_orchestrator_role` skip in `src/zf/runtime/orchestrator.py` when wiring disk usage readers.
   - Added `"antigravity"` / `"agy"` support in `src/zf/runtime/self_repair_runner.py::_spawn_command` using `[..., "--print", briefing]` (validated directly against real `agy 1.6.3`, which caught `--print` flag argument positioning during L2 live testing).
2. **RSI-03 (`drift.py` + `liveness_guards.py`)**:
   - Expanded `_OBSERVATION_EVENT_TYPES` and `_INFRA_ACTORS` (`"web"`), and skipped `origin == "kernel"` in `src/zf/runtime/drift.py::_check_repeat_decisions`.
   - Added `has_active_antigravity_progress()` in `src/zf/runtime/liveness_guards.py` and wired it into `should_exempt_stuck_for_active_work()` (bounded by `IN_FLIGHT_TOOL_GRACE_MAX_S = 1800s`).
3. **RSI-01 & RSI-07 (Three-Brain Unification + Fast Triage Seal + Candidate Review Fixes)**:
   - Propagated L0 `triage.json` structured summary from `src/zf/autoresearch/resident.py::_load_fast_triage_diagnosis` into `autoresearch.loop.completed` (`kind="autoresearch_fast_triage"`).
   - Added `src/zf/runtime/hic_triage_bridge.py` and registered `autoresearch.bug_candidate.triaged` in `src/zf/core/events/known_types.py` and `src/zf/runtime/orchestrator_reactor.py`; wired into `src/zf/runtime/run_manager.py` so L0 fast triage preserves open `triaged` HIC bundles instead of terminal `dismissed`, and Brain A (`run.manager.agent.recommendation`) evidence/scope enriches matching open `HIC-*` bundles without expanding repair authority.
   - Sealed `src/zf/runtime/escalation_terminal.py::_request_stage_cap_autoresearch` with a verified `context_ref` sidecar and `triage_mode="fast"` so `ar-stage-replan-*` always routes via `--fast-incident-triage`.
   - Fixed `src/zf/runtime/candidate_aggregate_review.py` + `src/zf/runtime/run_manager.py` (`_post_verify_action`, `_effect_event_matches_scope`) so candidate-scope `orchestrator-rework-triage` expects `orchestrator.semantic.decision.{applied,admitted}` bound by `effect_request_event_id`/`workflow_run_id`, and suppressed obsolete `candidate-review-unavailable` alerts when `binding_error == "candidate recovery target superseded"`.
4. **RSI-08 (`EventLog` Fast Copy + Read-Only Projection Path)**:
   - Replaced `copy.deepcopy` + `dataclasses.replace` in `src/zf/core/events/log.py::_copy_events` with `_fast_copy_json` + `_clone_event`; added `EventLog.read_all_readonly()` and wired read-only hot paths (`EventLog.count`, `events_for_task`, `query`, `get_causation_chain`, and `src/zf/web/main_bot_deliveries.py::delivery_feed`).
5. **RSI-09 & RSI-10 (Worker Hygiene & Log Noise)**:
   - Exported `PYTHONDONTWRITEBYTECODE=1` in `src/zf/runtime/spawn_coordinator.py`.
   - Suppressed empty `[]` stdout spam under `--watch` in `src/zf/autoresearch/resident_cli.py`.

## Verification Receipts

### Host Unit / Integration / Pre-Merge Gate
- New regression suite (`tests/test_cangjie_rsi_phase_ab_fixes.py`): **11 passed**.
- Affected modules suite (71 test files: drift, liveness, autoresearch, self-repair, candidate review, escalation terminal, event log, main-bot deliveries, session readers, spawn coordinator, antigravity): **783 passed in 115.66s**.
- Post-L2 fix verification (`tests/test_cangjie_rsi_phase_ab_fixes.py` + `tests/test_self_repair_runner.py`): **33 passed in 1.98s**.
- Pre-merge gate (`bash scripts/dev-premerge-gate.sh`): **PASSED** (`manual docs currentness: ok`, `ruff check: All checks passed!`, `55 passed, 1 skipped in 3.03s`).

### L1 Replay Verification (Read-Only 20,173-Event Real Cangjie Slice)
- Dataset: `/tmp/cangjie-local-verify-20261226/cangjie-zf-readonly-slice/.zf-cangjie` (20,173 real events).
- **RSI-03 `DriftDetector` replay (step=5)**: **226 triggers → 0 triggers** (`-100.0%` false positives; genuine worker repeat-decision loop still triggers in unit tests).
- **RSI-01 Fast Triage & HIC preservation**: `triage.json` loaded **0/9 → 9/9**; HIC classification **9 dismissed / 0 triaged → 0 dismissed / 9 triaged**; Brain A → HIC bridge attached **2 direct real Cangjie recommendations** (`evt-dc0095dfea64 → HIC-C149A65433`, `evt-dbe8675f9a64 → HIC-F40FC08C3B`).
- **RSI-07a `ar-stage-replan-*` fast-triage seal**: `context_ref` created & verified on disk, `--fast-incident-triage` in resident command **`False → True`**.
- **RSI-07b `orchestrator-rework-triage` effect matching**: real Cangjie decisions (`evt-b8af4564c848 → evt-479e5610a5f6`, `evt-55d072b6df05 → evt-ebef1142ad3e`) **`False → True`** (both bound & legacy); superseded `candidate-review-unavailable` alerts on full 20,173-event replay: **0**.
- **RSI-08 `EventLog` & `delivery_feed` latency (20,173 events, idle CPU)**:
  - `EventLog.read_all()` warm (full isolated copy): `0.578s → 0.2616s` (**2.21× faster**).
  - `EventLog.read_all_readonly()` warm: `0.578s → 0.000171s` (**3,380× faster**).
  - `EventLog.count()` warm: `0.578s → 0.001073s` (**538× faster**).
  - `delivery_feed()` cold: `1.483s → 0.4554s` (**3.26× faster**); warm: `0.492s → 0.0250s` (**19.7× faster**, `parity=True`).

### L2 Real-Provider Verification (`agy 1.6.3` Live Probe on Clean Cangjie Copy)
- CLI version: `agy 1.6.3`.
- Caught and fixed a real CLI bug during L2 probe: `--print` in `agy 1.6.3` takes the prompt as its argument, requiring `[..., "--print", briefing]` instead of leading `--print`.
- Re-ran live probe via `self_repair_runner._spawn_command("antigravity", ...)` with `PYTHONDONTWRITEBYTECODE=1`:
  - Exit code: `0` in `9.08s`, stdout: `'L2_AGY_PROBE_OK'`.
  - Brand-new session discovered via `conversation_summaries.db`: `ae78d31a-e7f4-4032-ab96-d8cccae809e5`.
  - Real `agent.usage` built via `AntigravitySessionReader` + `build_disk_usage_event`: `model="gemini-4-neon-xhigh"`, `input_tokens=12648`, `output_tokens=107`, `model_context_window=1_000_000`, `context_usage_ratio=0.0126`, `provider="antigravity"`.
  - Real liveness guard check against live transcript (`age=1.23s`): `exempt=True`, `detail="antigravity_transcript_active:1.2s"`.
  - Worktree `.pyc` count: `0`.

### Tier 1 Local Multi-Process Runtime Smoke (Real `zf start` + `resident --watch` + `zf web`)
- **Test 1 (`zf start` + real `agy 1.6.3` in private tmux)**:
  - Booted in `5.1s`; `/proc/<pid>/environ` confirmed `PYTHONDONTWRITEBYTECODE=1`; worktree `.pyc = 0`.
  - Orchestrator background observer discovered real session `f8c64313-1f70-47f0-95da-cfd9a4f95245` (+2.0s) and background usage poll automatically emitted `agent.usage` (`evt-cca06b510285`: `12,816 in / 221 out`, `gemini-4-neon-xhigh`, `1,000,000` window despite `120,000` config fallback, `ratio=0.0128`) at +6.0s.
  - `worker.drift.detected = 0`; `liveness_guards` matched `antigravity_transcript_active:1.2s`.
  - Also caught & fixed `AntigravityAdapter.capabilities.context_usage_reader = True` (`4c7ef834`, 25 passed + `dev-premerge-gate` PASS).
- **Test 2 (`zf autoresearch resident --execute --watch` + `run_manager_tick`)**:
  - Idle & active watch log had `0` empty `[]` lines; clean SIGTERM exit (`rc=0`).
  - Both `ar-stage-replan-*` (with verified `context_ref` + `triage_mode="fast"`) and runtime `rmar-tier1live001` completed in `5.01s` total (`returncode=0`, `diagnosis_ref_kind="autoresearch_fast_triage"`).
  - Live `run_manager_tick()` emitted `autoresearch.bug_candidate.triaged` (`dismissed=0`) and consumed Brain A recommendation (`evt-fb7240462756`) to enrich `HIC-TIER1LIVE1.json` with `repair_scope=["src/zf/runtime/liveness_guards.py"]` while keeping `status="triaged"`.
- **Test 3 (Real `zf web` HTTP server on 20,173-event Cangjie slice)**:
  - Authenticated via `/auth/local/login` over loopback TCP (`127.0.0.1:18766`).
  - `GET /api/projects/.../main-bot/deliveries` (HTTP 200): cold `82.09ms`, warm median `60.99ms`.
  - `GET /api/projects/.../loop-view` (HTTP 200, 425.8 KB): cold `798.04ms`, warm median `32.54ms`.

## Remaining Gaps & Follow-Up Scope
- Did not run a full multi-hour live Cangjie end-to-end orchestration loop locally (bounded L2 probe verified `agy 1.6.3` CLI spawn, session discovery, `agent.usage` capture, liveness guard, and `.pyc` hygiene).
- Remaining read-only Web routes beyond `delivery_feed` (e.g. `loop_routes.py`, `plan_health_routes.py`, `workflow_workbench_sources.py`) still benefit from `2.21×` faster `read_all()` today and can be progressively audited for `read_all_readonly()` in a follow-up batch.
- Report published at `/home/min/workspace/public/zaofu/docs/spec/cangjie-rsi-phase-ab-verify-report.html` (`http://10.9.100.143:8180/cangjie-rsi-phase-ab-verify-report.html`).
