# ZaoFu / 造父

[简体中文](README.zh-CN.md) · [User manual](docs/manual/00-index.en.md) · [Video walkthroughs](docs/manual/showcases/README.en.md) · [Install](#install) · [CLI walkthrough](#preview-a-workflow) · [Run](#run-and-inspect-work) · [Dashboard](#use-the-dashboard) · [Architecture](#architecture) · [Manage installation](#manage-the-installation) · [Development](#development)

ZaoFu coordinates coding agents on a Git project. Give it a requirement, a bug
report or a migration goal. Review the proposed work, let agents implement and
verify changes in separate worktrees, then inspect the candidate commit and the
checks that ran against it.

Use the **Dashboard** to discuss a requirement and approve a plan, or the **`zf` CLI**
to preview a route from a file. You can try the [word counter example](#preview-a-workflow)
without signing in to a model provider.

## Install

Start from a ZaoFu source checkout on Linux or macOS. The commands below use the
branch with the features described here. If you already have the checkout, start
at its root. Keep it separate from the project you want agents to work on.

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
```

Choose one installation path. Both provide the `zf` command.

### Local Dashboard and CLI

Run as your normal user with Bash, Python 3, Git, curl, tar and tmux on `PATH`.
The Python package requires **Python 3.11+**. The installer uses an available
compatible interpreter or lets uv provision one.

```bash
./install.sh --mode standalone
source .venv/bin/activate
zf --version
curl -fsS http://127.0.0.1:8001/readyz
```

[install.sh](install.sh) sets up uv, Node.js 22 and Herdr for Web Terminal
when needed, installs locked Python dependencies, builds the React UI and
starts the Dashboard in tmux. Expect `{"ok":true}` from `/readyz`. Keep the
checkout in place. The installer links `~/.local/bin/zf` to its virtual
environment when the name is free.

Open [http://127.0.0.1:8001/](http://127.0.0.1:8001/). On a fresh standalone
installation the username and password are both `zaofu`. Complete or skip the
[setup wizard](docs/manual/01-quickstart.en.md). **Change the password
immediately in Settings → Security → Password.** Keep the listener on loopback.
A writable session can control a terminal. Existing installations may retain a
token or passcode.

### CLI for development

To try the CLI without building the UI, install Git, uv and Python 3.11+.
The `dev` extra includes `httpx`, which the CLI imports at startup.

```bash
uv sync --locked --extra dev
source .venv/bin/activate
zf --version
```

## Preview a workflow

Keep the virtual environment active. This example creates a temporary Python
project, makes its first local Git commit and leaves it out of the workspace
registry. Run the remaining steps in the same shell.

```bash
demo="$(mktemp -d "${TMPDIR:-/tmp}/zf-counter-XXXXXX")"
zf project init --root "${demo:?}" --name counter --create --git-init \
  --stack python --backend codex --no-workspace-register
cd "$demo"
zf validate
zf workflow inspect
```

`zf validate` checks the project configuration. `zf workflow inspect` shows roles,
stages and diagnostics. Review any `WARN` entries and resolve `STOP` entries
before starting work. Neither command proves that a provider is signed in.

Write a small product requirements document (PRD) with two observable outcomes.

```bash
cat > counter.md <<'PRD'
# Count words on stdin
AC-1: python3 src/counter.py prints the number of whitespace-separated words.
AC-2: Empty input prints 0. Test both cases in tests/test_counter.py.
PRD

zf workflow run --kind prd --from counter.md \
  --scope src/counter.py --scope tests/test_counter.py \
  --verification "python3 -m unittest discover -s tests" --format json
```

Look for `"status": "preview"`, `"task_id": "PRD-COUNTER"`, a PRD `route_id` and
`acceptance_ids` containing `AC-1` and `AC-2`. The route lists the stages and roles.
For a new task this checks route selection only. No task or run has been created.
Keep `--from` files inside the project.

### Use an existing repository

Start on a named Git branch with a commit. Run `zf profile detect` at the target
root to inspect the stack. Then choose the step that fits the repository.

| Current state | Next step |
| --- | --- |
| No `zf.yaml` | Run `zf project init --name my-app --backend codex --workspace-register` with your project name. The default `multi` config includes Issue, PRD and Refactor routes. |
| `zf.yaml` exists, runtime state is missing | Run `zf init --workspace-register` to initialize state from that configuration. |
| Already initialized | Run `zf status` and `zf workflow inspect`. Use **Add/Open Project** in the Dashboard to register or reopen it. |

For a dedicated flow, pass `--kind issue --tier light` or `--kind prd --tier standard`
to `zf project init` when creating the configuration. Check the
[controller selection](src/zf/cli/project_controller.py) and the resulting
`deliveryPolicy`. The [Issue Light template](zf-issue-v5.2.yaml) uses
`report_only`. The [standard PRD template](zf-prd-v5.yaml) uses `ship_candidate`.

Initialization can add skills, update `AGENTS.md` and `CLAUDE.md`, and install a
pre-commit hook. Review `git status` and exclude the configured `project.state_dir`
from Git. Reserve `--git-init` for an empty directory. When it creates a repository,
it commits all unignored files. Avoid `--force` on existing state because
reinitialization can clear tasks and event history.

## Run and inspect work

Install and sign in to the selected provider CLI on the machine running ZaoFu.
For example, Codex uses `--backend codex` and Claude Code uses `--backend claude-code`.
You can select another provider for independent checks with `--verify-backend`
during project initialization. Run **`zf preflight`** in the project root to check
dispatch and provider login. For Codex, check local sandbox support with
`zf doctor provider --backend codex --json`.

**Use a trusted machine and repository.** Agent work can run commands, edit
files and spend model credits. The [Dashboard launcher](tools/start-webkanban.sh)
sets permissive defaults for some headless sessions, including Codex
`danger-full-access` with approval `never` and Claude Code `bypassPermissions`.
Check [provider permissions](src/zf/runtime/provider_permissions.py) before
granting access. Git worktrees separate file changes but do not sandbox processes.

### Start from the CLI

`zf workflow run` accepts an objective or a project file. Choose a route your
project provides. For a bug use `--kind issue` with a reproduction and a regression
check. For a migration use `--kind refactor` with separate `--source-root` and
`--target-root` paths. Use `--workflow` for a saved workflow package.

| Invocation | Effect |
| --- | --- |
| No action flag | Preview route selection. |
| `--propose` | Initialize state if needed, create the anchor task if missing and record a proposal for review. |
| `--apply` | Propose and submit an authorized run. ZaoFu can reuse a live project runtime or launch one automatically. |

If the goal still needs clarification, use `zf workflow prepare --objective "…"`
to create a request. Preparation may call a provider. Answer pending questions
using the printed command, then inspect the assembled plan with
`zf workflow preview --request REQUEST_ID --format yaml`.

To execute the word counter, first review and commit `counter.md` in the demo
repository so worker worktrees can read it. Review the generated `zf.yaml`,
including roles, permissions and delivery policy. Have the operator supply
`ZF_WORKFLOW_ACTION_TOKEN` in a private shell. The CLI compares it with
`--authorization-token`. The expanded argument may be visible to other local
processes. Keep it out of prompts, repository files and shared logs.

```bash
zf workflow run --kind prd --from counter.md \
  --scope src/counter.py --scope tests/test_counter.py \
  --verification "python3 -m unittest discover -s tests" \
  --apply --authorization-token "${ZF_WORKFLOW_ACTION_TOKEN:?}" \
  --wait 30 --format json
```

`--wait 30` limits how long the CLI waits for a result. A run can continue in
the background. Save the returned identifiers and check progress before retrying.

| What to check | Command from the project root |
| --- | --- |
| Session and dispatch loop | `zf status` and `zf status --dispatch` |
| Runs and attempts | `zf runs list` and `zf runs explain --task PRD-COUNTER` |
| Recent events and supporting files | `zf events --last 20` and `zf doctor sidecar --json` |
| Routes for an existing task | `zf workflow routes --task PRD-COUNTER` |
| Pause new dispatch for one run | `zf runs pause RUN_ID`, then `zf runs resume RUN_ID` |
| Manage the project loop manually | `zf start` in the foreground, `zf stop` from another shell |

Check the candidate revision, test output and delivery receipt before relying on
the result. In the delivered counter checkout, `printf 'red  blue' | python3 src/counter.py`
should print `2`, and `python3 src/counter.py </dev/null` should print `0`.
A successful submission can still lead to rework or a request for
human input. A report-only workflow can finish without updating a target branch.

## Use the Dashboard

[Check Codex and Antigravity replies](docs/manual/01-quickstart.en.md#check-a-real-reply) · [Run a light PRD](docs/manual/getting-started/first-verified-delivery.en.md#6-run-the-light-prd-example) · [Verify delivery in Loop](docs/manual/getting-started/first-verified-delivery.en.md#7-verify-the-delivered-commit) · [Videos](docs/manual/showcases/README.en.md)

1. **Add/Open Project → Inspect** checks a path on the Dashboard host. Open or
   register an existing project, or choose a name and assistant to initialize a
   new one. With no `zf.yaml`, the wizard defaults to the PRD controller. A fresh
   empty directory gets a Git baseline.
2. From **Overview**, open **Chat** and describe the goal and acceptance criteria. Try “Plan a Python CLI
   that counts words from stdin. Cover empty input and repeated spaces. Show me
   the workflow before starting.” Answer any clarification questions.
3. On a suggested route, select **Preview Workflow**. Choose **Prepare execution
   plan** when offered. Check the scope, writers, verifiers and configuration
   diff. Starting a plan that changes a tracked `zf.yaml` can commit that change
   locally. Approve only the version you reviewed.
4. Open the run from **Work items → Workflows**. Use **Execution graph**, **Activity**
   and **Artifacts** to follow stages, inspect failed checks and review outputs.
   Check **Inbox** for decisions and **Loop** or **Traces** for recovery history.

For parallel review with Codex or Antigravity, open [Team → New Swarm](docs/manual/workflows/team.en.md) in a project chat. A coordinator
assigns work to authors and a verifier checks their results in a Channel. Start
with read-only collaboration. For writes, give each author a separate linked
worktree, exact file paths and an existing Python or Node regression test. Pick
an integration test for multiple writers. [Swarm evidence](src/zf/web/main_bot_swarm_evidence.py)
ties a check to the tested revision and file contents.

## Architecture

The Dashboard serves a workspace. Each project has its own configuration,
runtime and history. The project loop can also run from the CLI with the
Dashboard stopped.

```mermaid
flowchart TD
  UI["React Dashboard / FastAPI"] --> A["Reviewed workflow request"]
  CLI["zf CLI"] --> A
  CFG["Project zf.yaml"] --> A
  A --> C["ControlledActionService"]
  C --> E["Event log"]
  E --> W["EventWatcher"]
  W --> K["WorkflowRuntimeCoordinator"]
  K --> P["Provider sessions and Git worktrees"]
  P --> R["Results, artifacts and checks"]
  R --> E
  K --> G["Candidate verification and delivery gates"]
  G --> D["Delivery receipt, rework or owner decision"]
  D --> E
  E --> V["Project views"]
  K --> S["Task, feature and session stores"]
  S --> V
  V --> UI
```

- **Route selection.** The [config loader](src/zf/core/config/loader.py)
  resolves `zf.yaml`, profiles and typed flows. The [route catalog](src/zf/runtime/workflow_route_catalog.py)
  derives available workflows from those stages. [Light flows](src/zf/runtime/light_flow.py)
  build one task directly. Larger flows can split planning, implementation
  and independent checks across parallel lanes.
- **Authorization.** The [CLI](src/zf/cli/main.py) and [Web API](src/zf/web/server.py)
  expose previews and authenticated actions. [WorkflowStartService](src/zf/runtime/workflow_start.py)
  checks task and proposal bindings. [ControlledActionService](src/zf/runtime/control_actions.py)
  executes approved actions. Changes to a task contract or proposal can require fresh review.
  Optional [Feishu integration](src/zf/integrations/feishu/) publishes progress
  and routes user decisions back through events and controlled actions.
- **Dispatch.** [`zf start`](src/zf/cli/start.py) wires [EventWatcher](src/zf/runtime/watcher.py)
  to [WorkflowRuntimeCoordinator](src/zf/runtime/orchestrator.py), also exported as
  `Orchestrator`. Its `run_once()` owns dispatch, retries and state transitions.
  A configured `orchestrator` agent can advise. Agents use [skills](yoke/) and
  [provider adapters](src/zf/core/config/provider_registry.py) to perform the work.
- **Evidence and recovery.** A task's `contract` records behavior, scope and checks.
  The [candidate builder](src/zf/runtime/candidates.py) combines approved changes
  and runs configured checks. [Periodic services](src/zf/runtime/tick_services.py)
  run Supervisor inspections and [Run Manager](src/zf/runtime/run_manager.py)
  recovery even when workers go silent. Optional [Autoresearch](src/zf/autoresearch/)
  can investigate recurring failures and propose repairs.

### Where data lives

| Location | What it holds |
| --- | --- |
| `ZF_WORKSPACE_HOME` (default `~/.zaofu`) | The [project registry](src/zf/core/workspace/registry.py), workspace settings and local login data. |
| Project root | `zf.yaml` is the control-plane configuration. Keep the profiles and skill sources it references with the project. |
| [`project.state_dir`](src/zf/core/config/project_context.py) | [EventWriter and EventLog](src/zf/core/events/) append events to `events.jsonl`. TaskStore, FeatureStore, SessionStore and RoleSessionRegistry own current records. |
| Within the state directory | [Sidecars](src/zf/runtime/sidecar_refs.py) store large payloads referenced by digest. [Web chat](src/zf/web/agent_runtime_db.py) uses `operator/webchat.sqlite3`. Retain these files with the event history. |

Use the CLI or authorized Dashboard actions to change state. Preserve worker
worktrees until you have checked for uncommitted work.

## Manage the installation

Run these commands from the installation checkout. Use the same workspace home
and port you chose during setup.

| Goal | Command |
| --- | --- |
| Install without starting services | `./install.sh --mode standalone --no-start` |
| Check the Dashboard or stop its tmux session | `bash tools/start-webkanban.sh --status` or `bash tools/start-webkanban.sh --stop` |
| Start again with existing dependencies and UI | `./install.sh --mode standalone --skip-deps` |
| Choose another port | Add `--port 8002` to the installer and status or stop commands. |
| Recover a local login | Stop the Dashboard, run `zf web --reset-password`, then restart. |
| Remove generated files | Stop project runtimes and terminals, then review the plan from `./install.sh remove`. It preserves projects, credentials and workspace data. |

For an organization using a [Controller](src/zf/integrations/controller/),
`./install.sh --mode observed` enrolls a local node for authorized telemetry.
Exit code 3 means enrollment is pending. After approval, retry with the same
workspace settings, `--skip-deps` and `--code-file` pointing to a private file
with mode `0600`. Cloud mode directs you to the portal. See `./install.sh --help`
for options.

## Development

Use a dedicated checkout with uv, Node.js 22+ and npm. Run a focused backend
check and build the Dashboard
from the repository root.

```bash
uv sync --locked --extra dev --extra web --extra stream-json --extra controller
.venv/bin/python -m pytest -q --no-cov tests/test_batch6_universal_workflow_run.py
npm --prefix web ci
npm --prefix web run build
```

The [mock workflow tests](tests/e2e/test_light_dual_entry_mock_e2e.py) cover
approval and input binding. The [host tests](tests/e2e/test_workflow_runtime_autostart.py)
use real tmux and mock providers. Live provider tests require separate credentials
and can incur costs.

[Apache License 2.0](LICENSE) · [Disclaimer](DISCLAIMER.md) · [Changelog](CHANGELOG.md)

<details>
<summary>Community</summary>

| Feishu group | Author on WeChat |
| --- | --- |
| <img src="assets/readme/zaofu-feishu-group.png" alt="ZaoFu Feishu group" width="200"> | <img src="assets/readme/zaofu-author-wechat.png" alt="Author on WeChat" width="200"> |

</details>
