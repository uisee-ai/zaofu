"""Exercise resource declaration at the authenticated chat and cold-start boundaries."""

from __future__ import annotations

from pathlib import Path
import shlex
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from zf.core.config.project_context import ProjectContext, resolve_project_context
from zf.core.events import EventLog
from zf.core.workspace.registry import WorkspaceRegistry
from zf.runtime import workflow_runtime_start as runtime
from zf.runtime.environment_resources import read_resource_paths
from zf.web.codex_app_server_pool import CodexAppServerPool
from zf.web.server import create_app

_HEADERS = {"x-zf-web-token": "chat-test"}
_PATHS = [".venv", "web/node_modules"]
_MESSAGE = "Fix checkout expiry and add a regression test"


@pytest.fixture
def pool(tmp_path, monkeypatch):
    """Keep a real pooled process in the project cwd after a simulated model turn."""
    provider = tmp_path / "fake_provider.py"
    provider.write_text("""
import json, os, sys

def emit(**fields):
    print(json.dumps({"jsonrpc": "2.0", **fields}), flush=True)

for line in sys.stdin:
    request = json.loads(line)
    if "id" not in request:
        continue
    method = request["method"]
    tid = request.get("params", {}).get("threadId") or str(os.getpid())
    result = {}
    if method in {"thread/start", "thread/resume"}:
        result = {"thread": {"id": tid}}
    elif method == "turn/start":
        result = {"turn": {"id": "turn-" + tid}}
    emit(id=request["id"], result=result)
    if method == "turn/start":
        emit(method="item/agentMessage/delta", params={
            "threadId": tid, "itemId": "reply", "delta": json.dumps({"answer": "Checkout should retain the active session."})
        })
        emit(method="turn/completed", params={
            "threadId": tid, "turn": {"id": "turn-" + tid, "status": "completed"}
        })
""")
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "registry"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", _HEADERS["x-zf-web-token"])
    monkeypatch.delenv("ZF_WEB_TRUSTED_SESSION", raising=False)
    monkeypatch.setenv("ZF_KANBAN_AGENT_CODEX_HEADLESS_CMD", shlex.join([sys.executable, str(provider)]))
    monkeypatch.setenv("ZF_KANBAN_AGENT_HEADLESS_TIMEOUT_S", "5")
    monkeypatch.setenv("ZF_KANBAN_AGENT_HEADLESS_SYNC", "0")
    monkeypatch.setenv("ZF_CODEX_POOL_ENABLED", "1")
    pool = CodexAppServerPool()
    monkeypatch.setattr("zf.web.codex_app_server_pool.CODEX_APP_SERVER_POOL", pool)
    try:
        yield pool
    finally:
        pool.shutdown_all()


def _project(root: Path) -> ProjectContext:
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "zf.yaml").write_text(f"""\
apiVersion: zaofu.dev/v1
kind: IssueFlow
metadata: {{name: issue-demo}}
spec:
  lanes: 1
  backend: mock
  issueRef: docs/intake/bug.md
---
apiVersion: zaofu.dev/v1
kind: ZfConfig
metadata: {{name: demo}}
spec:
  version: "1.0"
  project: {{name: {root.name}, state_dir: state}}
  runtime:
    workdirs:
      enabled: true
      provision_paths: [.venv, web/node_modules]
""")
    ctx = resolve_project_context(cwd=root)
    runtime.ensure_minimal_runtime_state(root, ctx.state_dir, config=ctx.config)
    return ctx


def _chat(client, project_id, *, sync=True, headers=_HEADERS, **extra):
    return client.post(
        f"/api/projects/{project_id}/actions/chat-orchestrator", headers=headers,
        json={"project_id": project_id, "payload": {
            "backend": "codex-headless", "thread_key": "orders",
            "conversation_id": f"kanban-agent:{project_id}",
            "message": _MESSAGE, "sync": sync, **extra,
        }},
    )


def _events(ctx):
    return [e.type for e in EventLog(ctx.state_dir / "events.jsonl").read_all()]


def _workspace(tmp_path, **kwargs):
    shell = tmp_path / "shell"
    return create_app(shell / "state", project_root=shell, default_project_enabled=False, **kwargs)


