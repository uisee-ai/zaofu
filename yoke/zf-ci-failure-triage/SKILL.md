---
name: zf-ci-failure-triage
description: "Diagnose red ZaoFu CI runs. Compare the first failure with the baseline and separate regressions, infrastructure and flaky tests."
---

# Triage the first root error

Stay read-only and branch-free unless a fix is authorized. Use `zf-verify-zaofu` for the pinned base. Compare the same node, command, dependencies and platform. Record both SHAs, local changes, exits, first assertion and isolation differences.

- Different causes at the same node do not prove a pre-existing issue. Keep matching failures visible. Confirm a regression by reproducing and tracing the defect to file and line. Name the offending commit only with proof and bound the fix.
- Missing or skipped assertions, collection errors, changed fixtures or an unavailable base are inconclusive. State the missing check.
- For intermittent outcomes without code changes, record the flake fingerprint and rate. Flag red above 10%.
- Treat runner, network, daemon, quota and auth outages as infrastructure. Route to the operator. Never change business logic for an outage or unverified flake.
