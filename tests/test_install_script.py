"""Installer behavior with isolated host tools; no package/network/provider side effects."""

import os
from pathlib import Path
import platform
import pty
import shutil
import shlex
import subprocess
import sys

import pytest
import yaml

from zf.core.config.controller_workspace import load_controller_workspace


ROOT = Path(__file__).resolve().parents[1]


def executable(path, body):
    path.write_text("#!/bin/bash\nset -eu\n" + body + "\n")
    path.chmod(0o755)


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / "source with spaces"
    for child in ("tools", ".venv/bin", "web/dist"):
        (root / child).mkdir(parents=True)
    for name in ("install.sh", "tools/install_config.py", "tools/install_herdr.py",
                 "tools/install_fetch.py", "tools/install_user.py", "tools/remove_install.py"):
        shutil.copy(ROOT / name, root / name)
    (root / "web/dist/index.html").write_text("test")
    (root / "pyproject.toml").write_text('[project]\nname = "zaofu"\n')
    executable(root / ".venv/bin/python", f"""
if [[ "$1" == -m && "$2" == zf.web.project_sandbox ]]; then
  echo probe >> "$CALLS"
  exit 0
fi
exec {shlex.quote(sys.executable)} "$@"
""")
    home = tmp_path / "home"
    home.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    env = {"HOME": str(home), "PATH": f"{bin_dir}:{os.environ['PATH']}",
           "PYTHONPATH": str(ROOT / "src"), "CALLS": str(tmp_path / "calls"),
           "STARTED": str(tmp_path / "started"), "ENROLLED": str(tmp_path / "enrolled")}
    for name in ("git", "tar", "node", "npm", "uv", "sleep", "codex"):
        executable(bin_dir / name, f'echo "{name} $*" >> "$CALLS"\n'
                   + ('exit "${SYNC_DEPS_FAIL:-0}"' if name == "uv" else "exit 0"))
    executable(bin_dir / "curl", 'exit "${UNHEALTHY:-0}"')
    executable(bin_dir / "herdr", '''
if [[ "$1" == --version ]]; then echo "herdr ${HERDR_VERSION:-0.9.5}";
elif [[ "$1" == api ]]; then echo '{}';
else exit "${HERDR_PROTOCOL_FAIL:-0}"; fi
''')
    executable(bin_dir / "tmux", '''
echo "tmux $*" >> "$CALLS"
if [[ "$1" == has-session ]]; then
  [[ "$3" == =zf-web-* && -e "$STARTED" ]] || [[ "$3" == =zf-controller-* && -e "$STARTED.connector" ]]
elif [[ "$1" == new-session ]]; then
  touch "$STARTED.connector"
elif [[ "$1" == list-sessions && -e "$STARTED" ]]; then
  printf '$1 zf-web-%s\n' "$(cat "$STARTED")"
  if [[ -e "$STARTED.connector" ]]; then printf '$2 zf-controller-%s\n' "$(cat "$STARTED")"; fi
elif [[ "$1" == set-option && "$3" == =* ]]; then
  exit 1  # set-option uses session IDs, not target-pane exact-name syntax.
fi
''')
    executable(root / "tools/start-webkanban.sh", '''
echo "launcher $*" >> "$CALLS"
echo 'write_url: http://127.0.0.1/#zf-action-token=private-test-token'
[[ "${LAUNCH_FAIL:-0}" == 0 ]] || exit 2
port=8001
while (($#)); do
  if [[ "$1" == --port ]]; then port="$2"; shift 2; else shift; fi
done
printf '%s' "$port" > "$STARTED"
''')
    executable(root / ".venv/bin/zf", '''
echo "zf $*" >> "$CALLS"
case "$2" in
  installation-key) echo '{"public_key":"test-public-key"}' ;;
  status)
    if [[ -e "$ENROLLED" ]]; then echo '{"status":"enrolled"}'; else echo '{"status":"unenrolled"}'; fi ;;
  enroll) touch "$ENROLLED"; echo '{"status":"enrolled"}' ;;
  sync) echo '{"status":"sync-result"}'; exit "${SYNC_FAIL:-0}" ;;
esac
''')
    return root, env


