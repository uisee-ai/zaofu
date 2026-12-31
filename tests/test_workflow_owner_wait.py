"""Visibility and orphan clocks for owner holds without an executable recovery action."""

from types import SimpleNamespace
import json

import pytest

from tests.test_orphan_timeout import config, state_dir, transport
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.task.schema import Task
from zf.runtime.candidate_anchor_owner_wait import CandidateAnchorWaits
from zf.runtime.operator_inbox import build_operator_inbox
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.workflow_activity import project_workflow_activity
from zf.runtime.workflow_origin import build_workflow_origin_binding
from zf.runtime.workflow_owner_wait import owner_waits
from zf.web.project_command_tools import ProjectCommandTools


def event(kind, key, *, task=None, actor="zf-cli", origin="kernel", cause=None, run="R", **payload):
    return ZfEvent(type=kind, id=key, actor=actor, origin=origin, task_id=task, causation_id=cause,
                   correlation_id=run, payload={"workflow_run_id": run, **payload})


def start():
    return event("workflow.invoke.accepted", "invoke", request_id="req", task="parent",
                 origin_binding=build_workflow_origin_binding(
                     source="workflow-submit", project_id="default",
                     conversation_id="kanban-agent:default", thread_key="orders"))


def history():
    binding = dict(fanout_id="scan", task_map_generation="rev", stage_id="discovery", pdd_id="parent")
    return [
        start(), event("task.pipeline.generation.admitted", "admit", task_map_generation="rev"),
        event("fanout.child.dispatched", "dispatch", task="assembly", operation_id="op", **binding),
        event("fanout.aggregate.completed", "aggregate", status="failed", **binding),
        event("flow.discovery.failed", "failure", cause="aggregate", status="failed", **binding),
        event("task.attempt.failed", "attempt", task="assembly", operation_id="op"),
        event("human.escalate", "hold", task="parent", actor="orchestrator", origin="",
              cause="failure", source_event_id="failure", reason="Check the offline evidence"),
    ]


def test_runtime_hold_remains_distinct_from_inbox_approval(tmp_path):
    events = history()
    inbox = build_operator_inbox(tmp_path, iter(events))
    assert not inbox["pending"]
    assert inbox["workflow_waits"] == project_workflow_activity(events, "R")[0]["owner_waits"]
    assert project_workflow_activity(events, "R")[0]["phase"] == "waiting_human"
    assert owner_waits(events, run_id="other") == []
    row, = inbox["workflow_waits"]
    assert row["reason"] == "Check the offline evidence" and row["request_id"] == "req"
    assert row["next_step"] == "review_blocker" and "actions" not in row and "decision_token" not in row
    assert not owner_waits([*events, event("run.cancelled", "cancel")])


