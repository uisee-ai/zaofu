# How ZaoFu delivers a change

[中文](architecture.md) · [Quickstart](quickstart.en.md) · [Home](../../README.md)

Imagine asking **Main Agent** to add **Undo** after archiving a note.
The button works once in a demo. What happens on a second click?
Which version passed that test? Did that version reach the target branch?

ZaoFu keeps the answers connected across agent sessions. Agents read the
project, propose a plan, write code and judge the result. The **runtime kernel**
checks permissions, dispatches work and records which evidence applies to
each version. You choose the scope of work and the delivery policy.

## The system at a glance

This guide follows a product requirements document (PRD) through **Product Flow**,
the kernel-managed path for project work. The example illustrates one possible
task breakdown. A small change can stay in Chat.

```mermaid
flowchart TB
  UI["Dashboard · Main Agent"] -->|Request| API["FastAPI"]
  API -->|Authorized action| K["Runtime kernel"]
  C["Project · zf.yaml"] --> K
  K -->|Dispatch| A["Agents in Git worktrees"]
  A -->|Results and evidence| K
  K --> D["Events, state and artifacts"]
  D --> V["Work items · Loop · Traces"]
  V -.-> UI
```

The workspace registers repositories. Each project has its own
`zf.yaml` for roles, workflows, permissions, budgets and delivery policy.
The project also chooses its runtime data directory with `project.state_dir`.
Switching projects changes which configuration, repository and history you see.

Five engineering concerns shape the path from a request to a result.

| Design question | Mechanism | Example |
| --- | --- | --- |
| What counts as success? | Goal Engineering | Undo restores exactly one note. |
| Which work depends on other work? | Graph Engineering | The combined test needs both storage and UI changes. |
| Who can work in parallel? | Swarm Engineering | Two writers own separate paths. |
| What happens when a check fails? | Loop Engineering | A failing double-click test goes back for repair. |
| What makes the result traceable? | Harness Engineering | Each attempt has a scope, version and evidence. |

## 1. Goal Engineering

### Turn a request into checks

A conversation can surface edge cases. In **Team**, a reviewer might
ask whether a double click creates a copy. A **Channel** can bring the
discussion together. Capture the answer in the requirement so that a
later verifier can find it without reading the entire conversation.

| Acceptance criterion | A check that could support it |
| --- | --- |
| Restore the note in its original position within ten seconds. | Archive the middle note, undo after five seconds and compare the ordered IDs. |
| A second click creates no duplicate. | Trigger Undo twice and count occurrences of the original ID. |
| Leave the note archived after the deadline. | Advance the clock past ten seconds, try Undo and inspect the archive. |

A **goal** describes the intended outcome. A **claim** is one part of
that outcome that needs evidence. For workflows with goal tracking, the
runtime [pins the claims](../../src/zf/runtime/goal_claim_set.py) and checks
that mandatory claims survive a change of plan.

A **task** assigns a unit of work. Its `contract` records the expected
behavior, permitted paths, acceptance criteria and verification requirements.
A task that adds the button can pass while the duplicate-click claim remains open.

### Keep decisions separate

1. **Confirm the requirement.** Check the criteria in the chosen PRD revision.
   **Confirm & match** connects it to a task and available routes.
2. **Review the execution plan.** Check roles, paths and the launch impact.
   A scope limited to `docs/prd/` cannot cover the Undo implementation.
   Ask for a revision before starting.
3. **Check delivery permissions.** Some routes allow automatic delivery.
   Others require a separate merge decision or produce a report only.

The [start service](../../src/zf/runtime/workflow_start.py) previews routes
and identifies proposals by their contents. When approval is required,
it applies to the reviewed proposal. Scheduled work uses the
[same route and permission checks](../../src/zf/runtime/schedule_executors.py).

**Home** and **Inbox** link to the original decision in Chat. **Workflows**
lists route decisions. Check the request version, available evidence, tradeoffs
and steps for each route. A request can offer several options without a
recommendation. Older recommendations may lack recorded evidence.

For an open question, use **Other direction** to ask for clarification or a
revised plan. Review your answer before confirming. The agent receives it
in the original conversation. Only an explicit choice can authorize a preset
action. Fixed approvals keep their original options.