def run(checkout, *args, **extra):
    root, env = checkout
    return subprocess.run(["/bin/bash", str(root / "install.sh"), *args],
                          env={**env, **extra}, text=True, capture_output=True, timeout=10)


def calls(checkout):
    path = Path(checkout[1]["CALLS"])
    return path.read_text() if path.exists() else ""


def observed_args():
    return ("--mode", "observed", "--endpoint", "https://controller.example",
            "--issuer", "https://identity.example/realms/zaofu", "--workspace-id", "external-1",
            "--project", "project-exact-id", "--skip-deps")


def test_noninteractive_requires_intent_and_cloud_has_no_host_effects(checkout):
    assert run(checkout).returncode != 0
    result = run(checkout, "--mode", "cloud")
    assert result.returncode == 0 and "Nothing is installed" in result.stdout
    assert not calls(checkout)


def test_installer_interface_and_helpers_are_english():
    for name in ("install.sh", "tools/install_config.py", "tools/install_herdr.py",
                 "tools/install_fetch.py", "tools/install_user.py", "tools/remove_install.py"):
        assert (ROOT / name).read_text().isascii(), name


def test_remove_command_deletes_runtime_without_installing_dependencies(checkout):
    root, env = checkout
    (root / "web/node_modules").mkdir()
    workspace = Path(env["HOME"]) / ".zaofu"
    workspace.mkdir()
    (workspace / "user-data").write_text("preserve")
    preview = run(checkout, "remove")
    assert preview.returncode != 0 and "--yes" in preview.stderr
    assert (root / ".venv").exists()
    result = run(checkout, "--mode", "remove", "--yes")
    assert result.returncode == 0, result.stderr
    assert "ZaoFu runtime removed" in result.stdout
    assert not (root / ".venv").exists() and not (root / "web/dist").exists()
    assert not (root / "web/node_modules").exists()
    assert (workspace / "user-data").read_text() == "preserve"
    assert (root / "install.sh").exists()
    assert "uv sync" not in calls(checkout) and "npm" not in calls(checkout)
    again = run(checkout, "remove", "--yes")
    assert again.returncode == 0 and "already removed" in again.stdout


