"""Exercise the board pilot through its authenticated parent-chat action."""

import json
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from zf.core.config.browser import BrowserConfig, parse_browser
from zf.core.config.loader import load_config
from zf.web import main_bot_browser as board
from zf.web import main_bot_providers
from zf.web.browser_provider import _permission
from zf.web.browser_runner import FILES, STEPS
from zf.web.browser_tool import process
from zf.web.chat_checkout import checkout_catalog
from zf.web.server import create_app

API = "/api/projects/default/main-bot/threads"
BOARD = API + "/orders/browser"


@pytest.fixture
def lab(tmp_path, monkeypatch, request):
    monkeypatch.setattr("zf.web.main_bot_providers._operator_backend_command_status", lambda key: (True, ""))
    monkeypatch.setattr("zf.web.main_bot_providers._login", lambda key: "unknown")
    monkeypatch.setitem(main_bot_providers._BOARD, "codex-headless", "git")
    root = tmp_path / "board"
    root.mkdir()
    state = tmp_path / "data"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    (state / "events.jsonl").touch()
    for name in FILES:
        (root / name).write_text("fixture\n")
    cfg = root / "zf.yaml"
    cfg.write_text(f"project:\n  name: board\n  state_dir: {state}\nbrowser:\n  enabled: true\n")
    if getattr(request, "param", None) == "journey":
        with cfg.open("a") as stream:
            stream.write("""  journey:
    entry: index.html
    assets: []
    steps:
      - {action: reload}
      - {action: fill, selector: '#promo', value: SUNSET}
      - {action: click, selector: '#apply'}
      - {action: expect, selector: '#note', value: Discount}
""")
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "board-test")
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")
    for args in (["init", "-q"], ["add", "--", *FILES], ["commit", "-qm", "fixture"]):
        subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
            cwd=root,
            check=True,
        )
    tree = checkout_catalog(root)["worktrees"][0]
    client = TestClient(create_app(state, config=load_config(cfg), project_root=root))
    assert client.post(BOARD, json={"action": "list"}).status_code in (401, 403)
    client.headers["x-zf-web-token"] = "board-test"
    assert client.post(API, json={"thread_id": "orders"}).is_success
    body = {"action": "preview", "checkout_id": tree["id"], "backend": "codex-headless"}
    preview = client.post(BOARD, json=body)
    assert preview.is_success, preview.text
    yield (
        client,
        root,
        {**body, "action": "start", "binding": preview.json(), "request_id": "request-01", "confirmed": True},
    )
    client.close()


def wait_for_finish(client, ident):
    for _ in range(100):
        status = client.post(BOARD, json={"action": "list"}).json()["runs"][0]["status"]
        if status not in ("running", "stopping"):
            return client.post(BOARD, json={"action": "read", "id": ident}).json()
        time.sleep(0.05)
    pytest.fail("browser did not stop")


def test_authenticated_snapshot_receipt(lab, monkeypatch):
    client, root, body = lab
    seen = []

    def run(policy, engine, files, deadline, cancelled, attempt, provider, progress):
        seen.append(engine)
        progress(attempt["mode"], 4)
        assert set(files) == set(FILES)
        attempt.update(
            status="passed",
            steps=[
                dict(
                    op=s,
                    items=1 if s == "filter" else 2,
                    ok=True,
                    owner="",
                    status="",
                    dataHash="hash",
                    png="fixture",
                )
                for s in STEPS
            ],
        )

    monkeypatch.setattr(board, "run_check", run)
    assert client.post(BOARD, json={**body, "confirmed": False}).status_code == 409
    first = client.post(BOARD, json=body).json()
    ident = first["id"]
    assert client.post(BOARD, json=body).json()["id"] == ident
    assert client.post(BOARD, json={**body, "backend": "antigravity-headless"}).status_code == 409
    proof = wait_for_finish(client, ident)
    assert proof["status"] == "passed" and not proof["stale"], proof
    assert proof["digest"].startswith("sha256:")
    assert seen == ["agent-browser", "playwright"]
    exported = client.post(BOARD, json={"action": "report", "id": ident}).json()["html"]
    assert "independent" in exported and "<script" not in exported
    (root / "board.mjs").write_text("other")
    assert client.post(BOARD, json={**body, "request_id": "request-02"}).status_code == 409
    assert client.post(BOARD, json={"action": "read", "id": ident}).json()["stale"]
    artifact = next((root.parent / "data" / "artifacts" / "webchat").glob("*/*/body"))
    artifact.write_bytes(b"wrong")
    assert client.post(BOARD, json={"action": "read", "id": ident}).json()["status"] == "unverified"
    assert client.post(BOARD, json={"action": "report", "id": ident}).status_code == 409
    monkeypatch.setattr(board, "browser_scope", lambda *_: "another-user")
    assert client.post(BOARD, json={"action": "read", "id": ident}).status_code == 409


