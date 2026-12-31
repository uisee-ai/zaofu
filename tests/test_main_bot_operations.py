"""Two independent browser profiles, a temporary Git project, and real application routes."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.test_main_bot_service import _API, _AUTH, _branch, _git, _state, order_project  # noqa: F401
from zf.core.events.factory import event_log_from_project
from zf.web import main_bot_analysis, main_bot_ci, main_bot_handoff, main_bot_operations  # noqa: F401
from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.server import create_app

_BASE = "/api/projects/default/main-bot"
_OP = _BASE + "/threads/orders/operations/"
_HANDOFF = _OP + "handoff"


def start(client):
    res = client.post(_OP + "register", headers=_AUTH)
    assert res.status_code == 200, res.text
    return res.json()["browser"]


def transfer(client, checkout, action="view", previous=None, status=200, **kwargs):
    data = {"action": action, "checkout_id": checkout}
    if previous:
        data.update(version=previous["version"], revision=previous["handoff"].get("revision", ""))
    res = client.post(_HANDOFF, headers=_AUTH, json={**data, **kwargs})
    assert res.status_code == status, res.text
    return res.json()


def test_transfer_fences_old_operator_and_preserves_other_worktrees(order_project):
    ctx, alice = order_project
    root = ctx.project_root
    endpoint = _branch(alice, "amount")
    tree = _state(alice, endpoint)
    checkout = tree["checkout_id"]
    cwd = Path(tree["cwd"])
    (cwd / "order").write_text("21")
    (cwd / "unrun.test.cjs").write_text("require('node:test')('order',()=>{});")
    assert alice.post(_OP + "register").status_code in (401, 403)
    first = start(alice)
    with TestClient(alice.app) as bob:
        second = start(bob)
        assert first != second and start(alice) == first
        view = transfer(alice, checkout)
        assert view["branch"] == "amount" and view["untested"] == ["unrun.test.cjs"]
        assert {f["path"] for f in view["files"]} == {"order", "unrun.test.cjs"}
        claimed = transfer(alice, checkout, "claim", view)
        transfer(bob, checkout, "release", claimed, status=409)
        offer = transfer(alice, checkout, "offer", claimed, recipient=second, next_step="test negative quantities")
        transfer(alice, checkout, "accept", offer, status=409)
        (cwd / "order").write_text("22")
        transfer(bob, checkout, "accept", transfer(bob, checkout), status=409)
        updated = transfer(alice, checkout, "offer", transfer(alice, checkout), recipient=second, next_step="check price")
        accepted = transfer(bob, checkout, "accept", updated)
        assert accepted["handoff"]["owner"] == second
        assert accepted["handoff"]["next_step"] == "check price"
        assert accepted["history"][0]["previous"] == first
        transfer(bob, checkout, "accept", updated, status=409)
        payload = {"project_id": "default", "checkout_id": checkout, "thread_key": "orders", "message": "test"}
        assert alice.post("/api/actions/chat-orchestrator", headers=_AUTH, json=payload).status_code == 403
        assert alice.post("/api/projects/default/actions/chat-orchestrator", headers=_AUTH, json={
            "project_id": "default", "payload": {**payload, "thread_key": "another"},
        }).status_code == 403
        queue = "/api/projects/default/webchat/queue"
        body = {**payload, "thread_id": "orders", "conversation_id": "kanban-agent:default", "idempotency_key": "q1"}
        assert alice.post(queue, headers=_AUTH, json=body).status_code == 403
        assert alice.post("/api/projects/default/terminal-sessions", headers=_AUTH,
                          json={"checkout_id": checkout}).status_code == 403
        assert alice.post(endpoint, headers=_AUTH, json={}).status_code == 403
        assert bob.post(endpoint, headers=_AUTH, json={}).status_code == 422
        assert bob.post(queue, json=body).status_code in (401, 403)
        assert bob.post(queue, headers=_AUTH, json=body).status_code == 201
        transfer(bob, checkout, "release", accepted, status=409)
        assert (root / "order").read_text() == "10" and (cwd / "order").read_text() == "22"
        primary = alice.get(_API).json()["default_id"]
        assert alice.post(_API + "/" + primary + "/service", headers=_AUTH, json={}).status_code == 422
        with TestClient(create_app(ctx.state_dir, project_root=root, config=ctx.config)) as after:
            assert after.post(queue, headers=_AUTH, json=body).status_code == 403
            after.cookies.update(bob.cookies)
            assert transfer(after, checkout)["handoff"]["owner"] == second


def test_only_owner_can_release_after_external_branch_change(order_project):
    ctx, owner = order_project
    checkout = owner.get(_API).json()["default_id"]
    start(owner)
    transfer(owner, checkout, "claim", transfer(owner, checkout))
    _git(ctx.project_root, "switch", "-qc", "renamed")
    changed = owner.get(_API).json()["default_id"]
    assert changed != checkout
    with TestClient(owner.app) as other:
        start(other)
        assert other.post("/api/projects/default/terminal-sessions", headers=_AUTH, json={}).status_code == 403
        transfer(other, changed, "release", transfer(other, changed), status=409)
    assert not transfer(owner, changed, "release", transfer(owner, changed))["handoff"]


def wait_ci(client, head, run):
    checkout = client.get(_API).json()["default_id"]
    binding = dict(repository="shop/orders", run_id=run, step="verify", check="node", head=head)
    response = client.post(_OP + "ci-wait", headers=_AUTH, json={**binding, "checkout_id": checkout})
    assert response.status_code == 200, response.text
    data = response.json()
    return (_BASE + "/ci/" + data["id"] + "/result", {"x-zf-ci-token": data["callback_token"]}, binding)


def test_ci_deduplication_provenance_and_late_versions(order_project):
    ctx, client = order_project
    root = ctx.project_root
    old, old_key, previous = wait_ci(client, _git(root, "rev-parse", "HEAD"), "one")
    (root / "order").write_text("21")
    _git(root, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm",
         "test: change order", "--", "order")
    path, key, fields = wait_ci(client, _git(root, "rev-parse", "HEAD"), "two")
    evidence = {**fields, "result": "failed", "summary": "negative quantity", "failed_tests": ["order.test.cjs"],
                "source_ref": "build/2/test.log"}
    assert client.post(path, headers=_AUTH, json=evidence).status_code == 403
    assert client.post(path, headers=old_key, json=evidence).status_code == 403
    for k in fields:
        assert client.post(path, headers=key, json={**evidence, k: "other"}).status_code == 409
    assert client.post(path, headers=key, json={**evidence, "source_ref": ""}).status_code == 422
    assert main_bot_ci.ci_summary(ctx.state_dir, "default", "orders")[0]["status"] == "needs_evidence"
    assert client.post(path, headers=key, json={**evidence, "summary": "TOKEN=do-not-store"}).status_code == 409
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: client.post(path, headers=key, json=evidence).json(), range(2)))
    assert sorted(r["duplicate"] for r in results) == [False, True]
    assert client.post(path, headers=key, json={**evidence, "summary": "changed"}).status_code == 409
    assert client.post(old, headers=old_key, json={
        **previous, "result": "passed", "summary": "suite passed", "source_ref": "build/1/log",
    }).status_code == 200
    current, prior = main_bot_ci.ci_summary(ctx.state_dir, "default", "orders")
    assert (current["status"], prior["status"]) == ("failed", "passed")
    assert current["head"] != prior["head"] and current["failed_tests"] == ["order.test.cjs"]
    assert main_bot_ci.ci_summary(ctx.state_dir, "default", "another") == []
    log = event_log_from_project(ctx.state_dir, config=ctx.config)
    events = [e for e in log.read_all() if e.payload.get("action") == "main-agent-ci-result"]
    assert len(events) == 2 and key["x-zf-ci-token"] not in (ctx.state_dir / "events.jsonl").read_text()
    (ctx.state_dir / current["evidence_ref"]).write_text("corrupted")
    assert main_bot_ci.ci_summary(ctx.state_dir, "default", "orders")[0]["status"] == "needs_evidence"


@pytest.fixture
def analysis_catalog(monkeypatch):
    # The host-configured default was unavailable with the account in the reported failure.
    catalog = {
        "backend": "codex-headless", "session_defaults": {"model": "gpt-6.2-astra", "effort": "xhigh"},
        "models": [
            {"model": "gpt-6-astra", "default": True, "default_effort": "medium", "efforts": ["medium", "high"]},
            {"model": "gpt-other", "default_effort": "high", "efforts": ["high"]},
        ],
    }

    def fetch(root, *, backend, state_dir, thread_key):
        assert backend == "codex-headless" and thread_key == "orders"
        return catalog

    monkeypatch.setattr("zf.web.main_bot_runtime.provider_model_catalog", fetch)
    return catalog


@pytest.mark.parametrize("kind,mode", [
    ("mode", "worker"), ("impact", "workflow"), ("ci", "direct"), ("bug", "direct"),
])
def test_agent_analysis_checked_without_dispatch(order_project, monkeypatch, analysis_catalog, kind, mode):
    ctx, client = order_project
    root = ctx.project_root
    checkout = client.get(_API).json()["default_id"]
    calls = []
    advice = dict(mode=mode, reason="Scope", tasks=[], files=["order"], tests=["order.test.cjs"],
                  risks=["unknown negative input"], questions=[], steps=["test with quantity -1"])
    class Backend:
        def available(self):
            return True

        def run_turn(self, *, prompt, cwd, thread_id, **kwargs):
            calls.append((prompt, cwd, thread_id, kwargs))
            return HeadlessTurnResult(ok=True, status="completed", backend="codex-headless", thread_id=thread_id,
                                      provider_session_id="s", reply=json.dumps(advice), messages=[], usage={})
    def provider(**kwargs):
        return KanbanHeadlessAgent(state_dir=ctx.state_dir, project_root=root, backends={"codex-headless": Backend()})
    monkeypatch.setattr("zf.web.observability.create_observed_headless_agent", provider)
    payload = {"checkout_id": checkout, "kind": kind, "backend": "codex-headless", "objective": "Reject negatives",
               "model": "gpt-6-astra", "reasoning_effort": "high"}
    if kind == "ci":
        path, key, fields = wait_ci(client, _git(root, "rev-parse", "HEAD"), "run")
        outcome = client.post(path, headers=key, json={**fields, "result": "failed", "source_ref": "logs/test",
                                                        "summary": "negative quantity failed"})
        payload["check_id"] = outcome.json()["id"]
    url = _OP + "analyze"
    assert client.post(url, headers=_AUTH, json=payload).status_code == 409
    payload["confirmed"] = True
    if kind == "bug":
        payload["image_data_url"] = "data:image/png;base64,ZmFrZQ=="
        assert client.post(url, headers=_AUTH, json=payload).status_code == 409
        payload["image_data_url"] = (
            "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
            "+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
    result = client.post(url, headers=_AUTH, json=payload)
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["advice"] == advice and len(calls) == 1 and calls[0][1] == root
    assert "Reject negatives" in calls[0][0]
    assert calls[0][3]["strict_read_only"] is True
    assert calls[0][3]["model"] == "gpt-6-astra" and calls[0][3]["thinking_level"] == "high"
    saved = json.loads((ctx.state_dir / data["artifact_ref"]["ref"]).read_text())
    for selected in (data, saved):
        assert (selected["model"], selected["reasoning_effort"]) == ("gpt-6-astra", "high")
    if kind == "ci":
        assert "negative quantity failed" in calls[0][0] and data["ci"]["evidence_ref"]
    assert (ctx.state_dir / data["artifact_ref"]["ref"]).is_file()
    verify = {**payload, "verify_version": data["version"], "verify_ref": data["artifact_ref"]["ref"]}
    if kind == "bug":
        encoded = payload["image_data_url"].split(",")[1]
        assert calls[0][3]["image_inputs"][0]["data"] == encoded
        assert encoded not in calls[0][0]
        assert encoded not in (ctx.state_dir / data["artifact_ref"]["ref"]).read_text()
        assert encoded not in (ctx.state_dir / "events.jsonl").read_text()
        assert client.post(url, headers=_AUTH, json={**verify, "image_data_url": ""}).status_code == 409
    assert client.post(url, headers=_AUTH, json=verify).status_code == 200
    for changed in ({"model": "gpt-other"}, {"reasoning_effort": "medium"}):
        assert client.post(url, headers=_AUTH, json={**verify, **changed}).status_code == 409
    previous_model = analysis_catalog["models"].pop(0)
    assert client.post(url, headers=_AUTH, json=verify).status_code == 409
    assert client.post(url, headers=_AUTH, json=payload).status_code == 409
    analysis_catalog["models"].insert(0, previous_model)
    assert client.post(url, headers=_AUTH, json={**verify, "verify_ref": "../other"}).status_code == 409
    artifact = ctx.state_dir / data["artifact_ref"]["ref"]
    artifact.write_text("{}")
    assert client.post(url, headers=_AUTH, json=verify).status_code == 409
    assert len(calls) == 1
    (root / "order").write_text("changed")
    assert client.post(url, headers=_AUTH, json=verify).status_code == 409
    advice["tasks"] = ["other-thread"]
    assert client.post(url, headers=_AUTH, json=payload).status_code == 409
    assert not any(e.type == "workflow.invoke.accepted" for e in event_log_from_project(ctx.state_dir).read_all())


def test_analysis_catalog_defaults_invalid_pairs_and_safe_provider_errors(order_project, monkeypatch, analysis_catalog):
    ctx, client = order_project
    checkout = client.get(_API).json()["default_id"]
    payload = {"checkout_id": checkout, "kind": "mode", "backend": "codex-headless",
               "objective": "Fix totals", "confirmed": True}
    url = _OP + "analyze"
    calls = []
    errors = []

    class Agent:
        def run_turn(self, **kwargs):
            calls.append(kwargs)
            issue = errors.pop() if errors else ""
            if isinstance(issue, Exception):
                raise issue
            return HeadlessTurnResult(
                ok=not issue, status="failed" if issue else "completed", backend="codex-headless", thread_id="turn",
                provider_session_id="s", messages=[], usage={}, error=issue,
                reply=json.dumps(dict(mode="direct", reason="One file", tasks=[], files=["order"], tests=[],
                                      risks=[], questions=[], steps=["Check totals"])),
            )

    monkeypatch.setattr("zf.web.observability.create_observed_headless_agent", lambda **_: Agent())
    for bad in ({"model": "--model"}, {"model": 1}, {"model": ""}, {"model": "gpt-6.2-astra"},
                {"model": "gpt-other", "reasoning_effort": "medium"}, {"reasoning_effort": "unsupported"},
                {"reasoning_effort": ["high"]}, {"model": "gpt-6-astra", "reasoning_effort": None}):
        assert client.post(url, headers=_AUTH, json={**payload, **bad}).status_code == 409
    assert not calls
    response = client.post(url, headers=_AUTH, json=payload)
    assert response.status_code == 200, response.text
    assert (response.json()["model"], response.json()["reasoning_effort"]) == ("gpt-6-astra", "medium")
    assert (calls[-1]["model"], calls[-1]["thinking_level"]) == ("gpt-6-astra", "medium")
    analysis_catalog["session_defaults"] = {"model": "gpt-other", "effort": "high"}
    for issue, reason in (
        ('{"code":"model_not_found","message":"account private@example.org TOKEN=secret-value"}', "model"),
        (RuntimeError("401 Unauthorized /home/private TOKEN=secret-value"), "selected credential"),
        ("429 rate_limit_exceeded TOKEN=secret-value", "rate limit"),
        (TimeoutError("private timeout"), "timed out"),
    ):
        errors.append(issue)
        error = client.post(url, headers=_AUTH, json=payload)
        assert error.status_code == 409 and "gpt-other" in error.text and reason in error.text.lower()
        assert "private" not in error.text and "secret-value" not in error.text
    assert len(calls) == 5
    analysis_catalog["models"] = []
    assert client.post(url, headers=_AUTH, json=payload).status_code == 409
    assert len(calls) == 5


def test_claude_read_only_adapters_keep_model_and_effort(tmp_path, monkeypatch):
    import shlex
    import sys
    from dataclasses import dataclass

    from zf.web.claude_sdk_headless import ClaudeSdkHeadlessBackend
    from zf.web.headless_agent import ClaudeHeadlessBackend

    monkeypatch.delenv("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_CMD", raising=False)
    monkeypatch.setenv("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_MODEL", "host-default")
    options_seen = []

    class SDK:
        @dataclass
        class ClaudeAgentOptions:
            cwd: str
            system_prompt: dict
            can_use_tool: object
            tools: list
            permission_mode: str
            model: str
            effort: str

        @staticmethod
        async def query(*, prompt, options):
            options_seen.append(options)
            yield {"session_id": "fake", "content": [{"type": "text", "text": "ok"}]}

    kwargs = dict(prompt="Read only", cwd=tmp_path, system_prompt="System", thread_id="t1",
                  provider_session_id="", on_message=None, on_session_id=lambda _: None, timeout_s=5,
                  model="claude-sonnet-4-6", thinking_level="medium", permission_profile="read_only",
                  strict_read_only=True)
    script = tmp_path / "capture.py"
    script.write_text(
        "import json, sys\n"
        "sys.stdin.readline()\n"
        "with open('args.json', 'w') as f: json.dump(sys.argv, f)\n"
        "print(json.dumps({'type':'result','session_id':'demo','result':'ok'}), flush=True)\n"
    )
    cli = ClaudeHeadlessBackend(command=shlex.join([sys.executable, str(script)]))
    agent = ClaudeSdkHeadlessBackend(sdk_module=SDK(), cli_fallback=cli)
    monkeypatch.setenv("ZF_KANBAN_AGENT_CLAUDE_DRIVER", "sdk")
    assert agent.run_turn(**kwargs).ok
    assert options_seen[0].model == kwargs["model"] and options_seen[0].effort == "medium"
    assert options_seen[0].tools == ["Read", "Glob", "Grep"]
    assert options_seen[0].system_prompt["append"] == "System"
    monkeypatch.setenv("ZF_KANBAN_AGENT_CLAUDE_DRIVER", "cli")
    assert agent.run_turn(**kwargs).ok
    captured = json.loads((tmp_path / "args.json").read_text())
    assert captured[captured.index("--model") + 1] == kwargs["model"] and "host-default" not in captured
    assert captured[captured.index("--effort") + 1] == "medium"
    assert "host-default" in cli.build_args(thread_id="other")


@pytest.mark.parametrize("conflict", [
    {"work_type": "prd"},
    {"work_type": " PRD ", "workflow_name": "IssueFlow"},
    {"workflow_name": "PrdFlow"},
    {"kind": "prd", "work_type": "feat"},
])
def test_l1_handoff_rejects_prd_before_locking_checkout(order_project, conflict):
    ctx, client = order_project
    (ctx.project_root / "order").write_text("42")
    url = "/api/projects/default/actions/task-escalate-from-l1"
    payload = {"thread_id": "orders", "title": "Reconcile outstanding orders"}

    def handoff(key, fields):
        return client.post(url, headers=_AUTH, json={
            "project_id": "default", "idempotency_key": key, "payload": {**payload, **fields},
        })

    rejected = handoff("invalid-route", conflict)
    assert rejected.status_code == 400, rejected.text
    assert "PrdFlow" in rejected.text
    assert not _git(ctx.project_root, "for-each-ref", "refs/zf/l1-handoff")
    accepted = handoff("valid-route", {"work_type": "bugfix"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["workflow_name"] == "IssueFlow"


@pytest.mark.parametrize("registered", [False, True])
def test_escalated_thread_is_read_only_even_without_browser_handoff(order_project, registered):
    ctx, client = order_project
    if registered:
        start(client)
    checkout = client.get(_API).json()["default_id"]
    api = "/api/projects/default"
    thread = "orders"
    original = _BASE + "/threads/" + thread
    assert client.post(_BASE + "/threads", headers=_AUTH, json={"thread_id": thread}).status_code == 201
    (ctx.project_root / "order").write_text("42")
    result = client.post(api + "/actions/task-escalate-from-l1", headers=_AUTH, json={
        "project_id": "default", "idempotency_key": "upgrade-orders",
        "payload": {"thread_id": thread, "title": "Reconcile outstanding orders", "work_type": "feat"},
    })
    assert result.status_code == 200, result.text
    assert result.json()["l1_read_only"]
    checkpoint = {"checkout_id": checkout, "prompt_preview": "new draft"}
    queue = {"thread_id": thread, "conversation_id": "kanban-agent:default",
             "message": "keep editing", "idempotency_key": "queued-after-escalation"}
    before = client.get(original + "/checkpoints", headers=_AUTH)
    assert before.status_code == 200
    denied = client.post(original + "/checkpoints", headers=_AUTH, json=checkpoint)
    assert denied.status_code == 409 and result.json()["task_id"] in denied.text
    assert client.post(api + "/webchat/queue", headers=_AUTH, json=queue).status_code == 409
    request = {"project_id": "default", "thread_key": thread, "message": "keep editing"}
    assert client.post(api + "/actions/chat-orchestrator", headers=_AUTH, json={
        "project_id": "default", "payload": request,
    }).status_code == 409
    assert client.post("/api/actions/chat-orchestrator", headers=_AUTH, json=request).status_code == 409
    assert client.get(original + "/checkpoints", headers=_AUTH).json() == before.json()
    assert client.post(_BASE + "/threads/other/checkpoints", headers=_AUTH, json=checkpoint).status_code == 409
    queue["thread_id"] = "other"
    assert client.post(api + "/webchat/queue", headers=_AUTH, json=queue).status_code == 409
    assert (ctx.project_root / "order").read_text() == "42"



def test_escalation_respects_browser_ownership_and_requires_a_fresh_preview(order_project):
    ctx, alice = order_project
    checkout = alice.get(_API).json()["default_id"]
    start(alice)
    view = transfer(alice, checkout)
    transfer(alice, checkout, "claim", view)
    other = TestClient(alice.app)

    def submit(client, previous, key):
        return client.post("/api/projects/default/actions/task-escalate-from-l1", headers=_AUTH, json={
            "project_id": "default", "idempotency_key": key,
            "payload": {"title": "Move to IssueFlow", "thread_id": "orders", "checkout_id": checkout,
                        "handoff_version": previous["version"]},
        })

    assert submit(other, view, "other-browser").status_code == 403
    (ctx.project_root / "new.txt").write_text("pending")
    assert submit(alice, view, "stale-browser").status_code == 409
    fresh = transfer(alice, checkout)
    assert not fresh["workflow_task"]
    assert any(row["path"] == "new.txt" and row["untracked"] for row in fresh["files"])
    issued = submit(alice, fresh, "owner-browser")
    assert issued.status_code == 200, issued.text
    assert transfer(alice, checkout)["workflow_task"] == issued.json()["task_id"]


@pytest.mark.parametrize("template", ["zf-issue-v5.2.yaml", "zf-prd-light-v5.2.yaml"])
def test_l1_handoff_with_warm_light_readers_and_busy_primary(order_project, template):
    from zf.core.config import load_config
    from zf.runtime.environment_usage import environment_in_use
    from zf.runtime.workdirs import WorkdirManager

    ctx, client = order_project
    config = load_config(Path(__file__).resolve().parents[1] / template)
    manager = WorkdirManager(project_root=ctx.project_root, state_dir=ctx.state_dir, config=config)
    role = next(r for r in config.roles if r.name == "orchestrator")
    manager.prepare(role, eager_startup=True)
    warm = manager.effective_project_path(role)
    assert warm != ctx.project_root and (warm / ".git").exists()
    judge = next(r for r in config.roles if r.name.startswith("judge-"))
    assert not manager.plan(judge).checkout_policy
    (ctx.project_root / "order").write_text("42")
    url = "/api/projects/default/actions/task-escalate-from-l1"
    body = {
        "project_id": "default", "idempotency_key": "warm-upgrade",
        "payload": {"thread_id": "orders", "title": "Reconcile outstanding orders", "work_type": "feat"},
    }
    with environment_in_use(warm):
        with environment_in_use(ctx.project_root):
            busy = client.post(url, headers=_AUTH, json=body)
            assert busy.status_code == 409 and "environment" in busy.json()["detail"]
            assert not _git(ctx.project_root, "for-each-ref", "refs/zf/l1-handoff")
        accepted = client.post(url, headers=_AUTH, json=body)
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["task_id"] and accepted.json()["l1_read_only"]
    config.runtime.workdirs.reader_checkout_mode = "zero_checkout"
    assert manager.plan(role).checkout_policy == "reuse_baseline_readonly"
