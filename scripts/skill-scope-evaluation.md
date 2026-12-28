# Evaluate instruction changes

Run in a separate ZaoFu checkout with development dependencies installed and
no active runtime. Compare the candidate with the batch start or target
revision. Keep the task, client version, model, language and permissions
fixed within each comparison.

## Check distribution

Edit the package in [yoke](../yoke/INDEX.md). Check its group in the
[publication manifest](../yoke/publication.json) before syncing published
files to the Codex and Claude Code mirrors. For project work, inspect the
configuration, role, stage and dependency bindings used by that project.

```bash
uv run python scripts/eval-skill-inventory.py --config zf.yaml --json
uv run pytest -q --no-cov tests/test_instruction_stack_contracts.py tests/test_developer_skill_eval.py tests/test_review_skill_package.py
```

Check the actual client catalog separately. A listed path proves visibility.
A tool result containing the file header shows a read. Assess decisions and
outputs independently to establish whether the method helped.

## Compare selection and behavior

```bash
uv run python scripts/eval-developer-skills.py selection
uv run python scripts/eval-developer-skills.py selection --catalog descriptions
uv run python scripts/eval-developer-skills.py behavior
```

These commands print blind prompts offline. The first uses names and paths.
The second exposes descriptions. The third provides method bodies. For each
view, use matching Chinese and English requests, including unrelated requests
that should select no optional method. Use `--root` for a separate baseline
checkout. Keep the answer key outside the trial project.

For example, a read-only ZaoFu code review should select `zf-cr` and report
defects without edits. A request to translate a greeting should select no
method. A verification request should select `zf-verify-zaofu` and distinguish
a mocked browser result from a live provider run.

Score each response with the same command and `--answers <answers.json>`.
Compare missed triggers, false activations, wrong methods and decisions by
language. Record failures, missing evidence and timeouts separately. Prompt
generation and fixture tests alone establish no live model behavior.

## Check role and review changes

For workflow bindings, inspect the selected controller. For example, run
`uv run python scripts/eval-skill-stages.py --config zf-prd-v5.2.yaml`
for PRD 5.2 and verify the actual briefing, required methods and replay in
a matching project. For review changes, use the `--prepare-only` mode of
[eval-review-skill.py](eval-review-skill.py) to prepare paired cases.
Include a clean fixture, a known defect and a separate holdout. Check that
the review identifies the caller and preserves the input tree.

Use authorized provider accounts, trial inputs and cost limits. Record the
baseline and candidate package digests, anonymized results, environment and
observed reads. Keep credentials out of evidence.
