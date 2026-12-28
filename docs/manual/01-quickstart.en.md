# From first sign-in to project chat

[简体中文](01-quickstart.md) · [Manual](00-index.en.md) · [Installation and remote access](getting-started/install.en.md) · [Videos](showcases/README.en.md)

Installation was checked on a fresh Ubuntu host. The assistant examples use a separate local workspace and the English Dashboard. Change the language in **Settings → Language**. Already have a project? Go to [Read a project with the Main Agent](#read-a-project-with-the-main-agent).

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
cat > README.md <<'EOF' &&
# Word count

Count words in standard input. A word is a run of non-whitespace characters.
Write the count as a decimal integer on a line of its own. Do not print a prompt.

## Acceptance examples

| Input | Output |
|---|---|
| empty | 0 |
| `red  blue   green` | 3 |
| `sun\tmoon\nstar  sky` | 4 |

Use Python 3 and the standard library. The entry point will be `src/counter.py`.
EOF
git add -- README.md &&
git commit -m "docs: describe the word counter" -- README.md &&
pwd
```

Select **Add Project**. Paste the output of `pwd` into **Server project path** and select **Inspect**. Use the project selector at the top left to switch projects or add another. The recording uses a separate temporary directory.

| Inspection result | Next step |
| --- | --- |
| No `zf.yaml` | Check the name, select **Python**, optionally add a brief, confirm the **Primary provider** (Codex in the recording) and choose **Initialize & Open**. |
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

## Check a real reply

Use the examples in the README above to check a provider before authorizing any writes. The two recordings use a local Dashboard with signed-in CLIs. Model availability varies by account.

### Codex

In a new chat, open the model picker, choose **Codex**, select a model and effort, then confirm **Plan**. Attach `@README.md` and send “List the first two acceptance examples and their output in two short English lines. Read only.” The answer should map empty input to `0` and `red  blue   green` to `3`. Compare `git status --short` before and after this read-only turn. The files created by initialization should be unchanged.

[![Codex returns the first two expected counts in project chat](assets/tour/codex-answer.png)](assets/tour/codex.mp4)

[See the model picker](assets/tour/codex-picker.png) · [Watch the question and response](assets/tour/codex.mp4)

### Antigravity

Choose **Antigravity** and a model available to your account. In **Plan**, ask “Read README.md only. Which separators does the last example test? Give the expected count.” Open **Conversations**, select the thread, expand **Worked for …**, then click **File README.md**. Compare the file with the answer. A tab, a newline and repeated spaces separate four words.

[![Antigravity file activity expanded next to the answer in Whitespace review](assets/tour/antigravity-file.png)](assets/tour/antigravity.mp4)

[Watch the saved answer and file activity](assets/tour/antigravity.mp4) · [Find the thread](assets/tour/antigravity-threads.png)

The recorded `Whitespace review` turn used the authenticated Main Agent `chat-orchestrator` action with `antigravity-headless`, `gemini-3.8-flash-medium` and `read_only`. The recording starts when reopening that conversation. The model shown beside the composer applies to the **next** message. In this case the picker offered Neon, which the account rejected.

If a model is missing or returns `403`, run `agy models` on the Dashboard host. A [slow model query](../../src/zf/web/main_bot_runtime.py) can leave the picker showing a fallback list. Try a model your account can actually use. This separate CLI check will consume quota. Run it from the example repository and substitute an available ID.

```bash
agy --mode plan --model gemini-3.8-flash-medium \
  --print 'Read only README.md and report the three expected counts. One short line. No changes.'
```

For `401`, sign in again as the user running the Dashboard. For `bwrap: loopback`, check [project command isolation](getting-started/install.en.md).

## Choose the next step

- If you have a requirement or no working model account yet, [write a PRD and prepare a proposal](getting-started/first-verified-delivery.en.md).
- [Create a Channel](workflows/channel-to-prd.en.md) to agree on scope. Use [Team and Swarm](workflows/team.en.md) to divide work between agents.
- To check existing work, see [Work items and Loop](06-web-observability-e2e.en.md). Open [Web Terminal](24-web-terminal.en.md) for the native CLI.
- For a CLI walkthrough, [preview a route in a separate repository](../../README.md#preview-a-workflow) and review [project setup and start options](20-project-bootstrap-workflow-ignition.en.md).
