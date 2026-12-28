# Dashboard videos

[简体中文](README.md) · [Manual](../00-index.en.md)

[**From Main Agent to a workflow plan · 20s**](../../../assets/readme/tour-en.mp4)

What if you click Undo twice? Main Agent reads the project rules. Two agents review them in parallel in **Team**, then one answers a private question in **Channels**. The film pairs close-ups of a live Codex session with music. It ends in **Workflows** with a plan awaiting approval.

**Offline player** · Open [index.html](../assets/tour/index.html) from your local checkout. Keep the entire `tour` folder together. Select a chapter, switch languages or open a full-size screenshot.

The step-by-step clips below are silent. Click a title to open the MP4. If you see only file details, download it or use the offline player. Recordings use Chromium in Docker. Some waits for replies are shorter in the videos.

A fresh Ubuntu machine was used to verify installation. The live Codex and Antigravity turns, Team assignment, private follow-up and light PRD run used a separate local workspace. The manual PRD stays at approval because its proposed scope needs review. In **counter-lab** the task passed before a time limit interrupted the parent. In **counter-proof** the default light workflow delivered to the example repository.

| Video | Time | What to watch for | Steps |
| --- | ---: | --- | --- |
| [First setup and password settings](../assets/tour/setup.mp4) | 0:17 | Choose an assistant, check tmux, enter the workspace and find the password form. | [Guide](../01-quickstart.en.md) |
| [Add a repository](../assets/tour/project.mp4) | 0:27 | Inspect a path, select Python and Codex, initialize the project and move from Overview to Chat. | [Guide](../01-quickstart.en.md) |
| [Main Agent](../assets/tour/chat.mp4) | 0:20 | Select Plan, inspect commands and reference a file. Stops before sending. | [Guide](../01-quickstart.en.md) |
| [Ask Codex about a file](../assets/tour/codex.mp4) | 0:27 | Choose a model and Plan, reference README.md and check the returned counts of 0 and 3. | [Guide](../01-quickstart.en.md) |
| [Inspect an Antigravity reply](../assets/tour/antigravity.mp4) | 0:18 | Reopen a turn submitted via the Main Agent API. Expand the file read and check the answer against the example with four words. | [Guide](../01-quickstart.en.md) |
| [Create a channel](../assets/tour/channel.mp4) | 0:23 | Post a local question and check that no member was notified. | [Guide](../workflows/channel-to-prd.en.md) |
| [Members and discussion modes](../assets/tour/members.mp4) | 0:15 | Inspect role permissions and discussion settings without granting access. | [Guide](../workflows/channel-to-prd.en.md) |
| [Team and Swarm](../assets/tour/team.mp4) | 0:21 | Inspect assignment and parallel review forms, including missing provider and worktree checks. | [Guide](../workflows/team.en.md) |
| [Assign one reviewer](../assets/tour/assign.mp4) | 0:25 | Dispatch a read-only Codex review. Check the three counts, Replied status and zero net file changes. | [Guide](../workflows/team.en.md) |
| [Link Team to a channel](../assets/tour/link.mp4) | 0:19 | Select one member, create the Counter review channel and inspect the link and empty timeline. | [Guide](../workflows/channel-to-prd.en.md) |
| [Ask a reviewer privately](../assets/tour/follow.mp4) | 0:24 | Ask about whitespace-only input under Private, check the reply and return to the channel timeline. | [Guide](../workflows/channel-to-prd.en.md) |
| [Publish a PRD](../assets/tour/prd.mp4) | 0:19 | Paste a human-written requirement, publish a revision and open the reader. | [Guide](../08-new-task-agent-squad.en.md#recreate-the-word-counter-card) |
| [Confirm and match](../assets/tour/match.mp4) | 0:19 | Check the source, confirm the revision and inspect the resulting task and routes. | [Guide](../08-new-task-agent-squad.en.md#recreate-the-word-counter-card) |
| [Inspect the task](../assets/tour/task.mp4) | 0:13 | Open the Todo card, check both criteria and find missing evidence in the handoff. | [Guide](../08-new-task-agent-squad.en.md) |
| [Prepare a proposal](../assets/tour/workflow.mp4) | 0:20 | Compare scope and roles and inspect the configuration diff. Stops before launch. | [Guide](../workflows/controlled-workflow-start.en.md) |
| [Work items](../assets/tour/work-items.mp4) | 0:24 | Find the pending proposal and inspect its graph, artifacts and YAML. | [Guide](../06-web-observability-e2e.en.md) |
| [Loop and Traces](../assets/tour/loop.mp4) | 0:23 | Check the empty pre-launch timeline, pending conditions and proposal event. | [Guide](../06-web-observability-e2e.en.md) |
| [Follow a running PRD](../assets/tour/running.mp4) | 0:18 | Filter by Running in a separate project. Check Activity and an open attempt on a light PRD. | [Guide](../06-web-observability-e2e.en.md) |
| [Inspect task verification](../assets/tour/verified.mp4) | 0:15 | Compare development and verification attempts in Loop. Inspect source events and track the parent candidate separately. | [Guide](../06-web-observability-e2e.en.md) |
| [Verify the delivery](../assets/tour/outcome.mp4) | 0:20 | Filter by Completed in counter-proof. Check the shipped commit and completion receipt, then inspect the parent verification and final review. | [Guide](../getting-started/first-verified-delivery.en.md) |
| [Web Terminal](../assets/tour/terminal.mp4) | 0:23 | Open a live Claude Code PTY through Herdr and inspect its controls. No inference. | [Guide](../24-web-terminal.en.md) |
| [Automations](../assets/tour/automations.mp4) | 0:12 | Preview recurring reports and time zones without saving or sending. | [Guide](../workflows/automations.en.md) |
| [Operations](../assets/tour/operations.mp4) | 0:13 | Inspect local health and disabled telemetry from Traces, then view events. | [Guide](../21-metrics-observability-operations.en.md) |

The [earlier multi-client terminal study](web-terminal.en.md) retains its original version and evidence. See the [terminal guide](../24-web-terminal.en.md) for current controls.
