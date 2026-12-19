# Architecture checklist

For scoped reviews read only relevant sections. Use historical symbols as search
hints and trace the current owners after migrations.

## System map

Before deep review, build a whole-system inventory so the second-pass prompt is
not biased toward only the files already known to the reviewer:

- entrypoints: CLI commands, Web/API routes, runtime loops, background
  sweepers, scripts, examples
- data/control flow: config -> kernel -> events/stores -> runtime projections
  -> Web/API/operator surfaces
- external contracts: provider CLIs, tmux, git worktrees, browser E2E,
  Feishu/OpenClaw integrations, file artifacts
- state/artifact inventory: source files vs event ledger vs canonical stores vs
  required artifacts/sidecars vs rebuildable projections and exported reports
- security boundaries: tokens, permission modes, path guards, read-only vs
  mutation routes, secret redaction
- compatibility surfaces: examples, runbooks, CLI flags, YAML schema, skill
  source resolution, migration behavior
- observability: events, traces, diagnostics, costs, token/context metrics,
  stuck-worker and recovery signals
- performance/scale risks: oversized handlers, polling, log scans, fanout
  concurrency, Web payload size, context growth

## Control plane

- Confirm `zf.yaml` is the only control-plane config.
- Search for hard-coded `.zf`, direct state path assumptions, duplicate task
  contracts (`sprint_contract` vs `contract`), and schema drift.
- Verify `project.state_dir` is respected by CLI, runtime, Web/API,
  simulations, examples, and tests.
- Check YAML schema/backward compatibility: old examples should fail clearly or
  migrate explicitly, not silently activate stale behavior.

## State ownership

- Verify layered authority against current code and the available authority docs: event occurrence/causation/verdict
  refs through `EventWriter` / `EventLog`; current state through `TaskStore`,
  `FeatureStore`, `SessionStore`, and `RoleSessionRegistry`; complete semantic
  bodies/evidence through sanctioned artifact/sidecar writers.
- Flag direct writes to `events.jsonl`, `kanban.json`, `session.yaml`,
  `feature_list.json`, or `role_sessions.yaml` outside allowed helpers.
- Treat `skills/` as source and provider skill trees as synced copies. Do not
  classify active workdirs/worktrees as disposable while they may contain
  uncommitted candidates. Classify lockfiles, progress, cost, diagnostics,
  traces, and dashboard state individually as projections unless code proves a
  narrower authority.
- Trace event type -> payload schema -> projector/store update -> Web/API
  projection for the critical workflows under review.

## Runtime and orchestration

- Separate deterministic kernel behavior from agent-driven behavior.
- Review orchestrator, worker protocol, Star fanout, child/synth payloads,
  inline override, heartbeat, recovery, stuck-worker fallback, rework routing,
  and task completion gates.
- Flag self-declared completion paths without supporting deterministic gate
  evidence.
- Check the 4-level rework cap (evidence_reissue / respawn / dispatch_retry /
  circuit_breaker) actually bounds long-running failures.
- Inspect the actual producers and consumers of the following contracts.
  - Tier-2 diagnosis uses `diagnosis.requested` and `diagnosis.completed`. Check
    that only a needs_owner outcome escalates.
  - Check `_plan_approval_satisfied` and `plan.minting.suppressed` for duplicate
    semantic fingerprints during a judge freeze.
  - Check `_delta_gate_allows` and `fanout.retrigger.suppressed`. Review the
    `target_commit` pinned at `fanout.child.dispatched` even after HEAD moves.
  - Verify `EventSchemaRule.non_empty` for required nonempty evidence such as
    `requirement_coverage_matrix` and `gap_findings`. Key presence alone is insufficient.
  - Check `CandidateRebuilder._task_commits` in `candidates.py` for idempotence.
    Confirm `git rev-list --cherry-pick` filters equivalent patches already on base.
- For Star/refactor-planning workflows, verify reader/writer/synth routes,
  artifact contracts, `target_ref` behavior, and final plan materialization
  boundary.
- Check concurrency semantics: fanout/fanin ordering, idempotency, retry
  dedupe, stale worker cleanup, and whether independent tasks can be traced
  under one parent without false dependencies.

## Integrations and Web/API

- Verify integrations do not write canonical business state directly or couple to
  orchestrator internals.
- Verify Web/API projections stay read-oriented unless a deterministic,
  token-gated kernel action path exists.
- Check workspace/project switching, Kanban agent, channel/group chat,
  headless provider sessions, token/context telemetry, and runtime metrics for
  project-state leakage.
- Check UX-backed runtime claims: if the UI shows streaming, progress, token
  usage, role context, or completion status, verify the authoritative backend
  field/ref, its provenance, and failure state.

## Tests, documentation and known debt

Read applicable tasks and backlog entries for known issues and reopening conditions.
Avoid any audit that writes files. Missing local records or commands alone are not defects.

Then:

- Identify coverage gaps for config validation, runtime state transitions,
  event append/query behavior, orchestration, verification, recovery, Web/API,
  Star fanout, skills, workspace/project, and regressions.
- Check whether architecture, runtime, config schema, Web/API, security, or
  external control-plane changes are reflected in relevant docs.
- Check doc 00-index hygiene: new design docs registered? orphan docs?
- Check task/backlog files follow status, acceptance, and done/defer rules.
- Cross-check examples and runbooks against current validation/runtime code;
  stale examples are review findings when they can mislead real runs.

## Module size

Recheck current sizes. Known debt in server, orchestrator, orchestrator_fanout and
orchestrator_dispatch merits review when new responsibilities accumulate.

- Check the new-file size rule in `.claude/rules/code.md`.
- Flag new unrelated responsibilities added to an oversized file when a sibling owner is clearer.
- Check how the refactor affected coupling.
