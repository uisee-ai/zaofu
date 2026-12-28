<h1 align="center">ZaoFu · 造父</h1>

<p align="center"><strong>Your AI engineering team, in your repository.</strong></p>
<p align="center">
  <b>English</b> · <a href="README.zh-CN.md">中文</a> ·
  <a href="#quick-start">Start</a> · <a href="#how-the-team-works">Team</a> ·
  <a href="#verify-a-delivery">Verify</a> · <a href="docs/manual/00-index.en.md">Docs</a>
</p>

[![ZaoFu Dashboard tour starting in an empty chat, defining quick search in Orbit, choosing a route and reviewing the proposed work](assets/readme/tour-en.gif)](assets/readme/tour-en.mp4)

<p align="center">
  <a href="assets/readme/tour-en.mp4">▶ HD tour · 20s</a> ·
  <a href="assets/readme/chat.png">Empty Chat</a> ·
  <a href="docs/manual/showcases/README.en.md">Videos</a>
</p>

**ZaoFu is a self-hosted platform for delivering software with coding agents.** Give it a goal and acceptance criteria. ZaoFu coordinates assistants such as Codex, Claude Code and Antigravity to plan, implement and verify the work. From your browser, you can approve a plan, compare approaches and check exactly what landed.

For a small change, work directly in Chat. For a larger feature, let a workflow divide the work across separate Git worktrees, run tasks in parallel and assign independent agents to verify the candidate.

## How the team works

Imagine adding `Ctrl + K` search to every screen in your app. Who checks for shortcut conflicts? Where should focus return when someone presses `Esc`?

| What you need | What to do in ZaoFu |
| --- | --- |
| Understand the current behavior | Use `@` in **Chat** to reference a file. Ask Main Agent to find the shortcut handler. Expand the reply to see which files it read. [See real replies](docs/manual/01-quickstart.en.md#check-a-real-reply) |
| Find blind spots | Assign a read-only reviewer in **Team** or start a **Swarm**. Have members check keyboard behavior, compatibility and test coverage separately, then compare their findings. [Set up a review](docs/manual/workflows/team.en.md) |
| Reach a decision | Link members to a **Channel**, discuss the trade-offs together and follow up privately. Record the agreed behavior in one requirements revision. [Link a reviewer](docs/manual/workflows/channel-to-prd.en.md) |
| Put the team to work | Confirm the PRD and choose whether to research or implement. Inspect the execution graph, file scope, parallel assignments and independent checks before you start. [Follow the tour](docs/manual/workflows/quick-search.en.md) |
| Understand a retry | Open **Loop** from **Work items** to trace a failed attempt, its verification result and the next retry. Check **Inbox** for decisions. [Follow a run](docs/manual/06-web-observability-e2e.en.md) |

## Quick start

Use a regular account on Linux or macOS. Have Bash, Git, Python 3, curl, tar, tmux and internet access ready. The installer sets up dependencies, builds the Dashboard and starts the service.

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

1. When you see `Dashboard ready`, open the [local Dashboard](http://127.0.0.1:8001/). A new standalone workspace uses `zaofu` for both username and password. Complete or skip the wizard, then immediately change the password under **Settings → Security → Password**.
2. Install and sign in to your coding assistant on the Dashboard host. Check **Settings → Providers**. Start with a test repository that has an initial commit and lives outside the ZaoFu installation.
3. Select **Add Project**, enter the server path to the repository and click **Inspect**. Open the existing project or confirm the name and assistant, then choose **Initialize & Open**.
4. Open **Chat**, select a model, set permissions to **Plan** and use `@` to attach the project's README. Try this prompt.

> Which feature would be a good first contribution? Find the entry point, the tests that cover it and one edge case that's easy to miss. Leave the files unchanged.

Use trusted repositories and keep the default loopback binding. Initialization can add configuration files and Git hooks. Agents can run commands, change files and use model quota. Git worktrees separate file changes. Processes retain their host permissions.

[Installation and remote access](docs/manual/getting-started/install.en.md) · [First project chat](docs/manual/01-quickstart.en.md) · [Preview a handwritten PRD](docs/manual/workflows/quick-search.en.md)

## Verify a delivery

The quick search tour ends at **Awaiting approval**. Look closely at the proposed scope. It only covers `docs/prd/`. This is the point to request a correction before approving work on the search panel.

In a [separate live run](docs/manual/getting-started/first-verified-delivery.en.md), Codex delivered a Python word counter in a test repository. Only the implementation and its test file changed. Both the candidate and the delivered branch passed three unit tests and four input/output checks.

[![Loop timeline showing development, independent verification and final review of the same requirement](docs/manual/assets/tour/outcome-final.png)](docs/manual/assets/tour/outcome.mp4)

Check the parent requirement's verification and final review in **Loop**. Then open **Work items → Workflows → Artifacts** to check the target branch, shipped commit and completion receipt. Some routes deliver a report. Others ask for separate merge approval.

[▶ Watch the delivery](docs/manual/assets/tour/outcome.mp4) · [See the shipped commit](docs/manual/assets/tour/outcome-artifacts.png) · [Approval and merge policies](docs/manual/workflows/controlled-workflow-start.en.md)

## Architecture

The Dashboard sends requests through FastAPI to the runtime kernel. Each project's `zf.yaml` defines roles, workflows and delivery policies. The kernel validates the plan version you reviewed, dispatches tasks and evaluates the checks to deliver, request rework or wait for a human decision. **Loop** and **Traces** connect each run to its attempts and source events.

The workspace keeps project registrations and sign-in settings in `~/.zaofu` by default. Each project's `project.state_dir` holds events, tasks, conversations and artifacts. See [architecture and data flow](docs/manual/architecture.en.md).

[User manual](docs/manual/00-index.en.md) · [Videos](docs/manual/showcases/README.en.md) · [Issues](https://github.com/uisee-ai/zaofu/issues) · [Changelog](CHANGELOG.md) · [Apache 2.0](LICENSE) · [Disclaimer](DISCLAIMER.md)
