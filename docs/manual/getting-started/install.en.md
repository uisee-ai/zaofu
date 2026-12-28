# Install ZaoFu and sign in

[简体中文](install.md) · [Getting started](README.en.md) · [First project](../01-quickstart.en.md)

## Start on one machine

Choose **standalone** for a local Dashboard, terminal and CLI. Keep the ZaoFu checkout separate from the repositories you want agents to work on. Run the [installer](../../../install.sh) as your normal user on Linux or macOS. It needs Bash, Git, Python 3, curl, tmux and tar on `PATH`. ZaoFu runs on Python 3.11 or newer.

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone --yes
.venv/bin/zf --version
curl -fsS http://127.0.0.1:8001/readyz
```

If you already have this checkout, start with `./install.sh` in its root. Running it without options opens a menu in an interactive terminal. Omit `--yes` to see interactive prompts. On a new Ubuntu machine with missing prerequisites, an administrator can install them with `sudo apt install python3 curl git tmux tar`.

The installer reuses working tools, installs missing uv and Herdr in `~/.local/bin`, and prepares Node.js 22 when Node.js 22+ and npm are unavailable. Load your version manager first to reuse its Node.js. The script synchronizes the locked Python dependencies, checks the Herdr protocol, runs `npm ci`, builds the Dashboard and starts a user tmux session. Keep the checkout in place. If `~/.local/bin/zf` is free, it becomes a link to this installation. To use `zf` in this shell, run `source .venv/bin/activate`.

## Connect and change the password

Look for `Dashboard ready` and `{"ok":true}`. Open [the Dashboard](http://127.0.0.1:8001/) on that machine. For a remote machine keep the default loopback binding and open this tunnel **on the computer running the browser**. Replace `user@your-node` with your SSH destination.

```bash
ssh -N -L 127.0.0.1:8002:127.0.0.1:8001 user@your-node
```

Keep the SSH session open and visit [the forwarded page](http://127.0.0.1:8002/). If the installer used `--port 18473`, replace the last `8001` in the tunnel command with `18473`. Project paths are always on the machine running ZaoFu.

On a fresh standalone workspace, sign in with `zaofu` for both fields. Complete or skip the setup wizard. **Change the password immediately in Settings → Security → Password** and sign back in. A password change ends existing sessions. If the form rejects the defaults, check which workspace and port you opened. Existing workspaces may retain a password or legacy access token. For local password recovery, stop the Dashboard, run `.venv/bin/zf web --reset-password` with the same workspace selected, then restart it. Keep launcher logs private. A session with write access can control a terminal.

## Check the three layers

| Check | What success means | If it fails |
| --- | --- | --- |
| `/readyz` and a successful sign-in | You can open the workspace. | Check the port and the private `install-web-<port>.log` in the workspace home. |
| `.venv/bin/python -m zf.web.project_sandbox` | The Main Agent can run the isolated command probe. | Review the warning before allowing project commands. Linux uses bubblewrap. |
| Sign in to your provider CLI and send a short read-only request in [Chat](../01-quickstart.en.md) | The chosen provider can reply in this project. | Check the selected provider, account, network and model. See [provider preflight](../16-real-codex-provider-preflight.en.md). |

Install and sign in to your chosen CLI on the Dashboard host. For Codex, run `codex login status`. For Antigravity, run `agy models`. Then [test the selected model with a file question](../01-quickstart.en.md#check-a-real-reply). The installer checks Codex sandbox startup when available. On Ubuntu 24.04 an administrator may authorize `./install.sh --yes --setup-sandbox` to install the missing host packages and load the distribution AppArmor profile. With an existing build, add `--skip-deps --no-start`. The ordinary `--yes` flag alone leaves host packages and profiles alone. A failed probe may leave a usable Dashboard with limited command execution.

## Recover interrupted downloads

Retry the same command after fixing network access. Keep the uv and npm caches and the same `UV_CACHE_DIR` and `npm_config_cache` if customized. The installer retries a dependency command up to three times. A build, launch or enrollment failure needs separate investigation.

- If a proxy is required only for dependencies, scope it to `https_proxy=http://proxy.example.com:9093 ./install.sh --mode standalone --yes --no-start`. After a successful build, run `./install.sh --mode standalone --yes --skip-deps` without that variable. The long-running service will inherit the second command's environment.
- If the bundled Claude SDK wheel stalls and you already have a compatible Claude Code CLI, try `UV_NO_BINARY_PACKAGE=claude-agent-sdk` on the install command. This builds the locked source package. Check the CLI separately.
- `--pypi-mirror HTTPS_URL` fetches compatible wheels checked against the lockfile. Other downloads still need their original sources. Avoid credentials in the URL. Keep the selected interpreter consistent with `UV_PYTHON` if needed.
- The [Herdr installer](../../../tools/install_herdr.py) checks the pinned 0.9.5 download against its SHA256 and probes the protocol. It reuses an existing compatible version and refuses to overwrite an incompatible binary. `--skip-deps` still checks Herdr and requires a completed build.

## Stop, restart or remove the installation

Run these commands in the same checkout. Substitute the actual port. Repeat a custom `--workspace-home` consistently, or set `ZF_WORKSPACE_HOME` before running the commands.

```bash
bash tools/start-webkanban.sh --status --port 8001
bash tools/start-webkanban.sh --stop --port 8001
./install.sh --mode standalone --yes --skip-deps --port 8001
```

The installer preserves existing tmux sessions and does not pull source updates. After changing the checkout, repeat the full installation. For optional Linux systemd user startup at login, use `--autostart` with standalone and a loopback address. Use `--no-start` to defer launch.

Before removal, stop project runtimes and terminal CLIs. Review the plan from `./install.sh remove` and confirm interactively. `--yes` authorizes removal without another prompt. It removes owned services, links, the virtual environment and frontend builds. Projects, source, workspace data, provider credentials and shared tools remain. Active users or unsafe paths can block removal.

## Other deployment modes

**Cloud** opens the request path for a Controller-managed workspace and installs nothing locally. **Observed** registers a local instance for telemetry. Obtain an approved workspace ID and allowed registry project IDs first.

```bash
./install.sh --mode observed \
  --endpoint https://controller.example.com \
  --issuer https://identity.example.com/realms/zaofu \
  --workspace-id YOUR_APPROVED_WORKSPACE_ID \
  --project YOUR_LOCAL_REGISTRY_PROJECT_ID
```

Repeat `--project` for additional authorized projects. Omission permits only instance heartbeats. Without a code, the first run writes the deployment configuration and public key and exits with code 3 before starting services. Have the Controller owner issue an enrollment code for that key and scope. Save it in an owner-only file.

```bash
chmod 600 /private/enrollment-code
./install.sh --mode observed --skip-deps --code-file /private/enrollment-code
```

Reuse the same workspace and config paths. The Connector runs in `zf-controller-<port>`. Stopping it does not revoke enrollment. Use the Controller lifecycle for drain, unenrollment or explicit managed takeover. See the [workspace commands](../../../src/zf/cli/controller_workspace.py).
