# RED / GREEN / REFACTOR Within Impl

First read the current Task contract, specification, and actual consumers, then choose the lowest test boundary that can observe the target behavior.
Use a named test for each risky behavior; do not copy generic TDD text as evidence for every AC.

| Step | Execution and evidence to save |
| --- | --- |
| RED | Pre-implementation baseline + test patch/file summary + exact command + expected failure + actual exit code/output reference |
| GREEN | Minimal implementation + passing result from the same test command + implementation version + regression checks for affected callers/shared contracts |
| REFACTOR | Only if needed; describe the behavior preserved, then rerun affected checks on the final version after cleanup |

Save evidence in the existing implementation summary/sidecar, binding it to task, attempt, generation,
target/tree, and command through the current protocol. RED and final GREEN refer to different trees; historical GREEN cannot serve as the final receipt.
Specify the cwd, environment prerequisites, and actual arguments for each command; evidence summaries must reference full output, not merely say “all passed.”

## Failures and Tests That Pass on the First Run

- Classify missing dependencies, unreachable services, mistyped commands, collection errors, or incorrect fixtures as environment/
  test issues first. After fixing them, observe the target assertion again; these issues do not count as a successful functional RED.
- If a new test passes on its first run, check whether the behavior already exists or the assertion is ineffective. If the behavior exists, retain the test as
  regression evidence and report “RED not observed”; do not add pointless implementation or break the product to manufacture a failure.
- Reproduce bugs before fixing them; if the current version cannot reproduce the bug, record the inputs/version/environment and differences, and do not claim it is fixed.
- For documentation-only changes or changes with no behavioral impact, explain why this is inapplicable; configuration changes that affect behavior still require corresponding behavioral verification.
- Do not achieve GREEN by deleting assertions, using skip or xfail, or relaxing acceptance criteria. Runtime
  acceptance options such as `expected_red` must follow the original contract; do not modify them in bulk to accommodate development-stage failures.

## How Verify Independently Reviews

First check the current wrapper, verification owner, and target identity, then assess whether the tests can observe the specified outcomes.
If necessary, apply the test patch to the RED baseline in an isolated temporary workspace to reproduce the result; never roll back the shared workspace.
For existing receipts from mechanical commands that may be reused, check the target, digest, owner, and validity under the current policy;
actually execute checks when evidence cannot be reused, is missing or expired, or requires independent product observation.
Independence comes from independent judgment and bound evidence, not unconditional reruns of the same commands.

Local GREEN does not cover behavior introduced by later tasks. Leave cross-task verification to Candidate Verify,
identify the specific failing behavior and rework owner; Judge consumes only accepted current evidence and does not take over TDD.
