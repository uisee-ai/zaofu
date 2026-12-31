# Evaluate method impact and cost

Before changing a method, define the target behavior and freeze the cases.
Use the original request's natural phrasing, keep the rubric outside
`project/`, and avoid revealing expected errors in the prompt. Include both
positive cases and closely matched negative cases.

Use `scripts/eval-plan-execution.py` with frozen Git method bundles for
the baseline and candidate. `--variant` replaces only specified existing
method text in an isolated copy. `--include-bare` adds a group without
methods. Give that group self-contained input that does not require files
available only to groups with methods. Keep facts and permissions identical
across groups. Retain container isolation, safety controls, and task
constraints even when removing methods. Set explicit call, repetition,
and timeout limits for each run. `--prepare-only` invokes neither providers
nor Docker. It verifies input grouping alone and cannot establish performance.

Use `scripts/eval-method-report.py export` to generate numbered, anonymized
responses and traces plus a scoring template. Give scorers only `review/`.
Keep the mapping and metrics with the operator. Content may reveal the
version, so claim only that group labels were hidden. Inspect actual inputs,
tool calls, and final answers. Score each critical acceptance criterion as
pass or fail with supporting evidence. Failures, timeouts, missing evidence,
and unscored cases cannot count as semantic passes. Keywords and file
existence alone cannot demonstrate effectiveness.

Audit the rubric as well. Could a wrong answer pass? Which critical outcomes
remain untested? If the rubric changes, start a new experiment version.
Never revise old scores to manufacture gains. Reserve cases unseen by the
people optimizing the method and report their results separately. Disclose
unblinded scoring, small samples, and ceiling effects from overly directive
prompts.

Change one attributable factor at a time. Compare mandatory AC results,
false blocks, missed issues, unnecessary rework, time to first feedback,
total duration, and actual usage. Repeated read commands warrant review
but can be justified. Count tokens separately from bytes, account for
cached input costs, and keep unknown prices unknown. Three repetitions
alone cannot establish statistical significance. When results tie, test
a reduced candidate. A single tie cannot justify removing safety rules or
declaring a Skill ineffective.

Only real, multi-turn delivery can test long-term benefits. A `state_prefix`
recovery simulation evaluates only the local decision. It cannot establish
that actual crash recovery, scheduling, or final delivery passed. Keep the
report read-only and never write a runtime verdict.
