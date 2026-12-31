"""Real foreground services in disposable Git worktrees, no provider or external URL."""

import json
import os
import socket
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from zf.core.config.loader import load_config
from zf.core.config.project_context import ProjectContext
from zf.web.main_bot_service_routes import owned_service
from zf.web.server import create_app

_API = "/api/projects/default/main-bot/checkouts"
_AUTH = {"x-zf-web-token": "worktree-test-only"}
_SERVER = """
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import os
assert 'ZF_WEB_ACTION_TOKEN' not in os.environ
print('serving', Path.cwd().name, 'TOKEN=secret-log-value', flush=True)
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(Path('order').read_bytes())
HTTPServer((os.environ['HOST'], int(os.environ['PORT'])), Handler).serve_forever()
"""


def _git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


@pytest.fixture()
def order_project(tmp_path, monkeypatch):
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", _AUTH["x-zf-web-token"])
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "workspace"))
    monkeypatch.delenv("ZF_WEB_TRUSTED_SESSION", raising=False)
    root = tmp_path / "orders"
    root.mkdir()
    state = root / "runtime-state"
    state.mkdir()
    (state / "events.jsonl").touch()
    (state / "kanban.json").write_text('{"tasks":[]}')
    _git(root, "init", "-q", "-b", "main")
    config = root / "zf.yaml"
    config.write_text("version: '1.0'\nproject:\n  name: orders\n  state_dir: runtime-state\n")
    (root / ".gitignore").write_text("runtime-state/\n.installed\n")
    (root / "order").write_text("10")
    (root / "server.py").write_text(_SERVER)
    (root / "package.json").write_text(json.dumps({"scripts": {"dev": f'"{sys.executable}" -u server.py'}}))
    _git(root, "add", "--", "order", "server.py", "package.json", ".gitignore", "zf.yaml")
    _git(root, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "base")
    ctx = ProjectContext(root, config, load_config(config), state)
    with TestClient(create_app(state, config=ctx.config, project_root=root)) as client:
        yield ctx, client


def _branch(client, name):
    source = client.get(_API).json()["default_id"]
    result = client.post(_API, headers=_AUTH, json={"source": source, "branch": name, "create": True})
    assert result.status_code == 200, result.text
    checkout = result.json()["selected_id"]
    return f"{_API}/{checkout}/service"


def _state(client, endpoint):
    response = client.get(endpoint, headers=_AUTH)
    assert response.status_code == 200, response.text
    return response.json()


def _body(state, action):
    return {"action": action, "confirmed": True, "idempotency_key": uuid.uuid4().hex,
            "service_id": state["service_id"], "digest": state.get(action, {}).get("digest", "")}


def _act(client, endpoint, body):
    response = client.post(endpoint, headers=_AUTH, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _reachable(client, endpoint):
    until = time.monotonic() + 8
    while time.monotonic() < until:
        state = _state(client, endpoint)
        if state["url"]:
            return state
        time.sleep(0.06)
    pytest.fail(f"No owned listener: {state}")


def _read(state):
    with urlopen(state["url"], timeout=2) as response:
        return response.read().decode()


def test_service_summary_only_reads_availability_for_the_selected_checkout(order_project, monkeypatch):
    ctx, client = order_project
    endpoint = _branch(client, "preview")
    url = endpoint + "?summary=1"
    checkout = endpoint.split("/")[-2]
    manifest = Path(_state(client, endpoint)["cwd"]) / "package.json"
    monkeypatch.setattr("zf.web.main_bot_service_routes.preview_workspace_tree",
                        lambda *_: pytest.fail("The composer must not snapshot the checkout"))
    assert client.get(url).status_code in (401, 403)
    assert _state(client, url) == {
        "checkout_id": checkout, "has_start": True, "running": False, "port": None,
    }
    manifest.write_text('{"scripts":{"test":"test"}}')
    assert not _state(client, url)["has_start"]
    manifest.write_text('{"scripts":{"start":"node server.js"}}')
    assert _state(client, url)["has_start"]
    manifest.unlink()
    assert not _state(client, url)["has_start"]
    assert (ctx.project_root / "package.json").exists()


def test_two_real_services_retries_log_ownership_and_stale_stop(order_project):
    ctx, client = order_project
    a, b = _branch(client, "amount"), _branch(client, "copy")
    for endpoint in (a, b):
        current = _state(client, endpoint)
        _act(client, endpoint, _body(current, "prepare"))
    first = _state(client, a)
    assert first["ready"] and first["start"]["origin"] == "package.json scripts.dev"
    request = _body(first, "start")
    _act(client, a, request)
    running_a = _reachable(client, a)
    assert _state(client, a + "?summary=1") == {
        "checkout_id": running_a["checkout_id"], "has_start": True,
        "running": True, "port": running_a["port"],
    }
    assert _act(client, a, request)["service_id"] == running_a["service_id"]
    assert client.post(b, headers=_AUTH, json=request).status_code == 409
    target = _state(client, b)
    (Path(target["cwd"]) / "order").write_text("copy")
    target = _state(client, b)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: _act(client, b, _body(target, "start")), range(2)))
    running_b = _reachable(client, b)
    assert {result["pid"] for result in results} == {running_b["pid"]}
    for key in ("pid", "url", "service_id", "port", "checkout_id", "cwd"):
        assert running_a[key] != running_b[key]
    assert _read(running_a) == "10" and _read(running_b) == "copy"
    assert "amount-" in running_a["log"] and "copy-" not in running_a["log"]
    assert "copy-" in running_b["log"] and "amount-" not in running_b["log"]
    assert "secret-log-value" not in running_b["log"]
    with pytest.raises(HTTPException):
        owned_service(ctx, running_a["checkout_id"], running_b["service_id"])
    (Path(running_a["cwd"]) / "order").write_text("21")
    binding = owned_service(ctx, running_a["checkout_id"], running_a["service_id"])
    assert binding["source_digest"] != running_a["source_digest"] and _read(binding) == "21"
    stale = _body(running_b, "stop")
    stopped = _act(client, b, stale)
    assert not stopped["running"] and not stopped["url"]
    assert not _act(client, b, stale)["running"]
    assert not _act(client, b, _body(running_b, "stop"))["running"]
    assert _read(binding) == "21" and (ctx.project_root / "order").read_text() == "10"
    _act(client, b, _body(stopped, "start"))
    replacement = _reachable(client, b)
    assert client.post(b, headers=_AUTH, json=_body(running_b, "stop")).status_code == 409
    assert client.post(b, headers=_AUTH, json=stale).status_code == 409
    assert _read(replacement) == "copy"
    _act(client, b, _body(replacement, "stop"))
    _act(client, a, _body(running_a, "stop"))


