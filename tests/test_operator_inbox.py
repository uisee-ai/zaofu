from __future__ import annotations

import json
from pathlib import Path

import pytest

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.runtime.operator_inbox import build_operator_inbox, build_runtime_requests
from zf.runtime.operator_plan_preview import build_plan_preview
from zf.runtime.operator_intent import infer_operator_intent


def _state(tmp_path: Path) -> tuple[Path, EventLog]:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    (state_dir / "kanban.json").write_text("[]\n", encoding="utf-8")
    (state_dir / "feature_list.json").write_text("[]\n", encoding="utf-8")
    return state_dir, EventLog(state_dir / "events.jsonl")


def _write_plan_artifacts(state_dir: Path) -> tuple[str, str]:
    digest = state_dir / "artifacts" / "plan-digest" / "evt-plan-1.md"
    digest.parent.mkdir(parents=True)
    digest.write_text("# Plan Ready\n\nReview this plan.\n", encoding="utf-8")
    task_map = state_dir / "artifacts" / "task-map.json"
    task_map.write_text(
        json.dumps({
            "tasks": [{
                "task_id": "TASK-1",
                "title": "Implement card",
                "root_owner_class": "assembly",
                "verification": "pytest",
            }],
        }),
        encoding="utf-8",
    )
    return "artifacts/plan-digest/evt-plan-1.md", str(task_map)


def _request_plan(log: EventLog, digest_ref: str, task_map_ref: str) -> None:
    log.append(ZfEvent(
        id="evt-request",
        type="plan.approval.requested",
        actor="zf-cli",
        correlation_id="trace-1",
        payload={
            "plan_id": "evt-plan-1",
            "stage_id": "writer",
            "trace_id": "trace-1",
            "pdd_id": "PDD-1",
            "task_count": 1,
            "digest_ref": digest_ref,
            "task_map_ref": task_map_ref,
        },
    ))


def test_operator_inbox_projects_pending_and_resolved_plan(tmp_path: Path) -> None:
    state_dir, log = _state(tmp_path)
    digest_ref, task_map_ref = _write_plan_artifacts(state_dir)
    _request_plan(log, digest_ref, task_map_ref)

    inbox = build_operator_inbox(state_dir, log.read_all(), project_root=tmp_path)
    item = inbox["pending"][0]

    assert inbox["schema_version"] == "operator-inbox.v3"
    assert item["kind"] == "plan_approval"
    assert item["plan_id"] == "evt-plan-1"
    assert item["preview"]["available"] is True
    assert item["policy"]["agent_can_propose_plan_approve"] is False

    log.append(ZfEvent(
        type="plan.rejected",
        actor="operator",
        payload={"plan_id": "evt-plan-1", "reason": "missing assembly detail"},
    ))
    resolved = build_operator_inbox(state_dir, log.read_all(), project_root=tmp_path)

    assert resolved["summary"]["pending"] == 0
    assert resolved["items"][0]["status"] == "rejected"
    assert resolved["items"][0]["reject_reason"] == "missing assembly detail"


def test_plan_preview_reads_digest_and_task_map(tmp_path: Path) -> None:
    state_dir, log = _state(tmp_path)
    digest_ref, task_map_ref = _write_plan_artifacts(state_dir)
    _request_plan(log, digest_ref, task_map_ref)

    preview = build_plan_preview(
        state_dir,
        log.read_all(),
        plan_id="evt-plan-1",
        project_root=tmp_path,
    )

    assert preview["ok"] is True
    assert preview["status"] == "pending"
    assert preview["refs"]["markdown_ref"] == digest_ref
    assert "# Plan Ready" in preview["markdown"]
    assert preview["task_map_summary"]["task_count"] == 1
    assert preview["actions"]["repair_chat"] == "chat-orchestrator"