def test_selected_workspace_chat_registers_before_provider_and_project_switch(tmp_path, pool, monkeypatch):
    from zf.web.headless_agent import CodexHeadlessBackend

    turns = []
    run_turn = CodexHeadlessBackend.run_turn

    def observe(backend, **kwargs):
        cwd = kwargs["cwd"]
        turns.append((cwd, read_resource_paths(cwd)))
        return run_turn(backend, **kwargs)

    monkeypatch.setattr(CodexHeadlessBackend, "run_turn", observe)
    first, second = (_project(tmp_path / name) for name in ("store", "catalog"))
    a, b = (WorkspaceRegistry().upsert_context(ctx).project_id for ctx in (first, second))
    with TestClient(_workspace(tmp_path)) as client:
        assert client.get(f"/api/projects/{a}/kanban-agent/summary").status_code == 200
        assert _chat(client, a, headers={}).status_code == 403
        assert client.post(f"/api/projects/{a}/actions/chat-orchestrator", headers=_HEADERS, json={
            "project_id": b, "payload": {"backend": "codex-headless", "message": _MESSAGE},
        }).status_code == 422
        assert _chat(client, a, checkout_id="unknown").status_code == 409
        assert not read_resource_paths(first.project_root)
        assert not read_resource_paths(second.project_root)
        response = _chat(client, a)
        assert response.status_code == 200, response.text
        assert "kanban.agent.turn.completed" in _events(first)
        assert read_resource_paths(first.project_root) == _PATHS
        assert not read_resource_paths(second.project_root)
        response = _chat(client, b, sync=False)
        assert response.status_code == 202, response.text
        deadline = time.monotonic() + 10
        while "kanban.agent.turn.completed" not in _events(second) and time.monotonic() < deadline:
            time.sleep(.05)
        assert "kanban.agent.turn.completed" in _events(second)
        assert read_resource_paths(second.project_root) == _PATHS
        assert not read_resource_paths(tmp_path / "shell")
        assert turns == [(first.project_root, _PATHS), (second.project_root, _PATHS)]


def test_read_only_dashboard_never_declares_resources(tmp_path, pool, monkeypatch):
    recovery = Mock()
    monkeypatch.setattr("zf.web.server.schedule_durable_webchat_recovery", recovery)
    ctx = _project(tmp_path / "store")
    key = WorkspaceRegistry().upsert_context(ctx).project_id
    with TestClient(_workspace(tmp_path, read_only=True)) as client:
        assert _chat(client, key).status_code == 403
    recovery.assert_not_called()
    assert not read_resource_paths(ctx.project_root)
    assert pool.stats()["alive_servers"] == 0


