# From a channel discussion to a PRD

[简体中文](channel-to-prd.md) · [Workflows](README.en.md) · [Team and Swarm](team.en.md)

## Start a conversation

In the selected project choose **New Channel** under **Channels**. Enter a display name such as `Counter review`, optionally supply an ID such as `counter-review` and select **Create Channel**. If you see **Open Channels**, use it to see the existing channels. Keep related questions in the same thread.

[![Creating a local channel with a name and optional ID](../assets/tour/channel-create.png)](../assets/tour/channel.mp4)

Ask “Should whitespace-only input print 0?” and send it. On the newly created channel the message persisted after refresh and showed **Recorded · No member was notified**. Check the member count and default responder before waiting for a reply.

[Watch channel creation and posting](../assets/tour/channel.mp4) · [See the message receipt](../assets/tour/channel-discussion.png)

## Ask a linked reviewer

1. In the original [Team assignment](team.en.md#assign-one-reviewer), open **Link to Channel**. Name the team `Counter review`. Choose **New Channel with this name** or an existing destination. Check the selected members and choose **Create and link** for a new channel. Earlier messages and approvals stay in the original chat.
2. Open **Channel** beside the linked team. Select **Private** and **@Input review**. From the timeline you can reopen the team via the Swarm control by the composer. Verify **Ask · Read only** and **Private · Only @Input review**.
3. Ask “What should the CLI print for only spaces and tabs?” and click **Send**. Read the reply (`0` on its own line) and choose **← Channel**. The question and answer stay outside the timeline. To share a conclusion, review what belongs in the channel and post it separately.

[![A private question and the Codex reviewer's answer outside the timeline](../assets/tour/follow-answer.png)](../assets/tour/follow.mp4)

[Link a member](../assets/tour/link.mp4) · [Check the destination](../assets/tour/link-destination.png) · [Ask a private question](../assets/tour/follow.mp4)

## Choose members and a discussion mode

Open **Members → Add role / member**. Select the type of participant, provider, role, context and permissions. For a review start with read-only access. Check who can read, message, summarize or propose a workflow before **Add to Channel**. Use **@** for a specific member. For a group of product, architecture and review roles, you can also ask the Main Agent to propose a PRD discussion group. Check its roster and budget before confirming creation.

[![Channel settings with discussion mode and start controls](../assets/tour/members-settings.png)](../assets/tour/members.mp4)

Open **More → Channel settings → Discussion Mode**. The recording shows configuration only. Actual agent replies require available providers.

| Mode | What to do |
| --- | --- |
| `conversation` | Discuss naturally. Mention an appropriate member or configure a default responder. |
| `clarification` | Collect missing constraints and owner decisions one question at a time. |
| `multi_lens` | Check participating roles and budget. Let pending replies settle and explicitly select **Start discussion** for independent perspectives and synthesis. |

## Review and hand off the result

1. Ask the group to resolve the edge case, for example “Empty and whitespace-only input must both produce 0. Provide one test for each.” Review the synthesis, remaining disagreements and constraints.
2. When a PRD is available, use **Preview** and check the text and revision. Request changes as needed. The owner approves the chosen PRD revision. Check its source receipt in the original discussion.
3. Open **More → Workflow** to review handoff options. For a confirmed channel PRD, select an existing task or use **Create Task from PRD** when available. Review the proposed task and verify that it refers to the approved revision. A workflow proposal from the channel requires its authorized leader and `propose_workflow` permission.
4. Check the task, route and exact proposal before a separate [workflow start](controlled-workflow-start.en.md). The [Chat PRD walkthrough](../getting-started/first-verified-delivery.en.md) shows a different entry where **Confirm & match** can create a task and offer routes immediately.

## Add A Message From CLI

The stable low-level message command is:

```bash
zf channel say CHANNEL-ID \
  --text "Add failure cases and ask @critic to verify them." \
  --member-id reviewer \
  --mention critic
```

Finalize, Owner confirm, member authority, and Workflow handoff currently use
Web/Main Agent, Feishu, or controlled-action surfaces. Do not simulate them by
editing `events.jsonl`.

## Observe And Diagnose

Check that:

- the origin message was admitted exactly once with an explicit ACK/NACK;
- the current product mode is expected;
- multi-lens work began only after an explicit action;
- PRD ref, digest, revision, and owner identity are complete;
- the receipt returned to the exact origin;
- Task/Workflow proposals bind the confirmed PRD revision;
- non-Leaders or unauthorized members cannot hand off;
- provider failures are deduplicated and remain recoverable.

```bash
zf events --last 100
zf status --workers
```

## Definition Of Done

Channel-to-PRD is complete when the Owner has confirmed a PRD with a ref,
digest, and revision and the origin has received its receipt. Delivery starts
only after a real Task exists, a Workflow is approved, and the Kernel executes
it.

## Related

- [Detailed Channel guide](../15-channel-collaboration.en.md)
- [Controlled Workflow start](controlled-workflow-start.en.md)
- [Feishu AI-Native Bridge](../19-feishu-ai-native-direct-bridge.en.md)
