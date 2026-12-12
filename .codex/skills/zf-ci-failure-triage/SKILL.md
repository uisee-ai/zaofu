---
name: zf-ci-failure-triage
description: "Use when diagnosing a CI, test-suite, or verification-gate failure in ZaoFu to compare with the same baseline failure and distinguish a regression, existing failure, flake or infrastructure issue before modifying production code. Do not use to mask real regressions as flaky."
---

# ZaoFu CI Failure Triage

Compare the same failing node, command, dependencies and platform against a clean, pinned base. Record both SHAs, local changes, exit codes, the first failing assertion and any isolation differences. Use `zf-verify-zaofu` for base selection.

- Candidate fails, base passes: investigate a possible regression and prove causation.
- Both fail: compare root errors and behavior. A matching node alone cannot establish a pre-existing defect. Keep confirmed existing failures visible.
- Only the candidate passes: confirm both actually exercised the assertion before crediting a fix.
- Missing node, skipped test, collection error, changed fixture or unavailable base: report inconclusive and identify the missing check. Never count absence as a pass.

## Hard Boundaries

- Always inspect the **first root error** in the log, never just the trailing summary cascade.
- Never modify business logic to chase an `Infrastructure` outage or unverified `Flaky` test.
- Keep read-only triage (Track 0) branch-free unless an explicit fix workflow is admitted.

## Three-Way Classification

1. **`Real failure`**: Reproduces consistently on rerun and has a demonstrated product or test defect. Report the first failing error, offending commit SHA if proven, exact `file:line`, and concrete fix scope.
2. **`Flaky`**: Passes without code changes or fails non-deterministically across unrelated branches. Record flake fingerprint and failure rate (flag red above 10%) for stabilization tracking instead of blind business-code edits.
3. **`Infrastructure`**: Runner crash/OOM, network/registry timeout, missing container daemon, or auth/quota outage. Route to infrastructure recovery (`ERROR` / operator alert) without burning retry budget on blind code changes.
