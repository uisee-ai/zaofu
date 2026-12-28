# Follow the quick search tour

[简体中文](quick-search.md) · [Manual](../00-index.en.md) · [Watch in 20 seconds](../../../assets/readme/tour-en.mp4)

Finish this exercise before launch. Publish one revision, follow it to its task and decide whether the plan authorizes the right work. The recording uses Orbit, a test repository with the standard PRD workflow.

## Start in an empty chat

[Add a test repository](../01-quickstart.en.md#add-a-project). Open **Chat → New chat** and check the project and branch below the composer. Reviews stay with the conversation that created them.

[![Empty Orbit conversation with the project and branch below the composer](../../../assets/readme/chat.png)](../../../assets/readme/chat.png)

Open **More chat actions → View requirements** at the top right and choose **Publish**. Enter `Quick search` as the title. Paste the text below into **PRD Markdown** and select **Publish revision**. This step uses your own text.

```markdown
# Quick search

## Goal
Open search from anywhere in Orbit.

## Acceptance criteria
- AC-1. Press Ctrl + K to focus the search field.
- AC-2. Press Escape to return to the previous view.

## Scope
Update the search panel and keyboard tests.

## Verification
Check both shortcuts from the project list and an open document.
```

## Confirm behavior and choose a route

Open the published revision. To return later, open the original conversation and select **Reviews in this chat → Review requirements**. Read both shortcut behaviors. Choose **Request changes** to revise them, or **Confirm & match** to accept the revision.

[![Quick search revision with the two keyboard acceptance checks](../assets/tour/orbit-review.png)](../assets/tour/orbit-review.png)

Note the task ID next to **Approval recorded**. The requirement is confirmed. The workflow is still [waiting for a route decision](../assets/tour/orbit-route.png).

| Route | When to choose it |
| --- | --- |
| **Implement the approved requirements** | You know the goal and want to review scope and assignments |
| **Research first** | You need to check existing shortcuts or compatibility risks |
| **Hold for now** | Keep the task and decide later |

The available routes depend on the project. If you see **No eligible workflow with complete inputs**, check for a configured PRD workflow, a current revision and all required inputs. A project with only a draft configuration can have no eligible routes. Resolve the issue and click **Match again**.

## Catch the scope mismatch

Choose implementation, then **Preview Workflow → Prepare execution plan**. Find the matching task under **Work items → Workflows → Needs attention** and open **Execution plan**. Compare **Execution steps**, **Launch impact** and **Acceptance criteria**.

[![The plan awaits approval. Launch impact shows the proposed paths and configuration change.](../assets/tour/orbit-plan.png)](../assets/tour/orbit-plan.png)

The plan covers planning, implementation, verification and review. But **Scope** contains only `docs/prd/`. Both the search panel and its tests are outside that directory. **Launch impact** also warns that starting would commit local configuration changes. Leave the plan at **Awaiting approval**. This is where the tour ends.

In your own project, select **Ask Agent to revise** and supply the actual source and test paths. This can use model quota. Review the new revision and its effects before authorizing a start.

[Review startup and merge policies](controlled-workflow-start.en.md) · [Inspect a separate completed delivery](../getting-started/first-verified-delivery.en.md)