def test_plan_preview_falls_back_to_bound_producer_markdown_ref(
    tmp_path: Path,
) -> None:
    state_dir, log = _state(tmp_path)
    markdown = state_dir / "artifacts" / "fanouts" / "f" / "planner" / "docs" / "plans" / "plan.md"
    markdown.parent.mkdir(parents=True)
    markdown.write_text("# Full Plan\n\n## Acceptance\n\n- AC-1\n", encoding="utf-8")
    task_map = state_dir / "artifacts" / "fanouts" / "f" / "planner" / "artifacts" / "plan" / "task_map.json"
    task_map.parent.mkdir(parents=True)
    task_map.write_text(json.dumps({"tasks": [{"task_id": "T-1", "title": "Ship"}]}), encoding="utf-8")
    log.append(ZfEvent(
        id="evt-plan-2",
        type="task_map.ready",
        actor="zf-cli",
        payload={
            "task_map_ref": str(task_map.relative_to(state_dir)),
            "artifact_refs": [
                str(markdown.relative_to(state_dir)),
                str(task_map.relative_to(state_dir)),
            ],
        },
    ))
    log.append(ZfEvent(
        type="plan.approval.requested",
        actor="zf-cli",
        payload={
            "plan_id": "evt-plan-2",
            "plan_artifact_ref": "docs/plans/missing-synth-plan.md",
            "task_map_ref": str(task_map.relative_to(state_dir)),
        },
    ))

    preview = build_plan_preview(
        state_dir, log.read_all(), plan_id="evt-plan-2", project_root=tmp_path,
    )

    assert preview["content_kind"] == "full_plan"
    assert preview["refs"]["markdown_ref"] == str(markdown.relative_to(state_dir))
    assert "## Acceptance" in preview["markdown"]


def test_requestless_plan_keeps_preview_outside_human_inbox(
    tmp_path: Path,
) -> None:
    state_dir, log = _state(tmp_path)
    markdown = state_dir / "artifacts" / "plans" / "prd.md"
    task_map = state_dir / "artifacts" / "plans" / "task_map.json"
    markdown.parent.mkdir(parents=True)
    markdown.write_text("# PRD Plan\n", encoding="utf-8")
    task_map.write_text(json.dumps({"tasks": [{"task_id": "T-PRD", "title": "PRD slice"}]}), encoding="utf-8")
    log.append(ZfEvent(
        id="evt-prd-plan",
        type="task_map.ready",
        actor="zf-cli",
        payload={
            "task_map_ref": str(task_map.relative_to(state_dir)),
            "artifact_refs": [
                str(markdown.relative_to(state_dir)),
                str(task_map.relative_to(state_dir)),
            ],
            "stage_id": "prd-plan",
            "pdd_id": "TASK-PRD",
            "trace_id": "loshu-fms-prd-v4-test",
        },
    ))
    log.append(ZfEvent(
        type="plan.approved",
        actor="orchestrator",
        payload={"plan_id": "evt-prd-plan"},
    ))

    inbox = build_operator_inbox(state_dir, log.read_all(), project_root=tmp_path)
    assert inbox["items"] == []

    preview = build_plan_preview(
        state_dir, log.read_all(), plan_id="evt-prd-plan", project_root=tmp_path,
    )
    assert preview["stage_id"] == "prd-plan"
    assert preview["task_map_summary"]["task_count"] == 1


def test_plan_preview_resolves_legacy_zf_alias_to_custom_state_dir(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "project"
    state_dir = tmp_path / "runtime-state"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    digest = state_dir / "artifacts" / "plan" / "digest.md"
    digest.parent.mkdir(parents=True)
    digest.write_text("# Custom State Plan\n", encoding="utf-8")
    task_map = state_dir / "artifacts" / "plan" / "task-map.json"
    task_map.write_text(
        json.dumps({"tasks": [{"task_id": "T-CUSTOM", "title": "Ship"}]}),
        encoding="utf-8",
    )
    _request_plan(
        log,
        ".zf/artifacts/plan/digest.md",
        ".zf/artifacts/plan/task-map.json",
    )

    preview = build_plan_preview(
        state_dir,
        log.read_all(),
        plan_id="evt-plan-1",
        project_root=project_root,
    )

    assert preview["markdown"].startswith("# Custom State Plan")
    assert preview["task_map_summary"]["tasks"][0]["task_id"] == "T-CUSTOM"


def test_kanban_agent_cannot_propose_plan_approve() -> None:
    intent = infer_operator_intent(
        "approve this plan",
        payload={"action": "plan-approve"},
        project_id="demo",
    )

    assert "plan-approve" not in intent["proposed_actions"]
    assert intent["blocked_actions"] == ["plan-approve"]


def test_operator_inbox_web_api_and_action_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from zf.web.server import create_app

    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "test-token")
    state_dir, log = _state(tmp_path)
    digest_ref, task_map_ref = _write_plan_artifacts(state_dir)
    _request_plan(log, digest_ref, task_map_ref)
    client = TestClient(create_app(state_dir, project_root=tmp_path))
    project_id = client.get("/api/snapshot").json()["project"]["project_id"]

    inbox = client.get(f"/api/projects/{project_id}/operator/inbox")
    assert inbox.status_code == 200
    assert inbox.json()["summary"]["pending"] == 1

    preview = client.get(f"/api/projects/{project_id}/plans/evt-plan-1/preview")
    assert preview.status_code == 200
    assert preview.json()["markdown"].startswith("# Plan Ready")

    no_token = client.post(
        f"/api/projects/{project_id}/actions/plan-approve",
        json={
            "project_id": project_id,
            "idempotency_key": "plan-approve:no-token",
            "payload": {"plan_id": "evt-plan-1"},
        },
    )
    assert no_token.status_code == 403

    wrong_token = client.post(
        f"/api/projects/{project_id}/actions/plan-approve",
        headers={"x-zf-web-token": "wrong"},
        json={
            "project_id": project_id,
            "idempotency_key": "plan-approve:wrong-token",
            "payload": {"plan_id": "evt-plan-1"},
        },
    )
    assert wrong_token.status_code == 403

    approved = client.post(
        f"/api/projects/{project_id}/actions/plan-approve",
        headers={"x-zf-web-token": "test-token"},
        json={
            "project_id": project_id,
            "idempotency_key": "plan-approve:ok",
            "payload": {"plan_id": "evt-plan-1"},
        },
    )
    assert approved.status_code == 200
    assert approved.json()["action"] == "plan-approve"

    after = client.get(f"/api/projects/{project_id}/operator/inbox").json()
    assert after["summary"]["pending"] == 0
    assert any(event.type == "plan.approved" for event in log.read_all())


