# From an existing repository to a first workflow

[简体中文](20-project-bootstrap-workflow-ignition.md) · [Manual](00-index.en.md) · [First sign-in](01-quickstart.en.md)

A new project can show zero tasks in **Overview**. You can already discuss code with Main Agent. Start a workflow for a specific requirement when you need independent verification, parallel assignments or a delivery record.

## Inspect the repository

Pick a Git repository you have permission to use. For a first trial, use a separate test repository with an initial commit and a clean baseline. The path, assistant accounts and permissions belong to the Dashboard host, including for remote connections.

Choose **Add Project** in the project selector. Enter **Server project path**, select **Inspect** and check the returned path against the intended repository. Follow the action offered by the Dashboard.

[![Inspect a repository and check its stack and assistant](assets/tour/project-inspect.png)](assets/tour/project.mp4)

| State | What to check |
| --- | --- |
| Initialization needed | Review the name, stack and **Primary provider**. Optionally add a brief. Allow for configuration files and Git hooks before selecting **Initialize & Open**. |
| `zf.yaml` found but state missing | Check `project.state_dir`, mounts and permissions. Locate the original state directory first for an existing project. |
| Ready to register or open | Use **Register** or **Open** to keep the current configuration and roles. |
| **Blocked** | Expand the diagnostics. Check the path, Git state, file permissions and session write access. |

Check **Overview** and inspect changes to configuration, roles, Skills and Git hooks in your editor. Verify the branch and worktree in **Chat**. Try a [read-only file question](01-quickstart.en.md#check-a-real-reply) before granting write access.

## Turn a requirement into a workflow

| Starting point | Next step |
| --- | --- |
| Discussion | Collect feedback in a [channel](workflows/channel-to-prd.en.md). Write down the objective, allowed files and testable acceptance criteria. |
| A PRD | Publish a revision under **Chat → More chat actions → View requirements**. Review it, select **Confirm & match** and keep the linked task ID. |
| A task | Choose an available route and select **Preview Workflow** to review roles and checks. Select **Prepare execution plan**. |
| A pending plan | Find the task in **Work items → Workflows** and [review the launch impact and delivery policy](workflows/controlled-workflow-start.en.md). After approval, check the run ID and actual attempts. |

One project can have several requests. A **Request** records the intended work. A **Run** records execution. You can keep a discussion and an approved requirement for later without starting work.

## When no route fits

Available routes depend on the project's workflows, roles, assistants and required inputs. A draft configuration may have no eligible route. Check the [project configuration](02-zf-yaml-control-plane.en.md) and confirmed requirements revision, then match again.

If the project offers **Research first**, use it to investigate compatibility or existing options. Read the findings, evidence and open questions before deciding whether to update the PRD and authorize implementation.

[Try the quick search exercise](workflows/quick-search.en.md) · [Follow a run in Loop](06-web-observability-e2e.en.md) · [Verify delivery](getting-started/first-verified-delivery.en.md)
