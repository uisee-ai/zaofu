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

In a blind turn, give an observable expectation for the defect and for
the unchanged control. For comparisons, state what happens on a match,
a mismatch and each one-sided absence separately. Test both directions.
Preserve supported behavior outside the change. Mark unsupported choices
as pending rather than turning them into requirements.

## Method

1. Confirm the desired behavior and explicit non-goals.
2. Identify missing facts separately from owner decisions.
3. Reject "quick" classification when the change crosses multiple independent
   ownership or migration boundaries.
4. Name focused verification tiers. Add browser E2E only when the actual change
   includes a browser user path.
5. The `tech_leader` synthesizes the result using the runtime-provided
   `channel_synthesis` JSON contract.

## Acceptance check for synthesis only

- Trace each distinct independent failure and compatibility control, including
  minority cases, to a stable ID in `acceptance_criteria`. Merge only cases
  with equivalent preconditions and outcomes. A mention in prose, a risk
  or a test name alone leaves the implementation without an expected result.
- Resolve factual disagreements against supplied behavior and the requested
  change. When compatibility is required, identify exactly which observation
  proves the defect. For inputs outside that change, keep supported prior
  behavior unless a stronger constraint contradicts it. Explain why in the
  decision log. Explicitly test both directions of asymmetric inputs.
- Write the setup, one changed fact, expected observable result and a
  reproducible check in each structured criterion. A verifier reading only
  those fields should be able to reject an overbroad fix. Give the same
  expectation in the PRD and link the originating contribution where available.
- For a genuine policy choice with insufficient evidence, retain alternatives,
  a discriminating probe and the decision owner. Mark affected conditions
  unresolved. Never invent approval, source IDs or a passing result.
- Before returning, compare each independent case against the structured
  criteria. Repair missing supported cases, contradictory expectations and
  silent losses. Use existing coverage, dissent and decision fields.

## Boundary

- Do not edit code, task state, `zf.yaml`, or runtime truth from Channel.
- Do not claim implementation or verification is complete.
- `recommended_workflow` is a recommendation only. Task creation and Workflow
  start require their separate controlled proposal and approval.
- Cite the source of each constraint. Ask the owner before narrowing scope or resolving conflicting preferences.
