# From first sign-in to project chat

[简体中文](01-quickstart.md) · [Manual](00-index.en.md) · [Installation and remote access](getting-started/install.en.md) · [Videos](showcases/README.en.md)

This walkthrough uses an Ubuntu host and the English Dashboard. Change the language in **Settings → Language**. Already have a project? Go to [Read a project with the Main Agent](#read-a-project-with-the-main-agent).

## First sign-in

1. [Install ZaoFu](getting-started/install.en.md) and open the address printed by the installer. A new standalone workspace uses `zaofu` for both fields.
2. In **Choose a coding assistant**, choose an assistant marked **CLI detected**. One assistant is enough. **Mixed team** requires a second CLI. The list reflects the server's `PATH`.
3. Select **Continue →**, review tmux in **Environment check** and choose **Enter workspace**. If you used **Skip all**, check assistants later in **Settings → Providers**.
4. Open **Settings → Security → Password**. Enter the current password and the new password twice, select **Update password** and sign back in. Do this before adding a project.

[![The wizard shows one detected assistant](assets/tour/setup-assistant.png)](assets/tour/setup.mp4)

[Watch setup](assets/tour/setup.mp4) · [See the password form](assets/tour/setup-security.png)

## Add a project

Choose a test repository with a Git commit on **the machine running the Dashboard**. To create a new example, first configure a Git author and choose an unused directory.

```bash
mkdir -p "$HOME/zf-lab" &&
mkdir "$HOME/zf-lab/word-count" &&
cd "$HOME/zf-lab/word-count" &&
git init -b main &&
printf '# Word counter\n\nCount words from standard input.\n' > README.md &&
git add -- README.md &&
git commit -m "docs: describe the word counter" -- README.md &&
pwd
```

Select **Add Project**. Paste the output of `pwd` into **Server project path** and select **Inspect**. Use the project selector at the top left to switch projects or add another. The recording uses a separate temporary directory.

| Inspection result | Next step |
| --- | --- |
| No `zf.yaml` | Check the name, select **Python**, optionally add a brief, confirm the **Primary provider** and choose **Initialize & Open**. |
| Configuration present, state missing | Check the project identity and state directory before initializing state. |
| Ready to register or already registered | Follow the **Register** or **Open** action to keep the current configuration. |
| **Blocked** or locked | Expand the diagnostics. Check the server path, permissions, Git and session write access. |

[![Inspect shows the project path, configuration, stack and coding assistant](assets/tour/project-inspect.png)](assets/tour/project.mp4)

Initialization opens **Overview**. ZaoFu may add configuration, agent instructions, Skills and a Git hook. Run `git status --short` and `zf validate` in the project. Review the generated files and stage source files individually, excluding runtime data under `project.state_dir` in `zf.yaml`. Zero tasks is expected at this point.

## Read a project with the Main Agent

1. Open **Chat** in the sidebar. Check the project name and branch. **New chat** creates another conversation. Review cards stay in their original thread.
2. Open the permissions menu next to the composer. Start with **Plan** for read-only analysis. **Ask** permits writes to designated paths subject to project controls. **Full Access** allows commands and edits in this project. Check the worktree first. Other directories require a separate grant.
3. Click **@ Files** or type `@READ` and select `@README.md`. **/ Commands** lists available commands. Check the assistant, model and reasoning effort in the model picker.
4. Once the provider is signed in, enter this prompt and choose **Send message**. Check that the assistant returns two concrete cases. Your own message and **Thinking** only show that the request was submitted.

> Use @README.md to plan a Python word counter for standard input. Give two acceptance tests covering empty input and repeated spaces. Do not edit files or start a workflow.

[![The Chat permissions menu includes Plan, Ask and Full Access](assets/tour/chat-permissions.png)](assets/tour/chat.mp4)

[Project chat](assets/tour/project-chat.png) · [File picker](assets/tour/chat-files.png) · [Watch prompt preparation](assets/tour/chat.mp4)

The video stops before sending. The host detected Claude Code, but a live request returned `401`. If you see this, sign in again as the same user on the same machine, then retry a short read-only prompt. A `bwrap: loopback` error requires a separate [project isolation check](getting-started/install.en.md).

## Choose the next step

- If you have a requirement or no working model account yet, [write a PRD and prepare a proposal](getting-started/first-verified-delivery.en.md).
- [Create a Channel](workflows/channel-to-prd.en.md) to agree on scope. Use [Team and Swarm](workflows/team.en.md) to divide work between agents.
- To check existing work, see [Work items and Loop](06-web-observability-e2e.en.md). Open [Web Terminal](24-web-terminal.en.md) for the native CLI.
- For a CLI walkthrough, [preview a route in a separate repository](../../README.md#preview-a-workflow) and review [project setup and start options](20-project-bootstrap-workflow-ignition.en.md).