def test_browser_rechecks_native_cli_after_preview(lab, monkeypatch):
    client, _, body = lab
    monkeypatch.setitem(main_bot_providers._BOARD, "codex-headless", "unavailable-board-command")
    result = client.post(BOARD, json=body)
    assert result.status_code == 409 and "missing_cli" in result.text
    assert not client.post(BOARD, json={"action": "list"}).json()["runs"]


def test_reject_unreviewed_provider_and_sensitive_sources(lab):
    client, root, body = lab
    assert client.post(BOARD, json={**body, "backend": "antigravity-headless"}).status_code == 409
    preview = {**body, "action": "preview"}
    (root / "index.html").write_text('<input type="password">')
    assert client.post(BOARD, json=preview).status_code == 409
    (root / "index.html").unlink()
    (root / "index.html").symlink_to("model.mjs")
    assert client.post(BOARD, json=preview).status_code == 409
    assert not client.post(BOARD, json={"action": "list"}).json()["runs"]


def test_stop_no_restart(lab, monkeypatch):
    client, _, body = lab

    def wait(policy, engine, files, deadline, cancelled, attempt, provider, progress):
        while not cancelled() and time.monotonic() < deadline:
            time.sleep(0.05)
        raise board.Blocked("stopped")

    monkeypatch.setattr(board, "run_check", wait)
    ident = client.post(BOARD, json=body).json()["id"]
    assert client.post(BOARD, json={**body, "request_id": "request-02"}).status_code == 409
    assert client.post(BOARD, json={"action": "stop", "id": ident}).is_success
    assert wait_for_finish(client, ident)["status"] == "cancelled"
    assert client.post(BOARD, json=body).json()["status"] == "cancelled"


@pytest.mark.parametrize("failure", ["startup", "denied", "assertion", "unknown_write", "stopped"])
def test_fallback_is_limited_to_pristine_startup(failure, monkeypatch):
    result = {"attempts": [], "calls": []}

    def fail(policy, engine, files, deadline, cancelled, attempt, provider, progress):
        if engine != "agent-browser":
            attempt.update(status="passed")
            return
        if failure == "unknown_write":
            attempt.update(steps=[{"ok": True}])
        if failure == "assertion":
            attempt.update(steps=[{"ok": False}])
        if failure in ("startup", "unknown_write", "stopped"):
            raise board.StartupFailure(failure)
        raise board.Blocked(failure)

    monkeypatch.setattr(board, "run_check", fail)
    args = (
        BrowserConfig(),
        {},
        "codex-headless",
        time.monotonic() + 50,
        lambda: failure == "stopped",
        result,
    )
    if failure == "startup":
        board._check(*args)
        assert [x["mode"] for x in result["attempts"]] == ["model", "fallback", "independent"]
    else:
        with pytest.raises(board.Blocked, match=failure):
            board._check(*args)
        assert len(result["attempts"]) == 1


def test_provider_and_config_fail_closed():
    assert not parse_browser({}).enabled
    for value in (None, {"enabled": "yes"}, {"max_steps": True}, {"runtime": "other"}, {"args": "--foo"}):
        with pytest.raises(ValueError):
            parse_browser(value)
    args = {"ServerName": "zfboard", "ToolName": "board_step", "Arguments": {"op": "seed"}}
    request = {"toolCall": {"name": "call_mcp_tool", "rawInput": args}}
    assert _permission(request, "seed") == {"behavior": "allow"}
    assert _permission(request, "reload") == {"behavior": "deny"}
    with pytest.raises(ValueError):
        process("tools/call", {"name": "board_step", "arguments": {"op": "seed", "url": "x"}}, "")

