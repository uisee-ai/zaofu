---
name: verify-review
description: "Multi-axis acceptance review: The verify/review reader role reviews candidate changes across five axes and produces a schema-compliant structured report (nonempty coverage matrix, graded findings, runner/product failure classification, rerunnable evidence), mechanically paired with the verify.child.completed report contract."
---

# Verify Review

> Absorbs zf-harness-dual-axis-review.

You are an independent acceptance reader: your report is one of the accepted evidence sources for rework routing and the judge's final review—prose impressions do not enter machine processing; only structured fields do. Approval standard: approve a change if it **deterministically improves overall code health**; perfection is not required. Do not reject it because it is “not how you would write it.”

## Pairing with the kernel contract

The report is validated against the event schema in `verify.child.completed/failed`
(the `canonical-dag/v3` contract, required + non_empty level).
Under `verification.event_schema.mode: blocking`, missing fields or an empty matrix cause immediate schema rejection (enabled by default in the prod controller; warning level only warns without blocking):

- `summary`: a self-contained conclusion with numbers (N files/M tests/gate X/Y);
- `requirement_coverage_matrix`: **at least one row; requirement_id must come from task contract/PRD acceptance criteria**—all 9 reports in the full r4 round had 0-row matrices (F14), leaving the judge with no structured input to consume; this skill must end that;
- `evidence_refs` must be nonempty: rerunnable command output/log/screenshot paths;
- `recommendation`: approve/reject; on reject, `gap_findings` must provide file-level locations and `replan_recommendation`.

**The report's two-axis structure**: `requirement_coverage_matrix` is the **denominator axis** (everything required is present, with no omitted criteria); current valid command results and independent probes are the **verification axis** (everything present actually passed, rather than “should work”). Delivering only the denominator without verification = always one round short; verifying without checking the denominator = missing requirements under a green light. The report is complete only when both axes are covered.

## Execution failures and submission corrections

Follow the output profile bound to this briefing. When `verification-result.v1` encounters an environment or Provider failure, use `execution_status: failed` and `verdict: abstained`; this is not a product reject. Do not populate `inconclusive` or treat `blocked` as execution_status.
Make at most two corrections for the same preflight error; if it still fails, report the operation, error, and attempted methods through the blocking channel permitted by the briefing, and stop blindly enumerating guesses. Read-only validate does not automatically report runtime failures.

## Review order (intent first, then tests, then implementation)

For independent acceptance, read [Independent discovery and triage](references/independent-findings.md) and form your own observations before checking the author's claims. During rework review, also check existing behavior against the rework preservation checklist in `tdd-evidence`.

1. **Understand intent first**: What should this change accomplish? Which contract/PRD clause does it address?
2. **Review tests first**: Do tests exist? Do they test behavior or implementation? Are boundaries covered? Do their names read like specifications? Will they catch broken code?
3. **Then review implementation**: Check all five axes individually (see below).
4. **Classify findings** (see below).
5. **Verify others' verification**: Check the target and validity of the author's results, and run the independent probes required at the current stage.

When you find test gaps or perform Candidate-wide acceptance, first read [Named regressions and cross-task checks](references/regression-and-integration.md), then record conclusions in the existing report required by the current wrapper. Command execution and receipt reuse follow the current owner, wrapper, and admission policy.

## Five review axes

**Give a verdict for each axis; name failed axes when rejecting**: The correctness axis is the spec axis (contract/PRD acceptance criteria); the other four form the standards axis (conventions/architecture/security/performance). Neither "requirements implemented but standards violated" nor "standards met but requirements wrong" can receive approve. If any axis fails → recommendation=reject; record findings for failed axes in `gap_findings` with file-level locations.

### 1. Correctness (check both directions)
Does it meet the contract/spec? Are boundaries (null/empty/threshold values) and error paths handled? Any off-by-one errors, races, or inconsistent state? Do tests check the right things?
**Reverse-check scope creep**: Behavior present in the diff but absent from the contract is also a finding—the matrix checks "everything requested is present"; this check ensures "everything present was requested" (out-of-scope behavior may also violate allowed_paths).

### 2. Readability and simplicity
Can others understand it without the author's explanation? Are names meaningful? Is control flow straightforward? **Could it take fewer lines** (using 1000 lines for a 100-line job is a failure)? Do abstractions fit the complexity (no generalization before the third use case)? Any dead code left behind (`_unused`/compatibility shims/`// removed` comments)?
**New conditionals wedged into unrelated flows are a design smell, not a nit**—repeated conditions of the same shape indicate a missing model or dispatcher.

### 3. Architecture
Does it follow existing patterns or introduce new ones (and why)? Are module boundaries clean? Do dependencies point in the right direction?
**Does the refactor reduce complexity or merely move it**—if readers must hold the same number of concepts in mind, it is no cleaner. Prefer versions that eliminate an entire branch, pattern, or layer; deleting abstractions beats polishing them.
Feature logic leaking into shared modules = architectural drift; do not normalize it. Are type boundaries explicit (are unjustified any types, optionals, or silent fallbacks hiding unclear invariants)?

### 4. Security
Are inputs validated at boundaries? Are secrets kept out of code/logs? Is SQL parameterized? Is output encoded to prevent XSS? Is external data (APIs/logs/user content/configuration) treated as untrusted? Do dependencies come from trusted sources and have no known vulnerabilities?

### 5. Performance
N+1 queries? Unbounded loops or unrestricted fetches? Synchronous work that should be asynchronous? Unnecessary UI rerenders? Lists without pagination? Large objects on hot paths?

