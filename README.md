<h1 align="center"><img src="web/public/assets/zaofu-steed-180.png" width="32" height="32" alt=""> ZaoFu · 造父</h1>

<p align="center"><strong>Work with coding agents from the first question to the verified commit.</strong></p>

<p align="center">
  <b>English</b> · <a href="README.zh-CN.md">简体中文</a>
</p>
<p align="center">
  <a href="#two-ways-to-work">Two ways to work</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#from-requirement-to-delivery">Workflow</a> ·
  <a href="#dashboard-tour">Dashboard tour</a> ·
  <a href="#faq">FAQ</a> ·
  <a href="docs/manual/00-index.en.md">Manual</a>
</p>

ZaoFu is a self-hosted workspace for coding agents. Connect a Git repository, discuss a change with Main Agent and coordinate assistants like Codex and Antigravity in your browser. Before a workflow starts, review who will write the code, who will verify it and which files can change. After delivery, trace the final commit back to its checks.

[![Chat offers three routes for the word counter after approval of the requirement. Implement it, research it first or put it on hold.](docs/manual/assets/tour/match-matched.png)](docs/manual/assets/tour/match.mp4)

<p align="center">
  <a href="docs/manual/assets/tour/match.mp4">▶ Workflow (19s)</a> ·
  <a href="docs/manual/assets/tour/outcome.mp4">▶ Delivery (20s)</a> ·
  <a href="docs/manual/showcases/README.en.md">All 23 videos</a>
</p>

## Two ways to work

| | Chat with Main Agent | Run a workflow |
| --- | --- | --- |
| Best for | Exploring code, debugging and discussing ideas | Shipping features, fixing bugs and refactoring |
| Start | Pick a model and permissions in **Chat**. Use `@` to reference files | Choose a route for a requirement or task. Preview and approve the plan |
| Review | Inspect file reads and get a second opinion in **Team** | Check artifacts in **Work items** and revisit attempts in **Loop** |

You can use both on the same project. For a word counter, start by asking Main Agent how to handle repeated spaces. Record the decision in a product requirements document (PRD) so the implementer and reviewer can test the same behavior.

## Quick start

Use a regular account on Linux or macOS with Bash, Git, Python 3, curl, tar, tmux and internet access. The installer sets up Python 3.11+, uv, Node.js and Herdr as needed, then builds and starts the Dashboard. Keep the installation directory separate from the repositories you give to agents.

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