def test_permission_declared_commands_and_project_changes(order_project):
    ctx, client = order_project
    target = _branch(client, "copy")
    assert client.get(target).status_code in (401, 403)
    before = _state(client, target)
    body = _body(before, "start")
    cwd = Path(before["cwd"])
    assert client.post(target, json=body).status_code in (401, 403)
    assert client.post(target, headers=_AUTH, json={**body, "confirmed": False}).status_code == 422
    for key in ("command", "cwd", "pid", "url"):
        assert client.post(target, headers=_AUTH, json={**body, key: "bad"}).status_code == 422
    (cwd / "package.json").write_text('{"scripts":{"start":"touch should-not-run"}}')
    assert client.post(target, headers=_AUTH, json=body).status_code == 409
    assert not (cwd / "should-not-run").exists()
    (cwd / "package.json").unlink()
    empty = _state(client, target)
    assert not empty["start"]["command"]
    assert client.post(target, headers=_AUTH, json=_body(empty, "start")).status_code == 409
    ctx.config_path.write_text(ctx.config_path.read_text() + "  scripts: {setup: 'touch setup-changed'}\n")
    assert client.post(target, headers=_AUTH, json=_body(empty, "prepare")).status_code == 409
    assert not (cwd / "setup-changed").exists()
    assert _state(client, target)["prepare"]["command"] == "touch setup-changed"
    _git(cwd, "switch", "--detach", "-q")
    assert client.get(target, headers=_AUTH).status_code == 409


def test_missing_dependency_corrected_in_place(order_project, monkeypatch):
    ctx, client = order_project
    # Darwin lacks Linux /proc. Replace only the host inventory, keeping the
    # actual locks, declared bash command, readiness markers and retry logic.
    if not Path("/proc/self/stat").exists():
        monkeypatch.setattr("zf.runtime.environment_exec.resource_holders", lambda plan: [])
    a, b = _branch(client, "amount"), _branch(client, "copy")
    _act(client, a, _body(_state(client, a), "start"))
    first = _reachable(client, a)
    cwd = Path(_state(client, b)["cwd"])
    ctx.config_path.write_text(ctx.config_path.read_text() + "  scripts: {setup: 'bash setup.sh'}\n")
    setup = cwd / "setup.sh"
    setup.write_text("test -f dependency || { echo missing-dependency >&2; exit 7; }\necho first >.installed\n")
    missing = _state(client, b)
    assert not missing["ready"]
    response = client.post(b, headers=_AUTH, json=_body(missing, "prepare"))
    assert response.status_code == 409 and "missing-dependency" in response.text
    assert not _state(client, b)["ready"]
    (cwd / "dependency").write_text("repaired")
    ready = _act(client, b, _body(_state(client, b), "prepare"))
    assert ready["ready"] and ready["cwd"] == str(cwd) and (cwd / ".installed").is_file()
    assert _git(cwd, "branch", "--show-current") == "copy"
    setup.write_text("echo second >.installed\n")
    assert client.post(b, headers=_AUTH, json=_body(ready, "prepare")).status_code == 409
    assert (cwd / ".installed").read_text().strip() == "first"
    ready = _act(client, b, _body(_state(client, b), "prepare"))
    assert (cwd / ".installed").read_text().strip() == "second"
    _act(client, b, _body(ready, "start"))
    second = _reachable(client, b)
    _act(client, b, _body(second, "stop"))
    assert _read(first) == "10"
    _act(client, a, _body(first, "stop"))