Check **Recorded decisions** in Chat or the receipt in **Inbox** for the saved
answer and version. Check the run separately for execution status. A failed
turn appears under **Needs attention** unless a decision is pending.

## 2. Graph Engineering

### Separate the route from a single execution

A **workflow** defines the available stages and their dependencies.
A **run** is one execution with its own ID. Its
[run contract](../../src/zf/runtime/run_contract.py) records the effective
configuration and input references at launch. On resume, the runtime can
detect when an input has changed.

The [task map](../../src/zf/runtime/task_map.py) breaks the goal into work
that agents can perform. It links tasks to claims, dependencies, ownership
and verification. Here is one way to divide the Undo feature after agreeing
on the interface between storage and the UI.

```mermaid
flowchart TB
  P["Agree on the restore operation"] --> S["Storage · restore once"]
  P --> U["UI · expire the button"]
  S --> I["Combine changes into a candidate"]
  U --> I
  I --> T["Test Undo on the candidate"]
  T --> R["Review all three claims"]
```

The graph lets the kernel identify work that is ready. It checks
dependencies, the current plan version, capacity limits and available
workers. A route can run independent tasks concurrently or put them
in successive waves. A join waits for the results required by that route.

If a shared interface has to change, the team can propose a new plan.
The kernel validates the replacement and tracks its generation so a
late result from an earlier plan cannot silently satisfy a new obligation.

### What drives the graph?

[Runtime startup](../../src/zf/cli/start.py) loads the project and starts
the configured transports, such as tmux or stream-json.
[EventWatcher](../../src/zf/runtime/watcher.py) reads new events. If a
[batch contains a trigger](../../src/zf/cli/watched_batch.py), the kernel
calls `WorkflowRuntimeCoordinator.run_once()`. Periodic checks also look for
stalled work and opportunities to resume.

The Python [coordinator](../../src/zf/runtime/orchestrator.py) also has the
compatibility name `Orchestrator`. A configured agent named `orchestrator`
may advise on exceptions. Product Flow keeps dispatch in the kernel.
The legacy `safe-team` profile can delegate assignment decisions to an
agent, subject to kernel validation.

## 3. Swarm Engineering

### Match the team to the work

**Team** and **Swarm** in Chat support direct assignments and group reviews.
The available [provider capabilities](../../src/zf/web/main_bot_providers.py)
can differ between Chat and Team. Workflow roles use the project's own
provider and execution settings.

| Pattern | How the team works | What the kernel checks |
| --- | --- | --- |
| Parallel review | Readers investigate timing and duplicate clicks independently. | Required responses, timeout and aggregation policy |
| Parallel implementation | Writers change storage and UI in separate Git worktrees. | Base revision, allowed paths and conflicts |
| Independent verification | Another role tests the assembled candidate and reviews coverage. | Candidate identity, required checks and evidence references |

[Writer admission](../../src/zf/runtime/writer_fanout_admission.py) checks
for overlapping paths. If one writer owns `src/notes/` and another needs
`src/notes/archive.py`, their scopes overlap. Give the shared file one
owner or sequence the dependent changes.

Combining the results produces a **candidate**, a specific version for
review. Storage might correctly reject duplicates while the UI still
renders a second note. Testing the combined version can catch that defect
even if each writer's own tests passed.

## 4. Loop Engineering

### Follow a failure back to its cause

A failed assertion and an interrupted worker need different responses.
In **Loop**, open the relevant attempt and check its result and source
events. The example below starts at candidate verification.

```mermaid
flowchart TB
  V["Verify the candidate"] --> Q{"Outcome"}
  Q -->|Test failed| F["Send failure to writer"]
  F -->|Limit reached| H["Report the blocker"]
  F -->|Rework allowed| N["Build a new candidate"]
  N --> V
  Q -->|Pass| G["Check claims and policy"]
  Q -->|Interrupted| M["Assess recovery options"]
  M -->|No safe retry| O["Ask for a decision"]
  M -->|Recovery verified| V
```

**Rework.** If two clicks restore two notes, the test result tells the
writer what to fix. A changed candidate needs evidence that applies to
that version. If the scope itself is wrong, a revised plan may be needed.

