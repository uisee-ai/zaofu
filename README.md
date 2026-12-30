<h1 align="center">ZaoFu · 造父</h1>
<p align="center"><strong>Lead a team of coding agents from one conversation.</strong></p>
<p align="center"><b>English</b> · <a href="README.zh-CN.md">中文</a></p>

**ZaoFu is a self-hosted platform for building and verifying software with coding agents.**
Tell Main Agent what to change and how to check it. Invite reviewers, split work across Git worktrees, and ask another agent to verify the result. Return to the same work item across sessions to see what changed, which checks passed, and what the team delivered.

<p align="center">
  <a href="https://htmlpreview.github.io/?https://github.com/uisee-ai/zaofu/blob/dev_nightly_1225/assets/readme/watch.html">▶ Play the full demo (1:24)</a> ·
  <a href="#quick-start">Try it locally</a> ·
  <a href="docs/manual/architecture.en.md">How delivery works</a>
</p>

## From one prompt to an interactive Three.js simulation

The road is wet. You’re traveling at 60 km/h when the car 18 meters ahead brakes hard. **Can your car still stop in time if it detects the danger 200 milliseconds later?**

[![Preview of ZaoFu building the AERIS braking simulation. Open the full video.](assets/readme/aeris-preview.gif)](https://htmlpreview.github.io/?https://github.com/uisee-ai/zaofu/blob/dev_nightly_1225/assets/readme/watch.html)

<p align="center"><sub>Mandarin narration · Chinese subtitles · 1080p · <a href="assets/readme/zaofu-threejs.mp4?raw=1">Download video (MP4, 19.46 MB)</a></sub></p>

Describe the scenario in **Main Agent** and ask for a web app with adjustable parameters, camera controls and a timeline. Main Agent builds the interactive page using the project’s existing 3D scene and vehicle dynamics library. Review the code, approve the write, then open the app and test the result yourself.

| Time | What you’ll see |
| --- | --- |
| 00:00 | Start in Chat, check progress in Overview, handle requests in Inbox and track assignments in Tasks and Work Items. |
| 00:20 | Group agents by topic in Channels. Explore roles in Team and configure parallel development and independent review in Swarm. |
| 00:37 | Enter the prompt, see which skills the agent reads, review the code and approve the write. The video condenses a 10-minute, 37-second run. |
| 00:54 | Open AERIS, follow the car, switch to an overhead view and rerun the simulation with only the perception delay changed. |

With a **630 ms** delay, the cars stop **2.88 m** apart. At **830 ms**, they make contact **6.27 seconds** into the simulation. These results come from a fictional scenario and do not predict real vehicle performance.

### Keep longer projects moving

- **Split the work.** Track the goal as a **Feature** and related problems as **Issues**. Give each developer a separate Git worktree, a list of files they can edit and a test to run.
- **Pick up across sessions.** Schedule recurring checks in **Automations**, compare attempts in **Loops** and investigate stalled work in **Traces**.
- **Verify delivery.** Open the work item’s workflow to inspect changes, test results and artifacts. Report-only delivery leaves the target branch unchanged. For a merged change, match the shipped commit to the target branch’s history.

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
