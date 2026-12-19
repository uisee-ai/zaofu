# Channel Collaboration Guide

[中文](15-channel-collaboration.md) · [Shortest Channel-to-PRD path](workflows/channel-to-prd.en.md)

> For operators who want people and multiple agents to discuss requirements,
> produce an Owner-confirmed PRD, and continue through Web, Kanban Agent, or
> Feishu.
>
> Current as of 2026-08-03 against code and tests.
> The default Channel mode is `conversation`; creation does not automatically
> fan out, and `multi_lens` must be started explicitly.

## 1. Preflight

Start real-provider Channels through the trusted-local canonical launcher:

```bash
tools/start-webkanban.sh --host 127.0.0.1 --port 8001
tools/start-webkanban.sh --port 8001 --status
```

Shared or untrusted hosts must use the normal sandbox. A trusted-local bypass
does not give every Channel Member Project write permission. See
[Real-provider preflight](16-real-codex-provider-preflight.en.md).

## 2. What A Channel Is

```text
Channel
├── Origin / Owner / Leader
├── Members and provider bindings
├── Messages, threads, ACK/NACK
├── Discussion mode and explicit actions
├── PRD draft / revision / owner confirmation
└── Result and workflow receipts
```

A Channel is a dynamic runtime object maintained through `channel.*` events,
sanctioned sidecars, and Channel contracts. It is not a static group block in
`zf.yaml`.

Channel and Workflow are separate state machines:

- Channel creation does not require a Task;
- Channel owns clarification, review, decisions, and PRD finalization;
- Channel does not schedule Tasks, modify code, or decide delivery terminal state;
- a confirmed PRD does not automatically create a Task;
- only a controlled Task/Workflow proposal approved by a human enters Kernel Workflow;
- Delivery receipts return read-only and do not let Channel own runtime state.

## 3. Three Product Modes

| Mode | Default trigger | Use case | Engine mapping |
|---|---|---|---|
| `conversation` | Default after creation | Natural chat, targeted mentions, continued discussion | `manual_mention` |
| `clarification` | Explicit selection or template | Resolve open questions and missing decisions | `mention_relay` |
| `multi_lens` | Explicit Discuss | Independent views, relay/critique, and synthesis | `fanout_then_synthesis` |

Engine mappings are compatibility details, not additional product modes.
`max_rounds` bounds explicit discussion; it does not make `conversation` wake
every member automatically.

## 4. Built-In Templates

The code contains five versioned templates at version `2026-07-31.1`:

| Template | Intended use | Required members | Default mode | Leader / default responder | Default budget ceiling |
|---|---|---|---|---|---|
| `prd-clarification` | Converge PRD scope, scenarios, and acceptance | `product_pm`, `arch`, `critic`, `synthesizer`; optional `security_reviewer` | `conversation` | `product_pm` / `synthesizer` | 20 rounds, parallel 5 |
| `research-review` | Verify sources, grade evidence, and compare approaches | `researcher`, `arch`, `critic`, `synthesizer` | `conversation` | `researcher` / `synthesizer` | 16 rounds, parallel 4 |
| `architecture-review` | Review architecture, implementation parity, security, and candidate gates | `arch`, `security_reviewer`, `dev_reviewer`, `critic` | `multi_lens` | `arch` / `arch` | 16 rounds, parallel 4 |
| `quick-change` | Handle a frozen small feature or defect | `tech_leader`, `dev_reviewer`, `qa_analyst` | `conversation` | `tech_leader` / `tech_leader` | 12 rounds, parallel 3 |
| `incident-triage` | Gather incident evidence, assess impact, and recommend recovery | `tech_leader`, `qa_analyst`; optional `security_reviewer` | `clarification` | `tech_leader` / `tech_leader` | 12 rounds, parallel 3 |

Budgets are ceilings, not required conversation lengths. A Kanban Agent Plan
may tighten a request through `budget.max_rounds`, `max_parallel_replies`, and
phase deadlines.

Templates fix required roles, skill refs, allowed overrides, and writer scope;
an override cannot add arbitrary roles. Every skill ref must resolve before
creation. Materialization starts every Member with a `read_only` permission
profile and ceiling. The Leader additionally receives `propose_workflow`.
`writer_role` and `writer_scope` describe artifact responsibility and a
controlled write boundary; they do not grant filesystem write permission.