def test_persistence_binds_confirmation_and_both_attempts(lab, monkeypatch):
    from zf.web.browser_runner import PERSIST, SCENARIOS
    from zf.web.main_bot_delivery import _passed

    client, _, body = lab
    request = {**body, "action": "preview", "scenario": PERSIST}
    assert client.post(BOARD, json={**request, "scenario": "arbitrary"}).status_code == 409
    binding = client.post(BOARD, json=request).json()
    assert binding["scenario"] == PERSIST
    assert client.post(BOARD, json={**body, "scenario": PERSIST}).status_code == 409
    assert client.post(BOARD, json={**body, "binding": binding}).status_code == 409

    def run(policy, engine, files, deadline, cancelled, attempt, provider, progress):
        assert attempt["scenario"] == PERSIST
        attempt.update(status="passed", steps=[
            dict(op=op, items=1, owner="", status="", ok=True, dataHash=("old" if i < 2 else "new"),
                 png="image", ticket_status="待处理" if i < 2 else "已完成", ticket_id_hash="same")
            for i, op in enumerate(SCENARIOS[PERSIST])
        ])

    monkeypatch.setattr(board, "run_check", run)
    started = client.post(BOARD, json={**body, "scenario": PERSIST, "binding": binding}).json()
    ident = started["id"]
    assert wait_for_finish(client, ident)["status"] == "passed"
    receipt = client.post(BOARD, json={"action": "read", "id": ident}).json()
    assert _passed(receipt, binding) and not _passed(receipt, body["binding"])
    html = client.post(BOARD, json={"action": "report", "id": ident}).json()["html"]
    assert "工单创建、编辑与持久化" in html and "已完成" in html and "筛选与清除" not in html
    for attempt in receipt["attempts"]:
        last = attempt["steps"][-1]
        for field in ("ticket_id_hash", "ticket_status", "dataHash", "op"):
            with monkeypatch.context() as patch:
                patch.setitem(last, field, "changed")
                assert not _passed(receipt, binding)


def test_static_journey_is_declarative_and_binds_source_and_proof(lab):
    from types import SimpleNamespace

    from zf.web.browser_runner import JOURNEY, SCENARIOS, valid_proof
    from zf.web.main_bot_browser import snapshot
    from zf.web.main_bot_delivery import _failure

    _, root, body = lab
    steps = [{"action": "fill", "selector": "#count", "value": "4"},
             {"action": "click", "selector": "#calculate"},
             {"action": "reload"},
             {"action": "expect", "selector": "#result", "value": "32 人时"}]
    spec = {"entry": "estimate.html", "assets": ["calculate.js", "base.css"], "steps": steps}
    config = parse_browser({"journey": spec})
    ctx = SimpleNamespace(project_root=root, state_dir=root.parent / "data", config=SimpleNamespace(browser=config))
    for name in [spec["entry"], *spec["assets"]]:
        (root / name).write_text("example\n")
    request = (ctx, body["checkout_id"], body["backend"], JOURNEY)
    binding, files = snapshot(*request)
    assert set(files) == {"estimate.html", "calculate.js", "base.css"}
    assert binding["policy"]["journey"] == spec
    (root / "calculate.js").write_text("updated\n")
    assert snapshot(*request)[0]["source"] != binding["source"]
    (root / "calculate.js").unlink()
    (root / "calculate.js").symlink_to(root / "board.mjs")
    with pytest.raises(ValueError, match="unsafe"):
        snapshot(*request)
    with pytest.raises(ValueError, match="verification-only"):
        _failure({"status": "failed", "binding": binding})
    proof = [dict(op=op, action=step["action"], matched=step["action"] == "expect", dataHash="data",
                  ok=True, png="image") for op, step in zip(SCENARIOS[JOURNEY], steps)]
    assert valid_proof(JOURNEY, proof)
    proof[-1]["matched"] = False
    assert not valid_proof(JOURNEY, proof)
    for invalid in ({"entry": "../outside.html"}, {"assets": ["secrets.json"]},
                    {"steps": steps[:3]}, {"steps": steps[:3] + [steps[1]]},
                    {"steps": [dict(steps[0], selector="input, iframe")] + steps[1:]},
                    {"steps": [dict(steps[0], action="execute")] + steps[1:]},
                    {"steps": [dict(steps[0], url="https://example.invalid")] + steps[1:]}):
        with pytest.raises(ValueError):
            parse_browser({"journey": {**spec, **invalid}})
    with pytest.raises(ValueError):
        parse_browser({"journey": spec, "runtime": "native"})