def test_operator_inbox_web_api_projects_run_manager_human_decision(
    tmp_path: Path,
) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from zf.web.server import create_app

    state_dir, log = _state(tmp_path)
    log.append(ZfEvent(
        type="human.escalate",
        actor="run-manager",
        payload={
            "decision_token": "hdec-web-1",
            "checkpoint_id": "ck-web-1",
            "fingerprint": "fp-web-1",
            "reason": "candidate rework exhausted",
        },
    ))
    client = TestClient(create_app(state_dir, project_root=tmp_path))
    project_id = client.get("/api/snapshot").json()["project"]["project_id"]

    inbox = client.get(f"/api/projects/{project_id}/operator/inbox")

    assert inbox.status_code == 200
    body = inbox.json()
    assert body["source"] == "read_model.sqlite"
    assert body["items"] == []
    source = client.get(f"/api/projects/{project_id}/observability/operations").json()["source_requests"]
    assert source["available"] is True
    assert source["items"][0]["decision_token"] == "hdec-web-1"


def test_operator_inbox_projects_run_manager_human_decision(tmp_path: Path) -> None:
    state_dir, log = _state(tmp_path)
    log.append(ZfEvent(
        type="human.escalate",
        actor="run-manager",
        payload={
            "decision_token": "hdec-123",
            "checkpoint_id": "ck-1",
            "fingerprint": "fp-1",
            "reason": "trigger_rework requires owner approval",
        },
    ))

    pending = build_operator_inbox(state_dir, log.read_all())
    assert pending["items"] == []
    item = build_runtime_requests(state_dir, log.read_all())[0]
    assert item["kind"] == "human_decision"
    assert item["decision_token"] == "hdec-123"
    assert pending["summary"]["human_decisions"] == 0

    log.append(ZfEvent(
        type="run.manager.human_decision.applied",
        actor="run-manager",
        payload={
            "decision_token": "hdec-123",
            "decision": "approve_controlled_action",
            "next_route": "controlled_action",
        },
    ))
    resolved = build_operator_inbox(state_dir, log.read_all())
    assert resolved["summary"]["pending"] == 0
    assert resolved["items"] == []
    assert build_runtime_requests(state_dir, log.read_all())[0]["status"] == "applied"


