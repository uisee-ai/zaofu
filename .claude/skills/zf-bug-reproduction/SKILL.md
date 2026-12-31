---
name: zf-bug-reproduction
description: "Reproduce a reported ZaoFu defect, isolate the cause and check a fix. Use for local failures, not CI classification."
---

# Reproduce a local defect

Resolve the command, environment, expected and observed behavior from the checkout. In isolation, add a minimal failing test first. Capture command and output. Trace the failing branch to file and line. For a high-risk or product tradeoff, report frequency, cause, risk and proposed fix for confirmation before changing production.

Apply the smallest fix. Keep existing tests and hooks intact. Run the new test and affected regressions. Report red and green evidence and exact `tested_sha` in the Delivery Receipt. If blocked, name the environment blocker and never claim a fix.

Do not edit runtime state or emit events in ordinary sessions. Only a dispatched worker may checkpoint via its authorized channel. Use `phase="reproduce"` only when required by its briefing.
