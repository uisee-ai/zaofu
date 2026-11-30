# Explain gaps with concrete regressions and verify the integrated product

First read the sources/acceptance criteria, changes, and real consumers, then review the relevant tests’ setup and assertions.
Coverage, filenames, test counts, or a particular test format alone cannot establish adequacy or inadequacy.
Where events or external calls are themselves public contracts, directly asserting their outcomes is valid.

## Gaps must be reproducible and actionable

In the existing `gap_findings`, specify: sources/acceptance criteria, affected entry points and owners, a minimal realistic regression, tests reviewed and why they miss it, recommended behavioral assertions, verification level, and evidence references. Follow the current report schema; do not create a second verdict. If there are no gaps, report no blocking findings; do not pad the count.

For example: on a conflicting request, the API incorrectly accepts it and writes data, but existing tests only check that the response contains `id`, without asserting the required conflict status and absence of database side effects. New assertions should fail on this regression; checking only that a mock was called or a response body exists does not close the gap.

When test sensitivity needs proof, inject a minimal regression into an isolated copy, record results before and after strengthening the tests, then revert the regression.
Clearly label this as fault injection; do not present it as a finding in the current product or modify the actual candidate to manufacture a finding.
Report environment failures, test errors, ambiguous requirements, implementation errors, and integration conflicts separately, and route rework through existing channels.

## Task Verify and Candidate Verify

Task Verify requires only outcomes this slice and established prerequisites can produce. Retain mandatory acceptance criteria assigned to explicit future producers; do not mark behavior green before it is due or require the current slice to fake an implementation.

Candidate Verify checks the final integrated tree for:

1. Current evidence for every mandatory criterion in the Epic/original Goal, with deferred issues still visible and resolved as needed.
2. Working real entry points: producer outputs and consumer inputs are compatible; APIs/events/data models do more than pass against separate mocks.
3. Shared transactions, permissions, post-error states, idempotency, and necessary regressions, covering minimal user journeys across tasks.
4. Tests and receipts matching the final candidate’s tree/revision/generation; stale local green results do not replace integrated green results.

Trace test failures to the behavior, task, and smallest rework scope. For planning/contract errors, propose a controlled replan; Verify must not alter the Task Map on its own. Missing evidence means verification remains unpassed; “all subtasks done” does not establish Goal completion.

Thin Judge uses accepted coverage and verification evidence for the same Goal version to determine Goal closure; it must not take over the exploration above, fix code, or run additional product verification. Kernel remains responsible for evidence checks, rework routing, and final state transitions.
