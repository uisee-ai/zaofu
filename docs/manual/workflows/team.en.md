# Divide work with Team

[简体中文](team.md) · [Project chat](../01-quickstart.en.md) · [Channels and PRDs](channel-to-prd.en.md)

Open **Chat → Team** in the intended project. Use **Assign** for one member or **New Swarm** for parallel analysis, synthesis and independent review. For a discussion without assignments, start a [Channel](channel-to-prd.en.md).

## Check the prerequisites

Check the actual choices under **Provider**. The [Team capability check](../../../src/zf/web/main_bot_providers.py) currently supports Codex and Antigravity. On a host with only Claude Code, Chat can offer Claude while Team displays **No available provider**. Install and sign in to a supported CLI on the Dashboard host, make it visible to the service process and check again. Changing the chat model alone cannot supply a missing CLI.

## Assign one reviewer

Start with the [word count examples](../01-quickstart.en.md#add-a-project). In **Chat → Team → Assign**, name the member `Input review`. Select **Review · Read only**, **Codex** and the primary checkout. A linked worktree is optional for this role.

1. Enter “Read README.md only. Which three counts should a test assert, in order? Answer in one English line. No file changes.”
2. Choose **Dispatch**. Watch the member move from **Running** to **Replied**. Check the answer against the examples (`0`, `3`, `4`) and look for **Net file changes: 0**. The member read the examples. No tests were run by this request.
3. Use **Link to Channel** to [continue with this reviewer](channel-to-prd.en.md#ask-a-linked-reviewer) or keep working in the original chat.

[![Codex reviewer returns the expected counts with zero net file changes](../assets/tour/assign-result.png)](../assets/tour/assign.mp4)

[Inspect the read-only assignment](../assets/tour/assign-ready.png) · [Watch dispatch and reply](../assets/tour/assign.mp4)

## Set up a parallel review

[![Read-only Swarm setup with the goal, team size, review method and provider status](../assets/tour/team-swarm.png)](../assets/tour/team.mp4)

[Watch the setup checks](../assets/tour/team.mp4) · [See the missing worktree warning](../assets/tour/team-worktrees.png)

1. Open **Team → New Swarm**. Give the members a self-contained **Shared goal**. For example, “Review the word counter. One author checks standard input and output. The other checks empty input and repeated spaces. Return a single test plan with any disagreements.” Members share the goal and board posts.
2. Choose 2 **Authors** from the range of 1 to 6. Verify one coordinator, two authors and one verifier.
3. Leave **Write in isolated worktrees with approvals** unchecked. Select a **Read-only method** such as **Final review**. Check the **Channel name**, **Provider**, **Members and checkouts** and branch.
4. Check the budget and time limits before **Confirm and launch**. This creates a channel and dispatches work in the background. Follow assignments, replies and blockers in **Board**. Open a member for a follow-up and check the channel for the verifier's findings and unresolved questions.

The Swarm setup video shows the unavailable-provider and missing-worktree checks. The single-reviewer video above shows a real dispatch. A full multi-author Swarm is a separate run.

## Before allowing writes

Each author needs a separate linked Git worktree. Run `git worktree list` in the project and check the paths and branches. Enable writes, then assign each author a worktree, exact file paths and an existing Python or Node regression test. Multiple writers also need a combined check. If there are too few worktrees, add them or return to read-only mode.

Review the revision, paths and test for each write approval. Compare the resulting revision and file contents with the [test evidence checks](../../../src/zf/web/main_bot_swarm_evidence.py). For project delivery continue to [workflow approval](controlled-workflow-start.en.md).
