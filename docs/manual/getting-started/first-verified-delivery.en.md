# Review a PRD and run a light workflow

[简体中文](first-verified-delivery.md) · [Add a project first](../01-quickstart.en.md) · [Work items and Loop](../06-web-observability-e2e.en.md)

Use the word counter to prepare a proposal from Markdown without waiting for a model to write the requirement. The example has a scope discrepancy. **Stop at Awaiting approval** and check the paths in your own project. To start with a fresh project and run the example locally, [jump to the light PRD](#6-run-the-light-prd-example).

## 1. Publish a revision

Start a new project conversation in **Chat**. Open the **More chat actions** menu at the top right and choose **View requirements**. Select **Publish** in the **PRD** panel. A blank title uses the first heading. Paste this into **PRD Markdown**, then select **Publish revision**.

```markdown
# Word counter

## Goal
Count words on standard input using Python 3. Print one integer and a newline.

## Acceptance criteria
- AC-1. Empty input prints 0.
- AC-2. Two words separated by repeated spaces print 2.

## Scope
Use src/counter.py and tests/test_counter.py. No new dependencies.

## Verification
python3 -m unittest discover -s tests
```

[![PRD publication form with optional path and Markdown body](../assets/tour/prd-publish.png)](../assets/tour/prd.mp4)

For an existing `docs/prd/*.md` file, use **Preview and pin** from the list. Look for a numbered draft. If you leave the page, return to the original thread through **Conversations**. Each conversation keeps its own review history.

## 2. Confirm the requirement and check the task

Open **Reviews in this chat → Review requirements**. Inspect the input, output, acceptance criteria and allowed paths using **Full text** or **Source**. Choose **Request changes** to revise the draft. If approval is unavailable, refresh the PRD list and review the latest draft again.

[![PRD reader showing the revision, acceptance criteria and Confirm & match](../assets/tour/prd-review.png)](../assets/tour/match.mp4)

On this project **Confirm & match** changed the card to **Approval recorded** and returned a `TASK-PRD-…` ID and **Workflow Route Match**. Open the matching card in **Tasks → Todo** to read both criteria. The workflow is still unstarted.

[Watch confirmation](../assets/tour/match.mp4) · [See the route choices](../assets/tour/match-matched.png) · [Inspect the task and handoff](../assets/tour/task.mp4)

## 3. Preview a route and prepare a proposal

| Choice | When to use it |
| --- | --- |
| **Implement the approved requirements** | The goal and acceptance criteria are clear. This project recommends `delivery:prd:standard`. |
| **Research first** | You need to investigate risks or existing behavior. Check the research route and its expected report. |
| **Hold for now** | Keep the task and choose a route later. |

Select the first option and click **Preview Workflow**. Verify the task ID, objective, scope, executors, acceptance and reviewers. Expand **Nodes, triggers and roles** to inspect how the stages fit together. Available routes depend on the project's `zf.yaml`.

[![Route preview showing scope, executors and stages](../assets/tour/workflow-preview.png)](../assets/tour/workflow.mp4)

**Check the scope in this example.** The PRD names `src/counter.py` and `tests/test_counter.py`. The preview shows `docs/prd/` under **Scope**. The video uses **Prepare execution plan** to inspect the diff and stops before **Approve config and start**. Use **Ask Agent to revise** to correct the paths. Recheck the task scope and configuration diff in the new revision and confirm both criteria survived.

## 4. Resume review outside Chat

Open **Work items → Workflows → Needs attention** and select the goal. Look for **Awaiting approval**, **Not started** and two acceptance criteria. Check **Execution plan**, **Execution graph**, **Raw YAML** and the launch impact. **Commits zf.yaml to local Git** means starting will commit the configuration locally. Review `git status --short` and keep unrelated changes separate.

[![Proposed stages, launch impact and approval control](../assets/tour/work-items-proposal.png)](../assets/tour/work-items.mp4)

To cross-check from a terminal, substitute the displayed ID and run these commands at the project root.

```bash
zf workflow routes --task TASK-ID
zf status
zf events --last 3
```

In [Loop and Traces](../06-web-observability-e2e.en.md), `workflow.request.proposed` records a proposal. Zero worker attempts is expected at this stage.

## 5. Verify an authorized delivery

This part needs correct scope, a working model account, budget and authorization. The proposal video stops before execution. The next example starts from a separate repository with a narrower contract.

1. Review the latest revision and complete the project's start approval. Follow actual execution under **Activity** and answer pending questions in **Inbox**. Check any subsequent plan approval separately.
2. Inspect outputs and checks under **Artifacts**. Confirm that the checks ran against the candidate you are reviewing. For projects requiring local integration, review [merge approval](../workflows/controlled-workflow-start.en.md) separately.
3. Run the following checks on the candidate. Expect `0` and `2` from the first two commands and tests covering both cases. On failure keep the command, observed output and revision for [recovery](../operations/recover-long-running-run.en.md).

```bash
python3 src/counter.py </dev/null
printf 'red  blue' | python3 src/counter.py
python3 -m unittest discover -s tests
```

## 6. Run the light PRD example

This is a separate local Codex exercise. Keep the proposal above on hold. Use a fresh directory, the same workspace as the Dashboard, a configured Git identity and a signed-in Codex CLI. The commands create a repository and a Git baseline. If the directory exists, choose a fresh path before continuing.

```bash
mkdir -p "$HOME/zf-lab" &&
mkdir "$HOME/zf-lab/counter-proof" &&
cd "$HOME/zf-lab/counter-proof" &&
cat > counter.md <<'PRD'
# Count words on stdin

Count words in standard input. A word is a run of non-whitespace characters.
Write the count as a decimal integer on a line of its own. Do not print a prompt.

## Acceptance examples

| Input | Output |
|---|---|
| empty | 0 |
| `red  blue   green` | 3 |
| `sun\tmoon\nstar  sky` | 4 |

Use Python 3 and the standard library. The entry point will be `src/counter.py`.

## Scope and verification

Implement only src/counter.py and tests/test_counter.py. Use Python's str.split() with no arguments and unittest. Verify the three examples using subprocess. No dependencies, network, CLI options, or other changes. Use python3 -m unittest discover -s tests.
PRD
```

Initialize a single-lane project and preview the route. The initial request may appear as **Draft**. Confirm that Git tracks `counter.md`, the working tree is clean and the preview selects `delivery:prd:light`. Review permissions, the two allowed paths, the verification command and the budget.

```bash
zf project init --name counter-proof --kind prd --tier light \
  --from counter.md --git-init --root "$PWD" --stack python \
  --backend codex --workspace-register
zf validate
git status --short
git ls-files -- counter.md
zf workflow run --kind prd --from counter.md \
  --scope=src/counter.py --scope=tests/test_counter.py \
  --verification 'python3 -m unittest discover -s tests' --format json
```

**Execution consumes model quota and allows project changes.** After approving this example, the operator sets the `ZF_WORKFLOW_ACTION_TOKEN` environment variable in a private terminal. The `--authorization-token` argument below must match it. Other local processes may see the expanded argument. Keep the token out of agent prompts, the repository and shared logs. Do not repeat `--apply` to check progress.

```bash
zf workflow run --kind prd --from counter.md \
  --scope=src/counter.py --scope=tests/test_counter.py \
  --verification 'python3 -m unittest discover -s tests' \
  --apply --authorization-ref operator:local-demo \
  --authorization-token "${ZF_WORKFLOW_ACTION_TOKEN:?}" --format json
zf goal show
zf kanban --all
```

Save `request_id`. Check `status`, `runtime_start` and the [attempts in Loop](../06-web-observability-e2e.en.md#follow-a-running-prd). If a new folder needs trust, inspect the provider prompt with `zf attach orchestrator`. Verify the repository and its hooks before deciding. In tmux, detach with **Ctrl+B**, then **D**.

## 7. Verify the delivered commit

In the recorded `counter-proof` run, both `TASK-COUNTER` and `PRD-COUNTER` reached `done`. The project runtime can stay active after the goal is complete. Inspect the result from the project directory.

1. Open **Work items → Workflows → Completed**. Match the request ID from the CLI, then open **Artifacts**. Look for **Shipped commit · main** and **Completion receipt**.
2. Open **Loop** for this run. On the `PRD-COUNTER` row, select **verify-lane-0** and **judge-prd** in turn. Check the source events `verify.child.completed` and `judge.child.completed`. The header shows **Goal complete**. **Evidence** gives the trace and event IDs.
3. Run `git rev-parse main`. In this isolated repository it matched the shipped commit recorded by `ship.completed`. The delivery changed only `src/counter.py` and `tests/test_counter.py`. Other delivery policies can produce a report or require further approval. Check your project's policy before expecting a branch update.

[![Artifacts for the completed PRD show the shipped commit on main and a completion receipt](../assets/tour/outcome-artifacts.png)](../assets/tour/outcome.mp4)

[Watch the final checks](../assets/tour/outcome.mp4) · [Inspect the final review in Loop](../assets/tour/outcome-final.png)

Run these checks **in the delivered checkout** after reviewing its two files. The four invocations should print `0`, `3`, `4` and `0` on separate lines. The final case adds whitespace-only input to the three test examples.

```bash
python3 -m unittest discover -s tests -v
python3 src/counter.py </dev/null
printf 'red  blue   green' | python3 src/counter.py
printf 'sun\tmoon\nstar  sky' | python3 src/counter.py
printf ' \t\n' | python3 src/counter.py
```

All three tests and the four output checks passed on the candidate and again on the delivered branch. For a run where only the task passed, see [the separate time-limited example](../06-web-observability-e2e.en.md#follow-a-running-prd).