def test_agent_browser_uses_read_only_launcher_with_sandbox_flags_preserved(tmp_path, monkeypatch):
    from zf.web import browser_runner

    launcher = browser_runner.DRIVER.with_name("browser_chrome.sh")
    chrome = tmp_path / "capture"
    chrome.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
    chrome.chmod(0o700)
    monkeypatch.setenv("ZF_CHROME", str(chrome))
    result = subprocess.check_output(
        [launcher, "--no-sandbox", "--lang=en", "--disable-setuid-sandbox", "two words"], text=True,
    )
    assert result.splitlines() == ["--lang=en", "two words"]

    monkeypatch.setattr(browser_runner, "_binary", lambda name: f"/tools/{name}")
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(
        args, 0, stdout="sha256:" + "a" * 64,
    ))
    args, _, _ = browser_runner._command(BrowserConfig(), "agent-browser", "lab")
    assert f"{launcher}:/app/browser_chrome.sh:ro" in args
    profile = browser_runner.DRIVER.with_name("browser_seccomp.json")
    assert f"seccomp={profile}" in args
    assert json.loads(profile.read_text())["defaultAction"] == "SCMP_ACT_ERRNO"
    assert args[args.index("--network") + 1] == "none"
    assert "no-new-privileges" in args and "--read-only" in args
    assert "exec" not in args[args.index("--tmpfs") + 1].split(",")


@pytest.mark.parametrize("lab", ["journey"], indirect=True)
def test_browser_run_binds_verified_delivery_and_rejects_tree_drift(lab, tmp_path, monkeypatch):
    from zf.web.browser_runner import JOURNEY, SCENARIOS
    from tests.test_main_bot_deliveries import URL, seed_delivery
    from tests.test_main_bot_review import git

    client, root, start = lab
    git(root, "add", "--", "zf.yaml")
    git(root, "commit", "-qm", "track project configuration")
    seed_delivery(tmp_path / "data", git(root, "rev-parse", "HEAD"))
    item, = client.get(URL).json()["items"]
    delivery = {key: item[key] for key in ("id", "run_id", "commit")}
    start["scenario"] = JOURNEY
    preview = {**start, "action": "preview", "delivery": delivery}
    response = client.post(BOARD, json=preview)
    assert response.is_success, response.text
    assert response.json()["delivery"] == delivery
    assert client.post(BOARD, json={**preview, "delivery": dict(delivery, run_id="other")}).is_error
    bound = {**start, "binding": response.json(), "delivery": delivery}
    assert client.post(BOARD, json={**bound, "delivery": None}).is_error

    def check(policy, engine, files, deadline, cancelled, attempt, provider, progress):
        assert set(files) == {"index.html"}
        attempt.update(status="passed", steps=[
            dict(op=op, action=step["action"], matched=step["action"] == "expect", dataHash="data",
                 ok=True, png="image") for op, step in zip(SCENARIOS[JOURNEY], policy.journey["steps"])
        ])

    monkeypatch.setattr(board, "run_check", check)
    result = client.post(BOARD, json=bound)
    assert result.is_success, result.text
    ident = result.json()["id"]
    proof = wait_for_finish(client, ident)
    assert proof["status"] == "passed" and proof["digest"] and not proof["stale"], proof
    assert proof["binding"]["delivery"] == delivery
    assert client.post(BOARD, json=bound).json()["id"] == ident
    (root / "index.html").write_text("changed")
    assert client.post(BOARD, json={**bound, "request_id": "different"}).is_error
    assert client.post(BOARD, json={"action": "read", "id": ident}).json()["stale"]
