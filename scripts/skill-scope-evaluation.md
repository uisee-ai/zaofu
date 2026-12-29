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

## Main Agent skill delivery

Use `$living-scenarios Design a braking simulation` or `Design a braking simulation $living-scenarios` to include the method in the current turn. Separate selectors with spaces. Quote a name in backticks to discuss it. Mid-sentence mentions, conversation history and summaries do not select methods. The existing `$zf-document-reading` binding still supplies the document method for sources, plans and role requirements.

Local Codex and Claude SDK project chats see a short description index. The model may skip every optional method. It can use `list_skills` to see additional descriptions and `read_skill` with a name to request a method. After that it can request a Markdown guide such as `references/driving.md` with the same name and a relative `path`. Other native project providers receive explicit text only through this mechanism. Text-only chat, reviewed cloud files, Team, task, Channel and Workflow sessions keep their existing boundaries.

The selected checkout takes priority. Only methods opted into `main_agent_delivery` in the installation's `yoke/publication.json` are available across projects. This subset of `role_or_on_demand` currently contains `living-scenarios`. It does not install developer mirrors, change role bindings or grant permissions. A missing or invalid selection is reported to the model. The composer can find a delivery method by typing the beginning of its name after `$`.

### Evaluate observed reads

Export one project's events or reply payloads as JSONL. Keep raw exports private. Label the expected methods per turn before looking at reads. Use an empty list for an unrelated request. Review the resulting work independently before adding optional helpfulness judgments.

```json
{
  "turn-a": {"expected": ["living-scenarios"], "helpful": {"living-scenarios": true}},
  "turn-b": {"expected": []}
}
```

```bash
python scripts/eval-main-agent-skills.py replies.jsonl --labels review.json
```

The evaluator uses `kanban.agent.reply` payloads with `telemetry.main_agent_skills`. It separates index exposure, inline methods, on-demand reads and reference reads. Multiple reads of a method in one turn count once for relevance. Automatic precision excludes inline selections. The false-positive rate uses labeled negative turns. Failed turns and unlabeled outcomes cannot count as successful matches. Missing denominators produce `null`.

Estimated skill tokens use one token per four UTF-8 bytes for guidance and successful tool payloads. The estimate excludes tool definitions and provider overhead. Provider-reported turn input includes other context. A read proves delivery to a prompt or tool response. Assess task impact separately with reviewed outputs or matched ablations.

普通计划讨论仍会携带文档方法。只有主对话中未回答、全部选项仅用于继续讨论、没有其他绑定的有效计划，才会缩短 Channel 与 Handoff 两节，并保留完整指南路径。空通道投影允许走这条路径。已有任务、通道 PRD、修订动作、已提交答案或无法识别的结构沿用完整指南。短稿不改变确认和权限。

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