def test_operator_inbox_excludes_automation_attention(tmp_path: Path) -> None:
    state_dir, log = _state(tmp_path)
    log.append(ZfEvent(
        type="runtime.attention.needed",
        actor="supervisor",
        payload={
            "attention_id": "attn-1",
            "fingerprint": "fanout:child:pending",
            "title": "Fanout child pending",
            "summary": "child still has no terminal event",
        },
    ))

    pending = build_operator_inbox(state_dir, log.read_all())
    assert pending["summary"]["pending"] == 0
    assert pending["summary"]["unread"] == 0

    log.append(ZfEvent(
        type="runtime.attention.acknowledged",
        actor="web",
        payload={
            "fingerprint": "fanout:child:pending",
            "reason": "operator reviewed",
        },
    ))

    acknowledged = build_operator_inbox(state_dir, log.read_all())
    assert acknowledged["summary"]["pending"] == 0
    assert acknowledged["summary"]["attention"] == 0
    assert acknowledged["summary"]["suppressed_acknowledged"] == 0
    assert acknowledged["items"] == []


def test_operator_inbox_classifies_and_dedupes_runtime_noise(tmp_path: Path) -> None:
    state_dir, log = _state(tmp_path)
    for index in range(30):
        log.append(ZfEvent(
            id=f"evt-attn-{index}",
            type="runtime.attention.needed",
            actor="supervisor",
            payload={
                "attention_id": f"attn-{index}",
                "fingerprint": "fanout:child:pending",
                "title": "Fanout child dispatched without a terminal child event",
                "summary": "Fanout child dispatched without a terminal child event",
            },
        ))
    log.append(ZfEvent(
        id="evt-human-1",
        type="human.escalate",
        actor="run-manager",
        payload={
            "decision_token": "hdec-runtime-1",
            "checkpoint_id": "ck-runtime-1",
            "fingerprint": "trigger-rework:broad-scope",
            "reason": "trigger_rework mutates broad candidate scope and requires owner approval",
        },
    ))

    inbox = build_operator_inbox(state_dir, log.read_all())

    assert inbox["items"] == []
    assert inbox["summary"]["action_required_pending"] == 0
    assert inbox["views"]["automation"]["count"] == 0
    source = build_runtime_requests(state_dir, log.read_all())
    assert len(source) == 1
    assert source[0]["decision_token"] == "hdec-runtime-1"
    assert source[0]["actions"]



def test_operator_inbox_tracks_read_state_without_removing_history(tmp_path: Path) -> None:
    state_dir, log = _state(tmp_path)
    log.append(ZfEvent(id="evt-plan", type="plan.approval.requested", actor="planner", payload={
        "plan_id": "plan-read",
    }))
    unread = build_operator_inbox(state_dir, log.read_all())
    assert unread["summary"]["unread"] == 1
    item_id = unread["items"][0]["id"]

    log.append(ZfEvent(type="inbox.item.read", actor="web", payload={"item_id": item_id}))
    read = build_operator_inbox(state_dir, log.read_all())
    assert read["summary"]["unread"] == 0
    assert read["items"][0]["unread"] is False
    assert read["items"][0]["status"] == "pending"


def test_operator_inbox_does_not_create_ack_only_items(tmp_path: Path) -> None:
    state_dir, log = _state(tmp_path)
    log.append(ZfEvent(
        type="runtime.attention.acknowledged",
        actor="web",
        payload={
            "attention_id": "attn-ack-only",
            "fingerprint": "ack-only",
            "reason": "operator reviewed",
        },
    ))
    log.append(ZfEvent(
        type="human.escalation.acknowledged",
        actor="web",
        payload={
            "decision_token": "hdec-ack-only",
            "decision": "request_autoresearch",
        },
    ))

    inbox = build_operator_inbox(state_dir, log.read_all())
    assert inbox["summary"]["pending"] == 0
    assert inbox["summary"]["total"] == 0
    assert inbox["summary"]["suppressed_acknowledged"] == 0
    assert inbox["items"] == []