Template boundaries are:

- `prd-clarification` owns the question ledger, Owner clarification, and the
  PRD/requirement snapshot without bypassing Create Task or Workflow approval;
- `research-review` discusses evidence without implicitly starting Research;
- `architecture-review` produces multi-lens findings and Workflow suggestions,
  not implementation;
- `quick-change` is only for a frozen, bounded change;
- `incident-triage` diagnoses and proposes controlled actions while Kernel or
  an approved action performs recovery.

Messages without an explicit mention route to the default responder. An
explicit `@role` always takes precedence.

## 5. Create Through Kanban Agent

```text
Create a PRD discussion Channel for the login-security change.
Invite product, architecture, and security perspectives. Start with natural
conversation and do not create a Task or start a Workflow automatically.
```

Review the action-bound setup Plan for:

- `template_id`, name, origin, and Owner;
- required and optional members;
- provider/model overrides;
- product mode, budget, and optional roles;
- Leader and `propose_workflow` authority;
- source receipt target.

Every option in an action-bound Channel setup Plan must explicitly bind one of
`conversation|clarification|multi_lens`; it cannot silently inherit the template
default. The confirmation surface also shows whether initial routing is a
single responder, facilitated relay, or N-way blind fanout. An old pending Plan
without a mode fails closed at apply time, while completed historical receipts
remain idempotently readable.

`Create & start` atomically performs:

```text
channel-create-and-start
  -> create Channel
  -> materialize Members, skills, permissions, and profile binding
  -> post the clean business requirement without control instructions, with durable ACK/NACK
  -> initialize the product mode
  -> conversation waits for directed interaction
```

The word `start` in the button does not imply automatic fanout. Bounded
multi-perspective work runs only when the mode is already `multi_lens` or an
explicit Discuss action follows.

`Chat about` returns additional context to the same Kanban Agent session and
revises the Plan. It does not execute an option or require hand-edited JSON.

## 6. Natural And Multi-Lens Discussion

In `conversation`:

- people, the Leader, or authorized Members post messages;
- mentions target only the needed Member;
- the same thread continues without rebuilding the Channel;
- reply deltas stream through SSE/sidecars while terminal bodies and refs persist;
- provider failure remains diagnosable and does not automatically rerun every Member.

When independent views are needed, run Discuss / `multi_lens` explicitly:

```text
phase1 blind answers
  -> phase2 relay / critique
  -> phase3 synthesis
```

This operation is bounded by rounds, members, and budget and links back to the
normal conversation history. It is an explicit operation, not the permanent
default state of a Channel.

After convergence the Channel remains interactive. People can ask follow-up
questions, add requirements, or explicitly reopen multi-lens discussion without
recreating the Channel. When the projection has an Owner-question frontier,
Web presents at most the current first three questions in sequence. Enumerable
questions use two or three mutually exclusive options and one recommendation;
open questions use free text. Submission still records individual resolved
facts in the `channel.question.*` ledger, so the component does not become a
second question state machine.

When an active discussion needs a mode change or a fresh review, use
`Restart discussion` in Details. The controlled action first closes the old
session with `cancelled / explicit_restart`, then starts the selected mode with
a fresh trigger-message identity. The original requirement is retained only as
`source_requirement_message_id`, so ingress idempotency cannot mistake the new
fanout for a duplicate post.

![Natural discussion, directed replies, and multi-role convergence in a Channel Group](assets/quickstart-channel-discussion.webp)

### Follow a long synthesis

Open **Activity** to distinguish synthesis from a follow-up waiting for the
same member. A queued message retains its request and retry budget until the
member is available. Refreshing the page does not start a new generation.
A confirmed timeout can be retried by the runtime for the same request and
context, up to three generations. Once a newer synthesis or repair has taken
over, the old prompt cannot start another provider turn. If delivery is
unknown, automatic retries stop. Open **Activity** and use the current
failure's recovery action to verify the original Codex abort receipt before
retrying. A completed or unverified turn stays blocked. Older synthesis
failures remain in history. When waiting for a short follow-up,
check that member's queue as well as the latest PRD revision.

### Check who received a message

