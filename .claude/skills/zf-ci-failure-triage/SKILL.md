---
name: zf-ci-failure-triage
description: "Use when diagnosing a CI, test-suite, or verification-gate failure in ZaoFu to classify it as Real failure, Flaky, or Infrastructure before modifying production code. Do not use to mask real regressions as flaky."
---

# ZaoFu CI Failure Triage

Classify every failing CI or verification run into one of three buckets before proposing edits.

## Hard Boundaries

- Always inspect the **first root error** in the log, never just the trailing summary cascade.
- Never modify business logic to chase an `Infrastructure` outage or unverified `Flaky` test.
- Keep read-only triage (Track 0) branch-free unless an explicit fix workflow is admitted.

## Three-Way Classification

1. **`Real failure`**: Reproduces consistently on rerun and traces directly to the candidate diff or a recent commit. Report the first failing error, offending commit SHA, exact `file:line`, and concrete fix scope.
2. **`Flaky`**: Passes without code changes or fails non-deterministically across unrelated branches. Record flake fingerprint and failure rate (flag red above 10%) for stabilization tracking instead of blind business-code edits.
3. **`Infrastructure`**: Runner crash/OOM, network/registry timeout, missing container daemon, or auth/quota outage. Route to infrastructure recovery (`ERROR` / operator alert) without burning retry budget on blind code changes.
