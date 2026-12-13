"""End-to-end report selection, checkout fencing and read-only follow-up delivery."""

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from zf.cli.events import run_emit
from zf.core.config.schema import ProjectConfig, RoleConfig, RuntimeConfig, WorkdirConfig, ZfConfig
from zf.core.events import EventWriter
from zf.core.events.factory import event_log_from_project
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.workdirs import WorkdirManager
from zf.web.chat_checkout import checkout_catalog, resolve_checkout, select_branch
from zf.web.claude_sdk_headless import ClaudeSdkHeadlessBackend
from zf.web.headless_agent import ClaudeHeadlessBackend, HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.server import create_app


def git(root, *args):
    return subprocess.check_output(
        ["git", "-C", str(root), "-c", "user.email=lab@example.invalid",
         "-c", "user.name=Fixture", *args], text=True,
    ).strip()


AUTH = {"x-zf-web-token": "test-followup"}


@pytest.fixture
def lab(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "workspace"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", AUTH["x-zf-web-token"])
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")
    monkeypatch.setenv("ZF_KANBAN_AGENT_HEADLESS_SYNC", "true")
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "total.py").write_text("def total(price, qty): return price + qty\n")
    git(root, "add", "total.py")
    git(root, "commit", "-qm", "fixture")
    state = root / ".zf"
    state.mkdir()
    (state / "events.jsonl").touch()
    task_store = TaskStore(state / "kanban.json")
    task_store.add(Task(id="T1", title="Order amount", status="in_progress"))
    source = checkout_catalog(root)["default_id"]
    checkout = select_branch(root, state, source=source, branch="order", create=True)
    cwd = resolve_checkout(root, checkout)
    (cwd / "total.py").write_text("def total(price, qty): return price * qty\n")
    writer = EventWriter(event_log_from_project(state, config=None), default_origin="worker")
    calls = []

    class Backend:
        backend_id = "codex-headless"

        def available(self):
            return True

        def run_turn(self, *, cwd, prompt, permission_profile, thread_id, **kwargs):
            value = subprocess.check_output(
                ["python3", "-B", "-c", "from total import total; print(total(7, -1))"],
                cwd=cwd, text=True,
            ).strip()
            calls.append((cwd, prompt, permission_profile, value))
            return HeadlessTurnResult(
                ok=True, status="completed", reply=f"Actual {value}. Requirement unmet.",
                backend=self.backend_id, thread_id=thread_id,
                provider_session_id="read-only-session", messages=[], usage={},
            )

    def agent(**kwargs):
        return KanbanHeadlessAgent(
            state_dir=state, project_root=kwargs["project_root"], backends={"codex-headless": Backend()},
        )

    monkeypatch.setattr("zf.web.observability.create_observed_headless_agent", agent)
    with TestClient(create_app(state, project_root=root)) as client:
        pid = client.get("/api/workspace/projects").json()["active_project_id"]
        api = f"/api/projects/{pid}/main-bot"
        tid = client.get(f"{api}/overview").json()["default_thread_id"]
        for did, text in [("D1", "zero quantity = 0"), ("D2", "other report")]:
            EventWriter(writer.event_log, default_origin="kernel").emit("task.dispatched", actor="orchestrator", task_id="T1", payload={
                "dispatch_id": did, "assignee": "dev-1", "role": "dev",
                "workdir": str(cwd), "source_branch": "order", "thread_key": tid,
            })
            ev = writer.emit("worker.completed", actor="dev-1", task_id="T1", payload={
                "worker_id": "dev-1", "dispatch_id": did, "summary": text,
            })
            if did == "D1":
                report = ev
        body = {
            "thread_id": tid, "backend": "codex-headless", "checkout_id": checkout,
            "head": git(cwd, "rev-parse", "HEAD"), "question": "What about negative quantity?",
            "request_id": "first-question", "permission_profile": "dangerous_full",
        }
        yield client, api, report, body, cwd, source, calls, writer, task_store


