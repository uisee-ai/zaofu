<h1 align="center">ZaoFu · 造父</h1>
<p align="center"><strong>One conversation. A team of coding agents.</strong></p>
<p align="center">
  <b>English</b> · <a href="README.zh-CN.md">中文</a> ·
  <a href="#run-locally">Run locally</a> ·
  <a href="docs/manual/architecture.en.md">Architecture</a>
</p>

<div align="center">

[![Main Agent receives a request in ZaoFu, then AERIS replays a braking scenario on a wet road. Play the full demo.](assets/readme/aeris-preview.gif)](https://htmlpreview.github.io/?https://github.com/uisee-ai/zaofu/blob/dev_nightly_1225/assets/readme/watch.html)

<a href="https://htmlpreview.github.io/?https://github.com/uisee-ai/zaofu/blob/dev_nightly_1225/assets/readme/watch.html"><strong>▶ From chat to simulation · 1:24</strong></a><br>
<sub>Mandarin narration · Chinese subtitles · <a href="assets/readme/zaofu-threejs.mp4?raw=1">Download MP4 · 1080p</a></sub>

</div>

**ZaoFu runs a team of coding agents on your machine.** Open a local Git repository in your browser and tell **Main Agent** what you want to change. It uses the coding assistants you’ve installed to read code and propose edits. You can bring in other agents to build and verify the change.

**What happens if a car detects sudden braking 200 ms later?** In the demo, Main Agent turns an existing Three.js scene and vehicle dynamics model into an interactive web app. With a 630 ms detection delay, the simulated cars stop 2.88 m apart. Replay the same scene with just the delay set to 830 ms and they collide.

## Two ways to work

| Main Agent | Swarm |
| --- | --- |
| **Build a prototype.** Make the detection delay adjustable in the braking simulation, as shown in the demo. | **Extend the prototype.** To compare different following distances, have one agent build the controls and another write batch tests. |
| Reference project files with `@`, describe the expected behavior and review the proposed edits in chat. | Use `/assign` to request a review or `/swarm` to start a group task. Swarm starts in read-only mode. For edits, give each writer a separate Git worktree, file scope and tests. |
| Adjust the delay and replay the scene to check the result. | Ask an independent verifier to run the combined version and compare the displayed results with the tests. |

For work that spans several stages, review the **workflow** plan, file scope and merge policy before starting. You can return to the same work item in another session and inspect failed checks and retries in **Loop** and **Traces**.

## Run locally

Use a regular account on Linux or macOS with Bash, Git, Python 3.11 or later, curl, tar, tmux and internet access.

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

1. **Sign in.** Keep the default loopback address. When you see `Dashboard ready`, open [127.0.0.1:8001](http://127.0.0.1:8001/). A fresh workspace uses `zaofu` for both username and password. Change the password immediately under **Settings → Security → Password**.
2. **Connect an assistant.** Install and sign in to its CLI as the user running the Dashboard. Check **Settings → Providers** to confirm ZaoFu detects it. Main Agent supports Codex, Claude Code, Antigravity, Qoder and DeepSeek Harness (DSH) for chat. Subagents, Swarm and browser tools require Codex or Antigravity.
3. **Try a read-only chat.** Use **Add Project** to open a trusted local repository with a README. In chat, choose **Plan**, type `@READ`, select `README.md` and ask the following question.

> How do I start this project and run its tests? Cite the relevant lines in the README. Flag any missing instructions and leave the files unchanged.

Check the answer against the README. Before allowing edits, review the file scope. Agents can run commands and edit files with your account’s permissions. They also use model quota.

## Documentation

- [Quickstart](docs/manual/quickstart.en.md) — Add Undo to a notes app and verify that clicking twice restores just one copy.
- [Architecture](docs/manual/architecture.en.md) — See how ZaoFu schedules work, records test results and tracks delivery.

[Issues](https://github.com/uisee-ai/zaofu/issues) · [Changelog](CHANGELOG.md) · [Apache 2.0](LICENSE) · [Disclaimer](DISCLAIMER.md)