def test_interactive_default_is_standalone(checkout):
    root, env = checkout
    master, slave = pty.openpty()
    try:
        process = subprocess.Popen(["/bin/bash", str(root / "install.sh"), "--skip-deps", "--no-start"],
                                   stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        os.write(master, b"\n")
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 0, stderr
        assert "Install and enroll with a Controller" in stdout.decode()
        assert "zf controller" not in calls(checkout)
    finally:
        os.close(master)
        os.close(slave)


def test_interactive_remove_can_be_cancelled(checkout):
    root, env = checkout
    master, slave = pty.openpty()
    try:
        process = subprocess.Popen(["/bin/bash", str(root / "install.sh")],
                                   stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        os.write(master, b"4\nno\n")
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 0, stderr
        assert "4) Remove ZaoFu" in stdout.decode() and "Removal cancelled" in stdout.decode()
        assert (root / ".venv").exists() and (root / "web/dist/index.html").exists()
    finally:
        os.close(master)
        os.close(slave)


def test_standalone_health_and_secret_output(checkout):
    result = run(checkout, "--yes", "--skip-deps", "--port", "8002")
    assert result.returncode == 0, result.stderr
    assert "Dashboard ready" in result.stdout
    assert "private-test-token" not in result.stdout + result.stderr
    assert "zf controller" not in calls(checkout)
    assert "--workspace-only" in calls(checkout) and "--no-restart" in calls(checkout)
    path = Path(checkout[1]["HOME"]) / ".zaofu/install-web-8002.log"
    assert path.stat().st_mode & 0o777 == 0o600
    assert "private-test-token" in path.read_text()
    previous = path.read_text()
    result = run(checkout, "--yes", "--skip-deps", "--port", "8002", LAUNCH_FAIL="1")
    assert result.returncode != 0
    assert path.read_text().startswith(previous)
    assert path.read_text().count("private-test-token") == 2


@pytest.mark.parametrize("failure", ["UNHEALTHY", "LAUNCH_FAIL"])
def test_web_failures_never_claim_ready(checkout, failure):
    result = run(checkout, "--yes", "--skip-deps", **{failure: "1"})
    assert result.returncode != 0
    assert "Dashboard ready" not in result.stdout


def test_locked_dependencies_fail_before_launch(checkout):
    result = run(checkout, "--yes", SYNC_DEPS_FAIL="7")
    assert result.returncode == 7
    assert "uv sync --locked --extra web --extra stream-json --extra controller" in calls(checkout)
    assert "npm" not in calls(checkout) and "launcher" not in calls(checkout)


@pytest.mark.parametrize("extra", [{"HERDR_VERSION": "0.7.0"}, {"HERDR_PROTOCOL_FAIL": "1"}])
def test_incompatible_herdr_blocks_even_skip_deps(checkout, extra):
    result = run(checkout, "--yes", "--skip-deps", **extra)
    assert result.returncode != 0 and "Herdr not ready" in result.stdout
    assert "launcher" not in calls(checkout) and "zf controller" not in calls(checkout)


@pytest.mark.parametrize("context", ["pin", "ZF_CONTROLLER_WORKSPACE_CONFIG", "ZF_CONTROLLER_CLIENT_ID", "ZFC_WORKSPACE_ID"])
@pytest.mark.parametrize("mode", ["standalone", "remove"])
def test_managed_installation_cannot_be_downgraded(checkout, context, mode):
    extra = {}
    if context == "pin":
        pin = Path(checkout[1]["HOME"]) / ".zaofu/controller-binding.json"
        pin.parent.mkdir()
        pin.symlink_to(pin.parent / "missing")
    else:
        extra[context] = "managed"
    result = run(checkout, "--mode", mode, "--yes", **extra)
    assert result.returncode != 0
    assert not calls(checkout)


def test_pending_enrollment_preserves_config_and_identity_on_rerun(checkout):
    first = run(checkout, *observed_args())
    assert first.returncode == 3, first.stderr
    config = Path(checkout[1]["HOME"]) / ".zaofu/controller/zf.yaml"
    original = config.read_bytes()
    loaded = load_controller_workspace(config)
    assert loaded.management == "observed" and loaded.projects == ("project-exact-id",)
    assert config.stat().st_mode & 0o777 == 0o600
    assert "launcher" not in calls(checkout) and "zf controller sync" not in calls(checkout)
    second = run(checkout, "--mode", "observed", "--skip-deps")
    assert second.returncode == 3 and config.read_bytes() == original
    conflicting = run(checkout, *observed_args(), "--workspace-id", "other")
    assert conflicting.returncode != 0 and config.read_bytes() == original
    assert run(checkout, "--yes").returncode != 0


def test_enroll_then_ack_then_start_watcher(checkout, tmp_path):
    code = tmp_path / "private-code"
    code.write_text("test-only-code-not-to-be-printed")
    code.chmod(0o600)
    result = run(checkout, *observed_args(), "--code-file", str(code))
    assert result.returncode == 0, result.stderr
    history = calls(checkout)
    assert history.index("zf controller enroll") < history.index("zf controller sync") < history.index("launcher")
    assert "--watch" in history and "zf-controller-8001" in history
    assert code.read_text() not in result.stdout + result.stderr + history
    # Reruns reuse the existing installation and still verify server delivery.
    result = run(checkout, "--mode", "observed", "--skip-deps", "--no-start")
    assert result.returncode == 0
    history = calls(checkout)
    result = run(checkout, "--mode", "observed", "--skip-deps", "--no-start", "--code-file", str(code))
    assert result.returncode == 0
    assert calls(checkout).count("zf controller enroll") == history.count("zf controller enroll")


def test_failed_controller_ack_does_not_fall_back_to_standalone(checkout, tmp_path):
    Path(checkout[1]["ENROLLED"]).touch()
    result = run(checkout, *observed_args(), SYNC_FAIL="1")
    assert result.returncode != 0
    assert "launcher" not in calls(checkout) and "--watch" not in calls(checkout)


@pytest.mark.parametrize("argument,value", [("--endpoint", "http://public.example"),
    ("--endpoint", "https://user:secret@example.com"), ("--issuer", "https://issuer/#secret"),
    ("--project", "invalid id"), ("--model-mode", "invalid-model-mode")])
def test_invalid_controller_config_not_published(checkout, argument, value):
    result = run(checkout, *observed_args(), argument, value)
    assert result.returncode != 0
    config = Path(checkout[1]["HOME"]) / ".zaofu/controller/zf.yaml"
    assert not config.exists()
    assert value not in result.stdout + result.stderr


def test_managed_yaml_not_rewritten_or_enrolled(checkout):
    run(checkout, *observed_args())
    config = Path(checkout[1]["HOME"]) / ".zaofu/controller/zf.yaml"
    raw = yaml.safe_load(config.read_text())
    raw["workspace"]["controller"].update(management="managed", gateway_origin="https://gateway.example")
    config.write_text(yaml.safe_dump(raw))
    before = config.read_bytes()
    Path(checkout[1]["CALLS"]).unlink()
    result = run(checkout, "--mode", "observed", "--skip-deps", "--setup-sandbox")
    assert result.returncode != 0 and config.read_bytes() == before
    assert not calls(checkout)


@pytest.mark.parametrize("argument,value", [("--port", "0"), ("--port", "65536"),
    ("--host", "127.0.0.1;touch /tmp/invalid"), ("--mode", "managed")])
def test_invalid_cli_arguments_fail_without_changes(checkout, argument, value):
    assert run(checkout, "--yes", argument, value).returncode != 0
    assert not calls(checkout)


def test_user_cli_is_idempotent_and_removed_only_if_owned(checkout):
    root, env = checkout
    link = Path(env["HOME"]) / ".local/bin/zf"
    for _ in range(2):
        result = run(checkout, "--yes", "--no-start", "--skip-deps")
        assert result.returncode == 0, result.stderr
        assert link.is_symlink() and link.resolve() == root / ".venv/bin/zf"
    assert "PATH" in result.stdout
    assert run(checkout, "remove", "--yes").returncode == 0
    assert not link.is_symlink()


def test_existing_user_command_is_never_overwritten(checkout):
    _, env = checkout
    link = Path(env["HOME"]) / ".local/bin/zf"
    link.parent.mkdir(parents=True)
    link.write_text("other checkout")
    assert run(checkout, "--yes", "--no-start").returncode == 0
    assert run(checkout, "remove", "--yes").returncode == 0
    assert link.read_text() == "other checkout"


@pytest.mark.parametrize("tool", ["uv", "npm"])
def test_transient_download_recovers_before_build_and_launch(checkout, tool):
    root, env = checkout
    executable(Path(env["PATH"].split(":")[0]) / tool, f"""
echo "{tool} $*" >> "$CALLS"
if [[ ! -f "$CALLS.failed" ]]; then
  touch "$CALLS.failed"
  echo 'read ECONNRESET' >&2
  exit 152
fi
""")
    result = run(checkout, "--yes")
    assert result.returncode == 0, result.stderr
    assert "2/3" in result.stderr
    history = calls(checkout)
    assert history.count("uv sync") == (2 if tool == "uv" else 1)
    assert history.count(" ci ") == (2 if tool == "npm" else 1)
    assert history.count(" run build") == history.count("launcher") == 1


@pytest.mark.parametrize("reason,attempts", [("ETIMEDOUT", 3), ("Exit handler never called!", 3), ("EINTEGRITY", 1)])
def test_failed_download_is_bounded_and_does_not_start_services(checkout, reason, attempts):
    _, env = checkout
    executable(Path(env["PATH"].split(":")[0]) / "npm",
               f'echo "npm $*" >> "$CALLS"\necho "{reason}" >&2\nexit 42')
    result = run(checkout, "--yes")
    assert result.returncode == 42
    assert calls(checkout).count(" ci ") == attempts
    assert "launcher" not in calls(checkout) and " run build" not in calls(checkout)
    assert not (Path(env["HOME"]) / ".local/bin/zf").exists()


def test_explicit_mirror_keeps_lock_and_checks_hashes(checkout):
    result = run(checkout, "--yes", "--pypi-mirror", "https://packages.example/simple")
    assert result.returncode == 0, result.stderr
    history = calls(checkout)
    assert "uv export --locked" in history
    assert "uv pip install --require-hashes" in history and "--only-binary :all:" in history
    assert "https://packages.example/simple" in history
    assert history.index("uv pip install") < history.index("uv sync --locked")


@pytest.mark.parametrize("options", [
    ("--pypi-mirror", "http://mirror.example/simple"),
    ("--pypi-mirror", "https://name:private@mirror.example/simple"),
    ("--autostart", "--mode", "observed"),
    ("--autostart", "--host", "0.0.0.0"),
])
def test_invalid_install_options_are_rejected_before_mutation(checkout, options):
    result = run(checkout, "--yes", *options)
    assert result.returncode != 0 and "private" not in result.stdout + result.stderr
    assert not calls(checkout)


@pytest.mark.skipif(sys.platform != "linux", reason="systemd user units require Linux")
def test_login_activation_is_opt_in_and_owned_by_checkout(checkout):
    root, env = checkout
    units = Path(env["HOME"]) / ".config/systemd/user"
    workspace = Path(env["HOME"]) / 'test "%h$USER"'
    args = ("--yes", "--skip-deps", "--no-start", "--port", "18008", "--workspace-home", str(workspace))
    assert run(checkout, *args).returncode == 0
    assert not units.exists()
    for _ in range(2):
        result = run(checkout, *args, "--autostart")
        assert result.returncode == 0, result.stderr
    unit, = units.glob("zaofu-*.service")
    enabled = units / "default.target.wants" / unit.name
    assert enabled.resolve() == unit.resolve()
    body = unit.read_text()
    assert "--skip-deps" in body and "18008" in body and "%%h$$USER" in body
    assert "--autostart" not in body and "--no-start" not in body
    assert run(checkout, "remove", "--workspace-home", str(workspace), "--yes").returncode == 0
    assert not unit.is_symlink() and not enabled.is_symlink()


@pytest.mark.skipif(sys.platform != "linux", reason="systemd user units require Linux")
def test_replaced_user_links_are_preserved_on_uninstall(checkout):
    _, env = checkout
    home = Path(env["HOME"])
    units = home / ".config/systemd/user"
    args = ("--yes", "--skip-deps", "--no-start", "--autostart")
    assert run(checkout, *args).returncode == 0
    unit, = units.glob("zaofu-*.service")
    command = home / ".local/bin/zf"
    for link in (unit, command):
        link.unlink()
        link.symlink_to(home / "another-checkout")
    refused = run(checkout, *args)
    assert refused.returncode != 0 and "preserved" in refused.stderr
    assert run(checkout, "remove", "--yes").returncode == 0
    assert all(os.readlink(link) == str(home / "another-checkout") for link in (unit, command))
    assert not (units / "default.target.wants" / unit.name).is_symlink()


def test_cold_install_prefers_local_python_and_respects_explicit_choice(checkout):
    root, _ = checkout
    (root / ".venv/bin/python").unlink()
    result = run(checkout, "--yes", SYNC_DEPS_FAIL="7")
    assert result.returncode == 7
    assert "--python /" in calls(checkout)
    Path(checkout[1]["CALLS"]).write_text("")
    result = run(checkout, "--yes", SYNC_DEPS_FAIL="7", UV_PYTHON="3.12")
    assert result.returncode == 7
    assert "--python" not in calls(checkout)


@pytest.mark.parametrize("options", [(), ("--pypi-mirror", "https://mirror.example/simple")])
def test_retry_keeps_existing_python_during_sync(checkout, options):
    root, _ = checkout
    (root / ".python-version").write_text("3.11\n")
    result = run(checkout, "--yes", "--no-start", *options)
    assert result.returncode == 0, result.stderr
    lines = calls(checkout).splitlines()
    sync = next(line for line in lines if line.startswith("uv sync "))
    assert f"--python {root}/.venv/bin/python" in sync
    assert not any(line.startswith("uv venv ") for line in lines)


def test_retry_honors_user_python_override(checkout):
    result = run(checkout, "--yes", "--no-start", UV_PYTHON="3.12")
    assert result.returncode == 0, result.stderr
    sync = next(line for line in calls(checkout).splitlines() if line.startswith("uv sync "))
    assert "--python" not in sync


@pytest.mark.parametrize("available", [True, False])
def test_install_probes_project_sandbox_without_blocking_dashboard(checkout, available):
    root, _ = checkout
    executable(root / ".venv/bin/python", f"""
if [[ "$1" == -m && "$2" == zf.web.project_sandbox ]]; then
  echo probe >> "$CALLS"
  exit {int(not available)}
fi
exec {shlex.quote(sys.executable)} "$@"
""")
    result = run(checkout, "--yes", "--skip-deps")
    assert result.returncode == 0, result.stderr
    assert calls(checkout).index("probe") < calls(checkout).index("launcher")
    assert ("scripts/setup-codex-sandbox.sh --check" in result.stderr) == (not available)


@pytest.mark.parametrize("scenario", ["ready", "repair", "still-denied", "apt-failed", "codex-failed"])
def test_sandbox_setup_rechecks_before_start(checkout, scenario):
    root, env = checkout
    (root / "scripts").mkdir()
    executable(root / "scripts/setup-codex-sandbox.sh", """
echo "host $*" >> "$CALLS"
[[ "$1" == --install-host && "$SCENARIO" != apt-failed ]]
touch "$HOME/repaired"
""")
    executable(root / ".venv/bin/python", f"""
if [[ "$1" == -m && "$2" == zf.web.project_sandbox ]]; then
  echo probe >> "$CALLS"
  [[ "$SCENARIO" == ready || "$SCENARIO" == codex-failed ||
     ( -e "$HOME/repaired" && "$SCENARIO" != still-denied ) ]]
  exit
fi
exec {shlex.quote(sys.executable)} "$@"
""")
    executable(Path(env["HOME"]).parent / "bin/codex", 'exit 0')
    executable(root / ".venv/bin/zf", """
echo "zf $*" >> "$CALLS"
[[ "$SCENARIO" != codex-failed ]]
""")
    result = run(checkout, "--yes", "--skip-deps", "--setup-sandbox", SCENARIO=scenario)
    history = calls(checkout)
    repair = scenario in {"repair", "still-denied", "apt-failed"}
    assert history.count("host --install-host") == int(repair)
    assert history.count("probe") == (2 if repair and scenario != "apt-failed" else 1)
    if scenario in {"ready", "repair"}:
        assert result.returncode == 0, result.stderr
        assert history.index("zf doctor provider --backend codex") < history.index("launcher")
    else:
        assert result.returncode != 0 and "launcher" not in history


@pytest.mark.parametrize("mode", ["cloud", "remove"])
def test_host_setup_requires_local_install(checkout, mode):
    result = run(checkout, "--mode", mode, "--yes", "--setup-sandbox")
    assert result.returncode != 0 and not calls(checkout)


@pytest.mark.parametrize("answer", ["y", "n", ""])
def test_interactive_host_setup_needs_consent(checkout, answer):
    if not Path("/etc/os-release").is_file():
        pytest.skip("Missing host distribution identity")
    release = platform.freedesktop_os_release()
    if release.get("ID") != "ubuntu" or release.get("VERSION_ID") != "24.04":
        pytest.skip("Interactive host repair is only offered on Ubuntu 24.04")
    root, env = checkout
    (root / "scripts").mkdir()
    executable(root / "scripts/setup-codex-sandbox.sh", """
echo "host $*" >> "$CALLS"
touch "$HOME/repaired"
""")
    executable(root / ".venv/bin/python", f"""
if [[ "$1" == -m && "$2" == zf.web.project_sandbox ]]; then
  [[ -e "$HOME/repaired" ]]
  exit
fi
exec {shlex.quote(sys.executable)} "$@"
""")
    master, slave = pty.openpty()
    try:
        process = subprocess.Popen(["/bin/bash", str(root / "install.sh"), "--mode", "standalone",
                                    "--skip-deps", "--no-start"], env=env,
                                   stdin=slave, stdout=subprocess.PIPE, stderr=slave)
        os.write(master, (answer + "\n").encode())
        stdout, _ = process.communicate(timeout=10)
        assert process.returncode == 0
        assert ("host --install-host" in calls(checkout)) == (answer == "y")
        assert (b"project command probe passed" in stdout) == (answer == "y")
    finally:
        os.close(master)
        os.close(slave)
