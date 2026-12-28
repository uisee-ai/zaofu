# Controlled Workflow Start

[中文](controlled-workflow-start.md) · [Workflow index](README.en.md)

> One Task-bound Workflow product capability is shared by Web, Main Agent,
> Channel, Feishu, and CLI through the same route catalog, proposal, and approval
> contract.

## Prerequisites

Before starting a Workflow, you need:

- a real tracked Task;
- the current Project's `zf.yaml` and active route catalog;
- a Task/PRD/issue/refactor source that explains the objective, inputs, and expected output;
- artifacts, profiles, roles, and provider capabilities required by the route;
- operator authorization, required only for the actual apply step.

A Project, Channel, or chat message is not a Task.

## Query Available Routes

```bash
zf workflow routes --task TASK-ID --format json
```

A route must come from the active Project catalog. A Planner may recommend a
route and parameters from the request, but it cannot invent stages, roles,
writers, or Kernel primitives from chat text.

Common families include PRD, Issue, Refactor, Research, and registered Generic
Workflows. The current command output is authoritative for availability.

## Preview, Propose, Apply

Read-only preview:

```bash
zf workflow start \
  --task TASK-ID \
  --route ROUTE-ID \
  --objective "The explicit objective for this Run" \
  --parameters-json '{"expected_output":"verified delivery"}' \
  --preview \
  --format json
```

Create a durable proposal:

```bash
zf workflow start \
  --task TASK-ID \
  --route ROUTE-ID \
  --objective "The explicit objective for this Run" \
  --parameters-json '{"expected_output":"verified delivery"}' \
  --propose \
  --format json
```

Apply only after an operator reviews the exact proposal:

```bash
zf workflow start \
  --proposal-event-id EVENT-ID \
  --authorization-ref APPROVAL-REF \
  --authorization-token "$ZF_WORKFLOW_ACTION_TOKEN" \
  --apply \
  --format json
```

Provider agents must not read or receive `ZF_WORKFLOW_ACTION_TOKEN`.

## Review in the Dashboard

After [confirming a PRD in Chat](../getting-started/first-verified-delivery.en.md), check the task ID and selected route. For an existing task you can also query routes with the command above. Select **Preview Workflow** to check scope, roles and acceptance, then **Prepare execution plan** to review the proposal.

[![Preview the route and prepare the execution plan](../assets/tour/workflow-preview.png)](../assets/tour/workflow.mp4)

Open the goal in **Work items → Workflows**. If the action reads **Approve config and start**, check **Raw YAML** and the Git baseline first. Use **Ask Agent to revise** for changes. Start only when authorized, then check the same task and run under **Activity**.

### Approve a local merge after verification

For a Task-bound Issue Light or PRD Light proposal, check the output policy
before starting. With `ship_candidate` and both Git auto-ship settings off,
**Approve and start** authorizes the run. After Verify and Judge pass, open
the pending item in Inbox or the Workflow page. Check the local target branch
and candidate commit, enter the approval evidence, tick the confirmation and
select **Approve local merge**. Until then, the candidate stays separate.
Leave it unapproved or cancel the run to withhold delivery. Reopen the current
checkpoint if the candidate or review changes.

The preview shows automatic delivery when either
`runtime.git.auto_ship_on_judge_passed` or
`runtime.git.auto_ship_on_candidate_complete` is enabled for candidate
delivery. For a separate merge decision, keep both settings off.
`report_only` retains the candidate without merging. Any checks marked
`post_delivery` still require their own sign-off after delivery.

## Current Dynamic-Workflow Boundary

Currently supported:

- controlled synthesis from Requirement to immutable proposal, effective config, and Run;
- registered PRD, Issue, Refactor, Research, and related routes;
- Generic Workflow static-safe v1 over registered safe primitives, DAG barriers, and artifact completion;
- an opt-in bounded, read-only provider-native adaptive Research root;
- Run evolution through replan/proposal when scope, Tasks, ACs, or the next action change.

Not currently claimed:

- arbitrary agent code hot-plugged into the Kernel;
- unrestricted writer-topology hot reload inside an active Run;
- arbitrary dynamic writers or partial checkpoints enabled by default;
- provider-native child graphs bypassing the root TaskContract, Verify, or completion gate.

When project semantics change, an Agent produces a new plan, artifact, or
proposal. The Kernel owns schema, identity, admission, currentness, permission,
replay, and effects.

## Observe And Diagnose

HTTP 202 records the submission. The runtime can still exit during startup.
If the Workflow page shows **Runtime failed to start**, inspect the project
startup log and correct the reported failure. Select **Retry original request**
to reuse the approved submission. A running or completed request cannot be
restarted with this action.

```bash
zf workflow inspect
zf workflow audit
zf workflow gates
zf task trace TASK-ID
zf events --last 80
```

When start is rejected, check:

- the Task exists and is current;
- the route is active;
- the proposal event matches the Task, route, and parameters;
- approval ref/token authorizes only that exact proposal;
- required input refs and provider capabilities are available;
- no incompatible Project Run is already active;
- admission produced explicit diagnostics.

## Definition Of Done

Workflow Start is complete when the exact proposal is authorized and one
`workflow.invoke.requested` is bound to the same Task, route, and parameters.
It does not mean software delivery is complete. Run, Verify, Closure, and the
Completion Gate decide that.

## Related

- [Project, bootstrap, and Workflow start](../20-project-bootstrap-workflow-ignition.en.md)
- [Plan, Task Map, and dispatch](../13-plan-task-map-orchestrator-dispatch.en.md)
- [Observe a delivery](../operations/observe-delivery.en.md)