Expand **Recipients** beneath the conversation. Each entry identifies the source
message, the target, the current status and any recorded request ID or reason.
The composer previews eligible targets. The receipt shows what the router did.
Code, quoted examples, email addresses and URLs do not count as direct mentions.
If a recipient fails or has no confirmed request, start with an empty draft and
choose **Mention only**. Check the draft and send it yourself. Existing completed
recipients receive no automatic retry.

### Start a shared Swarm board

1. Enter `/swarm <goal>` in Main Agent or choose **Team → New Swarm**.
   Expand **Members and checkouts** to edit names and branches. You can also ask
   Main Agent to convene a Swarm. A reply starting with `@swarm ` offers
   **Review with Swarm**. Check the editable goal, author count, names,
   provider and checkout. **Confirm and launch** creates a Channel and
   starts planning. Each member's first turn is their assignment. You can
   also link existing Team members to a topic. Choose **Open board** in
   Team or in the parent chat's progress summary to see it beside the chat.
   The Channel link opens the shared board when one exists. A link to a
   specific member opens **Private** instead.
2. Pick separate read-only members for coordination and verification. The other
   one to six members are authors. Enter the goal, exclusions and acceptance
   criteria. The goal, board replies and evidence are shared within this team.
   Previous private messages stay out of the board.
3. Start a read-only board for design work. For implementation, select isolated
   execution, give each writer a separate linked worktree and list the exact
   permitted files. Choose an existing Python or Node regression file outside
   that list. Review each proposed edit. The board checks the resulting file
   set at the end of each writing turn.
4. Authors can ask another author a question on a separate line beginning with
   `@Name `. The board wakes that peer and returns the answer to the sender.
   Expand **Brief and evidence** to inspect the referenced turn and version.
   During work, integration or revision, a separate `@coordinator` line can
   request a decision. The coordinator can revise the approach, offer a
   read-only subtask to another author or stop for an operator. The recipient
   can claim the subtask or suggest an alternative. The original author
   incorporates the response and keeps responsibility for the reviewed version.
   Delegation never moves file access or changes a writer's checkout.
5. Before a writer can pass review, inspect the checkout and confirm the
   displayed test command for that exact version. The command executes project
   code on the host. A failed check sends the findings to the original writer.
   A changed version requires fresh confirmation and a new test result.
6. For two or more writers, enter an existing Python or Node integration test.
   One writer can opt in. Writers must share a starting HEAD and tree. Use
   disjoint file scopes that exclude all selected tests. The combined check
   supports regular project files, without symbolic links or submodules.
   Once each current delivery passes review, inspect the combined tree and
   command, then approve that exact version. The test runs project code on the
   host in a new temporary copy without the writer environments or Git metadata.
   A new combined version requires fresh confirmation. The verifier must also
   review the result and identify a responsible writer on failure. Ambiguous
   ownership or inconclusive test evidence stops the board for inspection.

While the board is running, use **Revise goal and assignments** or enter
`/swarm update <complete revised goal>` in Main Agent. Review the affected
authors before confirming. All are selected by default. Uncheck an approved
author only when their work remains valid. Outstanding work is always replanned.
Earlier turns finish under their original permissions. The board excludes stale
answers and requires fresh verification for the revised assignments.

A worker can return `@standby` on a separate line with a reason. When the team
has no other work in progress, the coordinator receives a bounded request for
guidance. After two minutes a running turn may show a long-running indicator.
The board leaves approvals and active calls alone. If a turn is cancelled or
the provider fails, inspect the paused turn. Retry on the same thread, choose
another supported model for that provider, or replace an author with a fresh
thread and the same checkout scope. A changed interrupted checkout requires
inspection and a new board. **Member models** applies a new model ID on the
next dispatch. Expand **Collaboration graph** while replaying the timeline to
inspect the assignments and handoffs recorded so far.

**Check assumptions, boundaries and final output** is selected by default on
both Web launch forms. The verifier records one to three boundary examples
per contribution and combined candidate, with inputs, expectations and
observations. These examples can be static reasoning. Only separate test
receipts establish execution. A mismatch requires correction even if the
verifier also reports a pass. An unspecified boundary stays visible without
becoming a new requirement.

A required business decision pauses dispatch. Read the question and edit
the **full goal** to include the answer. **Confirm and replan** invalidates
all earlier approvals and sends the new goal through the full review cycle.
You can stop the board instead. Suggestions and optional unknowns do not
need a decision. The read-only coordinator gets one fresh planning turn
after invalid JSON, within the original turn budget. Invalid QA responses
stop publication.