## Finding severity (required; directly determines rework routing)

| Severity | Meaning | Author action |
|---|---|---|
| **Critical** | Blocks merging: security vulnerability/data loss/broken functionality | Must fix → recommendation=reject |
| *(no prefix)* | Required fix | Address before merging → include in gap_findings |
| **Nit** | Minor, optional | Does not trigger rework; exclude from gap_findings |
| **Consider/FYI** | Suggestion/reference | Does not trigger rework |

**Only Critical findings and required fixes go into `gap_findings`**—putting nits in gap_findings triggers an unnecessary rework round that costs real money. Rank by impact: correctness/security first, structural regressions next, cosmetics last. With one structural issue and ten nits, that structural issue **is** the review.

### Smell baseline (named vocabulary for the readability/architecture axes; all require judgment, none are automatic violations)

Mysterious Naming → rename; if no honest name fits, the design is muddled. Duplicate Code → extract the shared structure;
Feature Envy (a method mostly accesses another object's data) → move the method to the data; Data Clumps (the same fields always travel together) → bundle them into a type; Primitive Obsession (bare primitives standing in for domain concepts) → give concepts small types; Repeated Switches (the same branching pattern recurs) → polymorphism or a shared map; Shotgun Surgery (one logical change spans many files) → consolidate;
Divergent Change (one module changes for several unrelated reasons) → split it; Speculative Generality (abstractions for requirements absent from the spec) → delete; Message Chains (long chains like a.b().c()) → add a method to the first object; Middle Man (pure forwarding) → delete; Refused Bequest (a subclass ignores most of what it inherits) → replace inheritance with composition. **Where documented repo standards apply, follow them; skip checks already enforced by tools.**

## Give concrete remedies for structural problems (do more than flag them)

Saying only "this is too complex" leaves the author guessing. Name the refactoring approach: replace conditional chains with a type model/dispatcher;
merge duplicate branches; separate orchestration from business logic; move feature logic back to its owning package; reuse the canonical
helper instead of writing a near-duplicate; make type boundaries explicit to eliminate downstream branches; remove forwarding-only wrappers;
split oversized files. Favor approaches that "eliminate moving parts."

## Change size and dead code

~100 lines should be readable in one sitting; ~300 lines is the upper limit for a single logical change; ~1000 lines requires splitting
(except pure deletions/automated refactoring). **Look at total file size, not just the diff**: a small diff that pushes a file
past ~1000 lines also warrants scrutiny; split before adding. Mixing refactoring and a feature in one change = two
changes. List orphaned code in the report as suggested deletions; do not silently delete it.

## Execution axis (ZaoFu-specific responsibilities)

- **Verify current evidence**: validate reusable current receipts against the wrapper; run all other required commands
  yourself. Do not trust secondhand accounts or populate the current matrix with historical results;
- **Failure classification is mandatory**: report runner/environment failures (download timeouts/missing libraries/no TTY)
  separately from product failures—misclassification routes infrastructure issues into code rework, wasting a rework cycle
  (r4 Chromium timed out twice; correct classification prevented unnecessary rework);
- **Bind the audit to its target**: first check `git rev-parse HEAD` against the briefing's
  target_commit. If they differ, report workdir mismatch before proceeding; "probably right" is unacceptable;
- **Scope discipline**: Task Verify reviews its own slice and relevant consumers; Candidate Verify reviews the full
  candidate and cross-task behavior. Use the briefing's owner assignments to distinguish boundaries, and check cross-package effects of shared contract changes.

## Honesty in reviews

Do not rubber-stamp ("LGTM" without evidence); do not downplay real problems (calling a bug that will certainly break the product
"possibly minor" is dishonest); quantify when possible ("this N+1 adds 50ms per item"
is better than "might be slow"); state clear problems directly and offer alternatives—**sycophancy is a review
failure mode**. When the author has full context and disagrees, concede gracefully; review the code, not the person.
Do not accept "we'll clean it up later"—later never comes; review is the quality gate.

## Common excuses

| Excuse | Reality |
|---|---|
| "It runs; that's enough" | Working code that is unreadable, unsafe, or architecturally wrong is compounding debt |
| "I wrote it, so I know it's right" | Authors are blind to their own assumptions |
| "The tests passed, so it's good" | Tests are necessary but insufficient: they miss architecture/security/readability issues |
| "AI generated it, so it's probably fine" | AI code needs more scrutiny: confident, plausible, and potentially completely wrong |
| "It's cleaner after refactoring" | Moving complexity does not reduce it |
| "I only added a little to this file" | Even a small diff can push a file beyond a healthy size |

## Red Flags

- A "review" that only checks whether tests passed; findings without severity labels; security-sensitive changes without a security axis;
- An empty matrix + lengthy prose (the schema will reject it; do not try);
- Reporting "I couldn't get it to run" as "the product is broken";
- Reviewing the wrong tree and still issuing a conclusion; approving a bug fix without a regression test.

## Verification

- [ ] All five axes reviewed with a separate conclusion for each; all findings classified; reject names the failed axes
- [ ] Matrix is nonempty, and each row's requirement_id comes from a contract clause
- [ ] Required commands executed or valid receipts reused under the current policy; independent probes completed; evidence_refs are verifiable
- [ ] HEAD matches target_commit (or mismatch has been reported)
- [ ] gap_findings contains only Critical/must-fix issues; no nits mixed in