@pytest.mark.parametrize("recover", [False, True], ids=["cold", "recover"])
def test_idle_main_agent_does_not_block_approved_workflow_cold_start(
    tmp_path, pool, monkeypatch, workflow_runtime_launcher, recover,
):
    ctx = _project(tmp_path / "store")
    monkeypatch.setattr(runtime, "ensure_project_runtime", workflow_runtime_launcher.real)
    launch = Mock(return_value=Mock(pid=123, poll=Mock(return_value=None)))
    monkeypatch.setattr(runtime, "subprocess", SimpleNamespace(
        Popen=launch, DEVNULL=subprocess.DEVNULL, STDOUT=subprocess.STDOUT,
    ))
    monkeypatch.setattr(runtime, "_ready_owner", lambda _: 123 if launch.called else 0)
    monkeypatch.setattr(runtime, "_process_identity", lambda _: "test-watcher")
    app = create_app(ctx.state_dir, config=ctx.config, project_root=ctx.project_root)
    with TestClient(app) as client:
        response = _chat(client, "default")
        assert response.status_code == 200, response.text
        assert "kanban.agent.turn.completed" in _events(ctx)

        def action(name, key, payload):
            return client.post(
                "/api/projects/default/actions/" + name,
                headers={**_HEADERS, "X-Idempotency-Key": key},
                json={"project_id": "default", "idempotency_key": key, "actor": "web",
                      "payload": {**payload, "idempotency_key": key}},
            )

        response = action("workflow-request", "propose", {
            "request_id": "REQ-STORE", "conversation_id": "kanban-agent:default",
            "thread_key": "orders", "kind": "issue", "objective": _MESSAGE,
            "acceptance": ["Checkout remains valid for an active session."],
            "constraints": ["Do not change the public session API."],
            "backend": "mock", "allow_missing_env": True,
        })
        assert response.status_code == 202, response.text
        proposal = response.json()
        assert proposal["status"] == "proposal_ready"
        current = client.get("/api/projects/default/workflow-requests/REQ-STORE").json()
        review = client.post("/api/projects/default/workflow-preview-review", headers=_HEADERS, json={
            "request_id": proposal["request_id"], "revision": current["result"]["revision"],
            "proposal_digest": proposal["proposal_digest"], "field": "requirement.objective",
            "message": "Which session behavior will be preserved?",
        })
        assert review.status_code == 200, review.text
        assert pool.stats()["alive_servers"] == 1
        assert read_resource_paths(ctx.project_root) == _PATHS
        def submission(detail):
            fields = ("request_id", "proposal_ref", "proposal_digest", "kind")
            return {**{k: detail["result"][k] for k in fields}, "allow_missing_env": True,
                    "intake_ref": detail["links"]["intake_ref"]}

        approval = submission(current)
        stale = action("workflow-submit", "reject-stale", {**approval, "proposal_digest": "f" * 64})
        assert stale.status_code == 409, stale.text
        assert not launch.called and "workflow.invoke.requested" not in _events(ctx)
        key = f"web-submit-{approval['request_id']}-{approval['proposal_digest']}"
        if recover:
            from zf.runtime.environment_usage import EnvironmentResourceBusy, environment_lock_path

            busy = EnvironmentResourceBusy("environment resource in use", diagnostics={
                "resource_paths": [str(ctx.project_root)], "holder_pids": [321],
                "holder_reasons": ["open_resource"], "lock_path": str(environment_lock_path(ctx.project_root)),
            })
            with monkeypatch.context() as fault:
                fault.setattr(runtime, "register_with_recovery", Mock(side_effect=busy))
                failed = action("workflow-submit", key, approval)
            assert failed.status_code == 503, failed.text
            assert failed.json()["runtime_start"]["failure_class"] == "environment_resource_busy"
            assert not launch.called
            failure, = [e for e in EventLog(ctx.state_dir / "events.jsonl").read_all()
                        if e.type == "runtime.start.failed"]
            assert failure.causation_id == failed.json()["workflow_invoke_event_id"]
            detail = client.get("/api/projects/default/workflow-requests/REQ-STORE").json()
            lifecycle = detail["lifecycle"]
            assert detail["result"]["status"] == "requested"
            assert lifecycle["runtime_start_failed"] and lifecycle["submitted"]
            assert lifecycle["runtime_start_failure_event_id"] == failure.id
            assert lifecycle["runtime_start_resources"] == [str(ctx.project_root)]
            assert lifecycle["runtime_start_holder_pids"] == [321]
            assert not lifecycle["run_started"] and not lifecycle["terminal"]
            assert submission(detail) == approval
            approval = submission(detail)
            key = f"web-recover-{lifecycle['runtime_start_failure_event_id']}"

        submitted = action("workflow-submit", key, approval)
        assert submitted.status_code == 202, submitted.text
        if recover:
            assert submitted.json()["workflow_invoke_event_id"] == failed.json()["workflow_invoke_event_id"]
        resolved = client.get("/api/projects/default/workflow-requests/REQ-STORE").json()["lifecycle"]
        assert resolved["submitted"] and not resolved["runtime_start_failed"]
        assert resolved["runtime_start_failure_event_id"] == ""
        assert resolved["runtime_start_resources"] == resolved["runtime_start_holder_pids"] == []
        assert action("workflow-submit", key, approval).json()["idempotency"]["status"] == "replayed"
        assert launch.call_count == 1 and launch.call_args.kwargs["cwd"] == ctx.project_root
        events = _events(ctx)
        assert events.count("workflow.request.approved") == 1
        assert events.count("workflow.invoke.requested") == 1
        assert events.count("runtime.start.requested") == 1
        assert events.count("runtime.start.failed") == int(recover)
        assert pool.stats()["alive_servers"] == 1


def test_channel_as_first_turn_registers_before_the_provider(tmp_path, pool):
    from zf.core.events import EventWriter
    from zf.runtime.channel_adapter import _run_headless_reply

    ctx = _project(tmp_path / "store")
    result = _run_headless_reply(
        state_dir=ctx.state_dir, project_root=ctx.project_root,
        writer=EventWriter(EventLog(ctx.state_dir / "events.jsonl")),
        channel={"channel_id": "sales"}, member={
            "member_id": "analyst", "backend": "codex", "permission_profile": "read_only",
        },
        message={"text": _MESSAGE},
        request={"request_id": "chat-1", "target_member_id": "analyst",
                 "thread_id": "main", "message_id": "message-1"},
        request_id="chat-1", started_event_id="start-chat-1", actor="test",
        source="test", backend="codex-headless", backends=None,
    )
    assert result.ok
    assert pool.stats()["alive_servers"] == 1
    assert read_resource_paths(ctx.project_root) == _PATHS