def test_main_agent_reads_rejection_only_for_accepted_thread(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    log = EventLog(state / "events.jsonl")
    writer = EventWriter(log)
    for e in [start(), event("human.escalate", "host", actor="run-manager", blocking_scope="verification",
                             reason="Unresolved probe", decision_token="opaque-token"),
              event("plan.rejected", "rejected", actor="operator", reason="Map due.minute", plan_id="plan")]:
        writer.append(e)
    before = len(log.read_all_readonly())

    def query(thread, project):
        tools = ProjectCommandTools(tmp_path, state, SimpleNamespace(profile="read_only"), thread,
                                    project_id=project, project_root=tmp_path)
        assert any(spec["name"] == "workflow_status" for spec in tools.specs())
        assert not tools.execute("workflow_status", {"thread": "orders"})[0]
        ok, data = tools.execute("workflow_status", {})
        assert ok and "opaque-token" not in data, data
        return json.loads(data)["runs"]

    row, = query("orders", "default")
    assert row["last_plan_rejection"]["reason"] == "Map due.minute"
    assert row["holds"][0]["owner"] == "run_manager"
    assert row["holds"][0]["next_step"] == "inspect_evidence"
    assert not query("elsewhere", "default") and not query("orders", "other")
    assert len(log.read_all_readonly()) == before


@pytest.mark.parametrize("mutation", [
    "stale", "side", "forged", "redispatched", "unbound", "other_op", "cancelled", "wrong_stage", "reordered",
])
def test_orphan_wait_cannot_mask_lost_workers(mutation):
    events = history()
    if mutation == "stale":
        events.append(event("task.pipeline.generation.admitted", "new", task_map_generation="rev2"))
    elif mutation == "cancelled":
        events.append(event("run.cancelled", "closed"))
    elif mutation == "wrong_stage":
        events[2].payload["stage_id"] = "unrelated"
    elif mutation == "reordered":
        events[3], events[4] = events[4], events[3]
    elif mutation == "side":
        events[-1].payload["blocking_scope"] = "side"
    elif mutation == "forged":
        events[-2].origin = "worker"
    elif mutation == "redispatched":
        events.append(event("task.dispatched", "new", task="assembly"))
    elif mutation == "unbound":
        events[-1].payload["source_event_id"] = "other"
    else:
        events[-2].payload["operation_id"] = "other"
    assert not CandidateAnchorWaits(events).discovery_holds("R", "assembly")


def test_assigned_discovery_wait_has_an_independent_orphan_clock(state_dir, config, transport):
    config.runtime.run_manager.resident_agent.enabled = False
    runtime = Orchestrator(state_dir, config, transport)
    runtime.task_store.add(Task(id="assembly", title="assembly", status="in_progress", assigned_to="dev-lane-0"))
    events = history()
    for e in events:
        runtime.event_log.append(e)
    assert CandidateAnchorWaits(events).discovery_holds("R", "assembly")
    assert not CandidateAnchorWaits(events).discovery_holds("R", "other")
    assert not CandidateAnchorWaits(events).discovery_holds("elsewhere", "assembly")
    runtime._dispatch_epoch["assembly"] = 1
    now = 2000
    runtime._now = lambda: now
    runtime._check_orphaned_tasks()
    assert runtime._orphan_owner_waits == {"assembly"}
    runtime.event_log.append(event("run.manager.human_decision.applied", "resolved", decision_token="failure"))
    now += 3600
    runtime._check_orphaned_tasks()
    assert not runtime._orphan_owner_waits
    assert runtime._dispatch_epoch["assembly"] == now
    now += 1801
    runtime._check_orphaned_tasks()
    assert [e.task_id for e in runtime.event_log.read_all() if e.type == "task.orphaned"] == ["assembly"]


def test_owner_notices_use_only_their_admitted_context(tmp_path):
    from zf.web.projections import read_model

    failed = event("prd.plan.failed", "plan", pdd_id="parent", status="failed",
                   failure_kind="infra", resume_scope="candidate_diagnosis_only",
                   findings=[{"message": "Missing receipt for the approved capture"}])
    gate = event("human.escalate", "need", task="parent", actor="orchestrator", cause="plan",
                 source_event_id="plan", reason="Repair infrastructure")
    admitted = event("orchestrator.semantic.decision.admitted", "choice", cause="source",
                     decision="escalate", status="admitted", summary="Owner must supply the missing field mapping")
    decision = event("human.escalate", "other", cause="source", reason="Decision needed")
    events = [start(), failed, gate, admitted, decision]
    holds = owner_waits(events)
    log = EventLog(tmp_path / "events.jsonl")
    for row in events:
        log.append(row)
    assert read_model.operator_inbox(tmp_path)["workflow_waits"] == holds
    assert [row["reason"] for row in holds] == [
        "Missing receipt for the approved capture", "Owner must supply the missing field mapping",
    ]
    assert holds[0]["next_step"] == "inspect_evidence"
    failed.payload["resume_scope"] = "failed_children_only"
    failed.payload["findings"] = [{"message": "Confirm the pending field mapping"}]
    task_hold, = owner_waits([start(), failed, gate])
    assert task_hold["reason"] == "Confirm the pending field mapping" and task_hold["next_step"] == "review_blocker"
    failed.payload["pdd_id"] = "unrelated"
    admitted.payload["workflow_run_id"] = "another"
    assert [row["reason"] for row in owner_waits([start(), failed, gate, admitted, decision])] == [
        "Repair infrastructure", "Decision needed",
    ]
    failed.payload["pdd_id"] = "parent"
    admitted.payload["workflow_run_id"] = "R"
    failed.origin = admitted.origin = "worker"
    assert [row["reason"] for row in owner_waits([start(), failed, gate, admitted, decision])] == [
        "Repair infrastructure", "Decision needed",
    ]


def test_final_judge_hold_has_one_read_only_route_in_all_projections(tmp_path):
    from zf.web.projections import read_model

    binding = dict(target_commit="abc", task_map_generation="g1", pdd_id="parent")
    hold = event("goal.closure.blocked", "hold", recommended_action="human",
                 summary="Check browser receipts", **binding)
    alert = event("runtime.attention.needed", "alert", cause="hold", human_action_required=True,
                  failure_class="goal_closure_blocked", owner_route="run_manager", **binding)
    rows = [start(), hold, alert, alert]
    inbox = build_operator_inbox(tmp_path, rows)
    assert inbox["summary"]["workflow_waits"] == 1
    assert not inbox["pending"]
    wait, = inbox["workflow_waits"]
    assert wait["request_id"] == "req" and wait["event_id"] == "alert"
    assert wait["reason"] == "Check browser receipts" and wait["next_step"] == "inspect_evidence"
    assert "decision_token" not in wait and "actions" not in wait
    activity, _ = project_workflow_activity(rows, "R")
    assert activity["phase"] == "waiting_human" and activity["owner_waits"] == [wait]
    log = EventLog(tmp_path / "events.jsonl")
    for row in rows[:-1]:
        log.append(row)
    assert read_model.operator_inbox(tmp_path)["workflow_waits"] == [wait]
    for kind in ("run.cancelled", "flow.goal.closed", "goal.closure.superseded",
                 "goal.closure.synthesized", "task_map.ready"):
        assert not owner_waits([*rows, event(kind, "new")])
    assert not owner_waits([start(), alert])
    assert not owner_waits([hold, alert])
    alert.payload["target_commit"] = "other"
    assert not owner_waits(rows)
    alert.payload.update(target_commit="abc", human_action_required=False)
    assert not owner_waits(rows)
    alert.payload["human_action_required"] = True
    alert.origin = "worker"
    assert not owner_waits(rows)