def test_follow_up_only_runs_once_on_origin_branch_and_keeps_both_reports(lab):
    client, api, original, body, cwd, _, calls, writer, tasks = lab
    url = f"{api}/worker-reports/{original.id}/follow-ups"
    before = client.get(f"{api}/overview").json()["child_activities"]
    reports = [item for item in before if item.get("report_id")]
    assert [i["dispatch_id"] for i in reports] == ["D2", "D1"]
    assert reports[1]["summary"] == "zero quantity = 0"
    assert reports[1]["checkout_id"] == body["checkout_id"]
    assert reports[1]["head"] == body["head"]
    assert reports[1]["task_status"] == "in_progress"

    def send(_):
        return client.post(url, headers=AUTH, json=body)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(send, range(2)))
    assert all(r.status_code in {200, 202} for r in responses), [r.text for r in responses]
    replay = send(None).json()
    assert replay["idempotency"]["status"] == "replayed"
    assert len(calls) == 1
    workdir, prompt, permission, value = calls[0]
    assert (workdir, permission, value) == (cwd, "read_only", "-7")
    assert all(s in prompt for s in ("D1", "dev-1", body["question"], "zero quantity = 0"))
    assert "other report" not in prompt
    after = client.get(f"{api}/overview").json()["child_activities"]
    row = next(i for i in after if i.get("report_id") == original.id)
    assert row["summary"] == reports[1]["summary"]
    assert row["task_status"] == "in_progress"
    assert len(row["follow_ups"]) == 1
    follow_up = row["follow_ups"][0]
    assert follow_up["state"] == "completed" and "-7" in follow_up["answer"]
    assert follow_up["turn_id"] == replay["turn_id"]
    assert tasks.get("T1").status == "in_progress"
    assert next(e for e in writer.event_log.read_all() if e.id == original.id).payload == original.payload
    assert git(cwd, "status", "--porcelain") == "M total.py"
    assert client.post(url, headers=AUTH, json={**body, "question": "Other"}).status_code == 409


def test_follow_up_rejects_invalid_workspace_identity_and_stale_reports(lab):
    client, api, report, body, cwd, source, calls, writer, _ = lab
    url = f"{api}/worker-reports/{report.id}/follow-ups"
    assert client.post(url, json=body).status_code in (401, 403)
    assert client.post(f"{api}/worker-reports/missing/follow-ups", headers=AUTH, json=body).status_code == 404
    for changed in [
        {"checkout_id": source}, {"checkout_id": ""}, {"thread_id": "elsewhere"},
        {"head": "stale"}, {"question": ""}, {"request_id": ""}, {"backend": "qoder-headless"},
    ]:
        assert client.post(url, headers=AUTH, json={**body, **changed}).status_code in (400, 409)
    forged = writer.emit("worker.completed", actor="other", task_id="T1", payload={
        "dispatch_id": "D1", "worker_id": "other", "summary": "forged",
    })
    assert client.post(f"{api}/worker-reports/{forged.id}/follow-ups", headers=AUTH, json=body).status_code == 404
    git(cwd, "commit", "--allow-empty", "-qm", "advance head")
    assert client.post(url, headers=AUTH, json=body).status_code == 409
    git(cwd, "switch", "-q", "-c", "replacement")
    assert client.post(url, headers=AUTH, json=body).status_code == 409
    assert not calls


def test_archived_task_report_can_be_investigated_without_reopening(lab):
    client, api, report, body, _, _, calls, _, tasks = lab
    tasks.update("T1", status="done")
    assert not tasks.list_all()
    answer = client.post(f"{api}/worker-reports/{report.id}/follow-ups", headers=AUTH, json=body)
    assert answer.status_code == 200, answer.text
    assert len(calls) == 1
    assert tasks.get("T1").status == "done"
    assert not tasks.list_all()
    row = next(item for item in client.get(f"{api}/overview").json()["child_activities"]
               if item.get("report_id") == report.id)
    assert row["task_status"] == "done" and row["follow_ups"][0]["head"] == body["head"]


