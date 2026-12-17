"""Product-facing contracts for ZF-SPEC-005 scheduling."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from zf.core.config.loader import load_config
from zf.core.events import ZfEvent
from zf.core.events.factory import event_log_from_project
from zf.runtime.project_schedules import ProjectSchedules
from zf.runtime.schedule_calendar import future
from zf.runtime.workflow_schedule import definitions

NOW = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)


def project(root: Path, policy=None):
    root.mkdir(parents=True, exist_ok=True)
    state = root / "runtime"
    state.mkdir(exist_ok=True)
    spec = {
        "project": {"name": "demo", "state_dir": "runtime"},
        "roles": [{"name": "dev", "backend": "mock"}],
        "workflow": {"schedule_policy": policy or {}},
    }
    cfg_path = root / "zf.yaml"
    cfg_path.write_text(yaml.safe_dump(spec))
    cfg = load_config(cfg_path)
    return ProjectSchedules(root, state, cfg, "demo")


def report(**changes):
    return {
        "kind": "report",
        "name": "日报",
        "report": "daily-brief",
        "enabled": True,
        "mode": "interval",
        "interval": 15,
        "timezone": "Asia/Tokyo",
        **changes,
    }


def save(service, **changes):
    return service.change("save", {"job": report(**changes)}, now=NOW)["job"]


def test_shared_profile_and_plain_configuration(tmp_path):
    d = {
        "id": "audit",
        "action": "inspect",
        "enabled": True,
        "owner": "operator",
        "goal": "inspect",
        "workflow_run_id": "wf-1",
        "revision": "v1",
        "effective_at": NOW.isoformat(),
        "cron": "0 9 * * *",
        "timezone": "UTC",
        "max_occurrences": 5,
    }
    path = tmp_path / "zf.yaml"
    spec = {"project": {"name": "x"}, "workflow": {"orchestration_schedules": [d]}}
    path.write_text(yaml.safe_dump(spec))
    assert definitions(load_config(path)) == [d]
    path.write_text(
        yaml.safe_dump_all(
            [
                {
                    "apiVersion": "zaofu.dev/v1",
                    "kind": "ConfigProfile",
                    "metadata": {"name": "test/v1"},
                    "spec": {"workflow": {"plan_approval": "manual"}},
                },
                {
                    "apiVersion": "zaofu.dev/v1",
                    "kind": "ZfConfig",
                    "metadata": {"name": "x"},
                    "spec": dict(spec, uses=["test/v1"]),
                },
            ]
        )
    )
    assert definitions(load_config(path)) == [d]


def test_schedule_preview_uses_civil_time_and_has_no_side_effects():
    d = report(mode="cron", cron="0 9 * * 1-5", timezone="Asia/Shanghai")
    assert future(d, NOW) == [NOW + timedelta(days=i, hours=1) for i in range(3)]
    assert future(dict(d, timezone="Asia/Tokyo"), NOW)[0] == NOW + timedelta(days=1)
    with pytest.raises(ValueError):
        future(dict(d, cron="* * *"), NOW)


def test_hourly_view_ignores_cron_slots_before_activation(tmp_path):
    service = project(tmp_path)
    try:
        save(service, mode="cron", cron="0 12 * * *", timezone="UTC")
        assert sum(service.view(NOW - timedelta(days=1))["hours"]) == 0
        assert sum(service.view(NOW - timedelta(hours=12))["hours"]) == 1
        assert service.view(NOW)["hours"][11] == 1
    finally:
        service.close()


def test_duplicate_manual_restart_and_concurrent_timer(tmp_path):
    service = project(tmp_path)
    j = save(service)
    payload = {"id": j["id"], "revision": j["revision"], "request_id": "op-1"}
    service.change("run", payload, now=NOW)
    service.change("run", payload, now=NOW)
    assert len(service.view(NOW)["runs"]) == 1
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda _: service.tick(NOW + timedelta(hours=2)), range(3)))
    view = project(tmp_path).view(NOW + timedelta(hours=2))
    assert len(view["runs"]) == 2
    assert {row["status"] for row in view["runs"]} == {"completed"}
    assert view["runs"][0]["skipped"] >= 1
    events = event_log_from_project(service.state, config=service.config).read_all()
    assert len([e for e in events if e.type == "automation.run.completed"]) == 2


def test_optimistic_edit_and_lifecycle(tmp_path):
    s = project(tmp_path)
    j = save(s)
    ref = {"id": j["id"], "revision": 1}
    with pytest.raises(ValueError):
        s.change("save", dict(ref, job=report(mode="cron", cron="bad")))
    assert s.view(NOW)["jobs"][0]["revision"] == 1
    s.change("pause", ref, now=NOW)
    assert not s.tick(NOW + timedelta(hours=1))["runs"]
    with pytest.raises(ValueError, match="stale"):
        s.change("delete", ref)
    s.change("resume", dict(ref, revision=2), now=NOW + timedelta(hours=2))
    assert not s.tick(NOW + timedelta(hours=2))["runs"]
    assert s.tick(NOW + timedelta(hours=3))["runs"][0]["status"] == "completed"
    s.change("delete", dict(ref, revision=3))
    assert not s.view()["jobs"] and len(s.view()["runs"]) == 1


def test_crash_after_dispatch_and_after_receipt(tmp_path, monkeypatch):
    from zf.runtime import schedule_executors
    from zf.runtime.schedule_ledger import read_body

    s = project(tmp_path)
    save(s)
    due = NOW + timedelta(minutes=20)

    def crash(*_):
        raise SystemExit()

    with monkeypatch.context() as m:
        m.setattr(s, "_finish", crash)
        with pytest.raises(SystemExit):
            s.tick(due)
    restarted = project(tmp_path)
    result = restarted.tick(due)["runs"][0]
    assert result["status"] == "completed" and result["receipt_id"]
    assert read_body(s.state, result["definition_ref"])["name"] == "日报"
    with monkeypatch.context() as m:
        m.setattr(schedule_executors, "execute", crash)
        with pytest.raises(SystemExit):
            restarted.tick(due + timedelta(minutes=15))
    restarted = project(tmp_path)
    assert (
        restarted.tick(due + timedelta(minutes=20))["runs"][0]["status"]
        == "needs_owner"
    )
    assert not restarted.tick(due + timedelta(hours=1))["runs"]
    assert len([e for e in s.log.read_all() if e.type == "automation.run.started"]) == 1


def test_retry_and_delivery_are_independent(tmp_path, monkeypatch):
    from zf.runtime import schedule_executors

    s = project(tmp_path)
    save(s, retries=1, notify="inbox", notify_on="always")
    due = NOW + timedelta(minutes=15)

    def busy(*_):
        raise schedule_executors.AdmissionBusy()

    with monkeypatch.context() as m:
        m.setattr(schedule_executors, "execute", busy)
        assert s.tick(due)["runs"][0]["status"] == "retry"
        assert not s.tick(due)["runs"]
    s.tick(due + timedelta(seconds=3))
    row = s.view()["runs"][0]
    assert row["attempt"] == 2 and row["delivery"] == "delivered"
    s.change("notify", row)
    assert (
        sum(e.type == "owner.visible_message.requested" for e in s.log.read_all()) == 1
    )
    assert sum(e.type == "automation.run.started" for e in s.log.read_all()) == 1


def test_profile_approval_session_reuse_and_checkpoint(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from zf.runtime import schedule_prompts

    calls = []

    def invoke(**kwargs):
        calls.append(kwargs)
        assert kwargs["strict_read_only"]
        return SimpleNamespace(
            ok=True,
            incomplete=False,
            permission_drift={},
            usage={},
            provider_session_id="s1",
            fallback_reason="",
            resumed=bool(kwargs["provider_session_id"]),
            reply="result-data",
        )

    monkeypatch.setattr(
        schedule_prompts, "_adapter", lambda _: SimpleNamespace(run_turn=invoke)
    )
    policy = {
        "profiles": {
            "reader": {
                "provider": "codex",
                "model": "approved",
                "effort": "high",
                "timeout": 300,
                "max_tokens": 4096,
                "max_runs": 3,
                "expires_at": "2099-12-31T00:00:00Z",
            }
        }
    }
    s = project(tmp_path, policy)

    def create(**args):
        return save(
            s, kind="prompt", mode="manual", prompt="audit", profile="reader", **args
        )

    with pytest.raises(ValueError, match="asset"):
        create(assets=["private"])
    for mode in ("fixed", "fresh", "checkpoint"):
        j = create(session=mode)

        def run(n, j=j):
            return s.change("run", dict(j, request_id=str(n)))["run"]

        row = run(1)
        assert row["status"] == "completed"
        assert not calls[-1]["provider_session_id"]
        if mode == "checkpoint":
            assert run(2)["status"] == "waiting"
            s.change("accept", row)
        assert run(3)["status"] == "completed"
        assert bool(calls[-1]["provider_session_id"]) == (mode == "fixed")
        assert ("result-data" in calls[-1]["prompt"]) == (mode == "checkpoint")
    with pytest.raises(ValueError, match="policy changed"):
        project(tmp_path).change("run", dict(j, request_id="r4"))


def test_report_archive_only_reads_saved_project_results(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from zf.core.task.store import TaskStore, Task
    from zf.web.server import create_app

    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "simulated-only")
    monkeypatch.delenv("ZF_WEB_TRUSTED_SESSION", raising=False)
    s = project(tmp_path)
    TaskStore(s.state / "kanban.json").add(Task("demo"))
    s.log.append(ZfEvent(type="loop.started", actor="zf-cli"))
    monkeypatch.setattr("zf.web.schedules.WorkspaceRegistry.list_projects", lambda self: [])
    monkeypatch.setattr("zf.runtime.automation_projection._default_outputs",
                        lambda *a, **kw: pytest.fail("historical reports must not recalculate today's metrics"))
    with TestClient(create_app(s.state, s.config, tmp_path)) as client:
        url = "/api/projects/default/schedules"
        current = client.get(url)
        assert current.status_code == 200, current.text
        pid = current.json()["project_id"]
        for run_id, owner, source in [
            ("previous", pid, "web-automations-page"),
            ("foreign", "other", "web-automations-page"),
            ("tracked", pid, "schedule"),
        ]:
            s.log.append(ZfEvent(type="automation.run.completed", actor="zf-cli", payload={
                "project_id": owner, "automation_id": "weekly-review", "run_id": run_id,
                "trigger": "manual", "source": source, "status": "completed",
                "outputs": [{"summary": "Saved metrics", "window": "7d", "private": "not-for-the-browser"}],
            }))
        # A project that has not rotated its active log can still contain older events.
        s.log.append(ZfEvent(
            type="automation.run.completed", actor="zf-cli",
            ts=(datetime.now(timezone.utc) - timedelta(days=16)).isoformat(),
            payload={"project_id": pid, "automation_id": "daily-brief", "run_id": "old"},
        ))
        before = len(s.log.read_all())
        assert client.get(url).json()["jobs"] == []
        response = client.get(url + "/report-history")
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        assert "not-for-the-browser" not in response.text
        [row] = response.json()["runs"]
        assert row["run_id"] == "previous" and row["automation_id"] == "weekly-review"
        assert row["at"] and row["outputs"] == [{"summary": "Saved metrics", "window": "7d"}]
        assert len(s.log.read_all()) == before
    s.close()


def test_project_api_auth_redaction_and_resident_timer(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from zf.web.server import create_app
    from zf.core.task.store import TaskStore, Task
    from zf.runtime.schedule_worker import availability
    import time

    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "simulated-only")
    monkeypatch.delenv("ZF_WEB_TRUSTED_SESSION", raising=False)
    monkeypatch.setattr(
        "zf.web.schedules.WorkspaceRegistry.list_projects", lambda self: []
    )
    s = project(tmp_path)
    TaskStore(s.state / "kanban.json").add(Task("demo"))
    s.change(
        "save",
        {"job": report()},
        now=datetime.now(timezone.utc) - timedelta(minutes=20),
    )
    url = "/api/projects/default/schedules"
    auth = {"X-ZF-Web-Token": "simulated-only"}
    with TestClient(create_app(s.state, s.config, tmp_path)) as client:
        until = time.monotonic() + 8
        while (
            not availability(s.state)["available"] or not s.ledger.read().receipts
        ) and time.monotonic() < until:
            time.sleep(0.1)
        assert availability(s.state)["available"] and s.ledger.read().receipts
        public = client.get(url)
        assert public.status_code == 200, public.text
        assert not public.json()["writable"]
        data = client.get(url, headers=auth).json()
        assert data["writable"]
        assert data["execution_summary"]["completed"] == data["run_count"] > 0
        assert public.json()["execution_summary"] == data["execution_summary"]
        empty = client.get(url, params={"job_id": "other-job"}).json()
        assert empty["run_count"] == empty["execution_summary"]["completed"] == 0
        assert empty["jobs"][0]["id"] == public.json()["jobs"][0]["id"]
        body = {
            "policy": data["policy"],
            "operation": "save",
            "job": report(name="test", mode="manual"),
        }
        assert client.post(url, json=body).status_code == 403

        def send(**payload):
            return client.post(url, json={**body, **payload}, headers=auth)

        before = len(s.log.read_all())
        assert send(operation="preview").status_code == 200
        assert len(s.log.read_all()) == before
        r = send()
        assert r.status_code == 200, r.text
        j = r.json()["job"]
        assert send(operation="save", id=j["id"], revision=0).status_code == 409
        r = send(operation="run", id=j["id"], revision=1, request_id="a")
        assert r.status_code == 202 and r.json()["run"]["status"] == "claimed", r.text
        occurrence = r.json()["run"]["occurrence"]
        again = send(operation="run", id=j["id"], revision=1, request_id="a")
        assert again.json()["run"]["occurrence"] == occurrence
        result = url + "?occurrence=" + occurrence
        assert client.get(result).status_code == 403
        assert client.get(url + "?follow_task=T1").status_code == 403
        assert client.get(url + "?follow_task=T1", headers=auth).json()["targets"] == []
        until = time.monotonic() + 8
        while not s.ledger.read().runs[occurrence].get("finished_at") and time.monotonic() < until:
            time.sleep(0.1)
        assert s.ledger.read().runs[occurrence]["status"] == "completed"
        assert client.get(result, headers=auth).json()["result"]["outputs"]


def test_workflow_mixed_batch_and_authorized_dispatch(tmp_path, monkeypatch):
    from tests.test_workflow_start_service import _project
    from zf.core.task.schema import Task, TaskExecutionBinding
    from zf.core.task.store import TaskStore
    from zf.runtime.schedule_ledger import read_body

    root, state = _project(tmp_path)
    cfg = load_config(root / "zf.yaml")
    s = ProjectSchedules(root, state, cfg, "demo")
    tasks = TaskStore(state / "kanban.json")
    tasks.add(Task("second", id="second", blocked_by=["TASK-WORKFLOW-START"]))
    tasks.add(
        Task(
            "third",
            id="third",
            execution_binding=TaskExecutionBinding(workflow_run_id="active"),
        )
    )
    job = report(
        kind="workflow", route="research:fixed", strategy="scan", permission="approved"
    )
    preview = s.preview(job, NOW)
    rows = {r["task_id"]: r for r in preview["candidates"]}
    assert rows["second"]["reason"] == "dependencies"
    assert rows["third"]["reason"] == "active_or_bound"
    assert rows["TASK-WORKFLOW-START"]["status"] == "matched", rows
    assert not s.log.read_all()
    s.change("save", {"job": job}, now=NOW)
    result = s.tick(NOW + timedelta(minutes=15))["runs"][0]
    assert (
        result["status"] == "waiting"
        and result["proposed"] == 1
        and not result["dispatched"]
    ), result
    proposal = read_body(state, result["result_ref"])["candidates"][0]
    assert not any(e.type == "workflow.invoke.requested" for e in s.log.read_all())
    cfg.workflow.flow_metadata["schedule_policy"] = {
        "approved_workflows": {proposal["approval_scope"]: "2099-01-01T00:00:00Z"}
    }
    s = ProjectSchedules(root, state, cfg, "demo")
    from zf.runtime import control_actions_workflow_request

    monkeypatch.setattr(
        control_actions_workflow_request,
        "ensure_submitted_workflow_runtime",
        lambda result, **_: result,
    )
    j = s.change("save", {"job": dict(job, mode="manual")}, now=NOW)["job"]
    run = s.change("run", dict(j, request_id="test"))["run"]
    assert run.get("dispatched") == 1, (
        read_body(state, run["result_ref"]) if run.get("result_ref") else run
    )
    assert (
        len([e for e in s.log.read_all() if e.type == "workflow.invoke.requested"]) == 1
    )


def test_pending_approval_does_not_consume_successful_dispatch_limit(
    tmp_path, monkeypatch
):
    from tests.test_workflow_start_service import _project
    from zf.core.task.schema import Task, TaskContract
    from zf.core.task.store import TaskStore
    from zf.runtime import control_actions_workflow_request
    from zf.runtime.schedule_ledger import read_body

    root, state = _project(tmp_path)
    cfg = load_config(root / "zf.yaml")
    tasks = TaskStore(state / "kanban.json")
    tasks.add(
        Task(
            "Second",
            id="second",
            contract=TaskContract(behavior="Review notes", verification="Check notes"),
        )
    )
    service = ProjectSchedules(root, state, cfg, "demo")
    job = report(
        kind="workflow",
        route="research:fixed",
        strategy="scan",
        permission="approved",
        limit=1,
    )
    direct = service.change(
        "save", {"job": dict(job, strategy="direct", target="second")}, now=NOW
    )
    run = service.change("run", dict(direct["job"], request_id="review"))["run"]
    scope = read_body(state, run["result_ref"])["candidates"][0]["approval_scope"]
    service.close()
    cfg.workflow.flow_metadata["schedule_policy"] = {
        "approved_workflows": {scope: "2099-01-01T00:00:00Z"}
    }
    monkeypatch.setattr(
        control_actions_workflow_request,
        "ensure_submitted_workflow_runtime",
        lambda result, **_: result,
    )
    service = ProjectSchedules(root, state, cfg, "demo")
    scan = service.change("save", {"job": job}, now=NOW)
    run = service.change("run", dict(scan["job"], request_id="batch"))["run"]
    rows = read_body(state, run["result_ref"])["candidates"]
    assert [(i["task_id"], i["status"]) for i in rows] == [
        ("TASK-WORKFLOW-START", "waiting"),
        ("second", "dispatched"),
    ]
    assert run["proposed"] == run["dispatched"] == 1
    assert (
        len(
            [e for e in service.log.read_all() if e.type == "workflow.invoke.requested"]
        )
        == 1
    )
    service.close()


def test_main_agent_can_only_draft(tmp_path, monkeypatch):
    from zf.runtime import schedule_prompts
    from zf.web.headless_agent import HeadlessTurnResult

    class DraftProvider:
        backend_id = "codex-headless"

        def available(self):
            return True

        def run_turn(self, **args):
            assert (
                args["strict_read_only"] and args["permission_profile"] == "read_only"
            )
            return HeadlessTurnResult(
                True,
                "completed",
                self.backend_id,
                args["thread_id"],
                "mock-session",
                '{"name":"Draft","kind":"prompt","prompt":"audit","enabled":true,"notify":"feishu","permission":"approved","id":"overwrite"}',
                [],
                {},
            )

    monkeypatch.setattr(schedule_prompts, "_adapter", lambda _: DraftProvider())
    s = project(
        tmp_path,
        {
            "draft_profile": "audit",
            "profiles": {
                "audit": {
                    "provider": "codex",
                    "model": "approved",
                    "timeout": 30,
                    "max_tokens": 128,
                    "max_runs": 2,
                    "expires_at": "2099-01-01T00:00:00Z",
                }
            },
        },
    )
    job = s.change("draft", {"description": "weekly review"})["job"]
    assert (
        not job["enabled"]
        and job["notify"] == "none"
        and "id" not in job
        and job["permission"] == "read"
    )
    assert not s.view()["jobs"]


def test_report_history_and_redacted_delivery(tmp_path):
    from zf.runtime.schedule_executors import evidence
    from zf.runtime.owner_visible_delivery import project_owner_visible_inbox

    s = project(tmp_path, {"feishu": True})
    for name in ("daily-brief", "weekly-review", "project-monitor"):
        j = save(
            s,
            name="private title",
            mode="manual",
            report=name,
            notify="feishu",
            notify_on="always",
        )
        r = s.change("run", dict(j, request_id="once"))["run"]
        history = s.ledger.read()
        result = evidence(s, history, r)
        assert result["generated_at"] and result["outputs"][0]["window"]
        if name == "project-monitor":
            assert result["current_supervision"]["owner"] == "Run Manager"
        assert history.runs[r["occurrence"]]["delivery"] == "queued"
    events = s.log.read_all()
    assert "private title" not in str(project_owner_visible_inbox(events=events))
    assert len([e for e in events if e.type == "owner.visible_message.requested"]) == 3


def test_cli_timer_reconciles_without_browser(tmp_path, monkeypatch, capsys):
    from zf.cli.main import main

    s = project(tmp_path)
    before = datetime.now(timezone.utc) - timedelta(minutes=46)
    s.change("save", {"job": report()}, now=before)
    monkeypatch.chdir(tmp_path)
    for key in ("ZF_PROJECT_ROOT", "ZF_STATE_DIR"):
        monkeypatch.delenv(key, raising=False)
    assert main(["workflow", "schedule", "--tick"]) == 0
    assert main(["workflow", "schedule", "--tick"]) == 0
    assert len(s.ledger.read().receipts) == 1
    assert len(s.view(query="日报", status="completed")["runs"]) == 1
    assert not s.view(status="waiting")["runs"]


def test_invalid_legacy_sibling_does_not_displace_bound_wait():
    from zf.runtime.workflow_schedule import valid_definitions
    from types import SimpleNamespace

    d = {
        "id": "valid",
        "action": "inspect",
        "enabled": True,
        "owner": "RM",
        "goal": "inspect",
        "workflow_run_id": "run",
        "revision": "1",
        "effective_at": NOW.isoformat(),
        "cron": "* * * * *",
        "timezone": "UTC",
        "max_occurrences": 3,
    }
    cfg = SimpleNamespace(
        workflow=SimpleNamespace(
            flow_metadata={
                "orchestration_schedules": [d, dict(d, id="bad", cron="oops")]
            }
        )
    )
    rows, errors = valid_definitions(cfg)
    assert rows == [d] and set(errors) == {"bad"}


def test_immutable_subscriptions_and_authorization_boundaries(tmp_path):
    tpl = {
        "kind": "report",
        "id": "share",
        "version": "1",
        "name": "alpha",
        "report": "daily-brief",
        "notify": "feishu",
        "credentials": "forbidden",
        "provider_session_id": "forbidden",
    }
    s = project(tmp_path, {"templates": [tpl]})
    assert "forbidden" not in str(s.view()["templates"])
    j = save(s, template="share", version="1")
    newer = project(
        tmp_path, {"templates": [dict(tpl, version="2", report="weekly-review")]}
    )
    seen = newer.view(NOW)["jobs"][0]
    assert (
        not seen["error"] and seen["version"] == "1" and seen["report"] == "daily-brief"
    )
    with pytest.raises(ValueError, match="bot"):
        save(newer, notify="feishu")
    assert newer.view(NOW)["jobs"][0]["id"] == j["id"]
    forged = ZfEvent(
        type="schedule.execution.claimed",
        actor="untrusted",
        origin="agent",
        payload={"occurrence": "bad"},
    )
    s.writer.append(forged)
    assert "bad" not in s.ledger.read().runs


def test_late_notification_retry_does_not_repeat_work(tmp_path):
    s = project(tmp_path, {"feishu": True})
    j = save(s, notify="feishu", notify_on="always")
    r = s.change("run", dict(j, request_id="once"))["run"]
    key = r["occurrence"]

    def receipt(status, number):
        s.writer.emit(
            "owner.visible_message." + status,
            actor="owner-visible-delivery",
            payload={"target": "feishu", "message_id": f"schedule-{key}-{number}"},
        )

    receipt("failed", 1)
    assert s.ledger.read().runs[key]["delivery"] == "failed"
    s.change("notify", r)
    receipt("failed", 1)
    assert s.ledger.read().runs[key]["delivery"] == "queued"
    receipt("delivered", 2)
    assert s.ledger.read().runs[key]["delivery"] == "delivered"
    assert len(s.ledger.read().receipts) == 1


def test_dashboard_multiple_lifespans_share_one_resident_timer(tmp_path, monkeypatch):
    from threading import Event
    from fastapi.testclient import TestClient
    from zf.web.server import create_app

    observed = Event()
    starts = []

    def resident(scopes, resolve, stop):
        starts.append(stop)
        observed.set()
        stop.wait(8)

    monkeypatch.setattr("zf.web.schedules.serve", resident)
    s = project(tmp_path)
    app = create_app(s.state, s.config, tmp_path)
    with TestClient(app):
        assert observed.wait(2)
        with TestClient(app):
            assert len(starts) == 1
        assert not starts[0].is_set()
    assert starts[0].is_set()
    observed.clear()
    with TestClient(app):
        assert observed.wait(2)
        assert len(starts) == 2 and not starts[-1].is_set()
    assert starts[-1].is_set()


def test_bounded_prompt_budget_and_asset_binding(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from zf.runtime import schedule_prompts
    from zf.runtime.schedule_ledger import write_body, read_body

    s = project(tmp_path)
    ref = write_body(s.state, {"body": "approved artifact"}, "schedule_asset")
    policy = {
        "profiles": {
            "agent": {
                "provider": "claude",
                "model": "test",
                "effort": "high",
                "assets": {"SOP": ref},
                "timeout": 300,
                "max_tokens": 4096,
                "max_runs": 5,
                "cost_limit": 12,
                "cost_per_run": 10,
                "expires_at": "2099-01-01T00:00:00Z",
            }
        }
    }
    s = project(tmp_path, policy)
    seen = []

    def run(**kw):
        seen.append(kw)
        return SimpleNamespace(
            ok=True,
            incomplete=False,
            permission_drift={},
            usage={"output_tokens": 20},
            resumed=False,
            fallback_reason="",
            provider_session_id="s",
            reply="reviewed",
        )

    monkeypatch.setattr(
        schedule_prompts, "_adapter", lambda _: SimpleNamespace(run_turn=run)
    )
    j = save(
        s,
        kind="prompt",
        mode="manual",
        profile="agent",
        prompt="review",
        assets=["SOP"],
    )
    first = s.change("run", dict(j, request_id="1"))["run"]
    assert first["status"] == "completed" and "approved artifact" in seen[0]["prompt"]
    assert read_body(s.state, first["result_ref"])["provider"] == "claude"
    assert (
        s.change("run", dict(j, request_id="2"))["run"]["reason"]
        == "project_credit_budget_exhausted"
    )
    assert len(seen) == 1


def test_legacy_schedule_survives_profile_but_private_metadata_stays_private(tmp_path):
    config = tmp_path / "zf.yaml"
    config.write_text(
        yaml.safe_dump_all(
            [
                {
                    "apiVersion": "zaofu.dev/v1",
                    "kind": "ConfigProfile",
                    "metadata": {"name": "test/v1"},
                    "spec": {"workflow": {"plan_approval": "manual"}},
                },
                {
                    "apiVersion": "zaofu.dev/v1",
                    "kind": "ZfConfig",
                    "metadata": {"name": "demo"},
                    "spec": {
                        "project": {"name": "demo"},
                        "uses": ["test/v1"],
                        "workflow": {
                            "_flow_metadata": {
                                "orchestration_schedules": [{"id": "job"}],
                                "private_stub": "not_public",
                            }
                        },
                    },
                },
            ]
        )
    )
    metadata = load_config(config).workflow.flow_metadata
    assert metadata["orchestration_schedules"] == [{"id": "job"}]
    assert "private_stub" not in metadata


def test_provider_socket_failure_cannot_authorize_blind_retry(tmp_path, monkeypatch):
    from zf.runtime import schedule_executors

    s = project(tmp_path)
    save(s, retries=3)

    def unknown(*_):
        raise BlockingIOError()

    monkeypatch.setattr(schedule_executors, "execute", unknown)
    assert s.tick(NOW + timedelta(minutes=15))["runs"][0]["status"] == "needs_owner"
    assert not s.tick(NOW + timedelta(hours=2))["runs"]
    assert len(s.ledger.read().runs) == 1


def test_schedule_summary_uses_entire_filtered_projection_before_row_limit(tmp_path, monkeypatch):
    from zf.runtime.schedule_ledger import History

    service = project(tmp_path)
    history = History()
    base = dict(id="a", name="Review", claimed_at=NOW.isoformat(), scheduled_at=NOW.isoformat())
    history.runs = {
        str(i): dict(base, status="completed", kind="report") for i in range(501)
    }
    history.runs.update(
        agent=dict(base, status="completed", kind="prompt", started_at=NOW.isoformat(),
                   finished_at=(NOW + timedelta(seconds=2)).isoformat(),
                   usage={"last": {"inputTokens": 9, "outputTokens": 4}, "total": {"totalTokens": 900}}),
        failed=dict(base, status="failed", kind="prompt", usage={"total_tokens": 0},
                    started_at=NOW.isoformat(), finished_at="invalid"),
        waiting=dict(base, status="waiting", kind="workflow", proposed=2, dispatched=1),
        empty=dict(base, status="completed", kind="workflow", dispatched=0),
        other=dict(base, id="ab", status="failed", kind="prompt", usage={"total_tokens": 100}),
    )
    monkeypatch.setattr(service.ledger, "read", lambda: history)
    result = service.view(NOW, job_id="a", query="review", since=NOW.isoformat())
    assert len(result["runs"]) == 500
    assert result["run_count"] == 505
    assert result["execution_summary"] == {
        "completed": 503, "failed": 1, "pending_approvals": 2, "dispatched": 1,
        "no_dispatch": 1, "timed": 1, "average_ms": 2000, "metered": 2, "tokens": 13,
    }
    waiting = service.view(NOW, status="waiting")["execution_summary"]
    assert waiting["completed"] == waiting["failed"] == 0
    assert waiting["tokens"] is None and waiting["average_ms"] is None
    assert service.view(NOW, until=NOW.isoformat())["run_count"] == 0
