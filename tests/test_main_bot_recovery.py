"""Main Agent decisions, recovery and delivery evidence on isolated durable state."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tests.test_main_bot_review import git
from tests.test_task_pipeline_reconciler import _policy
from tests.test_task_pipeline_verify_retry import seed
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.task_contract_snapshot import current_task_contract_identity
from zf.runtime.task_pipeline_reconciler import TaskPipelineReconciler
from zf.runtime.thread_pipeline_retry import thread_retry, thread_runs
from zf.runtime.workflow_operation import reduce_workflow_operations
from zf.runtime.workflow_origin import build_workflow_origin_binding
from zf.web import main_bot_ci
from zf.web.agent_turn_store import AgentTurnStore
from zf.web.chat_checkout import checkout_catalog
from zf.web.main_bot_recovery import pending_decisions
from zf.web.main_bot_run_status import run_status
from zf.web.server import create_app

AUTH = {"x-zf-web-token": "test-recover"}
THREAD = "/api/projects/default/main-bot/threads/orders"
URL = THREAD + "/recovery"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "test-home"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", AUTH["x-zf-web-token"])
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")


def app(state):
    return TestClient(create_app(state, project_root=state.parent))


def view(web):
    response = web.get(URL, headers=AUTH)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def test_restart_choose_older_question_reject_stale_and_consume_once(tmp_path, monkeypatch):
    state = tmp_path / "runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    (state / "events.jsonl").touch()
    responses = []
    monkeypatch.setattr("zf.web.server.resume_durable_webchat_turn", lambda ctx, turn, item, **kwargs: (
        responses.append(item["interaction_id"]) or {"status": "accepted"}
    ))
    turns = AgentTurnStore(state)
    for key, project in (("orders", "default"), ("cart", "default"), ("foreign", "other")):
        turn = turns.submit(
            project_id=project, conversation_id="kanban-agent:" + project, thread_id=key,
            permission_profile="ask", backend="codex-headless", idempotency_key=key,
            task_id="task-" + key, request={"checkout_id": "checkout-" + key},
        )[0]
        turns.request_interaction(
            turn_id=turn["turn_id"], kind="ask_user", interaction_id=key, revision=2,
            currentness={"thread_id": key}, request={"question": "Confirm " + key, "options": ["yes", "no"]},
        )
    before = view(app(state))["pending"]
    assert before == pending_decisions(SimpleNamespace(state_dir=state), [], "default")
    assert [item["id"] for item in before] == ["orders", "cart"]
    earlier = before[0]
    assert earlier["question"] == "Confirm orders" and earlier["revision"] == 2
    assert "task-orders" in earlier["scope"] and "checkout-orders" in earlier["scope"]
    web = app(state)
    assert view(web)["pending"] == before
    url = "/api/projects/default/main-bot/decision-links"
    assert web.get(url).status_code == 403
    response = web.get(url, headers=AUTH)
    assert response.status_code == 200 and "Confirm orders" not in response.text
    links = response.json()["pending"]
    assert len(links) == 2
    assert links[0]["title"] == "Agent · 回答问题"
    assert "decision=orders&rev=2" in links[0]["deep_link"]
    assert "focusThread=orders" in links[0]["deep_link"]
    assert web.get(URL).status_code == 403
    answer_url = "/api/projects/default/webchat/interactions/orders/answer"
    payload = {"revision": 2, "request_digest": earlier["digest"], "currentness": {"thread_id": "orders"},
               "response": {"answer": "yes"}}
    for mismatch in [{"revision": 1}, {"request_digest": "other"}, {"currentness": {"thread_id": "cart"}}]:
        assert web.post(answer_url, headers=AUTH, json={**payload, **mismatch}).status_code == 409
    assert responses == []
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: web.post(answer_url, headers=AUTH, json=payload), range(2)))
    assert sorted(r.json()["consumed"] for r in replies) == [False, True]
    assert responses == ["orders"]
    assert view(web)["pending"] == [before[1]]
    assert web.post(answer_url, headers=AUTH, json={**payload, "response": {"answer": "no"}}).status_code == 409
    assert len(EventLog(state / "events.jsonl").query(type="agent.session.interaction.answered")) == 1


def bind(writer, thread="orders", origin="kernel"):
    writer.append(ZfEvent(type="workflow.invoke.accepted", origin=origin, payload={
        "workflow_run_id": "run", "request_id": "req", "request_revision": 1,
        "origin_binding": build_workflow_origin_binding(
            source="workflow-submit", project_id="default", conversation_id="kanban-agent:default", thread_key=thread,
        ),
    }))


def test_recovery_shares_current_delivery_review_with_inbox_and_limits_it_to_the_bound_thread(tmp_path):
    from zf.runtime.operator_inbox import build_operator_inbox

    state = tmp_path / "runtime"
    state.mkdir()
    TaskStore(state / "kanban.json").add(Task(id="T1", title="Deliver order"))
    log = EventLog(state / "events.jsonl")
    writer = EventWriter(log)
    bind(writer)
    web = app(state)
    payload = {"workflow_run_id": "run", "target_commit": "a" * 40, "branch": "dev"}
    claim = ZfEvent(type="run.goal.completion.claimed", origin="kernel", payload=payload)
    writer.append(claim)
    hold = ZfEvent(type="run.goal.completion.blocked", origin="kernel", causation_id=claim.id,
                   payload={**payload, "blockers": ["pre_delivery_human_approval"]})
    writer.append(hold)
    item, = build_operator_inbox(state, log.read_all())["pending"]
    recovery = view(web)
    assert not recovery["pending"]
    run, = recovery["runs"]
    assert run["delivery_review"] == {
        "event_id": item["created_event_id"], "summary": item["summary"], "action": "approve_delivery",
    }
    assert run["request_id"] == item["request_id"]
    assert web.get(URL.replace("orders", "cart"), headers=AUTH).json()["runs"] == []
    assert log.read_all()[-1].id == hold.id
    writer.append(ZfEvent(type="run.delivery.approved", origin="kernel", payload=payload))
    assert not build_operator_inbox(state, log.read_all())["pending"]
    assert "delivery_review" not in view(web)["runs"][0]


def confirm(retry):
    return {**{k: retry[k] for k in ("operation_id", "version", "next_stage", "run_id")},
            "reason": "Repaired timeout", "confirmed": True}


def test_runtime_binding_and_preview_do_not_grant_a_cross_thread_retry(tmp_path, monkeypatch):
    state, log, writer, _, _ = seed(tmp_path, monkeypatch)
    ctx = SimpleNamespace(state_dir=state, project_root=tmp_path, config=None)
    bind(writer)
    events = log.read_all()
    assert thread_runs(events, "default", "orders")["run"]["request_id"] == "req"
    for project, thread in [("foreign", "orders"), ("default", "cart")]:
        assert thread_runs(events, project, thread) == {}
    preview = thread_retry(ctx, log, project_id="default", thread_id="orders", operation_id="verify")
    assert preview == run_status(ctx, log, events, "default", "orders")["workers"][1]["retry"]
    bind(writer, thread="cart")
    with pytest.raises(ValueError, match="original run and thread"):
        thread_retry(ctx, log, project_id="default", thread_id="orders", operation_id="verify",
                     confirmation=confirm(preview), snapshot=events)
    assert not log.query(type="workflow.operation.superseded")


def test_same_run_retries_verification_once_without_rebuilding(tmp_path, monkeypatch):
    state, log, writer, task, failed = seed(tmp_path, monkeypatch)
    bind(writer)
    web = app(state)
    before = log.path.read_bytes()
    evidence = (state / failed["ref"]).read_bytes()
    result = view(web)
    assert result["requirements"][0]["status"] == "in_progress"
    assert result["runs"][0]["run_id"] == "run"
    assert result["workers"][0]["verdict"] == "passed"
    retry = result["workers"][1]["retry"]
    assert retry["next_stage"] == "verify" and retry["target_commit"] == "a" * 40
    body = confirm(retry)
    assert web.post(URL + "/retry", json=body).status_code == 403
    other = URL.replace("orders", "cart")
    assert not web.get(other, headers=AUTH).json()["workers"]
    assert web.post(other + "/retry", headers=AUTH, json=body).status_code == 409
    assert log.path.read_bytes() == before
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: web.post(URL + "/retry", headers=AUTH, json=body).json(), range(2)))
    assert sorted(r["status"] for r in replies) == ["already_requested", "requested"]
    assert replies[0]["event_id"] == replies[1]["event_id"]
    assert view(app(state))["workers"][1]["retry"]["event_id"] == replies[0]["event_id"]
    assert (state / failed["ref"]).read_bytes() == evidence
    assert log.path.read_bytes().startswith(before)
    assert [e.type for e in log.read_all() if e.type == "workflow.operation.superseded"] == ["workflow.operation.superseded"]
    ops = reduce_workflow_operations(log.read_all())
    assert ops["impl"]["status"] == "settled" and ops["impl"]["semantic_verdict"] == "passed"
    plan = TaskPipelineReconciler().reconcile(policy=_policy(), tasks=[task], operations=ops.values(), attempts=[])
    assert plan["dispatchable"]["impl"] == []
    assert [r["operation_generation"] for r in plan["dispatchable"]["verify"]] == ["3"]


@pytest.mark.parametrize("fault", ["pause", "head", "budget", "version", "mode", "ambiguous", "unconfirmed"])
def test_rechecks_before_applying(tmp_path, monkeypatch, fault):
    state, log, writer, _, _ = seed(tmp_path, monkeypatch)
    bind(writer, origin="worker")
    web = app(state)
    assert view(web)["workers"] == []
    bind(writer)
    body = confirm(view(web)["workers"][1]["retry"])
    if fault == "pause":
        writer.append(ZfEvent(type="run.paused", origin="kernel", payload={"workflow_run_id": "run"}))
    elif fault == "head":
        (state / "refs/task-index.json").write_text(json.dumps({"T1": {"source_commit": "b" * 40}}))
    elif fault == "budget":
        writer.append(ZfEvent(type="workflow.budget.exceeded", origin="kernel",
                              payload={"scope": "run", "workflow_run_id": "run", "scope_id": "run"}))
    elif fault == "mode":
        body["next_stage"] = "impl"
    elif fault == "ambiguous":
        bind(writer, thread="cart")
    elif fault == "unconfirmed":
        body["confirmed"] = False
    else:
        body["version"] = "old"
    before = log.path.read_bytes()
    assert web.post(URL + "/retry", headers=AUTH, json=body).status_code == 409
    if fault in {"pause", "head", "budget"}:
        row = view(web)["workers"][1]
        assert row["blocked"] and "retry" not in row
    assert before == log.path.read_bytes()


def test_product_failure_never_offers_verify_only(tmp_path, monkeypatch):
    state, _, writer, _, _ = seed(tmp_path, monkeypatch, verdict="failed", execution="completed")
    bind(writer)
    row = view(app(state))["workers"][1]
    assert row["failed"] and row["blocked"] and "retry" not in row


def test_failed_implementation_rework_and_per_operation_cost(tmp_path, monkeypatch):
    state, log, writer, task, _ = seed(tmp_path, monkeypatch)
    bind(writer)
    p = {**current_task_contract_identity(task), "operation_id": "repair", "operation_generation": 3,
         "task_pipeline_stage": "impl", "role_instance": "builder-2", "request_hash": "new"}
    writer.append(ZfEvent(type="workflow.operation.requested", task_id="T1", payload=p))
    source = writer.append(ZfEvent(type="dev.blocked", task_id="T1", origin="kernel", payload=p))
    descriptor = write_immutable_json_sidecar(
        state, {**p, "reason": "Dependency missing"}, root="build", kind="call_control_result",
        schema_version="implementation-result.v1", created_by="test", source_event_id=source.id,
    )
    writer.append(ZfEvent(type="workflow.call.result.admitted", task_id="T1", payload={
        **p, "semantic_verdict": "blocked", "control_result_ref": descriptor,
    }))
    writer.append(ZfEvent(type="workflow.operation.settled", task_id="T1", payload=p))
    (state / "cost.jsonl").write_text(json.dumps({"source_event_id": source.id, "cost_usd": 1.25}) + "\n")
    web = app(state)
    rows = view(web)["workers"]
    assert rows[0]["cost_usd"] is None and rows[-1]["cost_usd"] == 1.25
    assert rows[-1]["role"] == "builder-2" and rows[-1]["reason"] == "Dependency missing"
    body = confirm(rows[-1]["retry"])
    assert body["next_stage"] == "impl"
    assert web.post(URL + "/retry", headers=AUTH, json=body).json()["status"] == "requested"
    assert web.post(URL + "/retry", headers=AUTH, json=body).json()["status"] == "already_requested"
    assert len(log.query(type="task.rework.requested")) == 1


def test_two_live_workers_and_delivery_checks_are_version_bound(tmp_path):
    state = tmp_path / "runtime"
    state.mkdir()
    git(tmp_path, "init", "-q", "-b", "main")
    test = tmp_path / "test_total.py"
    test.write_text("def test_total(): assert 7 * 3 == 21\n")
    git(tmp_path, "add", "--", "test_total.py")
    git(tmp_path, "commit", "-qm", "fixture")
    checkout = checkout_catalog(tmp_path)["default_id"]
    writer = EventWriter(EventLog(state / "events.jsonl"))
    for index, name in enumerate(["orders", "orders", "cart"]):
        task = Task(id=f"T{index}", title=f"Goal {index}", active_dispatch_id=str(index),
                    status="in_progress" if index == 0 else "blocked", blocked_reason="Missing input" if index else "")
        TaskStore(state / "kanban.json").add(task)
        writer.append(ZfEvent(type="task.dispatched", origin="kernel", task_id=task.id,
                              payload={"dispatch_id": str(index), "thread_key": name, "assignee": f"worker-{index}"}))
    web = app(state)
    scoped = view(web)
    assert [r["role"] for r in scoped["workers"]] == ["worker-0", "worker-1"]
    assert scoped["workers"][1]["reason"] == "Missing input"
    assert len(scoped["requirements"]) == 2
    review = web.get(THREAD + "/review", params={"checkout_id": checkout}, headers=AUTH).json()
    check = web.post(THREAD + "/review/checks", headers=AUTH, json={
        **review["tests"][0], "checkout_id": checkout, "tree": review["workspace_tree"], "head": review["head"],
        "confirmed": True, "request_id": "test-total",
    })
    assert check.json()["check"]["status"] == "passed"
    ctx = SimpleNamespace(state_dir=state, project_root=tmp_path, config=None)
    ci = {"repository": "org/repo", "run_id": "ci", "step": "test", "check": "totals", "head": review["head"]}
    wait = main_bot_ci.create_wait(ctx, "default", "orders", {**ci, "checkout_id": checkout})
    main_bot_ci.receive(ctx, "default", wait["id"], wait["callback_token"],
                        {**ci, "result": "passed", "summary": "1 passed", "source_ref": "run/ci"})
    now = view(web)
    assert not now["ci"][0]["stale"] and now["ci"][0]["evidence_ref"]
    assert not now["reviews"][0]["checks"][0]["stale"]
    assert wait["callback_token"] not in json.dumps(now)
    test.write_text("def test_total(): assert False\n")
    changed = view(web)
    assert changed["reviews"][0]["paths"] == ["test_total.py"]
    assert changed["reviews"][0]["checks"][0]["stale"]
    git(tmp_path, "commit", "-qm", "change", "--", "test_total.py")
    assert view(web)["ci"][0]["stale"]


def test_custom_answer_has_one_versioned_receipt_after_restart(tmp_path, monkeypatch):
    state = tmp_path / "runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    (state / "events.jsonl").touch()
    monkeypatch.setattr("zf.web.server.resume_durable_webchat_turn", lambda *a, **kw: {"status": "accepted"})
    store = AgentTurnStore(state)
    turn = store.submit(project_id="default", conversation_id="kanban-agent:default", thread_id="orders",
                        backend="codex-headless", permission_profile="workspace_writer", idempotency_key="direction")[0]
    question = {"id": "q", "question": "Which workflow?", "options": ["Research", "Deliver"], "allow_other": True}
    item, _ = store.request_interaction(turn_id=turn["turn_id"], kind="ask_user", revision=2,
        request={"questions": [question], "subject_type": "task_workflow"}, currentness={"thread_id": "orders"})
    card_id, proof = item["interaction_id"], item["request_digest"]
    web = app(state)
    links_url = "/api/projects/default/main-bot/decision-links"
    original = web.get(links_url, headers=AUTH).json()["pending"][0]["deep_link"]
    def submit(answer):
        return web.post(f"/api/projects/default/webchat/interactions/{card_id}/answer", headers=AUTH,
                        json={"revision": 2, "request_digest": proof, "currentness": item["currentness"], "response": answer})
    user_text = "Compare two small samples first."
    answer = {"answer": user_text, "option_id": "other", "question_id": "q", "option_ids": ["other"]}
    assert submit({**answer, "answer": "  "}).status_code == 409
    assert submit({**answer, "option_ids": ["deliver", "other"]}).status_code == 409
    assert submit({**answer, "applied_action": "workflow-start"}).status_code == 409
    assert submit(answer).json()["consumed"] is True and submit(answer).json()["consumed"] is False
    restarted = app(state)
    links = restarted.get(links_url, headers=AUTH).json()
    assert not links["pending"] and links["recent"][0]["deep_link"] == original
    assert user_text not in str(links) and links["recent"][0]["subject_type"] == "task_workflow"
    url = "/api/projects/default/main-bot/threads/orders/decision-receipts"
    binding = {"decision": card_id, "rev": 2, "proof": proof}
    def read(path, params):
        return restarted.get(path, params=params, headers=AUTH).json()["receipts"]
    assert restarted.get(url, params=binding).status_code == 403
    assert read(url, binding)[0]["answer"] == user_text and read(url, binding)[0]["custom"]
    assert not read(url, {**binding, "rev": 1}) and not read(url, {**binding, "proof": "expired"})
    assert not read(url.replace("/orders/", "/foreign/"), binding)


def test_standalone_plan_receipt_links_to_the_answered_revision(tmp_path):
    from zf.runtime.kanban_plan_requests import PLAN_ANSWERED_EVENT, PLAN_REQUESTED_EVENT
    from zf.web.main_bot_decision_receipts import decision_receipts

    state = tmp_path / "state"
    state.mkdir()
    ctx = SimpleNamespace(state_dir=state)
    request = {"project_id": "default", "thread_key": "orders", "revision": 3, "request_digest": "version-three",
               "question": "Which route?", "subject_type": "task_workflow"}
    events = [ZfEvent(type=PLAN_REQUESTED_EVENT, id="original", payload={"request": request}),
              ZfEvent(type=PLAN_ANSWERED_EVENT, payload={"request_event_id": "original", "request_digest": "version-three",
                      "revision": 3, "answer": "Clarify storage costs", "option_id": "other"})]
    recent = decision_receipts(ctx, events, "default")
    assert recent[0]["id"] == "original" and recent[0]["custom"] and "answer" not in recent[0]
    binding = dict(decision="original", revision=3, digest="version-three")
    assert decision_receipts(ctx, events, "default", thread="orders", **binding)[0]["answer"] == "Clarify storage costs"
    assert not decision_receipts(ctx, events, "default", thread="elsewhere", **binding)
    assert not decision_receipts(ctx, events, "default", thread="orders", **{**binding, "revision": 4})
