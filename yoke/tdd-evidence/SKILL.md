---
name: tdd-evidence
description: "Test-driven development + completion evidence discipline: tests first, reproduce bugs first, tests as evidence. Use whenever writer/dev roles implement logic, fix bugs, or change behavior; completion evidence is mechanically paired with the kernel completion audit."
---

# TDD Evidence

Write a failing test first, then code that makes it pass; reproduce bugs with tests before fixing them. Tests are proof—
"it looks right" does not count as done. In ZaoFu, this is not a style preference but a **production line for completion evidence**:
your `dev.build.done` feeds 4 mechanical audits (schema / attempt binding / generation
current / contract scope). Verify reviews evidence under the current wrapper; distinguish reusable current
receipts from commands that must be executed independently, and never substitute the author's claim of success for evidence.

## When to Use

- Implementing any new logic or behavior; fixing any bug (Prove-It mode); changing any existing feature;
  adding any edge-case handling.
- **Not applicable**: configuration, documentation, or static content with no behavioral impact.

## Pairing with the kernel Contract

| What you produce | Who consumes it | Rejection conditions |
|---|---|---|
| New tests + implementation in the same commit | verify reader source-code axis | Implementation without tests → gap finding |
| Evidence for `dev.build.done` (test commands + counts) | Completion audit + Verify evidence checks | No acceptance without valid results; distinguish execution errors from product failures |
| Commit prefixes `feat:`/`fix:` | Archival audit | Use `feat:` for TDD commits (tests + implementation together); do not split into `test:` |
| Reproduction tests for bug fixes | verify regression axis | Fix without a corresponding regression test → rework |

## TDD Cycle

Before Impl begins and during Verify review, read [Cycle Evidence and Exception Handling](references/cycle-evidence.md).
It governs evidence for RED/GREEN/REFACTOR within a work slice; it adds no workflow stages or completion authority.

When receiving rework/resumption or reviewing rework results, read [Rework Preservation Checklist](references/rework-preservation.md)
to identify required fixes, behavior that must be preserved, and the current revalidation scope; do not load it for a normal first implementation.

```
   RED                       GREEN                         REFACTOR
 Write a failing test  ──→  Minimal implementation  ──→  Clean up with tests green  ──→ (repeat)
 Test must fail             Make it pass; avoid          Rerun tests at every step
                            overengineering
```

1. **RED**: Write a behavior test first and confirm it fails because the behavior is missing. If it passes on the first run, check whether the behavior already exists
   and record the result honestly; never deliberately break the implementation or fabricate RED.
   Keep that failure output: it is the first link in the evidence chain. **First read the task contract's
   `verification` field**: acceptance commands are the source of truth. Align your tests with them; do not invent
   your own acceptance criteria—the contract is ZaoFu's "pre-agreed seam": write tests at
   the agreed public boundary, not against internal structure.
2. **GREEN**: Write the minimum code needed to pass. Do not casually modify files outside allowed_paths
   (the scope gate will reject this); do not add abstractions for hypothetical future use.
3. **REFACTOR**: Refactor only while all tests are green, without expanding the changeset—a fix for a 5-line root cause
   should not touch 10 files.

## Prove-It Mode (Bug Fixes)

### Auditable Specification-to-Test Mapping

In the existing implementation summary/evidence sidecar, record each key behavior's source acceptance criterion or acceptance_id, test name,
rerunnable command, RED baseline and test changes, expected and actual failure, and GREEN implementation version and output references.
Preserve test changes or patches so reviewers can reproduce the same test against the pre-implementation version, then verify it against the post-implementation version.
Do not add a TDD state machine or separate task schema, or defer tests to another downstream task.

| Behavior | Specification-to-test example | Meaningful RED / GREEN |
| --- | --- | --- |
| Pure rules | AC-RULE → test_conflicting_payload_is_rejected | Invalid request accepted → specified conflict returned |
| Database transactions | AC-TXN → test_failure_rolls_back_all_writes | Partial writes remain after an injected business failure → all writes rolled back |
| UI behavior | AC-PREVIEW → full plan end marker through real API/page | End of body missing → end of body locatable on the real page |

Missing dependencies, unreachable services, mistyped commands, and incorrect test parameters are not sufficient evidence of RED for the target feature.
Fix the environment/test first, then obtain a failure in the target behavior. Final acceptance still requires passing results; `expected_red=false`
is consistent with writing failing tests first during development and must not be bulk-changed to true. For documentation-only changes or configuration changes
with no behavioral impact, record why TDD does not apply; configuration changes that affect behavior still need corresponding regression tests. Verify checks this chain;
neither test counts nor the presence of fields proves that TDD was performed.

When a bug is reported, **do not start by fixing it**. Write a reproduction test first:

