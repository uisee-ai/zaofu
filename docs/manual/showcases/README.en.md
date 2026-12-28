# Dashboard videos

[简体中文](README.md) · [Manual](../00-index.en.md)

**Offline player** · Open [index.html](../assets/tour/index.html) from your local checkout. Keep the entire `tour` folder together. Select a chapter, switch languages or open a full-size screenshot.

The Dashboard ran on Ubuntu and was recorded in Docker Chromium. The repository, questions and PRD are examples. Each title opens a silent MP4. If your browser shows only file details, download the video or open the files under `docs/manual/assets/tour/` locally.

These are real Dashboard interactions without simulated replies. Claude Code authorization failed on this host, and a Team provider was unavailable. The workflow remains pending. The videos do not demonstrate successful inference, dispatch, recovery or completed delivery.

| Video | Time | What to watch for | Steps |
| --- | ---: | --- | --- |
| [First setup and password settings](../assets/tour/setup.mp4) | 0:17 | Choose an assistant, check tmux, enter the workspace and find the password form. | [Guide](../01-quickstart.en.md) |
| [Add a repository](../assets/tour/project.mp4) | 0:27 | Inspect a path, select Python and Claude Code, initialize the project and move from Overview to Chat. | [Guide](../01-quickstart.en.md) |
| [Main Agent](../assets/tour/chat.mp4) | 0:21 | Select Plan, inspect commands and reference a file. Stops before sending. | [Guide](../01-quickstart.en.md) |
| [Create a channel](../assets/tour/channel.mp4) | 0:23 | Post a local question and check that no member was notified. | [Guide](../workflows/channel-to-prd.en.md) |
| [Members and discussion modes](../assets/tour/members.mp4) | 0:15 | Inspect role permissions and discussion settings without granting access. | [Guide](../workflows/channel-to-prd.en.md) |
| [Team and Swarm](../assets/tour/team.mp4) | 0:21 | Inspect assignment and parallel review forms, including missing provider and worktree checks. | [Guide](../workflows/team.en.md) |
| [Publish a PRD](../assets/tour/prd.mp4) | 0:19 | Paste a human-written requirement, publish a revision and open the reader. | [Guide](../getting-started/first-verified-delivery.en.md) |
| [Confirm and match](../assets/tour/match.mp4) | 0:19 | Check the source, confirm the revision and inspect the resulting task and routes. | [Guide](../getting-started/first-verified-delivery.en.md) |
| [Inspect the task](../assets/tour/task.mp4) | 0:13 | Open the Todo card, check both criteria and find missing evidence in the handoff. | [Guide](../08-new-task-agent-squad.en.md) |
| [Prepare a proposal](../assets/tour/workflow.mp4) | 0:20 | Compare scope and roles and inspect the configuration diff. Stops before launch. | [Guide](../getting-started/first-verified-delivery.en.md) |
| [Work items](../assets/tour/work-items.mp4) | 0:24 | Find the pending proposal and inspect its graph, artifacts and YAML. | [Guide](../06-web-observability-e2e.en.md) |
| [Loop and Traces](../assets/tour/loop.mp4) | 0:23 | Check the empty pre-launch timeline, pending conditions and proposal event. | [Guide](../06-web-observability-e2e.en.md) |
| [Web Terminal](../assets/tour/terminal.mp4) | 0:23 | Open a live Claude Code PTY through Herdr and inspect its controls. No inference. | [Guide](../24-web-terminal.en.md) |
| [Automations](../assets/tour/automations.mp4) | 0:12 | Preview recurring reports and time zones without saving or sending. | [Guide](../11-feishu-automation-kanban-sync.en.md) |
| [Operations](../assets/tour/operations.mp4) | 0:13 | Inspect local health and disabled telemetry from Traces, then view events. | [Guide](../21-metrics-observability-operations.en.md) |

The [earlier multi-client terminal study](web-terminal.en.md) retains its original version and evidence. See the [terminal guide](../24-web-terminal.en.md) for current controls.
