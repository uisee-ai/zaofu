# Real Codex Provider Preflight

> Audience: operators running real Codex E2E, Channel providers, or provider smoke tests.

## 1. Run Preflight First

```bash
uv run zf doctor provider --backend codex
uv run zf doctor provider --backend codex --json
```

Preflight reads the environment without starting a worker or writing runtime
truth. It checks whether the `codex` CLI is on `PATH`, whether
`codex --version` executes, and whether the installed Codex can launch a command through its own workspace permission profile.
The probe does not call a model or qualify credentials; unknown interfaces and failed probes return nonzero.

For restricted Dashboard turns, ZaoFu starts a model-free command in the selected
Codex profile in the turn's working directory. Interactive Plan and Ask use
`:read-only`, with approval policies `never` and `on-request` respectively.
Workspace-write uses `:workspace`. Codex applies managed requirements to both
profiles. A failed command probe stops the turn before inference. It does not
test whether the upstream provider can answer a text request.

### Dashboard capability checks

The agent picker checks CLI availability and known credential requirements.
Configured credentials do not prove a successful model call. The inventory
leaves inference and tool execution untested. A Dashboard authorization error
requires a valid Web session or action token. A provider credential error
refers to that provider's login, configured key or workspace binding. For
accepted turns, expand the failure diagnostics to see the failing stage,
reported usage and next check. A failed command probe shows blocked tool
execution and inference that never started. Keep the original approval policy
while repairing host prerequisites.

If the latest Codex Ask turn fails its sandbox check before inference,
**Review permissions** opens the picker with Ask still selected. Opening
the picker leaves your draft intact and sends nothing. Repair the sandbox
to keep per-patch review. Plan stays read-only.

In a trusted, isolated workspace, you can explicitly choose **Full Access**.
Check the draft and select **Send**. This selects `workspace_writer` and
uses the configured Codex execution policy. The default allows commands
and file changes without individual approvals. Consider everything the
process can access, including mounted credentials. A managed policy may
still restrict execution. The composer shows Full Access while selected.
Switching chats or reloading clears that selection. A successful Full Access
turn does not establish that Plan or Ask can start.

For a single question, select a supported agent and choose **Text only** in
the permissions menu. Only the current message is sent. Each request uses a
fresh native session without project context, chat history, tools or MCP.
Attachments, slash commands, queueing and steering are unavailable. Replies
are displayed as text and cannot trigger plans, proposals or PRD registration.
Switch back to Plan or Ask explicitly to resume agent work.

This option requires a compatible native Claude Code CLI and durable WebChat.
Codex, Antigravity and the other adapters keep their existing agent modes.
The UI blocks sending if the selected agent loses text-only support.

A plain answer has no activity header. Expand **Worked for** to review the
work performed. **New session** marks a cleared conversation. **Context handoff**
identifies providers when chat history actually crossed between them.

Failed-turn diagnostics show provider-reported input and output tokens.
**Turn tokens** include all observed Codex requests in that turn.
**Last request tokens** identify older snapshots or a reset in the cumulative
counters where the whole turn cannot be reconstructed. The context indicator
continues to use the last request. A dash means the provider supplied no counter for that field.
An explicit zero is shown as zero.

If the result says `sandbox: unsupported`, normal Codex sandbox startup may
fail with an error such as:

```text
bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted
Codex sandbox unsupported for sandbox=workspace-write:
unshare: unshare failed: Operation not permitted
```

## 2. E2E Policy

Real E2E must not replace restricted execution with a fake provider or a sandbox bypass.
Repair host prerequisites, then rerun as the intended ordinary service user, not root.

```bash
bash scripts/setup-codex-sandbox.sh --check
bash scripts/setup-codex-sandbox.sh --apply
```

The apply mode is qualified for Ubuntu 24.04 only. It installs distribution bubblewrap/AppArmor
packages when missing and loads the distribution bwrap-userns-restrict profile. It preserves
customized profiles, rejects symlinks/missing package profiles, and leaves global AppArmor/userns
restrictions enabled. It does not change Codex accounts, install a setuid helper, or reboot services.
Repeat execution reuses installed packages and an identical profile. Other distributions must use
their package manager and run doctor; they are not automatically qualified by this script.

