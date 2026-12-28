# ZaoFu user manual

[简体中文](00-index.md) · [Home](../../README.md) · [Videos](showcases/README.en.md) · [Architecture](architecture.en.md)

**Start with one decision you can check.** Before signing in to a coding assistant, you can write a requirement by hand and inspect its proposed route, roles and launch plan. With an assistant connected, pick a question from your own project and ask two agents to review it independently.

[![Main Agent reads the project README, two agents review Undo in parallel, and a private follow-up informs the workflow plan.](../../assets/readme/tour-en.gif)](../../assets/readme/tour-en.mp4)

[Watch with sound · 20s](../../assets/readme/tour-en.mp4) · [Try a quick search PRD](workflows/quick-search.en.md) · [Inspect a completed delivery](getting-started/first-verified-delivery.en.md)

## Open your first project

1. [Install the Dashboard](getting-started/install.en.md), sign in and change the initial password. If connecting remotely, identify the host running the service.
2. [Add a repository](01-quickstart.en.md#add-a-project) you can safely experiment with. Check the branch and assistant.
3. [Give Main Agent a file](01-quickstart.en.md#check-a-real-reply). Check what it read and where the answer came from. The examples include real replies from Codex and Antigravity.

## Organize a team

| Goal | Start here |
| --- | --- |
| Get a second opinion | [Assign a read-only reviewer](workflows/team.en.md#assign-one-reviewer). Check the reply and file changes |
| Have several people review different risks | [Team and Swarm](workflows/team.en.md) covers shared goals, roles, worktrees and budgets |
| Bring reviewers into one discussion | [Channels and private follow-ups](workflows/channel-to-prd.en.md) keep decisions and disagreements together |
| Check the design before development | [Review the PRD and design (中文)](workflows/prd-design-review.md) against the same revision |

## Get from plan to delivery

| Current state | Next step |
| --- | --- |
| Requirements ready | [Publish a PRD and match a route](workflows/quick-search.en.md). Check the task ID |
| Awaiting approval | [Review the startup effects](workflows/controlled-workflow-start.en.md), permissions, configuration and delivery policy |
| Development in progress | [Inspect the task](08-new-task-agent-squad.en.md) and open the attempt in [Work items and Loop](06-web-observability-e2e.en.md) |
| No progress | [Find the waiting condition](06-web-observability-e2e.en.md#when-work-stalls). Check for an approval, a failed check or a timeout |
| Task passed | [Verify the delivered commit](getting-started/first-verified-delivery.en.md#verify-the-delivered-commit), target branch, checks and receipt |

## Keep projects running

[Schedule a report](workflows/automations.en.md) · [Take over a Web Terminal](24-web-terminal.en.md) · [Check service health](06-web-observability-e2e.en.md#where-to-look)

<details>
<summary>Maintainers and contributors</summary>

- [Project setup](20-project-bootstrap-workflow-ignition.en.md) · [Configuration](02-zf-yaml-control-plane.en.md) · [Skills and worktrees](05-skills-workdirs-git-evidence.en.md)
- [Concepts](concepts/README.en.md) · [Runtime](04-harness-runtime.en.md) · [Planning and task maps](13-plan-task-map-orchestrator-dispatch.en.md) · [Delivery traces](14-delivery-trace-usage.en.md)
- [Workflows](workflows/README.en.md) · [Channels](15-channel-collaboration.en.md) · [Integrations](integrations/README.en.md) · [Operations](operations/README.en.md) · [References](reference/README.en.md)

</details>