def test_operator_inbox_exposes_only_current_owner_channel_questions(
    tmp_path: Path,
) -> None:
    state_dir, log = _state(tmp_path)
    log.append(ZfEvent(
        id="evt-owner-question",
        type="channel.question.opened",
        actor="pm",
        payload={
            "channel_id": "ch-product",
            "thread_id": "main",
            "question_id": "q-owner",
            "question": "Which audience should the first release target?",
            "kind": "owner_decision",
            "target_member_id": "owner",
            "priority": "p0",
            "asked_by": "pm",
        },
    ))
    log.append(ZfEvent(
        id="evt-agent-question",
        type="channel.question.opened",
        actor="critic",
        payload={
            "channel_id": "ch-product",
            "thread_id": "main",
            "question_id": "q-agent",
            "question": "Which API version exists?",
            "kind": "fact",
            "target_member_id": "architect",
        },
    ))

    pending = build_operator_inbox(state_dir, log.read_all())

    assert [item["created_event_id"] for item in pending["items"]] == ["evt-owner-question"]
    assert pending["summary"]["unread"] == 1
    assert pending["items"][0]["actions"] == []
    assert "question=q-owner" in pending["items"][0]["deep_link"]
    assert len(log.read_all()) == 2

    log.append(ZfEvent(
        id="evt-canonical",
        type="channel.question.opened",
        actor="pm",
        payload={
            "channel_id": "ch-product", "thread_id": "main",
            "question_id": "q-canonical", "question": "Which market first?",
            "kind": "owner_decision", "target_member_id": "owner",
        },
    ))
    log.append(ZfEvent(
        id="evt-owner-merged",
        type="channel.question.merged",
        actor="pm",
        payload={
            "channel_id": "ch-product",
            "thread_id": "main",
            "question_id": "q-owner",
            "into_question_id": "q-canonical",
        },
    ))
    merged = build_operator_inbox(state_dir, log.read_all())
    assert [item["created_event_id"] for item in merged["items"]] == ["evt-canonical"]
    assert len(log.read_all()) == 4


def test_operator_inbox_excludes_every_kanban_question_revision(
    tmp_path: Path,
) -> None:
    state_dir, log = _state(tmp_path)

    def request(event_id: str, revision: int, question: str) -> None:
        log.append(ZfEvent(
            id=event_id,
            type="kanban.agent.plan.requested",
            actor="kanban-agent",
            payload={
                "project_id": "project-a",
                "conversation_id": "kanban:project-a",
                "thread_key": "main",
                "plan_request": {
                    "request_id": "plan-route",
                    "revision": revision,
                    "header": "Choose route",
                    "question_id": "route",
                    "question": question,
                    "options": [
                        {"id": "research", "label": "Research"},
                        {"id": "channel", "label": "Channel"},
                    ],
                    "valid": True,
                },
            },
        ))

    request("evt-plan-r1", 1, "Which route should run?")
    request("evt-plan-r2", 2, "Which route should run first?")
    revised = build_operator_inbox(state_dir, log.read_all())

    assert revised["items"] == []
    assert revised["summary"]["unread"] == 0
    assert len(log.read_all()) == 2

    log.append(ZfEvent(
        id="evt-plan-answer-r2",
        type="kanban.agent.plan.answered",
        actor="web",
        payload={
            "request_event_id": "evt-plan-r2",
            "request_id": "plan-route",
            "revision": 2,
            "question_id": "route",
            "option_id": "research",
            "answer": "Research",
        },
    ))
    answered = build_operator_inbox(state_dir, log.read_all())
    assert answered["summary"]["decisions_pending"] == 0
    assert answered["pending"] == []
    assert answered["items"] == []
    assert log.read_all()[-1].payload["request_event_id"] == "evt-plan-r2"


def test_operator_inbox_read_model_excludes_human_decision(tmp_path: Path) -> None:
    from zf.web.projections import read_model

    state_dir, log = _state(tmp_path)
    log.append(ZfEvent(
        type="human.escalate",
        actor="run-manager",
        payload={
            "decision_token": "hdec-read-model",
            "reason": "needs owner decision",
        },
    ))

    projected = read_model.operator_inbox(state_dir, project_root=tmp_path)
    assert projected is not None
    assert projected["source"] == "read_model.sqlite"
    assert projected["items"] == []
    assert build_runtime_requests(state_dir, log.read_all())[0]["decision_token"] == "hdec-read-model"


def test_operator_inbox_read_model_preserves_plan_preview_refs(tmp_path: Path) -> None:
    from zf.web.projections import read_model

    state_dir, log = _state(tmp_path)
    digest_ref, task_map_ref = _write_plan_artifacts(state_dir)
    _request_plan(log, digest_ref, task_map_ref)

    projected = read_model.operator_inbox(state_dir, project_root=tmp_path)

    assert projected is not None
    item = projected["pending"][0]
    assert item["kind"] == "plan_approval"
    assert item["stage_id"] == "writer"
    assert item["trace_id"] == "trace-1"
    assert item["task_count"] == 1
    assert item["refs"]["digest_ref"] == digest_ref
    assert item["refs"]["task_map_ref"] == task_map_ref
    assert item["preview"]["available"] is True


