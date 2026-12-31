import asyncio
import base64
import hashlib
import json
from types import SimpleNamespace
import time

import pytest

from zf.web import cloud_sandbox, sandbox_files, sandbox_worker
from zf.web.project_command_tools import ProjectCommandTools
from zf.web.project_sandbox import pinned


def encoded(content):
    return base64.b64encode(content).decode()


def test_snapshots_exclude_state_and_reject_collision_and_links(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    (root / "a").write_bytes(b"initial")
    (root / ".env").write_bytes(b"fixture")
    (root / "state").mkdir()
    (root / "state/probe").touch()
    with pinned(root) as fd:
        initial = sandbox_files.snapshot(fd, "state")
        assert initial == {"a": encoded(b"initial")}
        for unsafe in ("../a", "a/../b", ".git/config", "/absolute", "state/probe", "zf.yaml",
                       "secrets.json", ".env", "key.pem", "x/credentials"):
            with pytest.raises(ValueError):
                sandbox_files.writeback(fd, "state", initial, {unsafe: ""})
        (root / "a").write_text("concurrent")
        with pytest.raises(ValueError):
            sandbox_files.writeback(fd, "state", initial, {})
        assert (root / "a").read_text() == "concurrent"
        (root / "a").write_bytes(b"initial")
        (root / "link").symlink_to(tmp_path)
        with pytest.raises(ValueError):
            sandbox_files.snapshot(fd, "state")
        (root / "link").unlink()
        (root / "link").hardlink_to(root / "a")
        with pytest.raises(ValueError):
            sandbox_files.snapshot(fd, "state")
        (root / "link").unlink()

        stage = sandbox_files._stage

        def fail_on_second(folder, name, data, mode=0o600):
            if data == b"fail":
                raise OSError
            stage(folder, name, data, mode)

        monkeypatch.setattr(sandbox_files, "_stage", fail_on_second)
        with pytest.raises(OSError):
            sandbox_files.writeback(fd, "state", initial, {"a": "", "sub/b": encoded(b"fail")})
        assert sandbox_files.snapshot(fd, "state") == initial
        assert not (root / "sub").exists()
        sandbox_files.writeback(fd, "state", initial, {"sub/renamed": encoded(b"ok")})
        assert (root / "sub/renamed").read_bytes() == b"ok"
        assert not (root / "a").exists()


def test_ticket_rejects_replay_expiry_wrong_bytes_and_scope():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    grants = sandbox_worker.Grants(key.public_key().public_bytes_raw())

    def grant(call, scope="a", ttl=10):
        message = json.dumps(dict(protocol=sandbox_worker.PROTOCOL, id=call, scope=scope,
                                  expires=time.time()+ttl, digest=hashlib.sha256(b"job").hexdigest())).encode()
        return dict(message=encoded(message), signature=encoded(key.sign(message)))

    assert grants.consume(grant("first"), b"job") == "first"
    for ticket, body in [(grant("second"), b"bad"), (grant("first"), b"job"),
                         (grant("second", ttl=-1), b"job"), (grant("second", "b"), b"job")]:
        with pytest.raises(ValueError):
            grants.consume(ticket, body)


@pytest.mark.parametrize("backend", ["codex-headless", "claude-headless"])
def test_provider_calls_current_policy_and_finish_before_writeback(tmp_path, monkeypatch, backend):
    root = tmp_path / "work"
    root.mkdir()
    state = root / "state"
    monkeypatch.setenv("ZF_PROJECT_SANDBOX", sandbox_worker.PROTOCOL)
    a = SimpleNamespace(turn_id="turn", attempt_id="attempt", backend=backend, session_id="sess",
                        boundary=["unit", "workspace_writer"], profile="workspace_writer")
    tools = ProjectCommandTools(root, state, a, "thread")
    ctx = SimpleNamespace(project_root=root, state_dir=state,
                          config=SimpleNamespace(observability=SimpleNamespace(controller=SimpleNamespace(project_id="p"))))
    binding = (SimpleNamespace(hosting="cloud", workspace_id="w"), dict(deployment_id="d", generation=1), ctx)
    monkeypatch.setattr(cloud_sandbox, "project_binding", lambda _: binding)
    monkeypatch.setattr(cloud_sandbox, "current_policy", lambda *a: {"version": 2})
    calls = []
    allow = False

    class Transport:
        def __init__(self, *_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def request(self, method, path, body):
            assert path == "/internal/v1/me/project-sandbox" and method == "POST"
            assert "command" not in body and "files" not in body
            calls.append(body)
            if body["action"] == "finish" and not allow:
                raise RuntimeError
            return dict(body, workspace_id="w", status="ready" if body["action"] == "prepare" else "closed")

    monkeypatch.setattr(cloud_sandbox, "WorkspaceTransport", Transport)

    def run(grant, payload):
        assert grant["digest"] == hashlib.sha256(payload).hexdigest()
        assert json.loads(payload)["files"] == {}
        return dict(status="ok", code=0, output="ok", files={"app.js": encoded(b"42")})

    monkeypatch.setattr(cloud_sandbox, "_exchange", run)

    def call(call_id):
        if backend == "codex-headless":
            request = dict(tool="project_shell", callId=call_id, turnId="turn", threadId="thread",
                           arguments={"command": "fixture"})
            return tools.codex_call(request, "thread", "turn")["success"]
        sdk = SimpleNamespace(tool=lambda name, *_: lambda fn: (name, fn), create_sdk_mcp_server=lambda **kw: kw)
        fn = dict(tools.claude_options(sdk)["mcp_servers"]["project"]["tools"])["project_shell"]
        return not asyncio.run(fn({"command": "fixture"}))["is_error"]

    assert not call("1") and not (root / "app.js").exists()
    allow = True
    assert call("2") and (root / "app.js").read_bytes() == b"42"
    assert [x["action"] for x in calls] == ["prepare", "finish"] * 2
    assert calls[0]["session"] == calls[-1]["session"]
    monkeypatch.setenv("ZF_PROJECT_SANDBOX", "invalid")
    assert not call("3")
