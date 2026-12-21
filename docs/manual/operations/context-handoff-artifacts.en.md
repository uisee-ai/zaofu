# Context, Artifacts, And Handoff

[中文](context-handoff-artifacts.md) · [Operations index](README.en.md)

> Goal: when an agent, session, provider, or stage changes, do not reconstruct
> the current objective, contract, code revision, and evidence from chat memory.
> Immutable artifacts/sidecars keep complete semantics; queries and briefings
> deliver only the current attempt's required slice.

## Keep Three Kinds Of Content Separate

| Content | Current carrier | Purpose |
|---|---|---|
| Current identity/state | Task/Session/TaskAttempt stores and EventLog verdicts/refs | Decide which run, generation, attempt, and contract are current |
| Complete semantic body | artifacts, sidecars, accepted packages | Preserve plans, Task Maps, results, evidence, diagnostics, and conversation bodies |
| Query/context projection | SQLite catalog, StatePacket, Goal Dossier, briefing sections | Find, aggregate, and deliver bounded context without becoming authority |

An event preview, filename, Web badge, or transcript excerpt does not replace a
required artifact body and digest check.

Task Summary, Activity, Evidence, Advanced, and Agent resources are different
read-only slices of the same delivery context; changing views does not mutate
canonical state:

![Animated Task context, artifacts, handoff, and Agent resources](../assets/task-context-handoff.webp)

## Attempt Source Manifest

Each provider attempt should receive an explicit input manifest containing:

- current TaskContract and revision;
- target/source revision;
- Task Map generation and Plan Package;
- stage required reads;
- previous admitted result, negative feedback, or recovery delta;
- artifact identity, locator, digest, access scope, and retention;
- actor, role, provider, and purpose.

The exact occurrence must be authorized before body hydration. Knowing a ref
exists does not authorize the current Actor to read it.

## Query Current Context

Agent-facing Task capsule:

```bash
zf ctx --task TASK-ID --mode implement --json
zf ctx --task TASK-ID --mode check --json
```

Attempt inputs and read state:

```bash
zf attempt inspect ATTEMPT-ID
zf artifact list --attempt ATTEMPT-ID --json
zf attempt missing-reads ATTEMPT-ID
```

Read an authorized bounded body:

```bash
zf artifact read \
  --attempt ATTEMPT-ID \
  --source SOURCE-ID \
  --artifact ARTIFACT-ID \
  --max-chars 12000
```

This command runs only inside a dispatched attempt's Worker context, where the
runtime injects an attempt-scoped credential. A normal operator shell fails
closed and appends denial audit evidence. A successful read appends read
evidence. A missing required read should be hydrated or
repaired within the same protocol attempt; “the Agent did not read its input”
must not become product-semantic rework.

## Artifact Catalog And Lineage

The SQLite catalog accelerates object, occurrence, and lineage queries but is
not a current selector:

```bash
zf artifact catalog list --help
zf artifact catalog show --help
zf artifact catalog lineage --help
zf projection status --json
zf projection doctor --projection artifact-catalog --json
```

One content digest may have several occurrences. Permission, Task, stage, and
event context belong to an occurrence and must not be unioned onto the content
object. When the catalog is stale or corrupt, dispatch-critical paths use the
canonical resolver or fail closed.

## Handoff And Session Continuity

Human-readable or Agent resume packets:

```bash
zf handoff --format md
zf handoff --format state-packet --task TASK-ID --score
```

A reliable handoff includes:

- current Task, Run, attempt, dispatch, and owner;
- objective, contract, scope, non-goals, and acceptance;
- target revision and worktree/branch evidence;
- completed work and admitted results;
- unresolved feedback, required reads, and next action;
- refs/digests instead of a copied full transcript.

Provider-session resume preserves conversational continuity but does not own
Task truth. After session rotation, provider change, or agent handoff, the new
briefing/context envelope is rebuilt from canonical facts, not from the old chat
as if it were the current contract.

### Controlled worktree handoff and follow-up

Use this handoff for an IssueFlow feature (`work_type=feat`) or fix (`work_type=bugfix`). Send an explicit PRD through PrdFlow. An incompatible handoff returns HTTP 400 before creating a snapshot or locking the source conversation.

