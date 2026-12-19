"""Single-schedule approvals and current workflow outcomes through real schedule callers."""

from datetime import datetime, timedelta, timezone
from importlib import import_module
from types import SimpleNamespace

import pytest

from tests.test_project_schedules import project, report, save
from tests.test_schedule_recovery import workflow, restart
from zf.core.events import ZfEvent
from zf.runtime import schedule_executors, schedule_prompts
from zf.runtime.schedule_ledger import read_body
from zf.web import main_bot_providers, main_bot_runtime


@pytest.fixture
def adapter(monkeypatch):
    calls = []

    def invoke(**kw):
        calls.append(kw)
        return SimpleNamespace(
            reply="ok",
            ok=True,
            incomplete=False,
            usage={},
            permission_drift={},
            provider_session_id="s",
            resumed=False,
            fallback_reason="",
        )

    # Bind the router to the real catalog before replacing the schedule lookup.
    # A first request inside this fixture would otherwise leak the fake to later Web tests.
    import_module("zf.web.webchat_routes")
    monkeypatch.setattr(main_bot_providers, "_operator_backend_command_status", lambda _: (True, ""))
    monkeypatch.setattr(main_bot_providers, "_login", lambda _: "configured")
    monkeypatch.setattr(
        main_bot_runtime,
        "provider_model_catalog",
        lambda *a, **kw: {"models": [{"model": "approved-model", "efforts": ["high"]}]},
    )
    monkeypatch.setattr(
        schedule_prompts, "_adapter", lambda _: SimpleNamespace(run_turn=invoke)
    )
    return calls