1. **Sign in and change the password.** When you see `Dashboard ready`, open [http://127.0.0.1:8001/](http://127.0.0.1:8001/) on that machine. On a fresh standalone installation both the username and password are `zaofu`. Complete or skip the wizard, then immediately change the password under **Settings → Security → Password** and sign in again. For another machine, see [remote access](docs/manual/getting-started/install.en.md).
2. **Choose an assistant.** Install and sign in to your coding assistant on the Dashboard host. Check **Settings → Providers**. Model calls use your account's quota. You can also [watch the demos](docs/manual/showcases/README.en.md) before connecting an account.
3. **Add a project.** Select **Add Project**, enter the path to a Git repository on the server and click **Inspect**. Register or open an existing project as prompted. For a first trial, choose a test repository with an initial commit, confirm the name and assistant, then select **Initialize & Open**. Initialization may add project configuration, agent instructions and Git hooks.
4. **Ask your first question.** Open **Chat**, select a model, set permissions to **Plan** and use `@` to attach your project's README. Try this message.

> Read only this README. What problem does the project solve? List two behaviors I can test and point me to the passages that describe them. Leave the files untouched and wait before starting a workflow.

[First sign-in](docs/manual/assets/tour/setup.mp4) · [Add a project](docs/manual/assets/tour/project.mp4) · [Ask Codex about a file](docs/manual/assets/tour/codex.mp4) · [Inspect an Antigravity file read](docs/manual/assets/tour/antigravity.mp4)

**Use trusted hosts and repositories.** Keep the default loopback binding. Agents can run commands and edit files, and some sessions have broad permissions by default. Git worktrees keep file changes separate. Processes retain their host permissions.

## From requirement to delivery

For our Python word counter, we use two acceptance criteria. Empty input should produce `0` and two words separated by repeated spaces should produce `2`. Limit changes to `src/counter.py` and `tests/test_counter.py`.

1. **Publish the requirement.** In the upper right of Chat, open **More chat actions → View requirements → Publish**. Paste the [sample PRD](docs/manual/getting-started/first-verified-delivery.en.md#1-publish-a-revision) and click **Publish revision**.
2. **Confirm the revision.** Read the source under **Reviews in this chat**. Choose **Confirm & match** and check the task ID and recommended route. Starting the workflow requires a separate approval.
3. **Review the plan.** Select **Preview Workflow** and check the scope, implementers, reviewers and acceptance criteria. If you see **Prepare execution plan**, open it to review the configuration changes and startup effects. Approve only the version you reviewed. Starting some plans commits changes to `zf.yaml` locally.
4. **Follow the run.** Open the matching entry in **Work items → Workflows**. Check **Execution graph** for progress, **Activity** for individual steps and **Inbox** for decisions that need your input.

**When should you hold off on approval?** In [this preview](docs/manual/assets/tour/workflow-preview.png), the PRD calls for code and tests, but the proposed scope covers only `docs/prd/`. We stopped before approval. In this situation, choose **Ask Agent to revise** and check the paths and acceptance criteria again.

**What actually shipped?** In a separate light PRD run, Codex delivered the counter. Only the two requested files changed. The delivered version passed three unit tests and four input/output checks. Open **Work items → Workflows → Completed** and select the run. Under **Artifacts**, check the [shipped commit and completion receipt](docs/manual/assets/tour/outcome-artifacts.png). Select **View loop timeline** to inspect verification and final review.

[![Loop shows development, verification and final review for the word counter. The inspector on the right shows the review event.](docs/manual/assets/tour/outcome-final.png)](docs/manual/assets/tour/outcome.mp4)

[Publish a PRD](docs/manual/assets/tour/prd.mp4) · [Review a plan](docs/manual/assets/tour/workflow.mp4) · [Inspect Work items](docs/manual/assets/tour/work-items.mp4) · [Verify the delivered commit](docs/manual/getting-started/first-verified-delivery.en.md#7-verify-the-delivered-commit)

## Dashboard tour

| Video | Try it in the Dashboard |
| --- | --- |
| [Assign a reviewer](docs/manual/assets/tour/assign.mp4) | Choose **Team → Assign → Review · Read only**. Check the reply and net file changes |
| [Parallel review](docs/manual/assets/tour/team.mp4) | Use **Team → New Swarm** to configure members, assignments and worktrees |
| [Link a channel](docs/manual/assets/tour/link.mp4) | Link a Team member to a channel, then [ask privately](docs/manual/assets/tour/follow.mp4) about an edge case |
| [Inspect a task](docs/manual/assets/tour/task.mp4) | Open a card in **Tasks** to see the acceptance criteria and handoff |
| [Investigate a delay](docs/manual/assets/tour/loop.mp4) | Check pending conditions in **Loop** and inspect the source event in **Traces** |
| [Recurring reports](docs/manual/assets/tour/automations.mp4) | Preview a template, schedule and time zone in **Automations** |

## FAQ

**Do I need a model account to try it?**

You can watch the videos, write a PRD by hand and review existing proposals before connecting an account. Agent replies and execution require access to the selected provider. Once the Dashboard detects an assistant, ask a [read-only question](docs/manual/01-quickstart.en.md#check-a-real-reply) to confirm the model responds.

**Why can I select an assistant in Chat but not in Team?**

Team currently supports Codex and Antigravity. Other assistants may be available in Chat. Follow the [Team guide](docs/manual/workflows/team.en.md) to check what the Dashboard host can use.

**Does a passing task mean the code was merged?**

Check the parent workflow and its delivery policy. Some routes produce a report, and some require separate approval for a local merge. To confirm a merge, check the target branch, shipped commit and completion receipt in **Artifacts**. See [delivery and merge approval](docs/manual/workflows/controlled-workflow-start.en.md).

## Architecture

The React Dashboard sends requests through FastAPI. Each project's `zf.yaml` defines roles, workflows and delivery policies. The kernel validates the approved plan version, dispatches agents to Git worktrees and uses check results to decide whether to deliver, request rework or wait for a human decision.

The workspace keeps project registrations and sign-in settings in `~/.zaofu` by default. Each project's `project.state_dir` identifies the directory containing events, task state, conversations and artifacts. Back up these records together. See [architecture and data flow](docs/manual/architecture.en.md).

## Documentation and community

[User manual](docs/manual/00-index.en.md) · [Installation and remote access](docs/manual/getting-started/install.en.md) · [Channels and requirements](docs/manual/workflows/channel-to-prd.en.md) · [Monitor workflows](docs/manual/06-web-observability-e2e.en.md) · [Recover a run](docs/manual/operations/recover-long-running-run.en.md)

<details>
<summary>Community</summary>

| Feishu group | Author on WeChat |
| --- | --- |
| <img src="assets/readme/zaofu-feishu-group.png" alt="ZaoFu Feishu group" width="200"> | <img src="assets/readme/zaofu-author-wechat.png" alt="Author on WeChat" width="200"> |

</details>

[Apache License 2.0](LICENSE) · [Disclaimer](DISCLAIMER.md) · [Changelog](CHANGELOG.md)
