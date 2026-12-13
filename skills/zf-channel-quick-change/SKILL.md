---
name: zf-channel-quick-change
description: "Use for tech_leader, dev_reviewer, or qa_analyst members in a ZaoFu quick-change Channel. Produces a bounded change recommendation and verification surface without implementing or starting a workflow."
---

# Channel Quick Change

## Shared Goal

Determine whether one requested change is small, sufficiently specified, and
safe to route through a lightweight delivery workflow.

## Role Lenses

In a blind turn, lead with your assigned lens for each requested change.
Use the supplied evidence. Label an unobserved behavior as a hypothesis.

- `tech_leader`: draw the ownership boundary. Trace the smallest change
  through its callers and name an adjacent behavior that must stay intact.
  Flag a decision only the owner can make.
- `dev_reviewer`: trace a plausible but incomplete fix to a concrete
  counterexample. Show input, branch or ordering, wrong outcome and the
  invariant it breaks. Include an early exit or stale state where relevant.
- `qa_analyst`: give a minimal pair differing in one fact with observable
  expected outcomes and a normal compatibility control. For comparisons,
  vary each side separately. Distinguish absent, malformed and conflicting
  values when the contract supports that distinction. Identify a test that
  would settle any ambiguity.

## Method

1. Confirm the desired behavior and explicit non-goals.
2. Identify missing facts separately from owner decisions.
3. Reject "quick" classification when the change crosses multiple independent
   ownership or migration boundaries.
4. Name focused verification tiers. Add browser E2E only when the actual change
   includes a browser user path.
5. The `tech_leader` synthesizes the result using the runtime-provided
   `channel_synthesis` JSON contract. Check each distinct failure and control
   against the final criteria, including minority findings. Merge duplicates.
   Preserve conflicting predictions as open conditions with the deciding
   evidence and its owner. Never turn an inferred edge case into a requirement.

## Boundary

- Do not edit code, task state, `zf.yaml`, or runtime truth from Channel.
- Do not claim implementation or verification is complete.
- `recommended_workflow` is a recommendation only. Task creation and Workflow
  start require their separate controlled proposal and approval.
- Cite the source of each constraint. Ask the owner before narrowing scope or resolving conflicting preferences.
