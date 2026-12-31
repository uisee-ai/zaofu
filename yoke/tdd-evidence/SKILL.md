---
name: tdd-evidence
description: "Test-driven development + completion evidence discipline: tests first, reproduce bugs first, tests as evidence. Use whenever writer/dev roles implement logic, fix bugs, or change behavior; completion evidence is mechanically paired with the kernel completion audit."
---

# TDD Evidence

Write failing behavior/reproduction tests before writing implementation or fixes ("tests are proof — unverified changes do not count as done"). Loaded for logic/bug changes (skip static docs/non-behavioral config with rationale).

## Pairing With ZaoFu Contracts & Cycle References

- Load [Cycle Evidence and Exception Handling](references/cycle-evidence.md) for RED/GREEN/REFACTOR audit details before Impl/Verify; load [Rework Preservation Checklist](references/rework-preservation.md) only on rework/resumption to protect intact behavior.
- Align tests with `contract.verification` at public seams (new tests + code in the same `feat:`/`fix:` commit; never fabricate RED, edit unrelated `allowed_paths`, omit reproduction tests on bugs, or bulk-flip `expected_red`). Environment/import/command errors are setup failures to fix first, not RED product proofs.
- Map key ACs to exact test names, rerunnable commands, RED failure baseline, and GREEN output (`HEAD`-bound). Browser UI E2E checks follow `zf-browser-e2e-contract` (Docker Playwright).

## Bug Fix & Test Quality Discipline

- **Prove-It bug flow**: Write lowest-seam failing repro test (unit `~80%` pure logic > integration `~15%` cross-boundary > E2E `~5%` critical user flows) -> confirm failure matches bug -> apply minimal fix -> confirm green + regression suite; cite both RED & GREEN outputs in handoff.
- **Five rules**: Test observable state (not private mocks); keep tests DAMP & isolated; prefer real deps over mocks unless external/slow; strict Arrange-Act-Assert; name tests as specifications.
- **Reject antipatterns**: Never write tautological assertions reusing implementation math, depend on CI-absent host TTY/ports, skip failing tests to go green, rerun failed unchanged commands expecting miracles, or claim completion with an empty coverage matrix or cross-lane typecheck skipped.

## Verification Gate

- [ ] Every new/changed behavior has behavior-named tests and bug fixes carry pre-fix failure repro proof.
- [ ] Executed every `contract.verification` command personally on current `HEAD` with reproducible counts and zero skipped/disabled assertions.
