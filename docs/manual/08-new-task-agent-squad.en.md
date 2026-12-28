# Inspect tasks and assignments

[简体中文](08-new-task-agent-squad.md) · [PRD walkthrough](workflows/quick-search.en.md) · [Team and Swarm](workflows/team.en.md)

**Tasks → New task** opens **Chat**. Describe the objective, scope and acceptance criteria. Other entry points include **Confirm & match** on a published Chat PRD and handoff from an [approved channel PRD](workflows/channel-to-prd.en.md). If a task proposal appears, check the title, paths, priority and criteria before confirming.

## Recreate the Word counter card

In a test project, open **Chat → More chat actions → View requirements → Publish**. Paste the following into **PRD Markdown** and choose **Publish revision**. If a file already exists under `docs/prd/`, you can also select **Preview and pin**.

<details>
<summary>Copy the requirement from the recording</summary>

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

</details>

Review the two criteria in the original conversation. Select **Confirm & match** and keep the task ID next to **Approval recorded**. In this example the task appeared in **Todo**. You can inspect it without approving execution.

[Publish a revision](assets/tour/prd.mp4) · [Match the task](assets/tour/match.mp4) · [See the route options](assets/tour/match-matched.png)

## Inspect task details

1. Find the task under **Tasks → Board**. Use **List**, **Table**, filters or sorting to narrow the results. Recheck the task ID after switching projects.
2. Open **Word counter**. Check the two criteria, source and latest progress. Expand the handoff section to distinguish kernel checks, missing evidence and agent notes.
3. Search **Work items → Workflows** for the same ID to inspect the proposal or run. **Awaiting approval** means the proposal still needs review. A reply in the task conversation alone cannot establish delivery.

[![Acceptance criteria and the task handoff](assets/tour/task-handoff.png)](assets/tour/task.mp4)

The [recorded task](assets/tour/task.mp4) came from confirming the PRD in Chat. It is still in Todo and has no acceptance evidence. Use [Team](workflows/team.en.md) to assign work from Chat. The section below explains the assignment intent interface for runtime developers.

## Propose Assignment Intent

Open **Assignment Intent** in the Task's **Summary** view and provide only the
fields that should change:

- **Role** for the intended role or instance;
- **Backend** for a configured Codex, Claude Code, or other backend;
- **Channel** for a related Channel Group;
- **Supervisor** for the intended observation surface;
- **Reason** for the proposal.

Selecting **Propose Assignment** appends `assignment.intent.proposed`:

```json
{
  "type": "assignment.intent.proposed",
  "payload": {
    "task_id": "TASK-...",
    "role": "dev-ui",
    "backend": "codex",
    "channel_id": "",
    "supervisor": "",
    "reason": "operator assignment intent",
    "dispatches": false
  }
}
```

`dispatches=false` is an invariant. This event records auditable intent; it
does not replace the current Worker and is not `task.dispatched`. Work starts
only through an approved Task-bound Workflow or a kernel-controlled dispatch
action.
