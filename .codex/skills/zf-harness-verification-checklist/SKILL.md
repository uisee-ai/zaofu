---
name: zf-harness-verification-checklist
description: "Use before a ZaoFu Verify/test role issues a product verdict; checks target binding, acceptance coverage, reproducibility, and failure classification without owning runtime state."
stages: [verify, test, discovery, scan, refactor_scan]
tags: [verification, evidence, checklist]
auto_inject: false
load_on_demand: true
---

# ZaoFu Verification Checklist

Use at verdict time under `zf-yoke-test-evaluator-role-context`. It defines
verification quality and claim-to-evidence mapping, not event schemas or recovery
routing.

## Verification References (load on demand)

- [Project Verification Method](references/project-verification.md) — link
  project acceptance scenarios, startup data, and entry points when adding probes.
- [Fresh Candidate Probe](references/fresh-candidate-probe.md) — capture native
  exit codes and outputs when `reusable: false` requires running on the frozen candidate.
- [Candidate & Recovery Verification Rules](references/candidate-and-recovery.md) —
  parallel candidate testing, adopted references, host media gaps, `plan_ports:`
  replan handoffs, and WRC checkpoint rules.

## Core Checklist

- Checked worktree/ref matches the immutable target named by the briefing.
- Task contract and every mandatory acceptance criterion (full statement, not just
  ID or author summary) were read and mapped to behavior-specific checks.
- Every claim in the verdict maps to a contracted criterion, trigger entry point,
  expected/observed behavior, and reviewable evidence (`pass|fail|unknown|not_applicable`);
  missing evidence is never a pass, and a green generic command alone is not coverage.
- Required verification tiers (`static`, `runtime`, `e2e`, `manual_evidence`) have
  reproducible command/artifact evidence on the clean candidate (never rely on
  runtime-injected sidecars or local worker fixtures to prove shipped links).
- Changed files/artifacts belong to assigned scope; skipped checks state reason,
  risk, and next owner; rejected/blocked criteria carry evidence of the same quality
  as passed criteria.

## Verdict & Handoff Rules

- `passed`: all mandatory criteria covered, no blocking finding remains.
- `rejected`: verification ran and evidence proves one or more product criteria failed.
- `blocked`: external prerequisite, contract conflict, or owner decision prevents verdict.
  If fixing an implementation requires changing an immutable Plan port, mark affected
  criteria `blocked` with `allowed_scope: plan_ports:<artifact_name>` and evidence;
  never widen permissions or mislabel product bugs as contract blockers.
- `verifier execution failure`: report `execution_status: failed` + `verdict: abstained`
  without fabricating a product verdict.
- End the summary with **Unverified items** (reason, impact, next responsible party).
- Only blocking product/parity gaps become gap work via `zf-verify-gap-producer-contract`
  (plus `zf-goal-closure-replan-contract` if task-map amendment is needed).