def test_regular_worker_dispatch_and_cli_report_select_the_actual_writer_worktree(lab, monkeypatch):
    client, api, _, body, _, source, calls, writer, tasks = lab
    state = writer.event_log.path.parent
    root = state.parent
    monkeypatch.chdir(root)
    git(root, "branch", "worker/dev", "HEAD")
    role = RoleConfig(name="dev", backend="mock", role_kind="writer")
    config = ZfConfig(
        project=ProjectConfig(name="test", state_dir=str(state)), roles=[role],
        runtime=RuntimeConfig(workdirs=WorkdirConfig(enabled=True, mode="worktree")),
    )
    plan = WorkdirManager(state_dir=state, project_root=root, config=config).prepare(role)
    workdir = Path(plan.project_path)
    assert workdir != root
    tasks.add(Task(id="T3", title="Total", status="in_progress", assigned_to=role.instance_id))
    transport = Mock(is_alive=Mock(return_value=True), capture_log=Mock(return_value=""))
    orch = Orchestrator(state, config, transport)
    assert orch._dispatch_task(tasks.get("T3"), role)
    transport.send_task.assert_called_once()
    dispatch = next(e for e in writer.event_log.read_all() if e.task_id == "T3" and e.type == "task.dispatched")
    assert dispatch.origin == "kernel"
    assert dispatch.payload["workdir"] == str(workdir)
    assert dispatch.payload["source_branch"] == git(workdir, "branch", "--show-current")
    (workdir / "total.py").write_text("def total(price, qty): return price * qty\n")
    assert run_emit(argparse.Namespace(
        type="dev.build.done", task="T3", actor=None, state_dir=str(state),
        payload='{"summary":"quantity zero checked"}', dispatch_id=dispatch.payload["dispatch_id"],
    )) == 0
    report = next(e for e in writer.event_log.read_all() if e.type == "dev.build.done")
    assert report.origin == "worker"
    assert report.payload["lease_id"] == dispatch.payload["lease_id"]
    row = next(item for item in client.get(f"{api}/overview").json()["child_activities"]
               if item.get("report_id") == report.id)
    assert row["checkout_id"] != source
    assert resolve_checkout(root, row["checkout_id"]) == workdir
    url = f"{api}/worker-reports/{report.id}/follow-ups"
    answer = client.post(url, headers=AUTH, json={**body, "checkout_id": row["checkout_id"], "head": row["head"]})
    assert answer.status_code == 200, answer.text
    assert len(calls) == 1 and calls[0][0] == workdir and calls[0][3] == "-7"


def test_legacy_sync_requires_a_matching_kernel_binding_and_exact_lease(lab):
    client, api, _, body, cwd, _, calls, writer, _ = lab
    kernel = EventWriter(writer.event_log, default_origin="kernel")
    for did, emitter, instance in [("ok", kernel, "dev-1"), ("spoof", writer, "dev-1"), ("wrong", kernel, "dev-2")]:
        emitter.emit("workdir.writer_synced", actor="zf-cli", task_id="T1", payload={
            "dispatch_id": did, "instance_id": instance, "project_path": str(cwd), "branch": "order",
        })
        identity = {"dispatch_id": did, "attempt_id": f"a-{did}", "lease_id": f"l-{did}"}
        kernel.emit("task.dispatched", actor="orchestrator", task_id="T1", payload={
            **identity, "assignee": "dev-1", "role": "dev",
        })
        ev = writer.emit("dev.build.done", actor="dev", task_id="T1", payload=identity)
        forged = writer.emit("dev.build.done", actor="dev", task_id="T1", payload={**identity, "lease_id": "expired"})
        rows = client.get(f"{api}/overview").json()["child_activities"]
        assert not any(item.get("report_id") == forged.id for item in rows)
        row = next(item for item in rows if item.get("report_id") == ev.id)
        assert row["checkout_id"] == (body["checkout_id"] if did == "ok" else "")
        result = client.post(f"{api}/worker-reports/{ev.id}/follow-ups", headers=AUTH, json=body)
        assert result.status_code == (200 if did == "ok" else 409)
    assert len(calls) == 1


