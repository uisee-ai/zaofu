"""Light PRD admission must agree across chat, preparation and the writer gate."""

import subprocess
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from tests.test_main_bot_spec009 import _make_git_project
from zf.core.config.loader import load_config
from zf.core.events import EventLog, ZfEvent
from zf.core.task.store import TaskStore
from zf.runtime.light_prd_admission import light_prd_limits, light_prd_conflict
from zf.runtime.workflow_config_handoff import handoff_blockers
from zf.runtime.workflow_requests import hydrate_workflow_requirement, load_workflow_request
from zf.runtime.workflow_route_catalog import workflow_route_catalog
from zf.runtime.workflow_start import WorkflowStartService
from zf.web.main_bot_prd import _prd_routing
from zf.web.main_bot_prd_actions import prd_turn_guidance
from zf.web.server import create_app

ROOT = Path(__file__).resolve().parents[1]
LIGHT = ROOT / "zf-prd-light-v5.2.yaml"
PRD = "/api/projects/default/main-bot/threads/kanban:default/prd"
HEADERS = {"X-ZF-Web-Token": "admission-test"}


def _document(count):
    return (
        "# Dispatch\n\n**类型**　Feat\n**状态**　草稿\n\n## Goal\nKeep ticket order.\n\n"
        "## Acceptance criteria\n"
        + "\n".join(f"### AC-{i:03d} Stable example {i}\nCheck result {i}." for i in range(1, count + 1))
        + "\n## Implementation\n允许修改的文件仅为 `desk/dispatch.py` 和 `tests/test_dispatch.py`。\n"
    )


@pytest.mark.parametrize("size,limit,mode,blocked", [
    (8, 8, "blocking", False), (9, 8, "blocking", True), (13, 8, "blocking", True),
    (9, 9, "blocking", False), (13, 0, "blocking", False), (13, 8, "warning", False),
])
def test_configured_boundaries(size, limit, mode, blocked):
    cfg = load_config(LIGHT)
    cfg.workflow.work_units.split_quality.max_acceptance_criteria = limit
    cfg.workflow.work_units.split_quality.mode = mode
    policy = _prd_routing(_document(size), cfg, approved=True)
    assert bool(policy.get("light_conflict")) is blocked
    assert policy["flow_topology"] == ("fanout" if blocked else "light")
    assert policy.get("recommended_plan_mode") == ("full" if blocked else None)
    if blocked:
        assert policy["light_conflict"]["criteria_count"] == size
        assert policy["light_conflict"]["max_acceptance_criteria"] == limit


def test_scope_policy_and_guidance_are_specific_to_light_prd_writer():
    cfg = load_config(LIGHT)
    limits = light_prd_limits(cfg)
    assert light_prd_conflict(limits, [], ["source"] * 13)["scope_count"] == 13
    ctx = {"operation_kind": "kanban_turn", "workflow_route_catalog": workflow_route_catalog(cfg)}
    assert "max_acceptance_criteria" in " ".join(prd_turn_guidance(ctx, "project_writer"))
    assert not prd_turn_guidance(ctx, "read_only")
    assert not prd_turn_guidance({**ctx, "plan_response": True}, "project_writer")
    for file in ("zf-prd-v5.2.yaml", "zf-issue-v5.2.yaml"):
        ctx["workflow_route_catalog"] = workflow_route_catalog(load_config(ROOT / file))
        assert "max_acceptance_criteria" not in " ".join(prd_turn_guidance(ctx, "project_writer"))


