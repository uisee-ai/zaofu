# From a written PRD to a workflow awaiting approval

[简体中文](first-verified-delivery.md) · [Add a project first](../01-quickstart.en.md) · [Work items and Loop](../06-web-observability-e2e.en.md)

Use the word counter to prepare a proposal from Markdown without waiting for a model to write the requirement. The example has a scope discrepancy. **Stop at Awaiting approval** and check the paths in your own project.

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

This part needs correct scope, a working model account, budget and authorization. The recordings stop before execution.

1. Review the latest revision and complete the project's start approval. Follow actual execution under **Activity** and answer pending questions in **Inbox**. Check any subsequent plan approval separately.
2. Inspect outputs and checks under **Artifacts**. Confirm that the checks ran against the candidate you are reviewing. For projects requiring local integration, review [merge approval](../workflows/controlled-workflow-start.en.md) separately.
3. Run the following checks on the candidate. Expect `0` and `2` from the first two commands and tests covering both cases. On failure keep the command, observed output and revision for [recovery](../operations/recover-long-running-run.en.md).

```bash
python3 src/counter.py </dev/null
printf 'red  blue' | python3 src/counter.py
python3 -m unittest discover -s tests
```