After a Web restart, resume the board explicitly. A running call can remain
visible until its lease expires. Inspect an interrupted turn and confirm a
retry. A quota or rate-limit notice can include a suggested retry time
when the provider supplies a delay in seconds. It never schedules a retry.

Passing Python tests still requires review. The board flags new syntax errors
and direct unreachable statements after unconditional exits in changed Python
files. This limited check cannot establish general correctness.

A renewable local Web session is required. After a restart, inspect the board
and resume to authorize further dispatch. **Stop new turns** leaves active
turns in Team. Each board has one hour and 48 posts. Peer questions and
coordinator interventions share a limit of eight. Each author has up to three
interventions (including counteroffers) and two revisions. A cross-author
conflict raised by QA, multiple unresolved rejections, or a failed integration
review can bring in the coordinator on the first rejection. When QA rejects
a second version and budgets allow, the coordinator gives guidance or
escalates to the operator before the final revision. This never grants extra
attempts or waives verification. A blocked board retains its evidence. Use the
parent chat to investigate approvals, failures or a changed checkout.

Authors advance as their own dependencies finish. Each member handles one
turn at a time. The coordinator summarizes once all current versions pass.
Expand **Verified** to see pending stages and remaining limits.

- **Board** shows each handoff from sender to recipient. The recipient's
  reply appears next to their avatar. Search messages or post numbers and
  use **Filter participants** to narrow the sender and recipient. **Follow**
  jumps to the latest post and keeps up with changes while the unfiltered
  board is in view. Update counts apply to the current view session.
- **Members** shows roles, latest assignments and last post numbers. Select
  a member to inspect their conversation. Private replies stay separate.
- **Graph** shows directed handoffs. Select a path to highlight it. Use
  **Replay** on the board or graph and drag the slider or step through
  recorded transitions. Playback is local and leaves dispatch unchanged.
  Switching to **Members** returns to current status. Older boards without
  transition data retain their post history.

**Reviewed** records a snapshot awaiting human acceptance. Expand **Read full delivery** to inspect the result. Read-only reviews
carry no independent test result. Acceptance, merging and workflow completion
remain separate operator and kernel actions. A combined check covers the
selected regression and records its tree and output. To hand off results, open the latest reviewed board
in Main Agent, choose **Continue in Workflow**, select a configured route,
and review the goal and summary. **Confirm and preview Workflow** opens the
existing preview with the board and final turn references. Preparing a plan
and approving execution are separate actions. This passes text only and
does not transfer files, private chats, approvals or verification status.

### Choose a design review

The **Read-only method** selector applies to one board. With **Standard
summary**, the coordinator combines reviewed contributions. When assumption
checks are enabled, an independent verifier also checks the exact final text
before publication, including on writing boards. **Design · final review**
checks the entire design even when assumption checks are disabled. **Design · risk assignments and final review** also asks the
coordinator to select one or two relevant profiles covering transactions,
access, time, delivery or product behavior. Authors own distinct risks and
report rules, invariants, counterexamples, decisions, observable checks and
assumptions. The coordinator receives those fields in full. Shorten the scope
if the complete evidence cannot fit in a review turn.

Reviewers can record suggestions and open questions alongside a pass. A
blocker needs a trigger, steps, wrong outcome, fix and observable expected
result. The coordinator can correct the complete design twice within the
existing board budget. A stale decision, malformed response or remaining
blocker stops publication. Expand **View candidate** to inspect earlier
drafts. Only the exact candidate approved by the verifier becomes the
summary available to Workflow. Design review provides no execution evidence.

### Compare design outputs

Before running a comparison, freeze the case prompts, twenty checks and three
additional failure probes per case. Use the same model, effort, length guidance
and timing boundaries. Save a local JSON manifest with a `spec` object
containing `arms` and `cases` as lists of names and `repeats` as a positive
integer. In `trials`, record each `arm`, `case`, one-based `repeat`, elapsed
`seconds` and either the published `answer` or a `failure` description.
Count failed trials and keep environment setup failures separately.

```sh
python scripts/eval_swarm_design.py blind manifest.json private.json packet.json
python scripts/eval_swarm_design.py score grades.json private.json scores.json
```