See [official prerequisites](https://learn.chatgpt.com/docs/sandboxing). On Ubuntu 24.04.2 with
Codex 0.164.0 and bubblewrap 0.9.0, installing the package alone still failed; loading the profile
restored normal startup while workspace-external writes remained denied. Verify each new host.

### 2.1 WebKanban Launch Modes

Channel `permission_profile` is a ZaoFu semantic write constraint; it no
longer selects a provider OS sandbox. Codex headless turns default to
`danger-full-access` and Claude headless turns default to
`bypassPermissions`; Kernel write-policy, artifact paths, and controlled
action gates remain independent.

Use the canonical launcher on a trusted local development host:

```bash
tools/start-webkanban.sh --host 127.0.0.1 --port 8001
```

The launcher loads the action token and Workspace provider environment. Unless
explicitly overridden, it configures trusted-local WebKanban with:

```text
ZF_KANBAN_AGENT_CODEX_HEADLESS_SANDBOX=danger-full-access
ZF_KANBAN_AGENT_CODEX_HEADLESS_APPROVAL_POLICY=never
ZF_KANBAN_AGENT_CLAUDE_HEADLESS_PERMISSION_MODE=bypassPermissions
```

Verify the effective launch policy:

```bash
tools/start-webkanban.sh --port 8001 --status
```

The historical trusted-local default may include `codex_headless_sandbox: danger-full-access`,
`claude_headless_permission_mode: bypassPermissions`, `tmux: running`, and
`api: ok`. This does not qualify restricted execution; explicitly choose `workspace-write` on restricted deployments. `zf doctor provider` may still report that the host's normal sandbox
is unsupported; it checks host capability, not whether ZaoFu explicitly
bypasses it.

Direct `uv run zf web ...` uses the same code defaults. These variables are
only needed to record or override the launcher process explicitly:

```bash
export ZF_KANBAN_AGENT_CODEX_HEADLESS_SANDBOX=danger-full-access
export ZF_KANBAN_AGENT_CODEX_HEADLESS_APPROVAL_POLICY=never
export ZF_KANBAN_AGENT_CLAUDE_HEADLESS_PERMISSION_MODE=bypassPermissions
uv run zf web --host 127.0.0.1 --port 8001
```

`danger-full-access` and `bypassPermissions` disable the provider-native
permission gates. Use them only for an explicitly trusted local repository and
network. Shared hosts, untrusted projects, and production-like environments
must not use this deployment default.

## 3. Channel Failure Signals

When Codex sandbox or app-server startup fails, the expected event sequence is:

- `channel.agent.reply.started`
- `channel.agent.reply.failed`

Web must show the provider failure rather than presenting a fabricated review
or completion. Inspect:

```bash
uv run zf events --last 80
uv run zf doctor provider --backend codex --json
```

The warning below is not itself fatal:

```text
Codex could not find bubblewrap on PATH ... Codex will use the bundled bubblewrap ...
```

For timeouts, determine whether Codex app-server stopped producing events
within the provider budget. Codex turns have no total wall-clock cap: token,
tool, and status events renew the budget after a turn starts. The default idle
budget is 1,800 seconds, increasing to 7,200 seconds while a tool call is in
flight. Override either budget for a local scenario with:

```bash
export ZF_CHANNEL_PROVIDER_HEADLESS_TIMEOUT_S=3600
export ZF_CODEX_HEADLESS_TOOL_TIMEOUT_S=14400
```

The legacy `ZF_KANBAN_AGENT_HEADLESS_TIMEOUT_S` is still read for
compatibility, but Channel uses `ZF_CHANNEL_PROVIDER_HEADLESS_TIMEOUT_S` first.

## 4. Redaction

Never print real tokens. Show only keys or redacted values:

```bash
env | grep -E 'CODEX|OPENAI|ZF_' | sed -E 's/(=.).+$/=***REDACTED***/' | sort
```

### Custom provider credentials

Main Bot, Channel auto-dispatch and Workflow check the selected Codex provider.
An explicit `env_key` must contain a nonblank value, including when an OAuth
account or another API key is present. Use the operator's Codex Home to select
the provider and API endpoint. If a service uses a separate Home, set
`ZF_SERVICE_CODEX_HOME` in the service environment. Web lists an installed
credential command as configured without executing it. The execution preflight
can run that command and checks for nonempty standard output. Direct CPA
clients require the mounted workspace credential. Guarded CPA clients receive
an execution grant at admission. Configuring both paths blocks the check.
The Main Agent model picker uses the managed catalog when a workspace model
policy applies. Denial never selects a local fallback model.
For managed Claude turns, the Agent SDK launches the workspace CLI wrapper
under the same admission and accounting policy as native CLI calls. Standalone
SDK sessions keep their default executable and credential selection.
A configured credential still requires a successful inference
request to establish upstream access.

On tmux launches the selected variable is refreshed for the new Codex pane.
The credential value travels through tmux stdin and is excluded from launch
arguments and command logs. Changing the service environment affects subsequent
worker launches.

### Cloud Ask on restricted containers

A cloud operator can explicitly select `reviewed-files-v1` in the Controller runtime profile.
The image receives `ZF_MANAGED_MAIN_AGENT_TOOLS` through the Pod template. This mode applies
to direct, interactive Main Agent Ask turns in the current project's primary checkout.
Codex uses dynamic file tools without a command environment. Claude requires the Agent SDK
and an in-process file server. Changes require a separate approval for each file. Declining
or changing the target while an approval is pending cancels that write. Use existing folders
and UTF-8 text files up to 32 KiB. Hidden paths, links, nested projects and runtime state
are excluded. Use Diff to review changes and confirm individual test runs.

The cloud welcome screen checks the native Codex read-only shell and runs an isolated
pytest smoke test. A failed native probe remains visible even when reviewed files work.
Plan, worker and other native sandbox checks are unchanged. An unavailable shell never
automatically selects reviewed files. Install the cloud-checks extra in the runtime image.

Check the browser bundle served by the Gateway as part of deployment. It must send
`source=main-bot` on direct chat requests. Legacy clients without this field keep
their existing restricted policy. Validate one denial and one approved write under
Ask after reloading the workbench.
