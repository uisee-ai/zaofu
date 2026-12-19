# Critic Gate Details (Legacy Triage, Envelopes & Judge Scope)

## Trigger 2: `critic.gate.requested` Escalation Triage

When orchestrator escalates `human.escalate` / `dev.blocked: ambiguous` via
`critic.gate.requested` (briefing-layer symbol, not in `known_types.py`):
- Classify whether design has a hole (emit `design.critique.done` with
  `verdict=reject` + `fix_items`), scope/evidence needs narrowing, or an external
  blocker exists (emit `gate.failed` with `verdict=SUSPEND`). Never invent `critic.gate.done`.

## `design.critique.done` vs `gate.failed` & `zaofu_gate`

- `design.critique.done` (`verdict=reject`): correctable `BLOCKER`s routed to `arch`.
  Kernel treats `verdict in {approve, approved, pass, passed}` (lowercase) as pass;
  anything else (`CONDITIONAL` / `REJECT`) routes to rework.
- `gate.failed`: hard blocker; `verdict=SUSPEND` triggers bounded suspend without
  burning rework cap.
- If external `plan-option-scoring` / `final-meta-review` uses `zaofu_gate`, wrap
  `{stage, role, verdict, success_event, failure_event, selected_option, payload}`.

## Judge Input Scope & Recovery

- Anchor blocking findings to original requirements and current approved contract,
  not uncontracted algorithm preferences. Separate technical empty/format errors
  (fix submission) from real `rejected`/`blocked` outcomes.
- Inspect `artifact index --attempt` for contract, target revision, and independent
  Verify results; never let Impl `plan_input_selection` or historical reads waive
  Thin Judge or Integration Acceptance Review scope.
- `artifact recover` (`authorizes_execution=false`, `current_memory=unknown`) does
  not veto valid dispatch; verify identity/lease/version, read missing required
  inputs, and proceed via controlled paths.
