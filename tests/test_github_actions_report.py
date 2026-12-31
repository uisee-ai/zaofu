"""Exercise the isolated runner and the actual check-specific callback on loopback."""

import http.client
import json
import runpy
import ssl
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest

from tests.test_main_bot_operations import wait_ci
from tests.test_main_bot_service import _git, order_project  # noqa: F401
from zf.core.events.factory import event_log_from_project
from zf.web.main_bot_ci import ci_summary

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "report-github-actions.py"
_PATH = "/api/projects/default/main-bot/ci/" + "a" * 32 + "/result"


def environment(origin, path=_PATH):
    return {
        "GITHUB_SERVER_URL": "https://github.com", "GITHUB_SHA": "b" * 40,
        "GITHUB_REPOSITORY": "shop/orders", "GITHUB_RUN_ID": "1357", "GITHUB_RUN_ATTEMPT": "2",
        "ZF_CI_RESULT": "failure", "ZF_CI_STEP": "verify", "ZF_CI_CHECK": "node",
        "ZF_CI_TOKEN": "x" * 48, "ZF_CI_CALLBACK_URL": origin + path, "ZF_CI_TRUSTED_ORIGIN": origin,
        "GITHUB_TOKEN": "unrelated-secret", "ZF_WEB_ACTION_TOKEN": "no-web-access",
    }


def run(env, error=None):
    result = subprocess.run([sys.executable, "-I", str(_SCRIPT)], env=env, capture_output=True, text=True, timeout=15)
    for name in ("ZF_CI_TOKEN", "ZF_CI_CALLBACK_URL", "GITHUB_TOKEN", "ZF_WEB_ACTION_TOKEN"):
        assert env[name] not in result.stdout + result.stderr
    if error:
        assert result.returncode != 0 and result.stdout == "" and error in result.stderr
        assert "Traceback" not in result.stderr
        return
    assert result.returncode == 0 and not result.stderr
    return json.loads(result.stdout)


@pytest.fixture
def listener():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            server.calls.append(self.path)
            status, body = server.reply(self.path, self.headers, raw)
            self.send_response(status)
            self.send_header("Location", "/trap")
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.calls = []
        server.origin = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(timeout=2)


def test_runner_bound_callbacks_and_evidence(order_project, listener):
    ctx, client = order_project

    def forward(path, headers, raw):
        assert all(name not in headers for name in ("X-ZF-Web-Token", "Authorization", "Cookie"))
        assert b"unrelated-secret" not in raw and b"no-web-access" not in raw
        assert headers["X-ZF-CI-Token"].encode() not in raw
        response = client.post(path, content=raw, headers={
            "content-type": headers["Content-Type"], "x-zf-ci-token": headers["X-ZF-CI-Token"],
        })
        return response.status_code, response.content

    listener.reply = forward
    root = ctx.project_root
    head = _git(root, "rev-parse", "HEAD")
    path, headers, _ = wait_ci(client, head, "1357")
    env = {**environment(listener.origin, path), "GITHUB_SHA": head, "ZF_CI_TOKEN": headers["x-zf-ci-token"]}
    run({**env, "ZF_CI_TOKEN": "y" * 48}, "HTTP 403")
    for field, wrong in (("GITHUB_SHA", "f" * 40), ("GITHUB_RUN_ID", "99"), ("GITHUB_REPOSITORY", "fork/orders"),
                         ("ZF_CI_CHECK", "unit"), ("ZF_CI_STEP", "other")):
        run({**env, field: wrong}, "HTTP 409")
    assert ci_summary(ctx.state_dir, "default", "orders")[0]["status"] == "waiting"
    for duplicate in (False, True):
        assert run(env) == {"id": path.split("/")[-2], "status": "failed", "duplicate": duplicate}
    run({**env, "ZF_CI_RESULT": "success"}, "HTTP 409")
    run({**env, "GITHUB_RUN_ATTEMPT": "3"}, "HTTP 409")

    (root / "order").write_text("11")
    _git(root, "-c", "user.name=Tester", "-c", "user.email=test@example.org", "commit", "-qm", "fix", "--", "order")
    new_head = _git(root, "rev-parse", "HEAD")
    new_path, new_headers, _ = wait_ci(client, new_head, "1358")
    green = {**environment(listener.origin, new_path), "GITHUB_SHA": new_head, "GITHUB_RUN_ID": "1358",
             "ZF_CI_RESULT": "success", "ZF_CI_TOKEN": new_headers["x-zf-ci-token"]}
    run({**green, "ZF_CI_TOKEN": env["ZF_CI_TOKEN"]}, "HTTP 403")
    assert run(green) == {"id": new_path.split("/")[-2], "status": "passed", "duplicate": False}
    current, previous = ci_summary(ctx.state_dir, "default", "orders")
    assert (current["head"], current["status"]) == (new_head, "passed")
    assert (previous["head"], previous["status"]) == (head, "failed")
    assert previous["source_ref"] == "https://github.com/shop/orders/actions/runs/1357/attempts/2"
    assert previous["failed_tests"] == [] and head in previous["summary"] and "failure" in previous["summary"]
    assert env["ZF_CI_TOKEN"] not in (ctx.state_dir / previous["evidence_ref"]).read_text()
    events = event_log_from_project(ctx.state_dir, config=ctx.config).read_all()
    assert sum(e.payload.get("action") == "main-agent-ci-result" for e in events) == 2