Give the reviewer the shuffled packet and case rubric. Keep `private.json`
separate until the grades are complete. Create one grade per response with
its `id`, `digest`, a `reason`, a `critical` counterexample (empty string
when none), and binary strings `checks` and `probes` in rubric order.
Use integer ratings from 0 (missing or incorrect) to 5 (fully supported) in
`scores`. The fields `requirements`, `architecture` and `failure_modes`
each carry 20 points, `feasibility` and `testability` carry 15 each, and
`simplicity` carries 10. Separate unstated scope from genuine counterexamples.
A demonstrated critical defect vetoes the result. Compare coverage and
weighted quality on completed designs alongside completion, average time
and effective points per attempt, with zero effective points for a veto
or missing answer. Provide an optional `held_out` list in `spec` to separate
novel cases. The target checks use at least 95% coverage and two thirds of
additional probes on completed reference cases. Across all cases they require
zero critical vetoes, at least 90% completion and mean elapsed time no greater
than 130% of the first arm's mean.

## 7. PRD Finalize And Owner Authority

```text
conversation / clarification / multi_lens
  -> explicit Finalize
  -> PRD draft artifact
  -> Continue | Revise | Owner confirm
  -> channel.consensus.reached(ref, digest, revision)
  -> exact-origin PRD receipt
```

Required invariants:

- the complete PRD body lives in a sanctioned artifact/sidecar;
- the readiness artifact must carry a `ready`, `needs_owner`, or `needs_multi_lens` verdict; an `unassessed` PRD cannot be Owner-confirmed;
- events carry identity, revision, digest, preview/ref, and causation;
- revision updates use currentness/CAS so an old revision cannot replace a newer confirmed result;
- only Owner confirm creates the canonical PRD;
- the receipt returns to the exact origin and remains retryable without duplicate confirmation;
- synthesis, an agent claim, or majority opinion does not replace Owner confirmation.

## 8. Handoff From PRD To Workflow

```text
confirmed PRD
  -> existing Task
     or Create Task proposal -> human confirm
  -> Task-bound Workflow Plan
  -> exact workflow-start proposal
  -> independent Approve
  -> Kernel Workflow
  -> Task/Run/Delivery receipt back to Channel
```

Only the exact `leader_member_id` with `propose_workflow` permission may create
the handoff proposal. It cannot approve the proposal, read the operator token,
or emit `workflow.invoke.requested` directly.

See [Controlled Workflow start](workflows/controlled-workflow-start.en.md).

## 9. Channel Versus Research Workflow

`research-review` is a discussion template for existing material and defaults
to conversation. A real Research Workflow requires:

1. a real Task;
2. an explicit Research request;
3. an active Research route returned by `zf workflow routes --task TASK-ID`;
4. route selection in Plan;
5. independent approval of the exact proposal.

Research output is an auditable artifact and does not automatically become a
PRD Workflow.

## 10. CLI Message Entry

```bash
zf channel say CHANNEL-ID \
  --text "Add failure cases and ask @critic to verify them." \
  --member-id reviewer \
  --mention critic
```

This uses the `channel-post-message` ControlledAction and does not edit
`events.jsonl`. Finalize, Owner confirmation, member authority, and Workflow
handoff currently use Web, Kanban Agent, Feishu, or another token-gated action.

## 11. Feishu Binding

A Feishu chat can route into an existing Channel. Inbound messages retain their
origin, and PRD/result receipts return to the same source. The Bridge publishes
messages, intent, refs, or controlled-action requests; it does not modify Task,
Workflow, or Run state directly. See the
[Feishu AI-Native Bridge](19-feishu-ai-native-direct-bridge.en.md).

## 12. Observation And Diagnosis

```bash
zf events --last 100
zf status --workers
```

Check:

- template digest, mode, Owner, Leader, and roster;
- exactly-once origin admission with ACK/NACK;
- no unexpected fanout in conversation mode;
- member, round, budget, and terminal refs for a Discuss operation;
- PRD draft/confirmed revision, digest, and exact-origin receipt;
- exact-Leader handoff followed by independent Approve;
- idempotent provider failure, retry, and result receipt;
- fail-closed behavior for a missing required sidecar.

## Definition Of Done

A Channel is complete when it remains interactive, the Owner-confirmed PRD is
traceable, and the source receipt succeeds. Software delivery completion belongs
to Task, Workflow, Run, and Delivery, not Channel synthesis.