def _project(tmp_path, monkeypatch):
    from zf.runtime import preflight

    monkeypatch.setattr(preflight, "_check_provider_auth_readiness",
                        lambda *a, **kw: preflight.CheckResult("provider_auth_readiness", True, "fixture"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "admission-test")
    root, state, _ = _make_git_project(tmp_path)
    path = root / "zf.yaml"
    path.write_text(LIGHT.read_text())
    (root / "controllers").symlink_to(ROOT / "controllers")
    (root / "yoke").symlink_to(ROOT / "yoke")
    (root / ".gitignore").write_text(f"{state.name}/\ncontrollers\nyoke\n")
    subprocess.run(["git", "add", "--", "zf.yaml", ".gitignore"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "test: configure Light PRD"], cwd=root, check=True)
    return root, state, load_config(path)


def _approve(client):
    published = client.post(PRD + "/publish", headers=HEADERS, json={"markdown": _document(13)})
    assert published.status_code == 201, published.text
    doc = published.json()
    result = client.post(PRD + "/approve", headers=HEADERS, json={
        "revision": 1, "artifact_ref": doc["artifact_ref"], "artifact_digest": doc["artifact_digest"],
        "auto_match_workflow": True,
    })
    assert result.status_code == 200, result.text
    body = result.json()
    assert not body["matched_routes"] and not body["workflow_plan_event_id"]
    assert body["routing_recommendation"]["light_conflict"]["criteria_count"] == 13
    return body["task_id"]


def test_card_blocks_invalid_light_and_prepares_only_reviewed_full_candidate(tmp_path, monkeypatch):
    root, state, cfg = _project(tmp_path, monkeypatch)
    with TestClient(create_app(state, project_root=root, config=cfg)) as client:
        tid = _approve(client)
        task = TaskStore(state / "kanban.json").get(tid)
        assert task.contract.behavior == "Keep ticket order."
        assert len(task.contract.acceptance_criteria) == 13
        service = WorkflowStartService(state, cfg, project_root=root)
        route = service.routes(task_id=tid)["routes"][0]
        assert route["task_eligibility"] == "blocked"
        raw = client.post("/api/projects/default/main-bot/workflow-preview", json={
            "task_id": tid, "route_id": route["route_id"], "objective": task.title,
        }, headers=HEADERS).json()
        assert not raw["can_prepare_request"] and "max is 8" in str(raw["preflight_errors"])
        view = f"/api/projects/default/tasks/{tid}/prd-admission"
        review = client.get(view).json()["review"]
        payload = {"task_id": tid, "prepare_workflow": True, "prepare_full_prd": True,
                   "task_contract_digest": review["task_contract_digest"]}
        url = "/api/projects/default/actions/workflow-request"
        def prepare(**kwargs):
            return client.post(url, headers=HEADERS, json={
                "project_id": "default", "actor": "web", "idempotency_key": str(uuid4()),
                "payload": {**payload, **kwargs},
            })

        for invalid in ({"task_contract_digest": "stale"}, {"scope": ["other"]},
                        {"prior_terminal_event_id": "stale"}, {"config_ref": "zf.yaml"},
                        {"prepare_full_prd": "yes"}, {"prepare_workflow": False}):
            response = prepare(**invalid)
            assert response.status_code == 409, response.text
        result = prepare()
        assert result.status_code in (200, 202), result.text
        assert client.get(view).json()["review"]["prepared"]
        request = load_workflow_request(state, review["request_id"])
        req = hydrate_workflow_requirement(state, request)
        assert len(req["acceptance"]) == 13
        assert req["scope"] == ["desk/dispatch.py", "tests/test_dispatch.py"]
        assert Path(req["source_ref"]).read_text() == _document(13)
        from zf.runtime.sidecar_refs import hydrate_sidecar_ref

        proposal = hydrate_sidecar_ref(state, request["proposal_ref"]).payload
        candidate = load_config(root / "zf.yaml", source_text=Path(proposal["private_config_candidate_ref"]).read_text())
        assert candidate.runtime.provider_home.mode == cfg.runtime.provider_home.mode
        assert candidate.workflow.work_units.split_quality == cfg.workflow.work_units.split_quality
        assert proposal["change_mode"] == "config_change"
        graph = client.post("/api/projects/default/main-bot/workflow-preview", headers=HEADERS, json={
            "task_id": tid, "request_id": review["request_id"],
        }).json()
        assert graph["preflight"] == "ready" and not graph["preflight_errors"]
        assert (root / "zf.yaml").read_text() == LIGHT.read_text()
        assert not any(e.type in {"workflow.invoke.requested", "workflow.config.change.applied"}
                       for e in EventLog(state / "events.jsonl").read_all())


def test_other_blocked_or_running_work_still_fences_config_handoff(tmp_path):
    events = [
        ZfEvent(type="run.goal.blocked", id="terminal-a", payload={"workflow_run_id": "first"}),
        ZfEvent(type="run.goal.blocked", id="terminal-b", payload={"workflow_run_id": "second"}),
        ZfEvent(type="run.started", id="started", payload={"workflow_run_id": "live"}),
    ]
    blockers = handoff_blockers(tmp_path, events, replacement=("task-a", "terminal-a"))
    assert "Run first (blocked)" not in blockers
    assert "Run second (blocked)" in blockers
    assert any("live" in b for b in blockers)


def test_explicit_scope_is_checked_before_approval():
    cfg = load_config(LIGHT)
    cfg.workflow.work_units.split_quality.max_scope_files = 1
    rec = _prd_routing(_document(3), cfg, approved=False)
    assert rec["flow_topology"] == "fanout"
    assert rec["light_conflict"]["scope_count"] == 2
    assert "scope has 2 files, max is 1" in rec["reason"]


def test_recovery_requires_the_exact_accepted_light_run_and_unchanged_contract(tmp_path, monkeypatch):
    from zf.core.task.schema import Task, TaskContract
    from zf.runtime import workflow_requests
    from zf.runtime.full_prd_review import _blocked_light_run
    from zf.runtime.task_workflow_plans import task_workflow_binding_digest

    task = Task(id="parent", title="Test PRD", status="blocked",
                contract=TaskContract(acceptance_criteria=[f"Item {i}" for i in range(13)]))
    cfg = load_config(LIGHT)
    binding = {"task_id": task.id, "task_contract_digest": task_workflow_binding_digest(task)}
    monkeypatch.setattr(workflow_requests, "load_workflow_request", lambda s, rid: {"request_id": rid})
    monkeypatch.setattr(workflow_requests, "hydrate_workflow_requirement", lambda s, req: {"task_input_binding": binding})
    rotation = dict(prior_request_id="old", prior_run_id="old", prior_terminal_event_id="blocked",
                    prior_request_revision=2, current_request_revision=2)
    accepted = ZfEvent(type="workflow.invoke.accepted", origin="kernel", task_id=task.id, payload={
        "workflow_run_id": "old", "topology": "light", "flow_kind": "prd", "request_id": "old",
    })
    detail = "writer fanout task_map policy failed: OLD-DELIVER-001 has 13 acceptance criteria, max is 8"
    goal = ZfEvent(type="run.goal.blocked", id="blocked", origin="kernel", payload={
        "workflow_run_id": "old", "failure_class": "plan_admission_failed", "detail": detail,
    })

    def eligible(*events, **kwargs):
        return _blocked_light_run(tmp_path, task, list(events), {**rotation, **kwargs}, cfg)

    assert eligible(accepted, goal)
    assert not eligible(goal)
    assert not eligible(accepted, goal, prior_terminal_event_id="stale")
    assert not eligible(accepted, goal, current_request_revision=3)
    assert not eligible(accepted, ZfEvent(type="fanout.child.dispatched", payload={"workflow_run_id": "old"}), goal)
    for key, wrong in (("detail", "unrelated failure"), ("detail", detail + " and another error"),
                       ("failure_class", "execution_failed"), ("workflow_run_id", "other")):
        with monkeypatch.context() as m:
            m.setitem(goal.payload, key, wrong)
            assert not eligible(accepted, goal)
    for key, wrong in (("flow_kind", "issue"), ("topology", "fanout"), ("request_id", "other")):
        with monkeypatch.context() as m:
            m.setitem(accepted.payload, key, wrong)
            assert not eligible(accepted, goal)
    task.contract.acceptance_criteria[0] = "Changed contract with the same number of criteria"
    assert not eligible(accepted, goal)


def test_prior_terminal_retires_only_after_kernel_accepts_the_replacement(tmp_path):
    blocked = ZfEvent(type="run.goal.blocked", id="closed", payload={"workflow_run_id": "old"})
    data = {"request_id": "full-123", "request_revision": 2, "flow_kind": "prd"}
    rotated = ZfEvent(type="task.contract.update", origin="kernel", task_id="parent", payload={
        **data, "source": "workflow_request_terminal_rotation", "prior_terminal_type": blocked.type,
        "prior_terminal_event_id": blocked.id,
    })
    accepted = ZfEvent(type="workflow.invoke.accepted", task_id="parent", origin="kernel", payload=data)
    assert "Run old (blocked)" in handoff_blockers(tmp_path, [blocked, rotated])
    assert "Run old (blocked)" not in handoff_blockers(tmp_path, [blocked, rotated, accepted])


def test_explicit_light_request_stops_before_submit_even_without_route_matching(tmp_path, monkeypatch):
    root, state, cfg = _project(tmp_path, monkeypatch)
    with TestClient(create_app(state, project_root=root, config=cfg)) as client:
        tid = _approve(client)
        review = client.get(f"/api/projects/default/tasks/{tid}/prd-admission").json()["review"]
        response = client.post("/api/projects/default/actions/workflow-request", headers=HEADERS, json={
            "project_id": "default", "actor": "web", "idempotency_key": str(uuid4()),
            "payload": {
                "task_id": tid, "task_contract_digest": review["task_contract_digest"],
                "kind": "prd", "prepare_workflow": True, "target_root": str(root),
                "source_root": str(root), "intake_in_state_dir": True,
            },
        })
        body = response.json()
        assert response.status_code == 409, response.text
        assert any(b.get("kind") == "light_prd_split_required" for b in body["blockers"]), body
        graph = client.post("/api/projects/default/main-bot/workflow-preview", headers=HEADERS, json={
            "task_id": tid, "request_id": body["request_id"],
        }).json()
        assert graph["preflight"] == "preflight_blocked"
        assert any("max is 8" in message for message in graph["preflight_errors"])
        assert TaskStore(state / "kanban.json").get(tid).status == "todo"
        assert not any(e.type in ("workflow.invoke.requested", "workflow.submit.accepted")
                       for e in EventLog(state / "events.jsonl").read_all())