def prompt():
    return report(
        kind="prompt",
        mode="manual",
        prompt="Read a test note",
        profile="@task",
        timeout=90,
        max_tokens=250,
        permission="read",
        agent=dict(
            provider="codex",
            model="approved-model",
            effort="high",
            max_runs=1,
            expires_at=(datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        ),
    )


def register(s, j):
    preview = s.change("preview", {"job": j})
    return s.change("save", dict(job=j, authorize_agent=preview["agent_digest"]))["job"]


def test_bound_approval_mandatory_budget_and_expiry(tmp_path, adapter):
    s = project(tmp_path)
    j = prompt()
    preview = s.change("preview", {"job": j})
    assert not s.log.read_all()
    with pytest.raises(ValueError):
        s.change("save", {"job": j})
    with pytest.raises(ValueError):
        s.change(
            "save",
            {
                "job": dict(j, prompt="Changed"),
                "authorize_agent": preview["agent_digest"],
            },
        )
    job = register(s, j)
    assert not adapter
    row = s.change("run", dict(job, request_id="first"))["run"]
    assert row["status"] == "completed"
    assert adapter[0]["strict_read_only"] and adapter[0]["model"] == "approved-model"
    assert (
        adapter[0]["thinking_level"] == "high"
        and adapter[0]["permission_profile"] == "read_only"
    )
    assert read_body(s.state, row["result_ref"])["reply"] == "ok"
    with pytest.raises(ValueError, match="budget"):
        restart(s).enqueue(dict(job, request_id="second"), datetime.now(timezone.utc))
    assert len(adapter) == 1


@pytest.mark.parametrize(
    "case",
    [
        "allowlist",
        "disabled",
        "expired",
        "effort",
        "provider",
        "asset",
        "model",
        "unbounded",
        "write",
        "profile",
    ],
)
def test_cannot_expand_project_authority(tmp_path, adapter, case):
    policy = (
        {"profiles": {}}
        if case == "allowlist"
        else {"enabled": False}
        if case == "disabled"
        else {}
    )
    s = project(tmp_path, policy)
    j = prompt()
    if case == "expired":
        j["agent"]["expires_at"] = "2001-01-01T00:00:00Z"
    if case == "effort":
        j["agent"]["effort"] = "unknown"
    if case == "provider":
        j["agent"]["provider"] = "other"
    if case == "asset":
        j["assets"] = ["secret"]
    if case == "model":
        j["agent"]["model"] = "other"
    if case == "unbounded":
        j["agent"]["max_runs"] = 0
    if case == "write":
        j["permission"] = "write"
    if case == "profile":
        j["profile"] = "reader"
    with pytest.raises(ValueError):
        register(s, j)
    assert not s.ledger.read().definitions and not adapter


def test_route_removed_while_queued_and_budget_not_renewed_by_resume(
    tmp_path, adapter, monkeypatch
):
    s = project(tmp_path)
    j = register(s, dict(prompt(), mode="interval"))
    s.change("run", dict(j, request_id="first"))
    paused = s.change("pause", j)["job"]
    with pytest.raises(ValueError, match="budget"):
        s.change("resume", paused)
    other = register(s, dict(prompt(), name="second"))
    s.enqueue(dict(other, request_id="test"), datetime.now(timezone.utc))
    monkeypatch.setattr(
        main_bot_runtime, "provider_model_catalog", lambda *a, **kw: {"models": []}
    )
    [cancelled] = restart(s).tick()["runs"]
    assert cancelled["status"] == "cancelled"
    assert len(adapter) == 1


def test_approval_projection_tracks_feedback_before_filter_and_preserves_history(
    tmp_path, monkeypatch
):
    s, j = workflow(tmp_path, monkeypatch, False)
    parent = s.change("run", dict(j, request_id="scan"))["run"]
    [item] = read_body(s.state, parent["result_ref"])["candidates"]
    req = dict(
        occurrence=parent["occurrence"],
        task_id=item["task_id"],
        proposal_digest=item["proposal_digest"],
    )
    assert s.view(status="waiting")["run_count"] == 1
    assert j["id"] in s.view(status="completed")["attention_ids"]
    approved = s.change("approve", req)["run"]
    assert not s.view(status="waiting")["runs"]
    assert j["id"] not in s.view(status="waiting")["attention_ids"]
    [r] = s.view(status="approved")["runs"]
    assert r["proposed"] == 0 and r["historical_status"] == "waiting"
    [result] = restart(s).tick()["runs"]
    assert approved["occurrence"] == result["occurrence"]
    [r] = s.view(status="dispatched")["runs"]
    assert r["downstream"] == "submitted"
    for event, status in [
        ("workflow.invoke.accepted", "running"),
        ("workflow.run.failed", "failed"),
    ]:
        ev = s.writer.append(
            ZfEvent(
                type=event,
                origin="kernel",
                actor="zf-cli",
                payload={"workflow_run_id": result["run_ids"][0]},
            )
        )
        snap = restart(s)
        [projected] = snap.view(status=status, query=parent["occurrence"])["runs"]
        assert projected["downstream"] == status and projected["downstream_refs"] == [
            ev.id
        ]
        assert (j["id"] in snap.view(status="waiting")["attention_ids"]) == (
            status == "failed"
        )
        history = snap.ledger.read()
        original = history.runs[parent["occurrence"]]
        assert original["status"] == "waiting" and original["proposed"] == 1
        detail = schedule_executors.evidence(snap, history, original)
        assert (
            original["status"] == status
            and detail["candidates"][0]["downstream"] == status
        )
    assert s.change("approve", req)["run"]["occurrence"] == approved["occurrence"]
    assert (
        len([e for e in s.log.read_all() if e.type == "workflow.invoke.requested"]) == 1
    )


def test_web_grant_requires_authorized_actor_and_is_redacted(
    tmp_path, monkeypatch, adapter
):
    from fastapi.testclient import TestClient
    from zf.web.server import create_app
    from zf.core.task.store import TaskStore, Task

    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "simulated-only")
    monkeypatch.delenv("ZF_WEB_TRUSTED_SESSION", raising=False)
    monkeypatch.setattr(
        "zf.web.schedules.WorkspaceRegistry.list_projects", lambda self: []
    )
    s = project(tmp_path)
    TaskStore(s.state / "kanban.json").add(Task("demo"))
    save(s, enabled=False)
    path = "/api/projects/default/schedules"
    auth = {"X-ZF-Web-Token": "simulated-only"}
    with TestClient(create_app(s.state, s.config, tmp_path)) as c:
        config = c.get(path, headers=auth).json()
        assert config["task_grants"] and not c.get(path).json()["task_grants"]
        data = dict(
            job=dict(prompt(), notify="inbox", notify_on="always"),
            policy=config["policy"],
            operation="preview",
        )
        preview = c.post(path, json=data, headers=auth).json()
        data.update(operation="save", authorize_agent=preview["agent_digest"])
        assert c.post(path, json=data).status_code == 403
        response = c.post(path, json=data, headers=auth)
        assert response.status_code == 200
        assert "approved-model" not in c.get(path).text
        assert not adapter
        job = response.json()["job"]
        row = s.change("run", dict(job, request_id="one"))["run"]
        assert c.get(path + "?notices=true").status_code == 403
        feed = c.get(path + "?notices=true", headers=auth).json()
        [notice] = feed["notices"]
        assert notice["occurrence"] == row["occurrence"]
        assert (
            notice["delivery_event_id"]
            == s.ledger.read().runs[row["occurrence"]]["delivery_event_id"]
        )
        assert not (
            {"prompt", "usage", "result_ref", "agent", "agent_digest"} & notice.keys()
        )
        assert "Read a test note" not in str(feed)
        assert (
            c.get("/api/projects/default/operator/inbox").json()["summary"]["pending"]
            == 0
        )
        assert len(adapter) == 1


def test_grant_stops_timer_and_predicts_only_authorized_slots(tmp_path, adapter):
    s = project(tmp_path)
    start = datetime.now(timezone.utc)
    raw = dict(prompt(), mode="interval", interval=1, enabled=True)
    assert len(s.preview(raw, start)["next"]) == 1
    job = register(s, raw)
    assert register(s, raw)["id"] == job["id"]
    snapshot = s.view()
    assert len(snapshot["jobs"][0]["next"]) == sum(snapshot["hours"]) == 1
    [row] = s.tick(start + timedelta(seconds=65))["runs"]
    assert row["trigger"] == "timer"
    resumed = restart(s)
    due = []
    later = start + timedelta(minutes=30)
    assert not resumed.tick(later, submit=due.append)["errors"] and not due
    [ended] = resumed.view(later)["jobs"]
    assert not ended["error"] and ended["remaining_runs"] == 0 and not ended["next"]
    assert len(adapter) == 1
    with pytest.raises(ValueError, match="budget"):
        s.change("run", dict(job, request_id="again"))
    s.change("delete", job)
    with pytest.raises(ValueError, match="consumed"):
        register(s, raw)
    assert not s.view()["jobs"]


