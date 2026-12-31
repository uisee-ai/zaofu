"""The approved Light workflow may run before its candidate is cleared for local delivery."""

from collections import Counter
import json
from types import SimpleNamespace

import pytest

from tests.test_delivery_review_routes import HEADERS, RUN, URL, _client
from tests.test_goal_delivery_recovery import _pending
from tests.test_ship import _candidate_branch, _git, _init_repo
from zf.core.config.project_context import ProjectContext
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.runtime.goal_completion_gate import maybe_complete_run_goal, reconcile_run_goal_completion
from zf.runtime.run_contract import build_run_contract, write_run_contract


def _ready(tmp_path, *, kind="prd", policy="ship_candidate", auto=False):
    base = _init_repo(tmp_path)
    target = _candidate_branch(tmp_path, "recover", "result.txt", "verified product\n")
    _git(tmp_path, "checkout", "-q", "main")
    source, old, _ = _pending(tmp_path, target=target)
    cfg = source.config
    cfg.workflow.flow_metadata = {"flow_kind": kind, "topology": "light", "delivery_policy": policy}
    cfg.runtime.git.ship_target_branch = "main"
    cfg.runtime.git.auto_ship_on_judge_passed = auto
    state = tmp_path / "project-state"
    state.mkdir()
    ctx = ProjectContext(tmp_path, tmp_path / "zf.yaml", cfg, state)
    ctx.config_path.write_text("project:\n  name: goal-gate-runtime\n  state_dir: project-state\n")
    manifest = state / "manifest.json"
    manifest.write_text(json.dumps({"kind": kind, "task_input_binding": {"task_id": "T1"}}))
    contract = build_run_contract(cfg, config_path=ctx.config_path, state_dir=state,
                                  workflow_input_manifest_ref=str(manifest))
    write_run_contract(state, contract)
    log = EventLog(state / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")
    for e in old.read_all()[:-1]:
        writer.append(e)
    runtime = SimpleNamespace(config=cfg, event_log=log, state_dir=state, project_root=tmp_path,
                              event_writer=writer)
    return runtime, _client(ctx), base, target


@pytest.mark.parametrize("kind", ["prd", "issue"])
def test_light_local_delivery_waits_for_web_approval_and_resumes_once(tmp_path, kind):
    runtime, client, base, target = _ready(tmp_path, kind=kind)
    for _ in range(2):
        reconcile_run_goal_completion(runtime)
    assert _git(tmp_path, "rev-parse", "main") == base
    counts = Counter(e.type for e in runtime.event_log.read_all())
    assert counts["run.goal.completion.blocked"] == 1
    assert not counts["run.delivery.requested"] and not counts["ship.started"]
    view = client.get(URL, params={"run_id": RUN}).json()
    assert view["action"] == "approve_delivery", view
    assert view["branch"] == "main" and view["target_commit"] == target
    body = {**view, "evidence": "AC-05 verified", "acknowledged": True}
    assert client.post(URL, json=body).status_code == 403
    for changed in ({"target_commit": base}, {"run_id": "old"}, {"event_id": "old"}, {"branch": "wrong"},
                    {"acknowledged": False}, {"evidence": ""}, {"action": "confirm_delivery"}):
        assert client.post(URL, json={**body, **changed}, headers=HEADERS).status_code == 409
    reconcile_run_goal_completion(runtime)
    assert _git(tmp_path, "rev-parse", "main") == base
    reply = client.post(URL, json=body, headers=HEADERS)
    assert reply.status_code == 200, reply.text
    assert client.post(URL, json=body, headers=HEADERS).status_code == 409
    approval = runtime.event_log.read_all()[-1]
    assert approval.type == "run.delivery.approved" and approval.causation_id == view["event_id"]
    maybe_complete_run_goal(runtime, approval)
    assert _git(tmp_path, "show", "main:result.txt") == "verified product"
    reconcile_run_goal_completion(runtime)
    counts = Counter(e.type for e in runtime.event_log.read_all())
    assert counts["run.delivery.requested"] == counts["ship.completed"] == counts["run.goal.completed"] == 1
    assert client.get(URL, params={"run_id": RUN}).json() == {}


@pytest.mark.parametrize("policy,auto,delivered", [("ship_candidate", True, True), ("report_only", False, False)])
def test_light_auto_and_report_only_remain_distinct(tmp_path, policy, auto, delivered):
    runtime, client, base, _ = _ready(tmp_path, policy=policy, auto=auto)
    reconcile_run_goal_completion(runtime)
    reconcile_run_goal_completion(runtime)
    assert (_git(tmp_path, "rev-parse", "main") != base) == delivered
    counts = Counter(e.type for e in runtime.event_log.read_all())
    assert counts["run.goal.completed"] == 1 and counts["ship.completed"] == int(delivered)
    assert not counts["run.delivery.approved"]
    assert client.get(URL, params={"run_id": RUN}).json() == {}


def test_candidate_drift_and_untrusted_approval_cannot_release_the_hold(tmp_path):
    runtime, client, base, target = _ready(tmp_path)
    reconcile_run_goal_completion(runtime)
    view = client.get(URL, params={"run_id": RUN}).json()
    body = {**view, "acknowledged": True, "evidence": "AC-05"}
    runtime.event_writer.append(ZfEvent(type="run.delivery.approved", actor="web", origin="worker",
                                       correlation_id=RUN, causation_id=view["event_id"], payload=body))
    reconcile_run_goal_completion(runtime)
    assert _git(tmp_path, "rev-parse", "main") == base
    assert client.get(URL, params={"run_id": RUN}).json()["action"] == "approve_delivery"
    _git(tmp_path, "branch", "-f", "candidate/recover", "main")
    assert client.post(URL, json=body, headers=HEADERS).status_code == 409
    assert _git(tmp_path, "rev-parse", "main") == base
    assert base != target


def test_inbox_and_alternate_ship_paths_respect_the_pending_candidate(tmp_path):
    from tests.test_control_actions_surgery import _exec
    from zf.runtime.control_actions import ControlledActionService
    from zf.runtime.operator_workflow_approvals import pending_delivery_reviews
    from zf.runtime.ship import ShipService

    runtime, client, base, target = _ready(tmp_path)
    runtime.event_writer.append(ZfEvent(type="workflow.invoke.accepted", correlation_id=RUN,
                                       payload={"workflow_run_id": RUN, "request_id": "PRD-5"}))
    reconcile_run_goal_completion(runtime)
    service = ShipService(state_dir=runtime.state_dir, project_root=tmp_path,
                          config=runtime.config, event_log=runtime.event_log)
    manual = service.ship(target_ref="candidate/recover", event_writer=runtime.event_writer)
    assert not manual.ok and _git(tmp_path, "rev-parse", "main") == base
    actions = ControlledActionService(runtime.state_dir, runtime.event_writer, config=runtime.config, project_root=tmp_path)
    retry = _exec(actions, "ship-retry", {"run_id": RUN, "claim_id": "claim-recover"})
    assert not retry.get("ok") and _git(tmp_path, "rev-parse", "main") == base
    item, = pending_delivery_reviews(runtime.event_log.read_all()).values()
    assert target[:12] in item["summary"] and "main" in item["summary"] and item["actions"] == []
    view = client.get(URL, params={"run_id": RUN}).json()
    assert view["action"] == "approve_delivery"
    response = client.post(URL, json={**view, "acknowledged": True, "evidence": "AC-05"}, headers=HEADERS)
    assert response.status_code == 200
    assert not pending_delivery_reviews(runtime.event_log.read_all())
    from zf.runtime.operator_inbox import build_operator_inbox

    events = runtime.event_log.read_all()
    inbox = build_operator_inbox(runtime.state_dir, events)
    resolved, = [v for v in inbox["items"] if v["id"] == item["id"]]
    assert resolved["status"] == "approved" and not resolved["actions"]
    assert resolved["resolved_event_id"] == response.json()["approval_event_id"]
    assert resolved not in inbox["pending"]
    approval = next(e for e in events if e.id == resolved["resolved_event_id"])
    approval.payload["target_commit"] = "wrong"
    assert not any(v["id"] == item["id"] for v in build_operator_inbox(runtime.state_dir, events)["items"])
    runtime.config.runtime.git.ship_target_branch = "other"
    reconcile_run_goal_completion(runtime)
    assert _git(tmp_path, "rev-parse", "main") == base
    assert "other" not in _git(tmp_path, "branch", "--list")


@pytest.mark.parametrize("approved", [True, False])
def test_new_blockers_invalidate_prior_web_checkpoint(tmp_path, approved):
    runtime, client, base, _ = _ready(tmp_path)
    reconcile_run_goal_completion(runtime)
    view = client.get(URL, params={"run_id": RUN}).json()
    body = {**view, "acknowledged": True, "evidence": "AC-05"}
    if approved:
        assert client.post(URL, json=body, headers=HEADERS).status_code == 200
    for status in ("pending", "passed"):
        runtime.event_writer.append(ZfEvent(type=f"run.manager.action.effect.{status}", correlation_id=RUN, payload={
            "run_id": RUN, "workflow_run_id": RUN, "effect_id": "new-effect"}))
        reconcile_run_goal_completion(runtime)
    assert _git(tmp_path, "rev-parse", "main") == base
    current = client.get(URL, params={"run_id": RUN}).json()
    assert current.get("action") == "approve_delivery" and current["event_id"] != view["event_id"], current
    assert client.post(URL, json=body, headers=HEADERS).status_code == 409
    fresh = {**current, "acknowledged": True, "evidence": "reviewed again"}
    assert client.post(URL, json=fresh, headers=HEADERS).status_code == 200
    reconcile_run_goal_completion(runtime)
    assert _git(tmp_path, "show", "main:result.txt") == "verified product"


def test_restart_cannot_downgrade_a_human_approval(tmp_path, monkeypatch):
    runtime, client, base, _ = _ready(tmp_path)
    reconcile_run_goal_completion(runtime)
    view = client.get(URL, params={"run_id": RUN}).json()
    body = {**view, "acknowledged": True, "evidence": "AC-05"}
    for downgraded in (None, *({"protocols": {"goal_closure": {"delivery_policy": policy}}}
                               for policy in ("ship_candidate", "report_only"))):
        monkeypatch.setattr("zf.runtime.run_contract.load_run_contract", lambda state: downgraded)
        reconcile_run_goal_completion(runtime)
        assert _git(tmp_path, "rev-parse", "main") == base
        assert client.post(URL, json=body, headers=HEADERS).status_code == 409


@pytest.mark.parametrize("after_ship", [False, True])
def test_approval_is_consumed_by_the_durable_delivery_request(tmp_path, monkeypatch, after_ship):
    runtime, client, base, target = _ready(tmp_path)
    reconcile_run_goal_completion(runtime)
    view = client.get(URL, params={"run_id": RUN}).json()
    body = {**view, "acknowledged": True, "evidence": "AC-05"}
    assert client.post(URL, json=body, headers=HEADERS).status_code == 200
    with monkeypatch.context() as patch:
        if not after_ship:
            patch.setattr("zf.runtime.goal_completion_gate._apply_delivery_request", lambda *_: None)
        reconcile_run_goal_completion(runtime)
    assert (_git(tmp_path, "rev-parse", "main") != base) == after_ship
    for status in ("pending", "passed"):
        runtime.event_writer.append(ZfEvent(type=f"run.manager.action.effect.{status}", correlation_id=RUN,
            payload={"run_id": RUN, "workflow_run_id": RUN, "effect_id": "late-effect"}))
        reconcile_run_goal_completion(runtime)
    reconcile_run_goal_completion(runtime)
    counts = Counter(e.type for e in runtime.event_log.read_all())
    assert counts["run.delivery.approved"] == counts["run.delivery.requested"] == 1
    assert counts["run.delivery.settled"] == counts["ship.completed"] == counts["run.goal.completed"] == 1
    assert _git(tmp_path, "show", "main:result.txt") == "verified product"
    from zf.runtime.ship import ShipService
    service = ShipService(state_dir=runtime.state_dir, project_root=tmp_path,
                          config=runtime.config, event_log=runtime.event_log)
    assert not service.ship(target_ref="candidate/recover", expected_source_commit=target, correlation_id=RUN).ok


def test_worker_settlement_cannot_bypass_web_approval(tmp_path):
    runtime, client, base, _ = _ready(tmp_path)
    reconcile_run_goal_completion(runtime)
    view = client.get(URL, params={"run_id": RUN}).json()
    runtime.event_writer.append(ZfEvent(type="run.delivery.settled", actor="worker", origin="worker",
        correlation_id=RUN, payload={"workflow_run_id": RUN, "claim_id": view["claim_id"]}))
    reconcile_run_goal_completion(runtime)
    assert _git(tmp_path, "rev-parse", "main") == base
    assert not any(e.type == "run.goal.completed" for e in runtime.event_log.read_all())
    assert client.get(URL, params={"run_id": RUN}).json()["action"] == "approve_delivery"


@pytest.mark.parametrize("stale", [True, False])
def test_retry_rechecks_the_current_verified_candidate(tmp_path, stale):
    from tests.test_control_actions_surgery import _exec
    from zf.runtime.control_actions import ControlledActionService
    from zf.runtime.ship import MainLock

    runtime, client, base, _ = _ready(tmp_path)
    reconcile_run_goal_completion(runtime)
    view = client.get(URL, params={"run_id": RUN}).json()
    body = {**view, "acknowledged": True, "evidence": "AC-05"}
    assert client.post(URL, json=body, headers=HEADERS).status_code == 200
    with MainLock(runtime.state_dir / "locks" / "main.lock"):
        reconcile_run_goal_completion(runtime)
    if stale:
        old = next(e for e in runtime.event_log.read_all() if e.type == "flow.goal.closed")
        runtime.event_writer.append(ZfEvent(type=old.type, correlation_id=RUN, payload={
            **old.payload, "task_map_generation": "g2", "candidate_head_commit": "e" * 40,
            "closure_fact_digest": "9" * 64}))
    reconcile_run_goal_completion(runtime)
    assert any(e.type == "run.goal.completion.rejected" for e in runtime.event_log.read_all()) == stale
    actions = ControlledActionService(runtime.state_dir, runtime.event_writer, config=runtime.config, project_root=tmp_path)
    _exec(actions, "ship-retry", {"run_id": RUN, "claim_id": "claim-recover"})
    assert (_git(tmp_path, "rev-parse", "main") == base) == stale
    reconcile_run_goal_completion(runtime)
    assert any(e.type == "run.goal.completed" for e in runtime.event_log.read_all()) != stale


def test_report_only_cannot_be_overridden_by_automatic_shipping(tmp_path):
    from zf.runtime.ship import ShipService

    runtime, _, base, _ = _ready(tmp_path, policy="report_only", auto=True)
    service = ShipService(state_dir=runtime.state_dir, project_root=tmp_path,
                          config=runtime.config, event_log=runtime.event_log)
    assert not service.ship(target_ref="candidate/recover", correlation_id=RUN).ok
    assert _git(tmp_path, "rev-parse", "main") == base


@pytest.mark.parametrize("fault", ["missing", "digest", "project", "state", "manifest", "protocols", "bound"])
def test_unavailable_light_policy_is_a_recoverable_blocker(tmp_path, fault):
    from zf.runtime.run_contract import active_run_contract_path, stable_json_sha256

    runtime, _, base, _ = _ready(tmp_path)
    contract = {
        "schema_version": "run-contract.v1", "workflow": {"kind": "prd"},
        "project": {"root": str(tmp_path), "state_dir": str(runtime.state_dir)},
    }
    if fault == "project":
        contract["project"]["root"] = str(tmp_path.parent)
    if fault == "state":
        contract["project"]["state_dir"] = str(tmp_path)
    if fault == "manifest":
        contract["workflow"]["workflow_input_manifest_ref"] = "bound.json"
    if fault == "protocols":
        contract["protocols"] = {"goal_closure": {}}
    contract["contract_digest"] = "stale" if fault == "digest" else stable_json_sha256(contract)
    if fault == "missing":
        active_run_contract_path(runtime.state_dir).unlink()
    else:
        write_run_contract(runtime.state_dir, contract)
    if fault == "bound":
        runtime.event_writer.append(ZfEvent(type="workflow.invoke.accepted", correlation_id=RUN,
            task_id="T1", payload={"workflow_run_id": RUN, "goal_id": RUN}))
    for _ in range(2):
        reconcile_run_goal_completion(runtime)
    assert _git(tmp_path, "rev-parse", "main") == base
    events = runtime.event_log.read_all()
    assert [e.payload["blockers"] for e in events if e.type == "run.goal.completion.blocked"] == [
        ["missing_delivery_policy"]
    ]
    assert not any(e.type in {"run.delivery.requested", "ship.started", "run.goal.completed"} for e in events)