For the authenticated project action `task-escalate-from-l1`, use a registered
checkout. The optional `include_untracked` array names individual new files
relative to its root. Omit it to leave new files in place. Ignored files,
symlinks, and runtime state cannot be selected. Check `unpatched_files`
before relying on the patch alone. Match `base_commit`, `handoff_snapshot_ref`
and `patch_sha256` before applying `patch_ref` in another checkout.

In Main Agent, open **Operations → Handoff → Identify this browser**.
Verify the checkout, describe the task and select the new files to include.
A changed preview or active writer requires a fresh check. Confirmation creates a
ready IssueFlow task. Check its status separately. A busy environment returns
HTTP 409. Wait for the provider, service or test to release the checkout and
check the preview before retrying. Automatic checkout selection gives persistent
Light readers their own workspace when managed worktrees are enabled. Explicit
zero-checkout readers can still hold the primary checkout until they exit. The manifest in
`handoff_artifacts` binds the approved paths and patch to the task, run and
base. Verify it against `handoff_context_digest`. Other chats cannot reserve
writes on this checkout until the task terminates. The source chat stays
read-only. These controls apply to Dashboard requests, not external editors.

Open the receiving task and select **准备工作流方案**. The authenticated
`workflow-request` action with `task_id` and `prepare_issue_flow: true`
uses the task's approved inputs and the configured orchestration provider.
Configure a light IssueFlow or a blocking IssueFlow task pipeline. A captured
patch requires a light writer in a managed worktree. Review the linked proposal
before starting it. If Plan approval is enabled,
approve the matching task map in Inbox. A ready task or submitted request
alone does not prove a worker received the assignment. A light IssueFlow
needs a compatible dispatch owner and a clean delivery baseline. Keep
uncommitted drafts in a separate registered worktree. The writer checks the
bound input and applies the captured patch only at the pinned base.

Check task creation and workflow preparation separately. If a PRD source fails
the origin check, return to the original PRD approval and bind the intended
task before requesting a plan again. **Work items → Local workflows** shows
unlinked workflow tasks, including archived tasks. Search by task, request or
run ID. A request is visible before its run starts.

Continue work in progress on its original task. To follow up on a done task,
enter the issue number and title in the task reader. The new task links to
the original through `fix_of`. The original run supplies any pinned recipe.
Use the same explicit `source_key` when retrying `task-spawn-followup` for the
same parent. A duplicate returns the original child and Run. Reusing that key
for a different parent returns a conflict.

With SHA matching enabled, the tested and reviewed revisions must agree with
the current candidate. A submitted receipt requires at least one criterion
and every criterion must pass. Supply an explicit `reviewed_sha`. New receipts
keep immutable versions alongside the current receipt. Damaged, mismatched
or missing versioned receipts block shipping. Legacy projects that never
issued receipts keep their existing behavior. Cleanup checks the branch and preserves local
edits and environment files, including ignored ones. Set
`cleanup_after_ship.keep_when` to `any_local_files` to protect all ignored files.

## Freshness And Currentness

Before adopting a result, verify:

1. run, Task, attempt, operation, and dispatch identity;
2. Task Map generation and contract revision;
3. target/source commit;
4. artifact digest and schema;
5. admitted result event/ref;
6. required-read ledger;
7. superseded and terminal state.

Any mismatch produces a stale diagnostic, a ref repair, or a new attempt. A late
result must not replace the current result.

## Data And Authority Boundaries

- Large stdout/stderr, provider output, conversation bodies, and context packages belong in sidecars, not event previews.
- Artifact reads are constrained by PathGuard, access scope, actor/purpose, and retention.
- SQLite is rebuildable and cannot be written by an Agent to influence dispatch.
- Required artifact hydration fails closed; optional UI sidecars may degrade.
- Bodies and memory are not propagated across Projects automatically.

## Definition Of Done

A cross-Agent or cross-session handoff is complete when the receiver can obtain
the current Goal, Task, Contract, Target, required inputs, admitted results,
unresolved feedback, and next action without reading the old full transcript,
and required-read evidence is recorded.

## Related

- [Observe a delivery](observe-delivery.en.md)
- [Skills, workdirs, and Git evidence](../05-skills-workdirs-git-evidence.en.md)
