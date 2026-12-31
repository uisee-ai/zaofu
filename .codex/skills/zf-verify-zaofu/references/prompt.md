# Verification prompt

Replace the placeholders with facts for this run. Stay within the authorized
execution tier. Check the briefing and project context for missing targets.
This prompt grants no permissions and cannot override a frozen contract or
task identity.

```text
Use $zf-verify-zaofu and the existing zf-harness-verification-checklist.
Project — <absolute path to the ZaoFu checkout>
Target — <candidate commit or explicitly identified dirty worktree>
Base — <comparison baseline>
Requirements/contract — <original source and clauses in scope>
Scope — <applicable startup, recovery, parallel lane and Dashboard scenarios>
Execution tier — <authorized deterministic/mock, browser or real provider>
Evidence — <dedicated output path for this run or briefing-specified location>

Map each original clause to a scenario, assertion and command before testing.
For recovery, identify the layer proven by the run (runtime reconstruction,
process restart or real provider).
For parallel lanes, check overlapping work, independent outputs and aggregation
against the same candidate revision.
Give each new acceptance probe a faulty artifact and verify rejection for
the intended defect.
Report each check as passed, failed, blocked or unrun. Keep commands and
artifact evidence.
Use the existing result handoff path. Never change canonical state to make a
check pass.
```

For another product, replace the first line with the general verification
method and that product's project Skill. Scope the checks to its business
journeys and supply its actual startup, fixtures, data isolation and acceptance
entry points. Avoid importing ZaoFu's internal test files or assuming the
product uses ZaoFu's state directory layout.