def test_foreign_port_and_forged_log_url_never_count_as_owned(order_project):
    ctx, client = order_project
    b = _branch(client, "copy")
    cwd = Path(_state(client, b)["cwd"])
    with socket.socket() as foreign:
        foreign.bind(("127.0.0.1", 0))
        foreign.listen()
        port = foreign.getsockname()[1]
        (cwd / "package.json").write_text(json.dumps({
            "scripts": {"dev": f"echo http://127.0.0.1:{port}/ && exec sleep 20"},
        }))
        state = _act(client, b, _body(_state(client, b), "start"))
        assert state["running"] and not state["url"]
        with pytest.raises(HTTPException):
            owned_service(ctx, state["checkout_id"], state["service_id"])
        from zf.runtime.checkout_service import _listener
        assert _listener(state["pid"], port) is None
        _act(client, b, _body(state, "stop"))
        assert foreign.getsockname()[1] == port
        assert os.getpid() != state["pid"]


def test_block_secret_commands_and_stop_with_broken_manifest(order_project):
    ctx, client = order_project
    target = _branch(client, "secret-check")
    state = _state(client, target)
    cwd = Path(state["cwd"])
    manifest = cwd / "package.json"
    original = manifest.read_text()
    manifest.write_text(json.dumps({"scripts": {"dev": "TOKEN='sensitive-value' touch denied"}}))
    masked = _state(client, target)
    assert "sensitive-value" not in str(masked)
    denied = client.post(target, headers=_AUTH, json=_body(masked, "start"))
    assert denied.status_code == 409 and not (cwd / "denied").exists()
    assert "sensitive-value" not in denied.text
    manifest.write_text(original)
    _act(client, target, _body(_state(client, target), "start"))
    live = _reachable(client, target)
    manifest.write_text("{")
    ctx.config_path.write_text(ctx.config_path.read_text() + (
        "  scripts: {setup: 'true'}\n  setup_inputs: [missing.lock]\n"
    ))
    changed = _state(client, target)
    assert changed["running"] and not changed["ready"] and "missing.lock" in changed["setup_issue"]
    assert not _act(client, target, _body(live, "stop"))["running"]
    receipts = (ctx.state_dir / "web-actions" / "idempotency.jsonl").read_text()
    assert "sensitive-value" not in receipts and "secret-log-value" not in receipts


def test_natural_exit_releases_lease_and_shutdown_reaps_service(order_project):
    ctx, _ = order_project
    with TestClient(create_app(ctx.state_dir, config=ctx.config, project_root=ctx.project_root)) as client:
        target = _branch(client, "retry")
        manifest = Path(_state(client, target)["cwd"]) / "package.json"
        original = manifest.read_text()
        manifest.write_text(json.dumps({"scripts": {"dev": "echo failed-to-start >&2; exit 3"}}))
        _act(client, target, _body(_state(client, target), "start"))
        until = time.monotonic() + 4
        while time.monotonic() < until:
            state = _state(client, target)
            if not state["running"] and "failed-to-start" in state["log"]:
                assert state["exit_code"] == 3
                break
        else:
            pytest.fail("Command did not exit cleanly")
        manifest.write_text(original)
        _act(client, target, _body(_state(client, target), "start"))
        live = _reachable(client, target)
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", live["port"]), timeout=1)


@pytest.mark.host
@pytest.mark.skipif(Path("/proc/self/stat").exists(), reason="requires a host without Linux procfs")
def test_real_host_without_procfs_never_runs_setup_unfenced(order_project):
    ctx, client = order_project
    target = _branch(client, "guard")
    ctx.config_path.write_text(ctx.config_path.read_text() + "  scripts: {setup: 'touch .installed'}\n")
    current = _state(client, target)
    response = client.post(target, headers=_AUTH, json=_body(current, "prepare"))
    assert response.status_code == 409 and "Linux procfs" in response.text
    assert not (Path(current["cwd"]) / ".installed").exists()
    assert not _state(client, target)["ready"]
