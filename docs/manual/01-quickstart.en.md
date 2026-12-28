# From first sign-in to project chat

[简体中文](01-quickstart.md) · [Manual](00-index.en.md) · [Installation and remote access](getting-started/install.en.md) · [Videos](showcases/README.en.md)

Installation was checked on a fresh Ubuntu host. The assistant examples use a separate local workspace and the English Dashboard. Change the language in **Settings → Language**. Already have a project? Go to [Read a project with the Main Agent](#read-a-project-with-the-main-agent).

## First sign-in

1. [Install ZaoFu](getting-started/install.en.md) and open the address printed by the installer. A new standalone workspace uses `zaofu` for both fields.
2. In **Choose a coding assistant**, pick an assistant detected on the Dashboard host. **Mixed team** requires two. You can start with just one.
3. Select **Continue →**, review tmux in **Environment check** and choose **Enter workspace**. If you used **Skip all**, check assistants later in **Settings → Providers**.
4. Open **Settings → Security → Password**. Enter the current password and the new password twice, select **Update password** and sign back in. Do this before adding a project.

[![The wizard shows one detected assistant](assets/tour/setup-assistant.png)](assets/tour/setup.mp4)

[Watch setup](assets/tour/setup.mp4) · [See the password form](assets/tour/setup-security.png)

## Add a project

Choose a trusted Git repository with at least one commit on the Dashboard host. To reproduce the recordings, use a separate test repository and save the following as its `README.md` in your editor. Commit it before adding the project.

```markdown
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
```

Select **Add Project**. Enter the repository’s absolute path on the server in **Server project path** and select **Inspect**. The project selector at the top left lets you add or switch projects.

| Inspection result | Next step |
| --- | --- |
| No `zf.yaml` | Check the name, select **Python**, optionally add a brief, confirm the **Primary provider** (Codex in the recording) and choose **Initialize & Open**. |
| Configuration present, state missing | Check the project identity and state directory before initializing state. |
| Ready to register or already registered | Follow the **Register** or **Open** action to keep the current configuration. |
| **Blocked** or locked | Expand the diagnostics. Check the server path, permissions, Git and session write access. |

[![Inspect shows the project path, configuration, stack and coding assistant](assets/tour/project-inspect.png)](assets/tour/project.mp4)

Initialization opens **Overview**. Review any configuration, agent instructions, Skills and Git hooks in your editor’s source control view. Keep runtime data under `project.state_dir` in `zf.yaml` out of version control. Zero tasks is expected at this point.

## Read a project with the Main Agent

1. Open **Chat** in the sidebar. Check the project name and branch. **New chat** creates another conversation. Review cards stay in their original thread.
2. Open the permissions menu next to the composer. Start with **Plan** for read-only analysis. **Ask** permits writes to designated paths subject to project controls. **Full Access** allows commands and edits in this project. Check the worktree first. Other directories require a separate grant.
3. Click **@ Files** or type `@READ` and select `@README.md`. **/ Commands** lists available commands. Check the assistant, model and reasoning effort in the model picker.
4. Once the provider is signed in, enter this prompt and choose **Send message**. Check that the assistant returns two concrete cases. Your own message and **Thinking** only show that the request was submitted.

> Use @README.md to plan a Python word counter for standard input. Give two acceptance tests covering empty input and repeated spaces. Do not edit files or start a workflow.

[![The Chat permissions menu includes Plan, Ask and Full Access](assets/tour/chat-permissions.png)](assets/tour/chat.mp4)

[Project chat](assets/tour/project-chat.png) · [File picker](assets/tour/chat-files.png) · [Watch prompt preparation](assets/tour/chat.mp4)

## Check a real reply

Check the examples against an actual reply before authorizing edits. The recordings use assistants signed in on a local Dashboard host. Available models vary by account.

### Codex

In a new chat, open the model picker, choose **Codex**, select a model and effort, then confirm **Plan**. Attach `@README.md` and send “List the first two acceptance examples and their output in two short English lines. Read only.” The answer should map empty input to `0` and `red  blue   green` to `3`. Compare the changes in your editor before and after this read-only turn. The files created by initialization should be unchanged.

[![Codex returns the first two expected counts in project chat](assets/tour/codex-answer.png)](assets/tour/codex.mp4)

[See the model picker](assets/tour/codex-picker.png) · [Watch the question and response](assets/tour/codex.mp4)

### Antigravity

Choose **Antigravity** and a model available to your account. In **Plan**, ask “Read README.md only. Which separators does the last example test? Give the expected count.” Open **Conversations**, select the thread, expand **Worked for …**, then click **File README.md**. Compare the file with the answer. A tab, a newline and repeated spaces separate four words.

[![Antigravity file activity expanded next to the answer in Whitespace review](assets/tour/antigravity-file.png)](assets/tour/antigravity.mp4)

[Watch the saved answer and file activity](assets/tour/antigravity.mp4) · [Find the thread](assets/tour/antigravity-threads.png)

The recorded `Whitespace review` turn used the authenticated Main Agent `chat-orchestrator` action with `antigravity-headless`, `gemini-3.8-flash-medium` and `read_only`. The recording starts when reopening that conversation. The model shown beside the composer applies to the **next** message. In this case the picker offered Neon, which the account rejected.

If the service returns `401`, sign in to the assistant again as the user running the Dashboard. On `403`, check the model entitlement and try an available model. The picker can display a fallback list if the [model query](../../src/zf/web/main_bot_runtime.py) times out.

## Continue

- [Write a PRD by hand](workflows/quick-search.en.md) and review its launch plan before running anything.
- [Assign a reviewer](workflows/team.en.md) or [discuss the result in a channel](workflows/channel-to-prd.en.md).
- [Connect an existing project](20-project-bootstrap-workflow-ignition.en.md) or [follow work in Loop](06-web-observability-e2e.en.md).