```
Bug report → write reproduction test → test fails (bug confirmed) → implement fix
           → test passes (fix demonstrated) → run all relevant tests (no regressions)
```

Write the reproduction test at the lowest-level seam that can reach the bug (unit > integration > e2e); include both the failing reproduction output and the passing post-fix output in the completion report.

## Test Pyramid and Size Decisions

```
        /\      E2E (~5%)        Complete user flows, real browser
       /--\     Integration (~15%) Cross-boundary (API/DB/filesystem)
      /----\    Unit (~80%)      Pure logic, milliseconds
```

| Size | Constraints | Speed |
|---|---|---|
| Small | Single process, no I/O, no network, no DB | Milliseconds |
| Medium | Multiple processes allowed, localhost only, no external services | Seconds |
| Large | Multiple machines and external services allowed | Minutes |

Decision: pure logic without side effects → unit; cross-boundary → integration; critical user flows → E2E (keep only critical paths). **Beyonce rule**: If you care about it, put a test on it—refactoring and migrations won't catch your bugs; your tests will.

## Five Rules for Good Tests

1. **Test state, not interactions**: Assert the *results* of an operation, not which internal methods it calls—interaction assertions break during refactoring even when behavior stays the same.
2. **Prefer DAMP over DRY in tests**: Each test should be independently readable and tell the whole story. Extracting setup into a shared helper to save a few lines of input structure forces readers to jump around. Duplication in tests is acceptable.
3. **Real implementations > fakes > stubs > mocks**: The more real code a test uses, the greater your confidence. Mock only when real dependencies are too slow, unpredictable, or have uncontrollable side effects (external APIs/sending email); fully mocked tests can stay green while the product falls apart.
4. **Arrange-Act-Assert**: Clearly separate the three phases. Each test verifies one concept; split multiple concepts into multiple tests.
5. **Names should read like specifications**: Use names like completing an already-completed task is a no-op, rather than works / handles errors.

## Antipatterns

| Antipattern | Problem | Fix |
|---|---|---|
| Testing implementation details | Breaks on refactoring | Test inputs and outputs |
| Flaky tests (timing/order dependencies) | Destroys trust | Use deterministic assertions, isolate state, pin time/seeds |
| Testing framework behavior | Wasted effort | Test only your own code |
| **Tautological assertions** | Recompute expected values the same way as the code (`expect(add(a,b)).toBe(a+b)`), passing by construction and never disagreeing with the code | Derive expected values from an independent source of truth: known literals, hand-calculated examples, specifications |
| Snapshot overuse | Large snapshots nobody reviews | Use sparingly and review every change |
| No isolation | Passes alone, fails in the suite | Separate setup/teardown for each test |
| Mocking everything | False green | Mock only at boundaries |
| Relying on the host environment | Guaranteed failure under CI=true | Avoid dependencies on TTY/ports/global caches (r4 pnpm no-TTY hit this twice) |

## ZaoFu Practical Reference Points

- **Self-declared completion** is the foremost violation of an honest completion culture: "implementation complete" without test output = incomplete.
- **An empty coverage matrix** (F14): Claiming to cover acceptance criteria without being able to name the corresponding tests—each acceptance criterion must map to a named test.
- **Cross-lane type drift**: If you change shared types (such as required fields) but test only your own package, the combined-tree typecheck will catch you during candidate integration; run the repository-wide typecheck locally before integrating shared contract changes.
- Runtime verification of browser behavior follows zf-browser-e2e-contract (Docker Playwright, bounded install, runner/product failure classification); this skill does not repeat it.

## Common Excuses

| Excuse | Reality |
|---|---|
| "Get it working first, add tests later" | You won't add them; after-the-fact tests test the implementation, not the behavior |
| "It's too simple to test" | Simple code becomes complex; tests document behavior |
| "Tests slow me down" | A little slower now makes every later change faster |
| "I tested it manually" | Manual tests don't persist; nothing catches tomorrow's regressions |
| "It's just a prototype" | Prototypes become products |
| "Run it again to confirm" | With no code changes, rerunning the same command adds no confidence |

## Red Flags

- Writing code without corresponding tests; tests passing on the first run without checking existing behavior or whether the assertions are meaningful;
- Claiming "all passed" without running anything; fixing bugs without reproduction tests;
- Skipping/disabling tests to make the suite green; rerunning the same command without code changes.

## Verification

- [ ] Every new behavior has a corresponding test, and all tests pass
- [ ] Bug fixes include a reproduction test that failed before the fix
- [ ] Test names describe behavior; no skipped/disabled tests
- [ ] The completion report includes reproducible test commands and counts, tied to HEAD
- [ ] Personally ran each contract.verification command once
