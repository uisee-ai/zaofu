<h1 align="center">ZaoFu · 造父</h1>
<p align="center"><strong>Lead a team of coding agents from one conversation.</strong></p>
<p align="center"><b>English</b> · <a href="README.zh-CN.md">中文</a></p>

**ZaoFu is a self-hosted platform for building and verifying software with coding agents.**
Tell Main Agent what to change and how to check it. Invite reviewers, split work across Git worktrees, and ask another agent to verify the result. Return to the same work item across sessions to see what changed, which checks passed, and what the team delivered.

<p align="center">
  <a href="assets/readme/overview-en.mp4">Watch the 42-second demo</a> ·
  <a href="#quick-start">Try it locally</a> ·
  <a href="docs/manual/architecture.en.md">How delivery works</a>
</p>

> A user archives a note, then clicks **Undo** twice. How many copies come back?

[![Main Agent in ZaoFu. Play the walkthrough of the Undo feature.](assets/readme/main-agent.png)](assets/readme/overview-en.mp4)

<p align="center"><sub>Replay of a single Codex run with waiting time condensed.</sub></p>

## From a request to a verified change

| Question | What to do in ZaoFu | What to check |
| --- | --- | --- |
| When does Undo expire? | Attach `@README.md` in **Main Agent** and ask for the rule. | Undo works before 10 seconds. At exactly 10 seconds, the note stays archived. |
| What could go wrong? | In **Team**, ask one reviewer to check repeated clicks and another to check the timeout. | Ask for a test for each case. A second click must never create a duplicate. |
| What can the team edit? | Review the stages, file scope and delivery policy in **Work items → Workflows** before approving the run. | Only `src/notes.py` and `tests/test_notes.py` are in scope. |
| Did the fix work? | Have a separate agent verify the change. Compare attempts in **Loop**. | Undo should restore one copy in its original position and expire on time. |
| What reached the branch? | Open the **Completion receipt** in the workflow’s **Artifacts**. | A report-only run leaves the branch unchanged. If a code candidate has merged, match **Shipped commit** to the target branch’s history. |

### Keep longer projects moving

- **Organize the work.** Track the goal as a **Feature** and related problems as **Issues**. Use **Team → New Swarm** to group agents by question. Give each developer a separate worktree, a list of files they can edit and a test to run.
- **Pick up across sessions.** Check **Overview** for project status and **Tasks** for assignments. ZaoFu can retry eligible work within project limits. Open **Inbox** for pending decisions and **Traces** to investigate a stalled run.
- **Reuse a method.** Start a Main Agent message with `$` to search for skills. Use **Automations** to schedule recurring work under the project’s permissions.

## Choose an assistant and a workspace

Main Agent supports **Codex, Claude Code, Antigravity, Qoder and DeepSeek Harness (DSH)** for chat. Model access depends on the installed CLI and your account. Team and browser tools currently require Codex or Antigravity.

| Workspace | How to get started |
| --- | --- |
| Standalone | Run ZaoFu locally without a Controller account using the commands below. |
| Managed local node | Use `observed` mode to enroll with your organization’s Controller and report telemetry for authorized projects. |
| Cloud | Request a workspace in the Controller portal. The Controller provisions it after approval. |

## Quick start

Use a regular account on Linux or macOS with Bash, Git, Python 3, curl, tar, tmux and internet access. The project runs on Python 3.11 or later.

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

Keep the default loopback address. When the installer prints `Dashboard ready`, open the [local Dashboard](http://127.0.0.1:8001/).
A fresh standalone workspace uses `zaofu` for both username and password. Change the password immediately under **Settings → Security → Password**.

1. Use the account that runs the Dashboard to install and sign in to your coding assistant’s CLI. Confirm that ZaoFu detects it in **Settings → Providers**.
2. Select **Add Project**, enter the absolute path to a trusted test repository on the host, then choose **Inspect → Open**. If prompted, **Initialize & Open** can add configuration, role instructions and Git hooks.
3. In a project with a README, open **Chat**, choose a model and select **Plan**. Type `@READ`, select `README.md` and ask Main Agent a question.

> How do I start this project and run its tests? Point to the relevant lines in the README. Flag any missing instructions and leave the files unchanged.

Check the answer against the file and confirm that the conversation made no edits. Then [follow the Undo tutorial](docs/manual/quickstart.en.md) to run the full workflow in a sample repository.

Agents can run commands, edit files and use model quota. Git worktrees separate file changes. Agent processes retain their host permissions.

[Issues](https://github.com/uisee-ai/zaofu/issues) · [Changelog](CHANGELOG.md) · [Apache 2.0](LICENSE) · [Disclaimer](DISCLAIMER.md)