def test_operator_inbox_web_human_decision_action_acknowledges(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from zf.web.server import create_app

    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "test-token")
    state_dir, log = _state(tmp_path)
    log.append(ZfEvent(
        type="human.escalate",
        actor="run-manager",
        payload={
            "decision_token": "hdec-web-1",
            "checkpoint_id": "ck-web",
            "fingerprint": "fp-web",
            "reason": "trigger_rework requires owner approval",
        },
    ))
    client = TestClient(create_app(state_dir, project_root=tmp_path))
    project_id = client.get("/api/snapshot").json()["project"]["project_id"]

    missing_token = client.post(
        f"/api/projects/{project_id}/actions/human-decision-request-autoresearch",
        headers={"x-zf-web-token": "test-token"},
        json={
            "project_id": project_id,
            "idempotency_key": "human-decision:missing-token",
            "payload": {},
        },
    )
    assert missing_token.status_code == 422
    assert missing_token.json()["reason"] == "decision_token is required"

    response = client.post(
        f"/api/projects/{project_id}/actions/human-decision-request-autoresearch",
        headers={"x-zf-web-token": "test-token"},
        json={
            "project_id": project_id,
            "idempotency_key": "human-decision:diagnose",
            "payload": {
                "decision_token": "hdec-web-1",
                "checkpoint_id": "ck-web",
                "fingerprint": "fp-web",
                "source": "operator-inbox",
            },
        },
    )
    assert response.status_code == 202
    assert response.json()["status"] == "acknowledged"
    assert response.json()["decision"] == "request_autoresearch"

    events = log.read_all()
    acknowledged = [event for event in events if event.type == "human.escalation.acknowledged"]
    assert acknowledged
    assert acknowledged[-1].payload["decision_token"] == "hdec-web-1"
    assert acknowledged[-1].payload["decision"] == "request_autoresearch"

    after = client.get(f"/api/projects/{project_id}/operator/inbox").json()
    assert after["summary"]["pending"] == 0
    assert after["items"] == []
    source = client.get(f"/api/projects/{project_id}/observability/operations").json()["source_requests"]
    assert source["items"][0]["status"] == "processing"


def test_runtime_dismissal_resolves_only_exact_owner_alert(tmp_path: Path) -> None:
    state, log = _state(tmp_path)
    source = ZfEvent(
        id="evt-source", type="human.escalate", actor="run-manager", task_id="TASK-1",
        correlation_id="run-1", payload={"decision_token": "token-1", "run_id": "run-1"},
    )
    log.append(source)
    for i, cause in enumerate([source.id, "evt-other", source.id, source.id]):
        log.append(ZfEvent(
            type="owner.visible_message.requested", actor="supervisor", causation_id=cause,
            task_id="TASK-2" if i == 2 else "TASK-1", correlation_id="run-2" if i == 3 else "run-1",
            payload={"attention_id": f"a{i}", "human_action_required": True, "title": "Same title"},
        ))
    log.append(ZfEvent(
        type="run.manager.human_decision.applied", actor="run-manager",
        payload={"decision_token": "token-1", "source_escalation_event_id": source.id,
                 "decision": "dismissed", "next_route": "none"},
    ))
    history = build_runtime_requests(state, log.read_all())
    alerts = {r["attention_id"]: r for r in history if r["kind"] == "owner_attention"}
    assert alerts["a0"]["status"] == "resolved" and alerts["a0"]["resolved_event_id"]
    assert not alerts["a0"]["verification_required"]
    assert [alerts[f"a{i}"]["status"] for i in (1, 2, 3)] == ["pending"] * 3


def test_failed_legacy_decision_preserves_linked_alert_for_review(tmp_path: Path) -> None:
    from dataclasses import asdict

    state, _ = _state(tmp_path)
    escalation = ZfEvent(type="human.escalate", actor="run-manager", causation_id="incident",
                         correlation_id="run1", payload={"blocking_scope": "run", "question": "Repair?"})
    alert = ZfEvent(type="owner.visible_message.requested", actor="supervisor", causation_id=escalation.id,
                    correlation_id="run1", payload={"route": "run_manager_human_decision", "human_action_required": True})
    failed = ZfEvent(type="run.manager.human_decision.applied", actor="run-manager",
                     payload={"decision_token": "incident", "controlled_action_status": "failed"})
    rows = build_runtime_requests(state, [asdict(e) for e in (escalation, alert, failed)])
    assert {row["created_event_id"]: row["status"] for row in rows} == {escalation.id: "failed", alert.id: "pending"}
