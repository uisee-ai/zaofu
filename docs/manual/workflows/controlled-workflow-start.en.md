# Review and authorize a workflow

[简体中文](controlled-workflow-start.md) · [Workflows](README.en.md) · [Quick search walkthrough](quick-search.en.md)

**Confirming requirements, authorizing a run and approving a merge are separate decisions.** Start with the task ID and check what the next action will change.

## Review in the Dashboard

1. Review the current PRD in **Chat** and select **Confirm & match**. Keep the task ID. For an existing task, find the matching request in **Work items → Workflows**.
2. Choose an available route and select **Preview Workflow**. Check the objective, inputs, sequence, roles and acceptance criteria. If no route is available, check the project configuration and required inputs.
3. Select **Prepare execution plan**. Find the same task under **Needs attention** and open **Execution plan**. Check **Revision**, **Scope** and **Launch impact**. Previewing and preparing leave execution pending.
4. For a scope change, use **Ask Agent to revise**. Name the files and tests that belong in the plan. Review the new revision. Keep access tokens out of revision requests.

[![Preview the roles and checks before preparing a plan](../assets/tour/workflow-preview.png)](../assets/tour/workflow.mp4)

## Check what the button authorizes

| Dashboard text | Effect |
| --- | --- |
| **Run parameters only** · **Approve and start** | Request a run with the reviewed parameters. Check the delivery policy first. Some routes merge automatically. |
| **Approve config and start** | The action may also commit `zf.yaml` to local Git. Check **Raw YAML**, the base commit and the target branch. If the configuration was already committed, compare it with the request status. |
| **Merge requires separate approval after startup** | After verification, someone still needs to approve the merge. |
| **Report only** | Keep the report and candidate without merging into the target branch. |

An authorized operator approves a specific revision. The kernel checks its task, route and parameters. To change the scope or steps during a run, review a new plan or proposal. Custom workflows can combine registered operations only.

## Check that work started

Look for the run ID and first attempt in **Activity**. In [Traces](../06-web-observability-e2e.en.md), `workflow.request.proposed` records a proposal. `workflow.invoke.requested` records a request to run it. Check dispatch and verification separately.

If startup fails, resolve the reported environment issue. Use **Retry original request** when offered to reuse the authorization. Check an existing run before submitting anything again.

## Approve a local merge after verification

For light PRD and Issue routes using `ship_candidate` with both settings below off, wait for **Verify** and **Judge** to pass. Open the pending review in Inbox or the workflow.

- `runtime.git.auto_ship_on_judge_passed`
- `runtime.git.auto_ship_on_candidate_complete`

Check the local target branch, candidate commit and test results. Fill in **Approval evidence**, acknowledge the target and select **Approve local merge**. Reopen the review if the candidate or approval record changes. Leave it pending if you need more time.

When either automatic delivery setting is enabled, check the preview for automatic merging. The `report_only` policy skips the merge. Complete any `post_delivery` checks after delivery. If sign-off is required, verify each claim before selecting **Confirm delivery**.

[Verify the shipped commit](../getting-started/first-verified-delivery.en.md) · [Project setup](../20-project-bootstrap-workflow-ignition.en.md) · [Task maps and dispatch](../13-plan-task-map-orchestrator-dispatch.en.md)

### Reviewing a Main Agent decision

Home and Inbox link to the original decision in chat. Workflows lists decisions about workflow routes. Open the link to check the request version, compare any supplied evidence and tradeoffs, and inspect the steps for the selected route. A request can offer several choices without recommending one. Historical requests may have a recommendation without recorded evidence.

For an open question, select **Other direction** to request clarification or a revised plan. Review the wording and scope, then confirm. The agent receives the answer on the originating conversation. A custom direction grants no authority to apply a preset action. Fixed approvals retain their original choices.

Open **Recorded decisions** in chat or the receipt link in Inbox to inspect the saved answer and version. Workflow execution has its own run status. A thread with a failed turn appears under **Needs attention** unless it has an actionable decision.