def test_grant_limits_future_slots_by_expiry(tmp_path, adapter):
    s = project(tmp_path)
    start = datetime.now(timezone.utc)
    raw = dict(prompt(), mode="interval", interval=1, enabled=True)
    raw["agent"].update(
        max_runs=5, expires_at=(start + timedelta(seconds=89)).isoformat()
    )
    assert len(s.preview(raw, start)["next"]) == 1
    register(s, raw)
    due = []
    s.tick(start + timedelta(minutes=5), submit=due.append)
    assert not due and not adapter


def test_mixed_partial_approvals_and_superseded_proposals():
    from zf.runtime.call_result_envelope import canonical_json_sha256 as digest
    from zf.runtime.schedule_recovery import approval_request, project_outcomes

    parent = dict(
        id="job", revision=2, status="waiting", proposed=2, result_ref="bound"
    )
    items = [
        dict(reason="approval_required", task_id=t, proposal_digest=t)
        for t in ("A", "B")
    ]
    history = SimpleNamespace(
        definitions={"job": {"revision": 2}},
        runs={},
        outcomes={
            "a": ("completed", "complete-event"),
            "b": ("failed", "failure-event"),
        },
    )
    for item, run in zip(items, ("a", "b"), strict=True):
        key = digest(["job", 2, "approval", approval_request(item)])
        history.runs[key] = dict(
            approval_ref="bound", status="completed", run_ids=[run]
        )
        row = parent.copy()
        project_outcomes(history, [row], None, candidates=items)
        if run == "a":
            assert row["proposed"] == 1 and row["status"] == "waiting"
            assert "decision" not in items[1]
    assert row["proposed"] == 0 and row["status"] == row["downstream"] == "mixed"
    assert row["downstream_refs"] == ["complete-event", "failure-event"]
    history.definitions["job"]["revision"] = 3
    history.runs.clear()
    new_items = [dict(reason="approval_required", task_id="C", proposal_digest="C")]
    row = dict(parent, proposed=1)
    project_outcomes(history, [row], None, candidates=new_items)
    assert row["status"] == "superseded" and not row["proposed"]
    assert new_items[0]["decision"] == "superseded"


@pytest.mark.parametrize("output, status", [(250, "completed"), (251, "needs_owner")])
def test_codex_output_limit_uses_the_last_turn_not_the_thread_total(
    tmp_path, adapter, monkeypatch, output, status
):
    service = project(tmp_path)
    job = register(service, prompt())
    old = schedule_prompts._adapter("codex")

    def invoke(**kw):
        result = old.run_turn(**kw)
        result.usage = {
            "threadId": "private",
            "tokenUsage": {
                "last": {"inputTokens": 2000, "outputTokens": output},
                "total": {"outputTokens": 99000},
            },
        }
        return result

    monkeypatch.setattr(
        schedule_prompts, "_adapter", lambda _: SimpleNamespace(run_turn=invoke)
    )
    row = service.change("run", dict(job, request_id="turn"))["run"]
    assert row["status"] == status
    if status == "completed":
        assert row["usage"]["output_tokens"] == output
        assert "threadId" not in row["usage"]
    else:
        assert row["reason"] == "output_budget_exceeded"
    assert len(adapter) == 1


def test_codex_admission_preserves_grant_and_rechecks_worker(tmp_path, adapter, monkeypatch):
    from zf.web import headless_agent

    service = project(tmp_path)
    job = register(service, prompt())
    payload = dict(job, request_id="once")
    now = datetime.now(timezone.utc)
    mock_adapter = schedule_prompts._adapter
    backend = headless_agent.CodexHeadlessBackend()
    monkeypatch.setattr(schedule_prompts, "_adapter", lambda _: backend)
    monkeypatch.setattr(backend, "available", lambda: True)
    blocked = True

    def probe(args, security, root):
        assert security["sandbox"] == "read-only" and root == service.root
        return "probe failed" if blocked else ""

    monkeypatch.setattr(headless_agent, "_codex_sandbox_preflight_error", probe)
    with pytest.raises(ValueError, match="sandbox_preflight_failed"):
        service.enqueue(payload, now)
    assert not service.ledger.read().runs
    blocked = False
    service.enqueue(payload, now)
    blocked = True
    row = service._run(job["id"], now)
    assert (row["status"], row["reason"]) == ("waiting", "sandbox_preflight_failed")
    assert service.view()["jobs"][0]["remaining_runs"] == 1
    assert not adapter
    monkeypatch.setattr(schedule_prompts, "_adapter", mock_adapter)
    run = service.change("run", dict(job, request_id="available"))["run"]
    assert run["status"] == "completed" and len(adapter) == 1
    assert service.view()["jobs"][0]["remaining_runs"] == 0