**Recovery.** If the verifier stops responding, [Supervisor](../../src/zf/runtime/supervisor_inspection.py)
reports the condition. [Run Manager](../../src/zf/runtime/run_manager.py)
chooses a permitted response and checks the outcome. It can request a
[controlled action](../../src/zf/runtime/control_actions.py) to resume
eligible work. Retry limits and lack of progress can leave a blocker
for the operator. Check **Inbox** for pending decisions.

### How can I tell two attempts apart?

A task can go through implementation, verification and rework. First note
the run ID. Then select an attempt in **Loop** and open **Evidence**.

| Identifier | What to look up |
| --- | --- |
| Attempt ID | A specific attempt within the task |
| Event ID | The event that ended that attempt |
| Trace ID | Related events in the trace |

Use **Compare** to inspect the roles, elapsed time and evidence for two
attempts on the same task.

### What counts as delivered?

For workflows with goal tracking, the [completion gate](../../src/zf/runtime/goal_completion_gate.py)
checks the claim evidence and the selected delivery policy. An independent
reviewer judges whether the tests actually exercise Undo. The kernel checks
that the results refer to the right run and version and satisfy the required
structure and approvals.

- **Report only** (`report_only`) produces a report without merging code.
- **Ship candidate** (`ship_candidate`) delivers to the configured branch
  when policy permits. A separate approval may be required.
- A required [post-delivery check](../../src/zf/runtime/delivery_phase.py)
  can keep the goal open after the merge.

In **Work items → Workflows → Artifacts**, look for the **Completion receipt**.
For a code delivery, compare **Shipped commit** with the target branch's
history. The [receipt](../../src/zf/runtime/goal_completion_receipt.py)
ties a completed run to its supporting events and evidence. The candidate
and the final merge can have different commit IDs.

## 5. Harness Engineering

### How an agent picks up a task

A role describes a responsibility. A worker is an instance of that role.
An **attempt** records one dispatch of the task. The runtime tracks the
attempt and its lease separately from the [provider session](../../src/zf/core/state/role_sessions.py).
This lets a verifier resume a conversation while the kernel still checks
which attempt owns the result.

The [briefing](../../src/zf/runtime/injection.py) supplies the task,
context, required skills and evidence expectations. Skills describe methods.
Permissions come from the project and the authorized action. A Git worktree
separates file changes. The agent process still has its host permissions
and can consume model quota.

### Where to look for evidence

Resolve `project.state_dir` from the project's `zf.yaml`. Relative paths
start at the project root. Different records answer different questions.

| Question | Record |
| --- | --- |
| What happened, in what order? | [EventLog](../../src/zf/core/events/log.py) reads `events.jsonl` and its archives. |
| Who owns the task now? | [TaskStore](../../src/zf/core/task/store.py) maintains current task status and assignment. |
| What did the agent submit? | Artifacts hold plans, results and tests. [Sidecars](../../src/zf/runtime/sidecar_refs.py) store larger payloads by reference and digest. |
| Where did time go? | **Loop** shows attempts. **Traces** links events. Optional [provider telemetry](../../src/zf/runtime/provider_telemetry.py) helps correlate activity. |

The Dashboard builds read-only views from these records. A button that
changes a run submits an authenticated request to the kernel. Workers
report results through supported actions, events and artifacts. Use these
interfaces for recovery and leave runtime files intact. Rebuilding a view
cannot recover a lost test report, and the event log alone cannot restore
every store.

## Trace one claim through the Dashboard

Suppose the archive contains note B and the active list is `[A, C]`.
You want to check the duplicate-click claim on a completed code delivery.

1. In **Work items → Workflows**, find the requirement and note the run ID.
   Check the execution plan for the duplicate-click condition.
2. Open **View loop timeline** and select the verification attempt on the
   combined candidate. Under **Evidence**, check the **Terminal event**
   and follow the **Source event** when available to find the test result.
3. Check the assertion itself. The active list should be `[A, B, C]`
   after both the first and second clicks. A test that only checks that B
   is present would also pass for `[A, B, B, C]`.
4. Return to **Artifacts** and check the delivery record for that run.
   If it points to a different candidate, resolve the mismatch before
   relying on the test.

[Try the Quickstart](quickstart.en.md) · [Back to ZaoFu](../../README.md)
