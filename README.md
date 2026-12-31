<h1 align="center"><img src="assets/readme/zaofu.svg" width="100%" alt="ZaoFu · 造父"></h1>

<p align="center">
  <strong>From idea to verified delivery.</strong><br>
  Your AI engineering team, running&nbsp;locally.
</p>

<p align="center">
  <img src="assets/readme/badges.svg" width="564" alt="Apache 2.0 · Python 3.11+ · Linux · macOS · Local Standalone">
</p>

<p align="center">
  <b>English</b> · <a href="README.zh-CN.md">中文</a> ·
  <a href="#run-locally">Start</a> ·
  <a href="docs/manual/architecture.en.md">Architecture</a>
</p>

<div align="center">

[![Main Agent builds an interactive web app in ZaoFu. AERIS replays a braking scenario on a wet road. Play the full demo.](assets/readme/aeris-preview.gif)](https://htmlpreview.github.io/?https://github.com/uisee-ai/zaofu/blob/dev_nightly_1225/assets/readme/watch.html)

<a href="https://htmlpreview.github.io/?https://github.com/uisee-ai/zaofu/blob/dev_nightly_1225/assets/readme/watch.html"><strong>▶ From chat to simulation · 1:24</strong></a><br>
<sub>Mandarin · Chinese subtitles · <a href="assets/readme/zaofu-threejs.mp4?raw=1">1080p MP4</a></sub>

</div>

**What difference does 200 ms make?** Main Agent built this interactive braking simulation with Three.js. At a detection delay of 630 ms, the cars stop 2.88 m apart. At 830 ms, they collide.

## How ZaoFu works

In ZaoFu, you can ask Main Agent to make a small change directly in chat. To test a range of following distances, you could have one agent build the controls, another write the tests and a third independently check that the results agree.

<img src="assets/readme/workflow.svg" width="100%" alt="Plan with Main Agent, split the work across agents with Swarm, then independently review the combined changes before delivery.">

- **Main Agent** — Reference files with `@`, describe the expected behavior and review edits in chat.
- **Swarm** — Use `/assign` for a review or `/swarm` for a group task. Swarm starts read-only. Parallel edits need a separate Git worktree per writer.
- **Workflow** — Check file scope, test commands and merge policy before starting a run.
- **Loop** — Return to the same work item across sessions to see which checks failed and whether a fix passed.
- **Traces** — Follow the events in a run to pinpoint where a task stopped.
- **Local Standalone** — Run the Dashboard on your machine with your own Git repositories and coding assistants.

## Run locally

Use a regular account on Linux or macOS with Bash, Git, Python 3.11 or later, curl, tar, tmux and internet access.

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

When you see `Dashboard ready`, open the [local Dashboard](http://127.0.0.1:8001/). A fresh workspace uses `zaofu` for both username and password. **Change the password immediately under Settings → Security → Password and keep the default loopback address.**

<details>
<summary><strong>Connect a coding assistant and try a read-only chat</strong></summary>

1. Install and sign in to your assistant’s CLI as the user running the Dashboard. Check **Settings → Providers** to confirm ZaoFu detects it. Chat supports Codex, Claude Code, Antigravity, Qoder and DeepSeek Harness (DSH). Subagents, Swarm and browser tools require Codex or Antigravity.
2. Use **Add Project** to open a trusted local repository with a README. Check file scope before allowing edits. Agents can run commands and edit files with your account’s permissions. They also use model quota.
3. In chat, choose **Plan**, type `@READ` and select `README.md`. Try the prompt below and check the answer against the file.

> How do I start this project and run its tests? Cite the relevant lines in the README. Flag any missing instructions and leave the files unchanged.

</details>

## Documentation

- [Quickstart](docs/manual/quickstart.en.md) — Add Undo to a notes app and verify that clicking twice restores just one copy.
- [Architecture](docs/manual/architecture.en.md) — See how ZaoFu schedules work, records test results and tracks delivery.

[Issues](https://github.com/uisee-ai/zaofu/issues) · [Changelog](CHANGELOG.md) · [Apache 2.0](LICENSE) · [Disclaimer](DISCLAIMER.md)
