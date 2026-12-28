# Find a task, workflow or execution trace

[简体中文](06-web-observability-e2e.md) · [Manual](00-index.en.md) · [Word counter delivery](getting-started/first-verified-delivery.en.md) · [Videos](showcases/README.en.md)

Compare three word counter examples. A written proposal awaits approval, `counter-lab` shows task verification, and `counter-proof` shows the complete delivery. Verify the project, run and task IDs when switching views.

## Where to look

| Question | Open | Check |
| --- | --- | --- |
| Where did this request come from? | **Chat → Conversations** | Original requirement, revision and review card |
| What needs my decision? | **Inbox** | Requested action, affected version and outstanding questions |
| What must the change do? | **Tasks** | Task ID, status, acceptance criteria, handoff and evidence |
| Where are issues, features and workflow proposals? | **Work items** | Choose a tab, then use search or filters |
| Which attempt failed? | **Loop** | Run, role, time interval and paired recovery |
| What did the server record? | **Traces** | Events for the request, channel or task |
| Can the service and provider run? | **Traces → Operations** | Process status, telemetry and warnings |

When you return to **Inbox**, **Work items** or **Automations** within 15 seconds, the last list can appear immediately at your previous scroll position. ZaoFu checks for updates in the background. Actions on the restored data become available after the check succeeds. Switching projects or accounts clears the saved lists.

## When work stalls

Start with the last attempt in **Loop**. Match the project, task and run ID before taking action.

| Last thing you can see | What to do next |
| --- | --- |
| A channel message with no reply | Check the receipt and designated responder. [Mention a member](workflows/channel-to-prd.en.md) if nobody was notified. |
| A confirmed PRD with no run | Reopen the review in the original chat. [Select a route](workflows/quick-search.en.md) and check whether a proposal needs approval. |
| A pending decision | Open **Inbox**. Check the exact revision, affected files and [delivery policy](workflows/controlled-workflow-start.en.md). |
| A failed attempt | Expand the attempt and its checks. Look for an existing retry. A provider error, a test failure and an expired budget each need a different response. |
| A passing task with no shipped commit | Check the parent in **Loop**, then the target branch and receipt in **Artifacts**. Check whether the route is report-only or waiting for merge approval. |

## Tasks and Work items

Open **Tasks → Board**. Select **Word counter** in **Todo** and check both acceptance criteria. The handoff separates kernel checks, evidence gaps and agent notes. **New task** opens Chat to collect a goal. [Watch the task inspection](assets/tour/task.mp4).

Open **Work items**. **Issues** includes local and synced records. **Manage sources** and **Sync** relate to connected sources. **Features** is a separate list. An empty Issues tab can coexist with a pending workflow.

1. Select **Workflows** and filter by **Needs attention**, **Running**, **Paused** or **Completed**. Search for a goal, task or ID. The example shows one result awaiting approval.
2. Open the goal. Compare the task ID, status, acceptance criteria and launch impact. **Execution plan** describes the planned roles and steps. **Execution graph** shows their relationships. Planned lanes can appear before workers run.
3. Inspect **Raw YAML** and **Details** before authorizing changes. A button labelled **Approve config and start** can write configuration and launch work. Use **Ask Agent to revise** when the scope or verification is wrong.
4. After an authorized start, check **Activity** and **Artifacts** for what actually ran. Find the candidate revision, the checks on it and any unresolved blocker before accepting delivery.

[![Workflows filtered to the pending proposal](assets/tour/work-items-workflows.png)](assets/tour/work-items.mp4)

[Execution graph](assets/tour/work-items-graph.png) · [Preview and prepare](assets/tour/workflow.mp4) · [Workflow approval](workflows/controlled-workflow-start.en.md)

## Follow a running PRD

