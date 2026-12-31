"""Chat delivery contract exercised through the real application and local Git."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tests.test_candidate_continuation import source as continuation_source
from tests.test_goal_dossier_owner_delivery import RUN_ID, TARGET, _completion_events
from tests.test_main_bot_recovery import AUTH, app, bind, confirm
from tests.test_main_bot_review import git
from tests.test_task_pipeline_verify_retry import seed
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.call_result_envelope import normalize_call_result_envelope
from zf.runtime.sidecar_refs import write_sidecar_json
from zf.runtime.workflow_origin import build_workflow_origin_binding
from zf.web.server import create_app

URL = "/api/projects/default/main-bot/deliveries"


def _binding(thread, project="default"):
    return build_workflow_origin_binding(
        source="workflow-submit", project_id=project, conversation_id=f"kanban-agent:{project}", thread_key=thread,
    )


def seed_delivery(state: Path, commit: str, project="default", thread="orders", task_id="FLOW"):
    """Build one isolated, admitted delivery with real evidence descriptors."""
    state.mkdir(parents=True, exist_ok=True)
    TaskStore(state / "kanban.json").add(Task(id="TASK-1", title="Implement owner delivery", status="done"))
    log = EventLog(state / "events.jsonl")
    writer = EventWriter(log)
    writer.append(ZfEvent(type="workflow.invoke.accepted", task_id=task_id, origin="kernel", payload={
        "workflow_run_id": RUN_ID, "request_id": "request-1", "request_revision": 1, "task_id": task_id,
        "origin_binding": _binding(thread, project),
    }))
    events = _completion_events(state)
    terminal = events[-1].payload
    for name, kind in (("verify", "verification-result"), ("closure", "goal-closure-result")):
        descriptor = write_sidecar_json(
            state, f"artifacts/{name}/result.json",
            {"workflow_run_id": RUN_ID, "target_commit": commit, "verdict": "passed",
             "summary": "Navigation works", "known_gaps": ["Mobile device"]},
            kind=kind, schema_version=kind + ".v1", created_by="test", required=True,
        )
        envelope = normalize_call_result_envelope(
            source_payload={"attempt_id": name, "target_commit": commit}, control_result=descriptor,
            workflow_run_id=RUN_ID, operation_id=name, request_hash="hash-" + name,
            source_event_id="evt-" + name, source_event_type="fanout.child.completed", actor=name,
            execution_status="completed",
        )
        descriptor = write_sidecar_json(
            state, f"artifacts/{name}/envelope.json", envelope, kind="envelope",
            schema_version="call-result-envelope.v1", created_by="test", required=True,
        )
        evidence = {k: descriptor[k] for k in ("ref", "sha256")}
        next(e for e in events if e.id == "evt-" + name).payload["admitted_call_result_ref"] = evidence
        terminal[("verification_" if name == "verify" else "") + "admitted_call_result_ref"] = evidence
    for event in events:
        event.origin = "kernel"
        event.payload = json.loads(json.dumps(event.payload).replace(TARGET, commit))
        writer.append(event)
    return log


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "test-home"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", AUTH["x-zf-web-token"])
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")


def project(tmp_path, html=None, link=False):
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "index.html").write_text("<h1>older root</h1>")
    git(root, "add", "--", "index.html")
    git(root, "commit", "-qm", "fixture")
    (root / "index.html").write_text(html or (
        '<!doctype html><html><head><meta charset="utf-8"><link rel="stylesheet" href="./game.css">'
        '<script defer src="src/game.js"></script></head><body><button id="launch">Start</button></body></html>'
    ))
    (root / "game.css").write_text("#launch { color: red; }")
    (root / "src").mkdir()
    if link:
        (root / "src/game.js").symlink_to("../../outside")
    else:
        (root / "src/game.js").write_text("document.querySelector('#launch').textContent = 'Pilot';")
    git(root, "add", "--", "index.html", "src/game.js", "game.css")
    git(root, "commit", "-qm", "candidate")
    sha = git(root, "rev-parse", "HEAD")
    git(root, "branch", "candidate", sha)
    git(root, "switch", "-q", "--detach", "HEAD~")
    state = root / "runtime"
    log = seed_delivery(state, sha)
    return app(state), root, log, sha


def feed(web, **params):
    response = web.get(URL, headers=AUTH, params=params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def selection(item):
    return {**{key: item[key] for key in ("thread_id", "run_id", "event_id", "commit")},
            "digest": item["preview"]["digest"]}


def test_admitted_terminal_reaches_original_chat_once_and_plays_the_pinned_tree(tmp_path):
    web, root, log, sha = project(tmp_path)
    before = log.path.read_bytes()
    assert web.get(URL).status_code == 403
    result = feed(web)
    item, = result["items"]
    assert item["verified"] and item["status"] == "completed" and item["readiness"] == "ready", item
    assert item["commit"] == sha and item["task_id"] == "FLOW" and item["request_id"] == "request-1"
    assert item["event_id"] == "evt-completed" and item["thread_id"] == "orders"
    assert item["verification_summary"] == "Navigation works" and "Mobile device" in item["unverified"]
    assert item["preview"]["status"] == "available", item
    assert item["task_counts"]["terminal"] == item["task_counts"]["total"] == 1
    assert item["claim_counts"]["closed"] == item["claim_counts"]["mandatory"]
    assert result["root"]["head"] == git(root, "rev-parse", "HEAD") != sha
    assert result["root"]["dirty"] is False
    assert not feed(web, thread_id="cart")["items"]
    assert feed(app(root / "runtime"), thread_id="orders")["items"] == [item]
    body = selection(item)
    assert web.post(URL + "/preview", json=body).status_code == 403
    first = web.post(URL + "/preview", json=body, headers=AUTH)
    assert first.status_code == 200, first.text
    bundle = first.json()
    assert bundle["commit"] == sha and bundle["digest"] == body["digest"]
    assert len(bundle["files"]) == 3
    assert all(len(f["sha256"]) == 64 for f in bundle["files"])
    html = bundle["html"]
    assert "Pilot" in html and "#launch { color: red; }" in html and "older root" not in html
    assert "default-src 'none'" in html and "script-src 'sha256-" in html and "base-uri 'none'" in html
    assert 'src="src/game.js"' not in html and "allow-same-origin" not in html
    (root / "index.html").write_text("<h1>uncommitted</h1>")
    assert feed(web)["root"]["dirty"] is True
    assert web.post(URL + "/preview", json=body, headers=AUTH).json() == bundle
    for key in [*body, "path"]:
        assert web.post(URL + "/preview", json={**body, key: "other"}, headers=AUTH).status_code in {400, 409}
    assert log.path.read_bytes() == before


def test_delivery_keeps_recorded_plans_distinct_from_local_edits(tmp_path):
    web, root, log, _ = project(tmp_path)
    ref = "docs/plans/prd-plan-planner-plan.md"
    plan = root / ref
    plan.parent.mkdir(parents=True)
    plan.write_text("# Implementation plan")
    payload = {
        "workflow_run_id": RUN_ID, "role_instance": "planner", "semantic_verdict": "passed",
        "report": {"plan_artifact_ref": ref, "plan_md": plan.read_text()},
    }
    writer = EventWriter(log)
    writer.append(ZfEvent(type="fanout.child.completed", origin="kernel", payload={**payload, "workflow_run_id": "other"}))
    assert feed(web)["root"]["plan_files"] == 0
    writer.append(ZfEvent(type="fanout.child.completed", origin="kernel", payload=payload))
    status = feed(web)["root"]
    assert status["dirty"] and status["plan_files"] == 1 and not status["has_other_changes"]
    unrelated = root / "docs" / "notes.md"
    unrelated.write_text("User notes")
    status = feed(web)["root"]
    assert status["plan_files"] == 1 and status["has_other_changes"]
    unrelated.unlink()
    plan.write_text("Manually updated")
    status = feed(web)["root"]
    assert status["dirty"] and status["plan_files"] == 0 and status["has_other_changes"]
    plan.write_text(payload["report"]["plan_md"])
    git(root, "add", "--", ref)
    assert feed(web)["root"]["plan_files"] == 0


@pytest.mark.parametrize("html,link,reason", [
    ('<script src="src/game.js"></script>', True, "unavailable"),
    ('<script src="../src/game.js"></script>', False, "unavailable"),
    ('<script src="//outside.invalid/game.js"></script>', False, "unavailable"),
    ('<link rel="stylesheet" href="missing.css">', False, "missing"),
    ('<base href="https://outside.invalid">', False, "unavailable"),
    ("""<meta http-equiv="Content-Security-Policy" content="default-src 'self'; script-src 'none'">
      <script src="src/game.js"></script>""", False, "unavailable"),
    ("""<meta http-equiv="Content-Security-Policy" content="default-src 'self'"><script>alert(1)</script>""",
     False, "unavailable"),
    ('<meta http-equiv="refresh" content="0;https://outside.invalid">', False, "unavailable"),
    ('<script>location.href="https://outside.invalid"</script>', False, "unavailable"),
    ('<iframe src="/api/projects"></iframe>', False, "unavailable"),
    ('<script src="runtime/leak.js"></script>', False, "unavailable"),
])
def test_preview_rejects_unsafe_or_missing_dependencies_without_falling_back(tmp_path, html, link, reason):
    web, _, _, _ = project(tmp_path, html, link)
    item, = feed(web)["items"]
    assert item["verified"] and item["preview"]["status"] == reason and item["preview"]["reason"]
    body = {**selection(item), "digest": "0" * 64}
    assert web.post(URL + "/preview", headers=AUTH, json=body).status_code == 409


def test_non_static_project_has_delivery_without_preview(tmp_path):
    web, root, _, _ = project(tmp_path)
    git(root, "switch", "-q", "candidate")
    git(root, "rm", "-q", "--", "index.html")
    git(root, "commit", "-qm", "remove entry")
    state = root / "other"
    seed_delivery(state, git(root, "rev-parse", "HEAD"))
    item, = feed(app(state))["items"]
    assert item["verified"] and item["preview"]["status"] == "unsupported"
    assert item["summary"] and item["evidence_refs"]


def test_completed_card_keeps_full_checks_without_exporting_the_dossier(tmp_path, monkeypatch):
    from zf.runtime import goal_dossier
    from zf.runtime.goal_dossier_delivery import owner_summary_from_goal_dossier

    web, root, log, _ = project(tmp_path)
    state = root / "runtime"
    events = log.read_all()
    dossier = goal_dossier.build_goal_dossier(state, RUN_ID, events=events, project_id="default")
    assert dossier["source_manifest"]["event_ids"] and dossier["source_fingerprint"]
    summary = owner_summary_from_goal_dossier(dossier)

    def unexpected(*args, **kwargs):
        pytest.fail("The delivery card should not construct the full export")

    for name in ("_event_source", "_source_refs", "_operations", "_evidence_index", "project_task_progress"):
        monkeypatch.setattr(goal_dossier, name, unexpected)
    item, = feed(web)["items"]
    for key in ("task_counts", "claim_counts", "summary", "next_action"):
        assert item[key] == summary[key]
    assert item["readiness"] == dossier["delivery_readiness"]["status"] == "ready"
    assert item["verified"] and item["evidence_refs"]
    (state / "artifacts/verify/result.json").write_text("{}")
    stale, = feed(web)["items"]
    assert stale["status"] == "unconfirmed" and not stale["verified"]


def test_exact_replay_is_idempotent_and_later_invalidation_revokes_preview(tmp_path):
    web, _, log, _ = project(tmp_path)
    item, = feed(web)["items"]
    log.append(log.read_all()[-1])
    assert feed(web)["items"] == [item]
    log.append(ZfEvent(type="run.goal.completion.rejected", origin="kernel", payload={"workflow_run_id": RUN_ID}))
    invalidated, = feed(web)["items"]
    assert not invalidated["verified"]
    assert web.post(URL + "/preview", headers=AUTH, json=selection(item)).status_code == 409


def test_new_authorization_evidence_and_run_binding_required_on_each_open(tmp_path, monkeypatch):
    web, root, log, _ = project(tmp_path)
    item, = feed(web)["items"]
    body = selection(item)
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "changed")
    assert web.post(URL + "/preview", headers=AUTH, json=body).status_code == 403
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", AUTH["x-zf-web-token"])
    verification = root / "runtime/artifacts/verify/result.json"
    verification.write_text("{}")
    unresolved, = feed(web)["items"]
    assert not unresolved["verified"] and unresolved["status"] == "unconfirmed"
    assert web.post(URL + "/preview", json=body, headers=AUTH).status_code == 409
    log.append(ZfEvent(type="workflow.invoke.accepted", origin="kernel",
                       payload={"workflow_run_id": RUN_ID, "origin_binding": _binding("cart")}))
    assert feed(web)["items"] == []
    assert web.post(URL + "/preview", json=body, headers=AUTH).status_code == 409


def test_kernel_binding_only_and_no_success_from_request_or_status(tmp_path):
    state = tmp_path / "runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    log = EventLog(state / "events.jsonl")
    for origin, project_id, run in (("worker", "default", "spoof"), ("kernel", "other", "foreign"),
                                    ("kernel", "default", "run")):
        log.append(ZfEvent(type="workflow.invoke.accepted", origin=origin, payload={
            "workflow_run_id": run, "origin_binding": _binding("orders", project_id)}))
    web = app(state)
    item, = feed(web)["items"]
    assert item["run_id"] == "run" and not item["verified"]
    log.append(ZfEvent(type="run.completed", origin="kernel", payload={"run_id": "run", "status": "completed"}))
    item, = feed(web)["items"]
    assert item["status"] == "unconfirmed" and not item["verified"] and item["reason"]
    log.append(ZfEvent(type="run.goal.completed", origin="worker", payload={"run_id": "run"}))
    item, = feed(web)["items"]
    assert item["status"] == "unconfirmed" and not item["verified"]


def test_stopped_run_without_frozen_candidate_has_no_retry_or_continuation(tmp_path):
    state = tmp_path / "runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    log = EventLog(state / "events.jsonl")
    log.append(ZfEvent(type="workflow.invoke.accepted", origin="kernel", payload={
        "workflow_run_id": "run", "origin_binding": _binding("orders")}))
    log.append(ZfEvent(type="run.cancelled", origin="kernel", payload={"run_id": "run"}))
    stopped, = feed(app(state))["items"]
    assert stopped["status"] == "cancelled"
    assert not stopped.get("retry") and not stopped["can_continue"]
    assert "冻结候选" in stopped["next_action"] and not stopped["verified"]


def test_original_run_recovery_appears_only_for_the_current_attempt(tmp_path, monkeypatch):
    state, log, writer, _, _ = seed(tmp_path, monkeypatch)
    bind(writer)
    web = app(state)
    item, = feed(web)["items"]
    assert item["status"] == "blocked" and item["retry"]["next_stage"] == "verify"
    assert item["operation_task_id"] == "T1" and item["operation_verdict"] == "abstained"
    assert item["commit"] == "a" * 40
    response = web.post("/api/projects/default/main-bot/threads/orders/recovery/retry",
                        headers=AUTH, json=confirm(item["retry"]))
    assert response.status_code == 200, response.text
    after, = feed(web)["items"]
    assert not after.get("retry") and not after["verified"]
    assert after["stage"] == "retry_requested", after
    assert after["progress_event_id"] == response.json()["event_id"]
    assert after["progress_event_id"] == response.json()["event_id"]
    assert len(log.query(type="workflow.operation.superseded")) == 1
    previous = log.query(type="workflow.operation.requested")[-1]
    replacement = {**previous.payload, "operation_generation": 3, "operation_id": "verify-3",
                   "request_hash": "hash-verify-3", "active_attempt_id": "verify-attempt-3"}
    for kind in ("requested", "started"):
        writer.append(ZfEvent(type="workflow.operation." + kind, origin="kernel", task_id="T1", payload=replacement))
    writer.append(ZfEvent(type="workflow.operation.settled", origin="kernel", task_id="T1", payload=previous.payload))
    # A later shadow review finishing must not cover the active delivery worker.
    shadow = {**replacement, "operation_id": "shadow", "request_hash": "hash-shadow",
              "operation_type": "orchestrator_agent_semantic", "active_attempt_id": "shadow",
              "role_instance": "orchestrator", "task_pipeline_stage": ""}
    for kind in ("requested", "started", "settled"):
        writer.append(ZfEvent(type="workflow.operation." + kind, origin="kernel", payload=shadow))
    executing, = feed(web)["items"]
    assert executing["stage"] == "verify" and executing["operation_status"] == "running"
    assert executing["operation_id"] == "verify-3" and executing["attempt_id"] == "verify-attempt-3"
    assert not executing.get("retry") and not executing["verified"]
    repair = {"workflow_run_id": executing["run_id"], "operation_id": "verify-3", "request_hash": "hash-verify-3",
              "repair_round": 1, "repair_cap": 2, "issues": [{"code": "missing_evidence"}]}
    for origin, fields in (("worker", {}), ("kernel", {"request_hash": "obsolete"})):
        writer.append(ZfEvent(type="workflow.call.result.repair.requested", origin=origin, payload={**repair, **fields}))
    assert feed(web)["items"][0]["operation_status"] == "running"
    writer.append(ZfEvent(type="workflow.call.result.repair.requested", origin="kernel", payload=repair))
    correcting, = feed(web)["items"]
    assert correcting["operation_status"] == "repair_requested" and not correcting["verified"]
    assert correcting["repair_round"] == 1 and correcting["repair_cap"] == 2
    assert correcting["progress_event_id"] != executing["progress_event_id"]
    assert correcting["steps"][-1]["status"] == "repair_requested"
    assert correcting["steps"][-1]["event_id"] == correcting["progress_event_id"]


def test_frozen_continuation_checks_operator_and_binding_then_links_successor(continuation_source, monkeypatch):
    from tests.test_run_admission import _Transport
    from zf.runtime.orchestrator import Orchestrator

    runtime, _, run, candidate = continuation_source
    web = TestClient(create_app(runtime.state_dir, config=runtime.config, project_root=runtime.project_root))
    monkeypatch.setenv("ZF_WEB_TRUSTED_SESSION", "1")
    item, = feed(web)["items"]
    assert item["status"] == "cancelled" and item["can_continue"], item
    assert not web.get(URL).json()["items"][0]["can_continue"]
    body = {k: item[k] for k in ("thread_id", "run_id", "event_id", "candidate_event_id")}
    assert body["run_id"] == run and body["candidate_event_id"] == candidate.id
    assert web.post(URL + "/continue", json=body).status_code == 403
    for field in body:
        response = web.post(URL + "/continue", headers=AUTH, json={**body, field: "other"})
        assert response.status_code == 409, response.text
    reviewed = web.post(URL + "/continue", headers=AUTH, json=body)
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["task_ids"] == ["TASK-1"]
    assert len(runtime.event_log.query(type="workflow.invoke.requested")) == 1
    apply = {**body, "confirmed": True, "reviewed_digest": reviewed.json()["reviewed_digest"]}
    assert web.post(URL + "/continue", headers=AUTH, json={**apply, "reviewed_digest": "wrong"}).status_code == 409
    created = web.post(URL + "/continue", headers=AUTH, json=apply)
    assert created.status_code == 200, created.text
    child = created.json()["run_id"]
    assert child != run and created.json()["status"] == "requested"
    parent, = feed(web)["items"]
    assert parent["continuation_run_id"] == child and not parent["can_continue"]
    assert web.post(URL + "/continue", headers=AUTH, json=apply).status_code == 409
    assert len(runtime.event_log.query(type="workflow.invoke.requested")) == 2
    invoked = next(e for e in runtime.event_log.read_all() if e.id == created.json()["event_id"])
    orchestrator = Orchestrator(runtime.state_dir, runtime.config, _Transport(), project_root=runtime.project_root)
    assert orchestrator._on_workflow_invoke_requested(invoked).action == "workflow_invoke"
    successor, original = feed(web)["items"]
    assert not successor["verified"] and successor["parent_run_id"] == run
    assert successor["thread_id"] == "orders" and original["status"] == "cancelled"
    assert not feed(web, thread_id="cart")["items"]


def test_new_writer_for_same_stage_supersedes_old_block_only_in_its_own_task(tmp_path):
    state = tmp_path / "runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    log = EventLog(state / "events.jsonl")
    log.append(ZfEvent(type="workflow.invoke.accepted", origin="kernel", payload={
        "workflow_run_id": "run", "origin_binding": _binding("orders")}))
    web = app(state)

    def dispatch(task, operation, *events):
        for kind in events:
            log.append(ZfEvent(type="workflow.operation." + kind, origin="kernel", task_id=task, payload={
                "workflow_run_id": "run", "operation_id": operation, "operation_type": "fanout_writer_child",
                "parent_stage_id": "impl", "role_instance": "dev-0", "task_map_generation": "G1",
                "task_id": task, "active_attempt_id": operation + "-attempt", "request_hash": "hash-" + operation,
            }))

    dispatch("TASK", "original", "requested", "started", "failed")
    dispatch("OTHER", "sibling", "requested", "started")
    first, = feed(web)["items"]
    assert first["status"] == "blocked" and first["operation_id"] == "original"
    from zf.runtime.workflow_activity import project_workflow_activity
    activity, _ = project_workflow_activity(log.read_all(), "run")
    assert first["activity"] == activity
    assert activity["phase"] == "running" and activity["active_operation_ids"] == ["sibling"]
    assert [b["operation_id"] for b in first["blockers"]] == ["original"]
    dispatch("TASK", "replacement", "requested", "started")
    dispatch("TASK", "original", "failed")
    current, = feed(web)["items"]
    assert {step["operation_id"] for step in current["steps"]} == {"replacement", "sibling"}
    assert current["active_roles"] == ["dev-0"]
    assert current["operation_id"] == "replacement"
    assert not current["activity"]["blocked_operation_ids"]
    assert current["status"] == current["operation_status"] == "running"
    assert current["attempt_id"] == "replacement-attempt" and not current["verified"]


def test_inline_steps_show_only_this_runs_current_operations_and_active_roles(tmp_path):
    state = tmp_path / "runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    log = EventLog(state / "events.jsonl")
    log.append(ZfEvent(type="workflow.invoke.accepted", origin="kernel", payload={
        "workflow_run_id": "run", "origin_binding": _binding("orders")}))
    log.append(ZfEvent(type="task.pipeline.generation.admitted", origin="kernel", payload={
        "workflow_run_id": "run", "schema_version": "task-pipeline-generation.v1", "task_map_generation": "G2"}))

    def operation(task, operation_id, role, *kinds, run="run", origin="kernel", generation="G2"):
        for kind in ("requested", *kinds):
            log.append(ZfEvent(type="workflow.operation." + kind, origin=origin, task_id=task, payload={
                "workflow_run_id": run, "operation_id": operation_id, "task_map_generation": generation,
                "operation_type": "fanout_writer_child", "parent_stage_id": "impl", "role_instance": role,
                "active_attempt_id": operation_id + "-attempt", "provider_session_id": "private-session",
                "request_hash": "hash-" + operation_id,
            }))

    operation("A", "old", "obsolete", "started", generation="G1")
    operation("A", "plan", "planner", "started", "settled")
    operation("B", "one", "dev-0", "started")
    operation("C", "two", "dev-1", "started")
    operation("D", "queue", "dev-2")
    operation("E", "forged", "forged", "started", origin="worker")
    operation("F", "one", "foreign", "started", run="different")
    web = app(state)
    item, = feed(web)["items"]
    assert set(item["active_roles"]) == {"dev-0", "dev-1"}
    assert [(step["operation_id"], step["status"]) for step in item["steps"]] == [
        ("plan", "settled"), ("one", "running"), ("two", "running"), ("queue", "requested")]
    assert all(step["event_id"] for step in item["steps"])
    history = item["history"]
    assert [entry["state"] for entry in history if entry["operation_id"] == "plan"] == ["started", "settled"]
    assert [entry["task_id"] for entry in history if entry["operation_id"] == "one"] == ["B"]
    assert not any(entry["operation_id"] in {"queue", "forged"} for entry in history)
    assert history[-1]["attempt_id"] == "two-attempt"
    assert "private-session" not in json.dumps(item)
    log.append(ZfEvent(type="run.cancelled", origin="kernel", payload={"run_id": "run"}))
    stopped, = feed(web)["items"]
    assert stopped["active_roles"] == []
    assert [step["operation_id"] for step in stopped["steps"]] == ["plan"]


def test_preview_translates_local_only_csp_to_isolated_script_hashes(tmp_path):
    html = """<meta http-equiv="Content-Security-Policy" content="default-src 'self' file:;
        script-src 'self' file:; style-src 'self' file:; connect-src 'none';
        img-src 'self' file: data:; object-src 'none'">
        <link rel="stylesheet" href="game.css"><script src="src/game.js"></script>"""
    web, _, _, _ = project(tmp_path, html)
    item, = feed(web)["items"]
    assert item["preview"]["status"] == "available"
    body = {**selection(item), "digest": item["preview"]["digest"]}
    response = web.post(URL + "/preview", headers=AUTH, json=body)
    assert response.status_code == 200
    rendered = response.json()["html"]
    assert "script-src 'sha256-" in rendered and "connect-src 'none'" in rendered
    assert "file:" not in rendered and "Pilot" in rendered


COUPON = """<!doctype html><html><head><meta charset="utf-8"><style>
body{background:#e4f1ef;font:16px system-ui;color:#12374a;padding:28px}
main{max-width:415px;margin:auto;background:white;padding:24px;border-radius:16px}
h1{font-size:22px}input,button{padding:10px;border:1px solid #b2cdca;border-radius:7px}
button{background:#006862;color:white}output{font-weight:bold;font-size:25px}
</style></head><body><main>
<svg viewBox="0 0 36 24" width="36" height="24"><path fill="#006862" d="M0 20 L16 0 L36 20 Z"/></svg>
<strong>ISLET · 海岛轮渡</strong><h1>南港 → 日落岛</h1><p>双人往返 · 2 张成人票</p>
<form id="coupon"><label for="promo">优惠码 </label><input id="promo" type="text" placeholder="输入优惠码">
<button type="submit">应用</button></form><p id="note">试试 SUNSET</p>
合计　<output id="total">¥336</output></main><script>
document.getElementById("coupon").addEventListener("submit", event => {
  event.preventDefault();
  const ok = document.getElementById("promo").value === "SUNSET";
  document.getElementById("total").textContent = ok ? "¥298" : "¥336";
  document.getElementById("note").textContent = ok ? "已减 ¥38" : "优惠码无效，已按原价计算";
});
</script></body></html>"""


def test_interactive_coupon_preview_keeps_forms_local(tmp_path):
    web, root, _, sha = project(tmp_path, COUPON)
    item, = feed(web)["items"]
    assert item["preview"]["status"] == "available", item["preview"]
    bundle = web.post(URL + "/preview", headers=AUTH, json=selection(item)).json()
    assert bundle["commit"] == sha and bundle["local_forms"]
    assert "SUNSET" in bundle["html"] and "form-action 'none'" in bundle["html"]
    assert "connect-src 'none'" in bundle["html"] and "unsafe-inline" not in bundle["html"].split("script-src")[1].split(";")[0]
    assert "older root" in (root / "index.html").read_text()


@pytest.mark.parametrize("element", [
    '<form action="/post"></form>', '<form><button formaction="/post">Send</button></form>',
    '<input type="file">', '<input type="password">', '<svg><use href="other.svg#foo"/></svg>',
    '<svg onload="alert(1)"></svg>', '<form><input onfocus="alert(1)"></form>',
])
def test_active_form_and_vector_resources_are_not_admitted(tmp_path, element):
    web, _, _, _ = project(tmp_path, element)
    item, = feed(web)["items"]
    assert item["preview"]["status"] == "unavailable"


def test_assignment_origin_is_verified_in_the_selected_conversation(tmp_path):
    web, root, _, sha = project(tmp_path)
    item, = feed(web)["items"]
    from zf.web.main_bot_delivery_binding import verified_delivery

    ctx = SimpleNamespace(state_dir=root / "runtime", config=None, project_root=root)
    binding = {k: item[k] for k in ("id", "run_id", "commit")}
    git(root, "switch", "-q", "candidate")
    assert verified_delivery(ctx, "default", "orders", binding, root) == binding
    for other in ("", "cart"):
        with pytest.raises(ValueError):
            verified_delivery(ctx, "default", other, binding, root)
    with pytest.raises(ValueError):
        verified_delivery(ctx, "default", "orders", dict(binding, commit=sha[::-1]), root)



def test_local_svg_background_is_bound_to_git_and_cannot_load_active_content(tmp_path):
    from zf.web.main_bot_candidate_preview import PreviewError, preview_bundle

    _, root, _, _ = project(tmp_path)
    git(root, "switch", "-q", "candidate")
    (root / "game.css").write_text('body { background: url("./coast.svg") }')
    svg = root / "coast.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><path d="M1 1L3 3"/></svg>')
    git(root, "add", "--", "game.css", "coast.svg")
    git(root, "commit", "-qm", "static coast")
    commit = git(root, "rev-parse", "HEAD")
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>bad()</script></svg>')
    bundle = preview_bundle(root, root / "runtime", commit)
    assert "data:image/svg+xml;base64," in bundle["html"] and "bad()" not in bundle["html"]
    assert "coast.svg" in {file["path"] for file in bundle["files"]}
    git(root, "add", "--", "coast.svg")
    git(root, "commit", "-qm", "active coast")
    with pytest.raises(PreviewError):
        preview_bundle(root, root / "runtime", git(root, "rev-parse", "HEAD"))


def test_retry_history_preserves_each_attempt_and_its_own_reason():
    from zf.web.main_bot_deliveries import _attempt_history

    def receipt(kind, **payload):
        return ZfEvent(type="workflow.operation." + kind, origin="kernel", task_id="A",
                       payload={"operation_id": "build", **payload})

    events = [
        receipt("started", active_attempt_id="first"),
        receipt("failed", reason="timeout"),
        receipt("retry_started", active_attempt_id="second"),
        receipt("settled", reason="verified"),
    ]
    assert [(r["state"], r["attempt_id"], r["reason"]) for r in _attempt_history(events)] == [
        ("started", "first", ""), ("failed", "first", "timeout"),
        ("retry_started", "second", ""), ("settled", "second", "verified"),
    ]


@pytest.mark.parametrize("fault", ["", "revision", "unissued", "no_feedback", "other_task", "other_pipeline", "other_map",
                                   "same_generation", "wrong_attempt", "foreign", "abstained", "independent"])
def test_actual_impl_rework_replaces_its_verification_block_only(tmp_path, fault):
    state = tmp_path / "runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    log = EventLog(state / "events.jsonl")
    bind(EventWriter(log))
    web = app(state)

    def append(kind, payload, origin="kernel"):
        log.append(ZfEvent(type=kind, origin=origin, task_id=payload["task_id"], payload=payload))

    first = dict(workflow_run_id="run", task_id="T1", task_map_generation="map", pipeline_key="pipeline",
                 operation_type="task-stage", task_pipeline_stage="verify", operation_generation=1,
                 operation_id="verify", role_instance="verifier", request_hash="verify-hash",
                 active_attempt_id="verify-attempt")
    if fault == "revision":
        first["task_pipeline_stage"] = "acceptance_review"
    for phase in ("requested", "started"):
        append("workflow.operation." + phase, first)
    verdict = {"abstained": "abstained", "revision": "revise"}.get(fault, "rejected")
    append("workflow.call.result.admitted", {**first, "semantic_verdict": verdict})
    append("workflow.operation.settled", first)
    old, = feed(web)["items"]
    assert old["status"] == "blocked" and old["operation_verdict"] == verdict
    new = {**first, "task_pipeline_stage": "impl", "operation_id": "rework",
           "operation_generation": 2, "role_instance": "developer",
           "request_hash": "rework-hash", "active_attempt_id": "rework-attempt"}
    new.update({"other_task": {"task_id": "T2"}, "other_pipeline": {"pipeline_key": "different"},
                "other_map": {"task_map_generation": "different"},
                "same_generation": {"operation_generation": 1}}.get(fault, {}))
    for phase in ("requested", "started"):
        append("workflow.operation." + phase, new)
    if fault != "unissued":
        append("task.pipeline.stage.dispatched", {
            **new, "attempt_id": "other" if fault == "wrong_attempt" else "rework-attempt",
            "rework_feedback": [] if fault == "no_feedback" else [{"rework_item_id": "CF-01"}],
        }, origin="worker" if fault == "foreign" else "kernel")
    if fault == "independent":
        other = {**first, "task_id": "T3", "operation_id": "unrelated", "pipeline_key": "second"}
        for phase in ("requested", "started", "failed"):
            append("workflow.operation." + phase, other)
    row, = feed(web)["items"]
    if fault in {"", "revision"}:
        assert (row["status"], row["stage"], row["role"]) == ("running", "impl", "developer")
        assert not row.get("retry") and not row["verified"]
        assert any(step["operation_id"] == "verify" and step["state"] == "settled" for step in row["history"])
    else:
        assert row["status"] == "blocked"
        assert row["operation_id"] == ("unrelated" if fault == "independent" else "verify")


def test_background_delivery_keeps_its_identity_without_verifying_another_thread(tmp_path, monkeypatch):
    from zf.web import main_bot_deliveries

    web, _, _, _ = project(tmp_path)
    full = feed(web)
    original = main_bot_deliveries._complete
    checked = []

    def record(ctx, events, project_id, row, terminal):
        checked.append(row["thread_id"])
        return original(ctx, events, project_id, row, terminal)

    monkeypatch.setattr(main_bot_deliveries, "_complete", record)
    background = feed(web, detail_thread_id="other")
    assert checked == []
    item = background["items"][0]
    assert item["id"] == full["items"][0]["id"]
    assert background["sequence"] == full["sequence"]
    assert item["detail_deferred"] and item["status"] == "unconfirmed"
    assert not item["verified"] and not item["can_continue"]
    assert not item["files"] and not item["commit"] and item["preview"]["status"] == "unavailable"
    assert feed(web, detail_thread_id="orders") == full
    assert checked == ["orders"]
    assert feed(web, thread_id="other", detail_thread_id="orders")["items"] == []


def test_workspace_wait_is_scoped_to_live_kernel_handoff_and_clears_at_dispatch(tmp_path):
    from zf.runtime.task_pipeline_dispatch_events import emit_task_pipeline_waiting_once

    state = tmp_path / "runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    log = EventLog(state / "events.jsonl")
    writer = EventWriter(log)
    writer.append(ZfEvent(type="workflow.invoke.accepted", origin="kernel", payload={
        "workflow_run_id": "run", "request_id": "request", "origin_binding": _binding("orders")}))
    scope = {"workflow_run_id": "run", "task_map_generation": "map1"}
    admission = ZfEvent(type="task.pipeline.generation.admitted", origin="kernel", actor="orchestrator", payload={
        **scope, "task_ids": ["ATTENTION"], "schema_version": "task-pipeline-generation.v1"})
    writer.append(admission)
    web = app(state)

    def wait(stage="verify", generation=1):
        emit_task_pipeline_waiting_once(
            SimpleNamespace(event_log=log, event_writer=writer), task_id="ATTENTION", stage=stage,
            operation_generation=generation, context={**scope, "generation_admitted_event_id": admission.id},
            reason="waiting_for_worker_exit", detail="sensitive path must not reach Chat",
        )
        return log.query(type="task.pipeline.stage.waiting")[-1]

    def current():
        row, = feed(web, detail_thread_id="orders")["items"]
        return row.get("workspace_waits", [])

    task = {**scope, "task_id": "ATTENTION", "task_pipeline_stage": "verify", "operation_generation": 1}

    def emit(kind, *, actor="orchestrator", origin="kernel", **extra):
        writer.append(ZfEvent(type="task.pipeline.stage." + kind, origin=origin, actor=actor, task_id="ATTENTION",
                              payload={**task, "reason": "waiting_for_worker_exit", **extra},
                              causation_id=admission.id))

    emit("waiting", origin="worker")
    emit("waiting", actor="foreign")
    emit("waiting", workflow_run_id="foreign")
    emit("waiting", task_map_generation="old")
    assert not current()
    original = wait()
    wait()
    emit("dispatched", task_pipeline_stage="impl")
    emit("dispatched", origin="worker")
    emit("dispatched", task_map_generation="old")
    emit("dispatched", workflow_run_id="foreign")
    before = log.path.read_bytes()
    assert not feed(web, thread_id="other")["items"]
    assert current() == [{"task_id": "ATTENTION", "stage": "verify", "created_at": original.ts,
                          "reason": "waiting_for_worker_exit", "event_id": original.id}]
    assert log.path.read_bytes() == before
    emit("dispatched")
    assert not current()
    wait("impl", 2)
    assert current()[0]["stage"] == "impl"
    emit("dispatched", operation_generation=1, task_pipeline_stage="impl")
    assert current()
    emit("dispatched", operation_generation=3, task_pipeline_stage="impl")
    assert not current()
    wait("verify", 3)
    assert current()
    writer.append(ZfEvent(type=admission.type, origin="kernel", payload={
        **admission.payload, "task_map_generation": "map2"}))
    assert not current()


@pytest.mark.parametrize("case,expected", [
    ("linked", "sidecar ref missing: artifacts/plan/acceptance_matrix.json"),
    ("stale", "stage replan cap exhausted"),
    ("foreign", "stage replan cap exhausted"),
    ("worker", "stage replan cap exhausted"),
    ("unlinked", "unrecoverable_human_escalation"),
    ("foreign_escalation", "unrecoverable_human_escalation"),
    ("worker_escalation", "unrecoverable_human_escalation"),
    ("wrong_task", "stage replan cap exhausted"),
])
def test_terminal_escalation_follows_only_the_bound_failure(tmp_path, case, expected):
    state = tmp_path / "runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    log = EventLog(state / "events.jsonl")
    accepted = ZfEvent(type="workflow.invoke.accepted", origin="kernel", task_id="PRD-RUN", payload={
        "workflow_run_id": "run", "origin_binding": _binding("orders")})
    failure = ZfEvent(type="prd.plan.failed", actor="zf-cli", correlation_id="run",
                      task_id="other" if case == "wrong_task" else None,
                      origin="worker" if case == "worker" else "kernel", payload={
                          "workflow_run_id": "other" if case == "foreign" else "run",
                          "reason": "sidecar ref missing: artifacts/plan/acceptance_matrix.json"})
    escalation = ZfEvent(type="human.escalate", actor="orchestrator", task_id="",
                         origin="worker" if case == "worker_escalation" else "",
                         correlation_id="other" if case == "foreign_escalation" else "run",
                         payload={"source_event_id": failure.id, "reason": "stage replan cap exhausted"})
    for event in ((failure, accepted) if case == "stale" else (accepted, failure)):
        log.append(event)
    log.append(ZfEvent(type="prd.plan.failed", actor="zf-cli", origin="kernel", correlation_id="run",
                       payload={"workflow_run_id": "run", "reason": "unrelated failure"}))
    log.append(escalation)
    log.append(ZfEvent(type="run.goal.blocked", actor="run-manager", origin="kernel",
                       correlation_id="run", causation_id=escalation.id, payload={
                           "workflow_run_id": "run", "reason": "unrecoverable_human_escalation",
                           "escalation_event_id": "missing" if case == "unlinked" else escalation.id}))
    row, = feed(app(state))["items"]
    assert row["status"] == "blocked" and not row["verified"]
    assert row["reason"] == expected


def test_main_delivery_exposes_only_requested_plan_receipts_from_same_run(tmp_path):
    state = tmp_path / "runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    log = EventLog(state / "events.jsonl")
    log.append(ZfEvent(type="workflow.invoke.accepted", origin="kernel", payload={
        "workflow_run_id": "run", "request_id": "req", "origin_binding": _binding("orders")}))

    def plan(kind, key, *, run="run", origin="kernel", **payload):
        event = ZfEvent(type="plan." + kind, correlation_id=run, origin=origin, actor="operator",
                        payload={"workflow_run_id": run, "plan_id": key, **payload})
        log.append(event)
        return event

    plan("approval.requested", "first")
    denied = plan("rejected", "first", reason="revise")
    plan("approval.requested", "new")
    plan("approved", "new", run="another")
    plan("approved", "new", origin="worker")
    plan("approved", "new", semantic_control=True)
    plan("approval.requested", "auto")
    plan("approved", "auto", auto=True)
    web = app(state)
    row, = feed(web)["items"]
    first, new = row["plan_reviews"]
    assert first["plan_id"] == "first" and first["status"] == "rejected"
    assert first["resolved_event_id"] == denied.id
    assert new["plan_id"] == "new" and new["status"] == "pending"
    approved = plan("approved", "new")
    row, = feed(web)["items"]
    assert row["plan_reviews"][-1]["resolved_event_id"] == approved.id
    assert row["plan_reviews"][-1]["status"] == "approved"


def test_retired_plans_and_old_receipts_are_not_reviewable_in_main_or_inbox(tmp_path):
    from zf.runtime.operator_inbox import build_operator_inbox
    from zf.runtime.operator_plan_preview import pending_plan_ids

    state = tmp_path / "runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    log = EventLog(state / "events.jsonl")
    log.append(ZfEvent(type="workflow.invoke.accepted", origin="kernel", payload={
        "workflow_run_id": "run", "request_id": "req", "origin_binding": _binding("orders")}))

    def record(kind, plan, **fields):
        event = ZfEvent(type=kind, origin="kernel", actor="operator", correlation_id="run",
                        causation_id=plan, payload={"workflow_run_id": "run", "plan_id": plan, **fields})
        log.append(event)
        return event

    record("plan.approval.requested", "cancelled")
    record("fanout.cancelled", "cancelled", failure_scope="plan_admission", reason="conflict",
           trigger_event_id="cancelled")
    scope = dict(stage_id="test", pdd_id="PDD-1", plan_fingerprint="plan-approval.v2:" + "1" * 64)
    record("plan.approval.requested", "approved", **scope)
    decision = record("plan.approved", "approved")
    record("plan.approval.requested", "equivalent", **scope)
    old = record("plan.approval.requested", "current")
    current = record("plan.approval.requested", "current")
    record("plan.rejected", "current", request_event_id=old.id)
    row, = feed(app(state))["items"]
    from zf.web.projections.read_model import inbox_snapshot_events

    inbox = build_operator_inbox(state, log.read_all(), project_root=tmp_path)
    indexed = build_operator_inbox(state, inbox_snapshot_events(log.read_all()), project_root=tmp_path)
    for reviews in (row["plan_reviews"], inbox["items"], indexed["items"]):
        assert len(reviews) == 2
        assert {r["created_event_id"] for r in reviews if r["status"] == "pending"} == {current.id}
        assert {r["resolved_event_id"] for r in reviews if r["status"] == "approved"} == {decision.id}
    assert pending_plan_ids(log.read_all()) == ["current"]