@pytest.mark.parametrize(("field", "value"), [
    ("ZF_CI_RESULT", "skipped"), ("ZF_CI_RESULT", "cancelled"), ("ZF_CI_RESULT", "passed"),
    ("ZF_CI_RESULT", ""), ("ZF_CI_RESULT", "unknown"), ("ZF_CI_RESULT", "failure\n"),
    ("GITHUB_REPOSITORY", "repo/.."), ("GITHUB_SHA", "a123"), ("GITHUB_RUN_ID", "0"),
    ("GITHUB_RUN_ATTEMPT", "?secret"), ("GITHUB_SERVER_URL", "https://token@github.com/"),
    ("ZF_CI_STEP", "bad\r\nheader"), ("ZF_CI_TOKEN", "x\nfoo"),
])
def test_invalid_result_or_metadata_sent_nowhere(listener, field, value):
    run({**environment(listener.origin), field: value}, field)
    assert not listener.calls


def test_credential_cannot_enter_ci_evidence(listener):
    env = environment(listener.origin)
    run({**env, "ZF_CI_CHECK": env["ZF_CI_TOKEN"]}, "Credential")
    assert not listener.calls


def test_direct_https_verifies_certificates_and_hides_network_errors(monkeypatch, capsys):
    env = environment("https://zf.example.org")
    connections = []

    def connect(conn):
        assert conn._context.verify_mode == ssl.CERT_REQUIRED and conn._context.check_hostname
        connections.append((conn.host, conn.port))
        raise ssl.SSLError(env["ZF_CI_TOKEN"])

    monkeypatch.setattr(http.client.HTTPSConnection, "connect", connect)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example.org")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(sys, "argv", [str(_SCRIPT)])
    assert runpy.run_path(str(_SCRIPT))["main"]() == 1
    assert connections == [("zf.example.org", 443)]
    assert env["ZF_CI_TOKEN"] not in capsys.readouterr().err


@pytest.mark.parametrize(("origin", "callback"), [
    ("http://192.0.2.4", "http://192.0.2.4" + _PATH),
    ("http://127.0.0.1.example.org", "http://127.0.0.1.example.org" + _PATH),
    ("https://zf.example.org", "https://zf.example.org.evil.example" + _PATH),
    ("https://zf.example.org", "https://zf.example.org@evil.example" + _PATH),
    ("https://zf.example.org", "https://zf.example.org:9999" + _PATH),
    ("https://zf.example.org", "https://zf.example.org" + _PATH + "?token=secret"),
    ("https://zf.example.org", "https://zf.example.org" + _PATH.replace("default", "..")),
    ("https://zf.example.org", "https://zf.example.org" + _PATH.replace("default", "%2f")),
    ("https://zf.example.org/path", "https://zf.example.org/path" + _PATH),
    ("https://token@zf.example.org", "https://token@zf.example.org" + _PATH),
])
def test_untrusted_destinations_rejected_before_connect(monkeypatch, origin, callback):
    def forbidden(*args, **kwargs):
        pytest.fail("Connection attempted")

    monkeypatch.setattr(http.client, "HTTPConnection", forbidden)
    monkeypatch.setattr(http.client, "HTTPSConnection", forbidden)
    for key, value in {**environment(origin), "ZF_CI_CALLBACK_URL": callback}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(sys, "argv", [str(_SCRIPT)])
    assert runpy.run_path(str(_SCRIPT))["main"]() == 1


def test_redirect_http_errors_invalid_receipts_and_credential_echo(listener):
    env = environment(listener.origin)
    token = env["ZF_CI_TOKEN"]
    receipt = {"id": "a" * 32, "status": "failed", "duplicate": False, "extra": token}
    for status in (307, 308, 422, 500):
        listener.reply = lambda *args: (status, token.encode())
        run(env, f"HTTP {status}")
    assert listener.calls == [_PATH] * 4
    for update in ({"id": token}, {"status": "passed"}, {"duplicate": 1}, {"extra": token * 100}):
        listener.reply = lambda *args: (200, json.dumps({**receipt, **update}).encode())
        run(env, "receipt")
    listener.reply = lambda *args: (200, token.encode())
    run(env, "receipt")
    listener.reply = lambda *args: (200, json.dumps(receipt).encode())
    assert run(env) == {"id": "a" * 32, "status": "failed", "duplicate": False}