In the [light PRD example](getting-started/first-verified-delivery.en.md#read-a-task-in-progress), open **Work items → Workflows → Running**. Select **Count words on stdin (counter.md)**. You may see another row labeled **Draft** from project initialization. Look for `PRD-COUNTER` and the request ID returned at launch.

1. Select **Activity**. Look for the accepted request and a started operation. A running workflow may still be waiting for the provider to accept input. For instance, Codex asked whether to trust this new folder. Inspect the path, files and hooks in the provider session before deciding.
2. Open **Loop → Timeline** for the same run. Select an attempt to open **Attempt inspector**. An open attempt can show **No verified event** while work is in progress.
3. Once there are results, select the bars for `TASK-COUNTER`. In the recording, **dev-lane-0** has source `dev.build.done` and **verify-lane-0** has `task.pipeline.verify.completed`. Each has a separate `task.attempt.succeeded` event. Use **Evidence** for IDs and **Events** for the sequence.

[![Loop shows the two successful attempts on TASK-COUNTER and a separate parent PRD](assets/tour/verified-verification.png)](assets/tour/verified.mp4)

[Find the running request](assets/tour/running.mp4) · [Inspect Activity](assets/tour/running-activity.png) · [Watch the two attempts](assets/tour/verified.mp4) · [Read the evidence IDs](assets/tour/verified-evidence.png)

**Check the parent separately.** In `counter-lab` the task passed and the parent reached candidate verification. A 720-second limit set for that demonstration interrupted the parent. In **Traces**, `workflow.budget.exceeded` followed by `run.goal.blocked` explains why. Check the parent goal in **Activity** and its last attempt in **Loop**. Restoring an active goal alone does not prove that a cancelled operation resumed. In this run there were no resumable checkpoints. In the separate [completed run](getting-started/first-verified-delivery.en.md#verify-the-delivered-commit), `counter-proof` used the generated defaults and delivered to its local `main`.

## Loop and Traces

Open **Loop** under **Monitoring**. Check the selected run. In the recorded example **Timeline** shows **No matching intervals** and **Conditions** is waiting for evidence. The proposal is still awaiting approval. Do not restart a service solely because this view is empty.

| View | How to read it |
| --- | --- |
| **Timeline** | Filter by task or role. Use **Failures** or **Next failure**, select an interval and read **Attempt inspector**. Clear filters when intervals disappear. |
| **Recovery** | Look for a failed attempt and its recovery. Missing pairs call for checking events. |
| **Plans** | Compare admissions and revisions with actual attempts. A partial admission may omit active tasks. |
| **Conditions** | Inspect each missing completion signal. A generic fallback is labelled when there is no custom completion contract. |
| **Business loops** | Check delivery and recovery counters. Historical totals can include unpaired events. |
| **Event links** | Follow recorded relationships. Timestamp order alone cannot establish causation. |

[![Conditions before the first execution attempt](assets/tour/loop-conditions.png)](assets/tour/loop.mp4)

Open **Traces** and search for the same task ID or the `prepare-…` request. Open the matching trace, select **Events** and choose a row to inspect the evidence. The example ends at `workflow.request.proposed`. A launch request would still need corresponding run and verification evidence. If the state is unclear, compare the run ID in **Activity** with recent **Traces** events before taking action.

[See the event inspector](assets/tour/loop-events.png) · [Recover a run](operations/recover-long-running-run.en.md) · [Operations and metrics](21-metrics-observability-operations.en.md)

## Other workspace controls

- Use [Channels](workflows/channel-to-prd.en.md) for shared discussion and [Team](workflows/team.en.md) for assignments. [Web Terminal](24-web-terminal.en.md) opens a separate terminal.
- **Automations → Templates** offers recurring reports. Check the timezone, audience and **Enable after saving** before reviewing changes. Closing a browser leaves server schedules intact. [Watch template selection](assets/tour/automations.mp4).
- When live status is unconfirmed, refresh and compare the current project and backend state. Recheck the receipt before retrying any write.

## More Chat controls

### Start and switch conversations

- A new chat opens with the composer beneath the project name. Choose **Explore project**, **Review changes**, **Plan a task**, or **Discuss options** to fill in an editable draft. The shortcuts hide when you type or attach a file. The composer moves below the conversation after your first message.
- The old L1, L2 and L3 labels grouped examples. Choosing a shortcut leaves permissions unchanged and does not start delivery. Type `@` for files, `/` for commands or `$` for skills. **Discuss options** includes `$zf-committee` in the draft, which you can edit before sending.
- The thread list starts closed. Select **+** beside the title to start a project chat. Open the adjacent menu and choose **New scratch chat** for a temporary conversation.
- Select the thread list button to show project navigation, conversations and chat side by side. The list stays open while you search, switch conversations or type. Select the same button to close it. Reloading starts with the list closed.
- A dot indicates unread updates. The number counts conversations that need your input. When space is limited, the list and the context panel take turns. On phones, selecting a conversation returns to the chat.

### Project permissions in Chat

On Linux, local Codex and Claude Code commands use bubblewrap with a private temporary home and no host network. **Full Access** lets the assistant run commands and edit the selected checkout without asking. **Plan** keeps commands read-only. **Ask** uses read-only commands and requests approval for permitted edits. Install bubblewrap and the Claude Agent SDK on the Dashboard host. When isolation is unavailable the shell cannot run. Tools that require network access or other checkouts may need a separate operator-run step.

To read another directory, name its absolute path in chat. Check the path and command on the approval card. **Allow once** covers one read-only command. A session grant permits further reads of that directory in this provider session. Decline or revoke future reads in **Permissions**. Revoking access does not erase previously returned text or stop a running command. The terminal and Workflow workers have separate policies.

### Review requirements and track workflows in chat

1. Ask Main Agent to turn the discussion into a PRD. A registered revision appears below the reply that produced it. Chat text and Markdown files alone do not submit a draft. Use **More chat actions** (⋯) for manual publication or history.
2. Choose **Review requirements** to read the first draft or compare a revision with its verified predecessor. **View context** opens the affected section. Quote a section or a selection within one section to add it to the composer. Esc returns to the conversation with the draft intact. Reselect outdated quotes before sending.
3. **Confirm & match** creates or associates a task. The reply records the version, actor, time and task link. Preview a route, change it, or defer the choice. If no routes match, address the missing inputs and match again. Execution still requires approval.
4. Prepare the plan and check the steps, roles, outputs and acceptance criteria. Ask the agent to adjust it or approve and start. Resume a prepared proposal from the original reply or **Workflow history**. Task and idea creation use the same plan without requiring a PRD or opening Raw YAML.
5. Configuration changes are applied and committed to local Git before submission. Parameter-only plans leave the configuration intact. A linked draft pauses the previous pending proposal until it is reviewed again after withdrawal. Submitted runs keep their original snapshots.
6. Wait for run evidence after submission. Open the receipt to follow the same request or use Operations to inspect blockers and evidence. Completed deliveries remain in the conversation.

If only the requirements file and target are missing, review the project intake and choose **Change** to adjust the directory. Select **Confirm & prepare plan**, or **Answer manually** to give a different response. Refresh and review again if the file or revision changes.

When a workflow needs clarification before a plan exists, open the request to answer its questions. **View and edit requirements** lets you change the objective, directories and acceptance criteria. Visiting Activity or Details preserves unsent answers on the same revision. Review the resulting plan and approve it separately to start the run.

The execution plan lists planned steps. When a full PRD includes a post-verification review, it appears between verification and final review. Open the execution graph to inspect active parallel tasks and their actual progress. If a completed task shows “Evidence Missing”, check the task map generation and its acceptance receipt.

For candidate delivery, Deliverables describes the planned code changes before launch. Once the run completes, the target branch and short delivery commit appear only if the completion record matches the settlement, claim, and candidate for that run. Hover over the hash for the full commit. If the records do not match, check Delivery. Report workflows continue to list their declared artifacts.

### Terminal sign-in and reconnection

Use the global Web Terminal to manage project terminals. To resume a conversation in the selected worktree, open ⋯ and choose **Continue in Terminal**. When there is no matching native session, **New terminal in this worktree** opens a standalone session without chat history.

The global terminal and the terminal in chat share your Dashboard sign-in. Read-only workspaces cannot connect to a terminal. Only workspaces using legacy authorization ask for an action token or workspace passcode.

If the terminal rejects your session, check that the Dashboard and terminal requests reach the same service, then select **Reconnect**. Reconnecting requests a fresh ticket for an existing terminal. If creation or takeover failed, check the terminal list before trying that action again. When your sign-in expires, the Dashboard returns to the login page.

A Web takeover returns HTTP 409 while another writer holds the role. Wait for the current turn or local takeover to end before trying again. When releasing a role takeover through the API, send the positive integer `lease_generation` from the grant as `expected_generation`. An invalid or missing value returns HTTP 400. If the lease changed or was released, HTTP 409 leaves the current owner unchanged. Check the active session before requesting another takeover.

### Send follow-ups during a reply

The composer has one primary button. Click ↑ to send. During a reply the empty composer shows ■ to stop. Typing or attaching a file brings back ↑. Esc stops the turn and keeps the draft. Open menus and input methods handle keys first.

- Enter queues the next turn by default. Use ⌘ Enter or Ctrl Enter to add text to the current turn. Hold the modifier to preview the alternate action. Shift Enter adds a line. Swap the defaults in **Settings → Chat input**.
- Attachments and conversations without live updates use the next turn. Send code review notes or page annotations after the turn finishes. Answer questions and approvals on their own cards.
- The queue appears after admission. Drag a handle or focus it and press ↑ or ↓ to reorder. Edit a message with Enter to save or Esc to cancel. The edit lock lasts two minutes. If the page closes unexpectedly, dispatch can resume with the last saved message after expiry. Remove a queued message to cancel it.
- When available, choose **Send to current turn** on an item. Use ⌘ Shift Enter or Ctrl Shift Enter to send the first queued text without touching your draft. With the default queue preference and an empty composer, ⌘ Enter or Ctrl Enter also sends that item.
- After a rejection, review the draft or queued item. If delivery is unconfirmed, check the result and execution history before sending again. A delivery receipt confirms input only.

### Inspect a reply and its changes

- Follow the status above a reply. Elapsed time starts with the first execution attempt and includes later waits and retries. Select the duration to inspect the operations. A request for approval, an interruption and a failure have distinct labels.
- After a failed reply, choose **Add to draft** to put the previous question before any unsent text. Review the draft and send it when ready. If the Ask sandbox did not start, check the [installation warnings](getting-started/install.en.md) and assistant sign-in on the host.
- Select **View changes** below a reply to compare the snapshots taken before and after that turn. Reading a file does not count as an edit. Binary changes contribute to file counts only. The summary requires both snapshots.
- Hover the original question or focus its actions with the keyboard and select **Edit from here**. Without a matching snapshot you can only return the prompt to the composer. To save a snapshot manually, open **⋯ → Snapshot history**.
- Expand **Workflow steps** on the delivery card to see up to 24 recent steps. Only role instances with evidence of execution count as active. The workflow may still be running when the reply ends.
- In the same browser tab, new replies and deliveries in other conversations get an unread marker. Opening a conversation clears its marker. Refreshing restores the last conversation.

### Choose a worktree and sync a branch

The folder below the composer shows the current working directory. When several worktrees exist, select a folder to switch. Each chat remembers its selection in this browser. If a worktree disappears, select a valid folder again.

Open the branch menu to search local branches, create a branch with its own worktree, or view changes. Switching to a checked-out branch reuses its worktree. **Manage worktrees** shows the host and paths. Choose **Pull** or **Push** to inspect the configured source or destination. Review the remote branch, commits and direction before confirming. Manage repository bindings in **Settings → Integrations**.

### Preview a file from a reply

Open a file link or choose **Preview**. When the worktree changes, **Preview latest version** reads the same path in the selected worktree. **View historical version** opens the snapshot saved at the end of that turn. Switch versions in the same tab. Refresh keeps your selection. Viewing a snapshot leaves the worktree untouched.

HTML runs in a sandbox. Markdown (`.md`, `.markdown`) has reading and source views. Code and plain text open as source. Missing or unverifiable snapshots never fall back to live content. For multiple files, choose **View changes** and open individual files.

HTML can reference scripts, stylesheets and images by relative path. Each dependency comes from the same version. If a snapshot lacks an asset, explicitly select the latest version. Previews do not fetch network resources. For applications requiring a build tool, generate a standalone HTML file and open it in **Files**.

**Files** also lists supported outputs under `dist/`, `build/` and `out/`. Preview prefers an identical standalone build when available. Choose **Preview latest version** for outputs omitted from the snapshot. Their history action stays hidden.

Zoom in on PNG, JPEG, GIF, WebP, static SVG and PDF files up to 8 MiB. Use the page controls to navigate PDFs. HTML entries support up to 200,000 bytes and 48 local resources, with a combined limit of 2 MiB.

### Fix a page in a Git worktree

1. Choose the worktree and branch below the composer. Select **Preview** or the running port. If the project has no launch script, use the branch menu → **Manage worktrees → Worktree service**. Review the directory, source and command. Only approve trusted scripts. They run as your local user. A remembered approval expires when you switch worktrees or the version changes.
2. Optional setup uses `project.scripts.setup` in `zf.yaml`. Setup requiring an environment occupancy check needs Linux procfs. The foreground server must read the assigned `HOST=127.0.0.1` and `PORT`. It uses `scripts.dev` or `scripts.start` in the selected worktree's `package.json`. Check the log if the address remains unconfirmed. You can edit without a launch command.
3. Choose **Open**, select incorrect text on the service home page and describe the expected behavior. For client-side rendering, use a local `mcp/playwright:latest` Docker image. Review the offline, redacted layout. Choose whether to share the URL, element location and cropped image before attaching the note to the original chat. Keep credentials out of notes.
4. **Diff** shows changes since HEAD or a turn with both snapshots. Select deleted lines by their original line numbers. Confirm a Node or pytest test file to run local project code, which can change files. Run the same test before and after the fix. Older results are marked stale.
5. Reopen the same service and choose **Recheck last annotation**. Compare the page, diff and test results separately. Only the home page is read. Clicks, sign-in and payments remain unverified. Reselect the target if the service, worktree or page context changes.
6. To undo a turn, preview it in **⋯ → Snapshot history**. Chat-only rewind leaves all files intact. Stop this worktree’s service and writers before restoring files. Review the paths to overwrite. Restoration preserves the Git index and newly added files. Refresh a stale preview before confirming.

### Recover work and hand it over

Check the delivery message in the original conversation. Use **Thread workflows** to resume a pending review. Acceptance, execution, correction requests and delivery readiness are separate states. Reloading the page restores progress from the ledger.

- **Try verified version** opens a supported static project at its verified commit. Compare the short hash with the checkout. Select **Preview** or the running port below the composer to inspect local changes. Isolated previews do not persist scores across sessions.
- **Give feedback** adds the version and preview size to your draft. **Plan next change** captures the new behavior, what to preserve and what to retest. Review the baseline before sending. Stash drafts you want to keep before reloading.
- **Recovery** shows eligible retries for an active run. After termination, an operator can review a frozen candidate before confirming a linked successor. Without an eligible candidate, review the existing work before making a new request.

Open the chat sidebar and choose **Operations**. Check the branch and worktree below the composer first.

- **Run status** takes you back to the original question and its revision. Inspect each worker’s blockers, changes and reported costs. Review what will repeat before confirming a retry. A verification retry preserves the implementation. Rework repeats implementation and checks. A receipt confirms the request only. After a disconnect, check the receipt in the original browser before sending again.
- **Evidence** separates explicit issue and PR links from chat mentions. Past checks show commands, versions and original output. Retest when the environment changes. Cleanup preview explains which worktrees to keep. Project memory shows the excerpts available to new conversations.
- **Plan a change** offers impact analysis or an execution recommendation. Read-only Codex and Claude calls may incur charges. Review the tasks, files, tests and reasoning before adding them to your draft. Repeat the analysis if the inputs change.
- **Bug** accepts symptoms, expectations and known steps. You can opt in to sharing an attached screenshot or a page annotation. Remove sensitive material first. Review the draft, then authorize a test in Diff and compare the same test before and after the fix.
- **Delivery review** in Run status separates requirements, independent tests, CI, open decisions and risks. Acceptance remains manual.

Both people need project access. In the original conversation and worktree, open **Handoff** and identify each browser. The writer reserves writes, enters the recipient’s browser ID and describes the next step. Finish active turns, queues, terminals, services and tests before offering a handoff. The recipient refreshes and reviews the goal, directory, changes and checks before accepting. Refresh the offer after changes. The lock covers controlled Web writes. Approval rights stay separate. External editors and terminals remain independent. Release or transfer ownership before switching browsers or clearing site data.

For an IssueFlow handoff, check the files and task type before confirming. After the task is created, the original composer becomes a read-only notice. Open the task from that notice to prepare the workflow for review. Transferring the changes does not approve execution. For uncommitted changes, set `runtime.workdirs.enabled` to `true` and `runtime.workdirs.mode` to `worktree` in `zf.yaml`. Preparation checks these settings before requesting a proposal so the writer can restore the patch in an isolated checkout.

If the project runtime fails to start after approval, the workflow page marks the request as blocked. Check the startup log before attempting recovery. The original approval is preserved.

At widths up to 920 pixels, threads and Operations each use the chat area. Press Escape or close the panel to return to the preserved draft. Review suggestions before sending them.

Read-only analysis uses the model and effort selected in chat. Recompute advice after changing either setting. In Past checks, expand a verified repair and choose **Compare with current worktree**. The failed attempt, passing rerun and repair diff must still be available. Review the suggested retest against the current version and environment. Earlier success cannot establish a new result.

Delivery review lists parallel implementation commits, verification, judgment and uncommitted changes separately. Previous CI checks retain earlier commits. A missing current result for the same checkout, repository, step and check remains a risk. A passing run cannot clear another pending or failed run on the same commit.

**Before upgrading a managed deployment**, release outstanding worktree locks and handoffs. Registration now binds the authenticated gateway identity and browser. Register again after switching accounts. Older browser credentials do not establish which user owned the lock.

### Wait for a CI check

Open **Operations**, choose **CI**, then **Wait for a CI check**. Register the repository, run ID, step and check against the selected worktree’s HEAD. Give only the trusted runner the displayed POST URL and the check-specific `X-ZF-CI-Token` header. The token is returned once and expires after 24 hours. Remove it from the panel after copying. Keep credentials out of logs and chat.

POST JSON to that URL. Match the first five fields exactly and replace the placeholder with the full commit ID.

```json
{
  "repository": "shop/orders",
  "head": "<full-commit-id>",
  "run_id": "run-6",
  "step": "verify",
  "check": "integration",
  "result": "failed",
  "summary": "Order total mismatch",
  "source_ref": "orders/6/log",
  "failed_tests": ["total.test.cjs"]
}
```

Use `passed`, `failed` or `needs_input`. Missing summaries or source references return 422. Supply the missing evidence and retry. Identical callbacks count once. Conflicting results return 409. Refresh CI to investigate failures. The callback updates the original check only. Repair, approval and release require separate actions.

The CI panel shows registration and result times. For **Evidence needed**, resend the same check with both `summary` and `source_ref`, then refresh the panel.

#### Report a check from GitHub Actions

Install a reviewed copy of the [reporter](../../scripts/report-github-actions.py) on a dedicated, ephemeral trusted runner where repository code cannot change it. This example assumes a protected `main` branch and a separate `verify` job. Add `report` under your existing `jobs` and adjust the branch, runner label and trusted origin. Restrict the runner group and environment to trusted workflows and protected branches. The reporting job requires no checkout and runs no PR code or test artifacts. See [GitHub Actions security guidance](https://docs.github.com/en/actions/reference/security/secure-use).

1. Require approval for the protected `zf-ci-report` environment. Start the workflow and check the [built-in run variables](https://docs.github.com/en/actions/reference/workflows-and-actions/variables). In ZaoFu, register `GITHUB_REPOSITORY`, the numeric `GITHUB_RUN_ID`, step `verify` and check `integration`. The worktree HEAD must match the full `GITHUB_SHA`.
2. Before approving the reporting job, store the full POST URL and check token as environment secrets `ZF_CI_CALLBACK_URL` and `ZF_CI_TOKEN`. Inject them only into the reporting step. Isolate concurrent runs and remove the secrets after use. Pin `ZF_CI_TRUSTED_ORIGIN` independently to the HTTPS origin with any nondefault port and no trailing slash. Local testing may use HTTP on a loopback IP such as `http://127.0.0.1:8002`.
3. Approve the job and refresh CI in the original conversation. The script maps [upstream job results](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts#needs-context) `success` and `failure` to `passed` and `failed`. It includes a summary and a link to the specific run attempt. Skipped, cancelled and unknown results stay unresolved.

```yaml
jobs:
  # Keep the existing verify job here. It needs no callback credentials.
  report:
    needs: verify
    if: >-
      ${{ !cancelled() && github.event_name == 'push' &&
          github.ref == 'refs/heads/main' &&
          (needs.verify.result == 'success' || needs.verify.result == 'failure') }}
    permissions: {}
    runs-on: [self-hosted, zf-ci-report]
    environment: zf-ci-report
    steps:
      - name: Report CI to ZaoFu
        env:
          ZF_CI_TRUSTED_ORIGIN: https://zf.example.org
          ZF_CI_CALLBACK_URL: ${{ secrets.ZF_CI_CALLBACK_URL }}
          ZF_CI_TOKEN: ${{ secrets.ZF_CI_TOKEN }}
          ZF_CI_STEP: verify
          ZF_CI_CHECK: integration
          ZF_CI_RESULT: ${{ needs.verify.result }}
        run: python3 -I /opt/zaofu/scripts/report-github-actions.py
```

Exit code 0 means the check was reported, including when the tests failed. Output contains the check ID, status and duplicate flag. Redirects, delivery failures and inconsistent receipts produce a nonzero exit code. A GitHub rerun keeps the run ID and changes `GITHUB_RUN_ATTEMPT`. Once a result has been recorded, start a new run and register a new check to preserve the earlier evidence.