def test_busy_project_keeps_chat_available_without_bypassing_lock(tmp_path, pool, caplog):
    from zf.runtime.environment_usage import environment_mutation

    ctx = _project(tmp_path / "store")
    dependency = ctx.project_root / ".venv"
    dependency.mkdir()
    (dependency / "existing").write_text("keep")
    with TestClient(create_app(ctx.state_dir, config=ctx.config, project_root=ctx.project_root)) as client:
        with environment_mutation(ctx.project_root):
            response = _chat(client, "default")
            assert response.status_code == 200, response.text
            assert not read_resource_paths(ctx.project_root)
            assert "Cannot declare chat environment" in caplog.text
            assert (dependency / "existing").read_text() == "keep"
            assert not (ctx.project_root / "web").exists()
        response = _chat(client, "default")
        assert response.status_code == 200, response.text
        assert read_resource_paths(ctx.project_root) == _PATHS


def test_synthesis_can_be_the_first_pooled_turn(tmp_path, pool):
    from zf.runtime.workflow_synthesis_provider import invoke_synthesis_agent

    ctx = _project(tmp_path / "store")
    response = invoke_synthesis_agent(
        config=ctx.config, state_dir=ctx.state_dir, project_root=ctx.project_root,
        request={"project_id": "store", "request_id": "REQ-STORE"}, requirement={},
        operation_id="first", backend="codex-headless", agent=None, catalog={},
        correction_prompt="Explain the objective.",
    )
    assert response["answer"]
    assert pool.stats()["alive_servers"] == 1
    assert read_resource_paths(ctx.project_root) == _PATHS


def test_team_review_uses_project_configuration_and_leaves_linked_checkout_alone(tmp_path, pool, monkeypatch):
    from zf.web.chat_checkout import checkout_catalog

    monkeypatch.setattr("zf.web.main_bot_providers._operator_backend_command_status", lambda key: (True, ""))
    monkeypatch.setattr("zf.web.main_bot_providers._login", lambda key: "unknown")
    monkeypatch.setenv("ZF_KANBAN_AGENT_HEADLESS_SYNC", "1")
    ctx = _project(tmp_path / "store")
    linked = tmp_path / "linked"

    def git(*args):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=tests@example.invalid", *args],
                       cwd=ctx.project_root, check=True)

    git("commit", "--allow-empty", "-qm", "fixture")
    git("worktree", "add", "-q", "-b", "review", str(linked))
    (linked / "zf.yaml").write_text(ctx.config_path.read_text().replace(".venv", "foreign-deps"))
    tree = next(t for t in checkout_catalog(ctx.project_root)["worktrees"] if t["linked"])
    with TestClient(create_app(ctx.state_dir, config=ctx.config, project_root=ctx.project_root)) as client:
        threads = "/api/projects/default/main-bot/threads"
        response = client.post(threads, headers=_HEADERS, json={"thread_id": "orders"})
        assert response.is_success, response.text
        response = client.post(threads + "/orders/team", headers=_HEADERS, json={
            "action": "dispatch", "role": "review", "name": "Reviewer", "backend": "codex-headless",
            "message": _MESSAGE, "checkout_id": tree["id"], "head": tree["head"], "request_id": "first",
        })
        assert response.is_success, response.text
        assert "kanban.agent.turn.completed" in _events(ctx)
        assert read_resource_paths(ctx.project_root) == _PATHS
        assert not read_resource_paths(linked)


@pytest.mark.parametrize("condition", ["no-config", "disabled", "state-drift"])
def test_declaration_requires_matching_workdir_config(tmp_path, condition):
    from zf.web.chat_environment import declare_chat_environment

    ctx = _project(tmp_path / "store")
    if condition == "no-config":
        ctx.config_path.unlink()
    elif condition == "disabled":
        ctx.config_path.write_text(ctx.config_path.read_text().replace("enabled: true", "enabled: false"))
    else:
        ctx.config_path.write_text(ctx.config_path.read_text().replace("state_dir: state", "state_dir: moved"))
    declare_chat_environment(ctx.project_root, ctx.state_dir)
    assert not read_resource_paths(ctx.project_root)


@pytest.mark.parametrize("provision", [[], [".venv"]], ids=["copy-only", "copy-and-provision"])
def test_chat_declares_copy_sources_without_creating_them(tmp_path, pool, provision):
    ctx = _project(tmp_path / "store")
    ctx.config_path.write_text(ctx.config_path.read_text().replace(
        "provision_paths: [.venv, web/node_modules]",
        f"provision_paths: {provision}\n      copy_paths: [web/node_modules]",
    ))
    ctx = resolve_project_context(cwd=ctx.project_root)
    with TestClient(create_app(ctx.state_dir, config=ctx.config, project_root=ctx.project_root)) as client:
        response = _chat(client, "default")
        assert response.status_code == 200, response.text
        assert read_resource_paths(ctx.project_root) == [*provision, "web/node_modules"]
        assert not (ctx.project_root / "web").exists()
