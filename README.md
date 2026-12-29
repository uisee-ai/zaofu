<h1 align="center">ZaoFu · 造父</h1>
<p align="center"><strong>One Agent. An Entire Engineering Team.</strong></p>
<p align="center">
  <b>English</b> · <a href="README.zh-CN.md">中文</a> ·
  <a href="docs/manual/quickstart.en.md">Quickstart</a> ·
  <a href="docs/manual/architecture.en.md">Architecture</a>
</p>

[![Main Agent in ZaoFu. Play the demo of a simulated car yielding to a pedestrian in Shanghai.](assets/readme/main-agent.png)](assets/readme/overview.mp4)

<p align="center"><a href="assets/readme/overview.mp4">▶ Watch Main Agent and Swarm work on a Shanghai driving simulation · 60 seconds</a><br>
<sub>Chinese and English subtitles · Recorded with Codex · Wait times shortened</sub></p>

**ZaoFu is a self-hosted framework for building software with a team of coding agents.**
Start a conversation about your repository, bring in reviewers, and decide which files the team can change.
Follow the work through implementation and independent verification to the exact commit delivered to your branch.

## How the team works

In the Quickstart example, a notes app lets people undo an archive action. What happens if someone clicks **Undo** twice?

| In ZaoFu | What you can do |
| --- | --- |
| **Main Agent** | Attach `@README.md` and ask how long Undo should stay available. |
| **Team** | Have two reviewers check double clicks and timeouts in parallel. Give writers separate Git worktrees when they need to edit files. |
| **Workflows** | Check the proposed stages, file scope and delivery policy before approving the run. |
| **Loop** | See who implemented the change, who verified it and what happened on each retry. Check the shipped commit in **Artifacts**. |
| **Self-hosting** | Run the Dashboard alongside your repositories and configure providers such as Codex, Claude Code or Antigravity on your host. |

## Quick start

Use a regular account on Linux or macOS with Bash, Git, Python 3, curl, tar, tmux and internet access.

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

When the installer prints `Dashboard ready`, open the [local Dashboard](http://127.0.0.1:8001/).
A fresh standalone workspace uses `zaofu` as both username and password. Change the password immediately under **Settings → Security → Password**.

Keep the default loopback address and start with a trusted test repository. Agents can run commands, edit files and use model quota.
Git worktrees separate file changes. Processes retain their host permissions.

## Documentation

- [Quickstart](docs/manual/quickstart.en.md) — Connect a repository and reproduce the Undo example.
- [Architecture](docs/manual/architecture.en.md) — Follow a requirement through planning, dispatch, verification and recovery.

[Issues](https://github.com/uisee-ai/zaofu/issues) · [Changelog](CHANGELOG.md) · [Apache 2.0](LICENSE) · [Disclaimer](DISCLAIMER.md)