def test_report_becomes_read_only_history_when_lane_is_reassigned(lab):
    client, api, report, body, cwd, _, calls, writer, _ = lab
    EventWriter(writer.event_log, default_origin="kernel").emit(
        "task.dispatched", actor="orchestrator", task_id="T2", payload={
            "dispatch_id": "new", "assignee": "dev-1", "role": "dev",
            "workdir": str(cwd), "source_branch": "order",
        },
    )
    row = next(i for i in client.get(f"{api}/overview").json()["child_activities"]
               if i.get("report_id") == report.id)
    assert not row["checkout_id"] and row["summary"] == report.payload["summary"]
    assert client.post(f"{api}/worker-reports/{report.id}/follow-ups", headers=AUTH, json=body).status_code == 409
    assert not calls


def test_provider_launch_ignores_full_access_defaults_and_keeps_resume_sandbox(lab, tmp_path, monkeypatch):
    from tests.test_web_headless_agent import _fake_codex_script

    client, api, report, body, cwd, _, _, _, _ = lab
    capture = tmp_path / "codex.jsonl"
    monkeypatch.setenv("ZF_KANBAN_AGENT_CODEX_HEADLESS_CMD", f"{sys.executable} {_fake_codex_script(tmp_path)}")
    monkeypatch.setenv("ZF_KANBAN_AGENT_CODEX_HEADLESS_SANDBOX", "danger-full-access")
    monkeypatch.setenv("ZF_KANBAN_AGENT_CODEX_HEADLESS_APPROVAL_POLICY", "on-request")
    monkeypatch.setenv("FAKE_CODEX_EXPECT_RESUME_SECURITY", "1")
    monkeypatch.setenv("FAKE_CODEX_CAPTURE", str(capture))
    monkeypatch.setenv("FAKE_CODEX_SANDBOX", "read-only")
    monkeypatch.setattr("zf.web.observability.create_observed_headless_agent", lambda **kw: KanbanHeadlessAgent(
        state_dir=kw["state_dir"], project_root=kw["project_root"],
    ))
    for request_id in ("one", "two"):
        response = client.post(f"{api}/worker-reports/{report.id}/follow-ups", headers=AUTH,
                               json={**body, "request_id": request_id})
        assert response.status_code == 200, response.text
    requests = [json.loads(line) for line in capture.read_text().splitlines()]
    threads = [r for r in requests if r.get("method") in {"thread/start", "thread/resume"}]
    assert [r["method"] for r in threads] == ["thread/start", "thread/resume"]
    for thread in threads:
        params = thread["params"]
        assert params["cwd"] == str(cwd)
        assert params["sandbox"] == "read-only" and params["approvalPolicy"] == "never"

    monkeypatch.setenv("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_PERMISSION_MODE", "bypassPermissions")
    monkeypatch.setenv("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_TOOLS", "Bash,Edit")
    args = ClaudeHeadlessBackend().build_args(thread_id="investigate", strict_read_only=True)
    assert args[args.index("--permission-mode") + 1] == "plan"
    assert args[args.index("--tools") + 1] == "Read,Glob,Grep"


def test_claude_sdk_worker_followup_cannot_approve_write_tools(lab, monkeypatch):
    client, api, report, body, cwd, _, _, _, _ = lab
    monkeypatch.setenv("ZF_KANBAN_AGENT_CLAUDE_DRIVER", "sdk")
    monkeypatch.delenv("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_CMD", raising=False)
    decisions = []

    class SDK:
        @staticmethod
        async def query(*, prompt, options):
            assert options["cwd"] == str(cwd) and options["permission_mode"] == "plan"
            assert options["tools"] == ["Read", "Glob", "Grep"]
            for tool in ("Bash", "Edit", "Read"):
                decisions.append((await options["can_use_tool"](tool, {}))["behavior"])
            yield {"session_id": "worker-sdk", "content": [{"type": "text", "text": "Inspection only."}]}

    backend = ClaudeSdkHeadlessBackend(sdk_module=SDK(), on_permission_request=lambda _: {"approved": True})
    monkeypatch.setattr("zf.web.observability.create_observed_headless_agent", lambda **kw: KanbanHeadlessAgent(
        state_dir=kw["state_dir"], project_root=kw["project_root"], backends={"claude-headless": backend},
    ))
    response = client.post(f"{api}/worker-reports/{report.id}/follow-ups", headers=AUTH,
                           json={**body, "backend": "claude-headless"})
    assert response.status_code == 200, response.text
    assert decisions == ["deny", "deny", "allow"]
