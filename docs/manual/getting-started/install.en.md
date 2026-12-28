# Install and open the Dashboard

[简体中文](install.md) · [Getting started](README.en.md) · [First project](../01-quickstart.en.md)

Install ZaoFu on your own computer or a server you can reach over SSH. The browser can run elsewhere. Keep the repositories and coding assistants on the Dashboard host.

## Install

Use a regular account on Linux or macOS with Bash, Git, Python 3, curl, tar, tmux and internet access. Keep ZaoFu separate from the repositories the agents will work on. If you already have the source, run the last line in its root directory.

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

The [installer](../../../install.sh) reuses compatible tools, prepares uv, Herdr and Node.js as needed, installs locked dependencies, builds the frontend and starts the Dashboard in a user tmux session. The application runs on Python 3.11 or newer. Keep the checkout in place.

## Connect and change the password

When you see `Dashboard ready`, open [the Dashboard](http://127.0.0.1:8001/) on that machine. For a remote host, keep the loopback binding. Open this tunnel **on the computer running the browser**, replacing `user@your-node` with your SSH destination.

```bash
ssh -N -L 127.0.0.1:8002:127.0.0.1:8001 user@your-node
```

Keep the SSH session open and visit [the forwarded Dashboard](http://127.0.0.1:8002/). For a custom server port, replace the last `8001` in the tunnel command.

A new standalone workspace uses `zaofu` for both username and password. Complete or skip the wizard, immediately change the password under **Settings → Security → Password** and sign in again. Changing the password ends existing sessions. Existing workspaces retain their sign-in method. Users with write access can control a terminal. Keep access links and startup logs private.

[![Choosing an assistant in the setup wizard](../assets/tour/setup-assistant.png)](../assets/tour/setup.mp4)

## Check that you can work

| What to verify | How to check |
| --- | --- |
| Dashboard access | Sign in and open the workspace. If it fails, check the port and `install-web-<port>.log` in the workspace home. |
| Model access | Install and sign in to the assistant on the host. Check **Settings → Providers**. Send a [read-only question](../01-quickstart.en.md#check-a-real-reply) to confirm access to the selected model. |
| Project commands | Review installer sandbox warnings. In a trusted test project, authorize one known test and expand its command and result in the reply. Dependencies and host isolation can affect execution. |

The installer probes sandbox startup when it detects Codex. On Linux, check for bubblewrap warnings. On Ubuntu 24.04 an administrator can authorize the installer option `--setup-sandbox` to install missing host packages and load the AppArmor profile.

## Retry, restart or remove

- **Interrupted downloads** — Keep the uv and npm caches and retry after reconnecting. For a download-only proxy, build with `https_proxy=http://proxy.example.com:9093 ./install.sh --mode standalone --no-start`. Start with `./install.sh --mode standalone --skip-deps` in the normal network environment.
- **Port in use** — Identify the existing service first. To choose another port, append `--port 18473` to the install command and use the printed address. The installer preserves the existing service.
- **Restart** — In the original checkout run `bash tools/start-webkanban.sh --stop --port 8001`. Once stopped, reuse the build with `./install.sh --mode standalone --skip-deps`. Repeat a full installation after changing the source. Reuse any custom port and workspace settings.
- **Remove the local runtime** — Finish active tasks and terminal sessions. Run `./install.sh` in the checkout and choose **Remove ZaoFu**. Review the proposed service and file changes before confirming. Projects, workspace data, source, shared tools and assistant sign-ins remain.

Follow the administrator's process for deactivating and unenrolling a Controller-bound deployment. Removing local files leaves registration intact.

<details>
<summary>Controller deployments</summary>

**Cloud** opens the request flow for a managed workspace without installing a local runtime. **Observed** registers a local instance for monitoring. Ask your administrator for the Controller origin, identity issuer, approved external workspace ID and allowed project IDs.

```bash
./install.sh --mode observed \
  --endpoint https://controller.example.com \
  --issuer https://identity.example.com/realms/zaofu \
  --workspace-id YOUR_APPROVED_WORKSPACE_ID \
  --project YOUR_LOCAL_REGISTRY_PROJECT_ID
```

Repeat `--project` for each approved project. Omitting it allows only instance heartbeats. The first run without a registration code creates the configuration and a public key, then exits with status 3 before starting services. Give the public key and project scope to the administrator. Store the issued code in a private file owned by your account.

```bash
chmod 600 /private/enrollment-code
./install.sh --mode observed --skip-deps --code-file /private/enrollment-code
```

Repeat any custom workspace and configuration paths. Check the first successful sync before relying on telemetry. Keep the private key and code private. Full management requires separate approval and local takeover.

</details>

[Add a repository](../01-quickstart.en.md#add-a-project) · [Try quick search without a model reply](../workflows/quick-search.en.md)
