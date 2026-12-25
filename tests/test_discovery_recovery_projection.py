"""The execution graph and delivery card must agree with a rejected amendment and owner recovery."""

import hashlib
from types import SimpleNamespace

import pytest

from tests.test_main_bot_deliveries import _binding, app, feed, isolated  # noqa: F401
from zf.core.events import EventLog, ZfEvent
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.sdlc_graph import build_sdlc_graph
from zf.runtime.stage_replan_generation import escalation_generation_id
from zf.web.projections.workflow_workbench_sources import read_workbench_sources


def _events(state, fault):
    log = EventLog(state / "events.jsonl")
    stage = "prd-post-verify-discovery"

    def emit(kind, *, actor="zf-cli", origin="kernel", cause=None, **data):
        event = ZfEvent(type=kind, actor=actor, origin=origin, causation_id=cause, task_id="T1",
                        correlation_id="run", payload={"workflow_run_id": "run", **data})
        log.append(event)
        return event

    def operation(key):
        fields = dict(operation_id=key, task_id="T1", operation_type="fanout_reader_child",
                      parent_stage_id=stage, role_instance="flow-discovery", task_map_generation="base",
                      request_hash="hash-" + key, active_attempt_id="attempt-" + key)
        for phase in ("requested", "started"):
            emit("workflow.operation." + phase, **fields)
        return fields

    def plan(name, title):
        path = state / "artifacts" / (name + ".json")
        path.parent.mkdir(exist_ok=True)
        path.write_text('{"tasks":[{"task_id":"T1","title":"' + title + '"}]}')
        return dict(task_map_ref="artifacts/" + path.name, task_map_generation=name,
                    task_map_digest=hashlib.sha256(path.read_bytes()).hexdigest())

    emit("workflow.invoke.accepted", origin_binding=_binding("orders"))
    emit("task_map.admitted", **plan("base", "Current"))
    emit("task.done.accepted")
    old = operation("first")
    emit("fanout.child.dispatched", fanout_id="first-group", stage_id=stage, child_id="flow",
         attempt_id="attempt-first", target_commit="abc", **old)
    emit("workflow.operation.failed", reason="metrics gap", **old)
    candidate = dict(candidate_head_commit="abc", task_map_generation="base")
    finding = emit("flow.discovery.failed", stage_id=stage, fanout_id="first-group", **candidate)
    gap = emit("flow.gap_plan.ready", source="flow_discovery_bridge", cause=finding.id,
               source_event_id="wrong" if fault == "finding" else finding.id, **candidate)
    ready = emit("task_map.ready", **plan("delta", "Unadmitted"), gap_event_type=gap.type, source="gap_plan_bridge",
                 resume_scope="gap_tasks_only", source_event_id=gap.id, candidate_head_commit="abc",
                 amend_of="artifacts/base.json", supersedes_task_map_generation="other" if fault == "parent" else "base")
    emit("plan.artifact_package.rejected", cause=ready.id, mode="blocking", source_event_id=ready.id,
         task_map_generation="other" if fault == "generation" else "delta",
         origin="worker" if fault == "untrusted" else "kernel",
         workflow_run_id="foreign" if fault == "run" else "run")
    failure = emit("flow.discovery.failed", cause=ready.id, trigger_event_id=ready.id, stage_id=stage,
                   failure_scope="plan_admission", resume_scope="gap_tasks_only", gap_event_type=gap.type)
    cap = emit("human.escalate", actor="orchestrator", origin="", source_event_id=failure.id,
               failure_class="stage_replan_cap_exhausted", allowed_actions=["start_new_generation"])
    action = "stage-replan-new-generation"
    owner = emit("web.action.requested", actor="web", action=action, request={
        "workflow_run_id": "run", "escalation_event_id": cap.id, "approval_ref": "approval"})
    generation = dict(stage_replan_generation=escalation_generation_id("run", cap.id),
                      stage_replan_generation_source_event_id=cap.id)
    goal = emit("run.goal.updated", actor="web", cause=owner.id, reason="authorized_stage_replan_new_generation",
                source_failure_event_id=failure.id, status="active", approval_ref="approval", **generation)
    retry = emit("flow.discovery.requested", origin="", cause=owner.id, rework_of=ready.id, rework_attempt=1,
                 operator_authorized=True, operator_authorization_ref="approval", source_event_id=gap.id,
                 **candidate, **generation)
    emit("runtime.action.completed", actor="web", action=action, run_id="run", status="applied",
         escalation_event_id=cap.id, source_failure_event_id=failure.id, stage_trigger_event_id=retry.id,
         run_goal_update_event_id=goal.id, cause="other" if fault == "receipt" else retry.id, **generation)
    if fault != "undispatched":
        emit("fanout.child.dispatched", fanout_id="second-group", stage_id=stage, child_id="flow",
             attempt_id="attempt-next", target_commit="def" if fault == "commit" else "abc",
             cause=retry.id, rework_attempt=1, rework_of=ready.id, **generation, **operation("next"))
    return log.read_all()


@pytest.mark.parametrize("fault", ["", "untrusted", "generation", "run", "receipt", "finding", "undispatched", "commit", "parent"])
def test_only_bound_recovery_updates_delivery(tmp_path, fault):
    (tmp_path / "kanban.json").write_text("[]")
    web = app(tmp_path)
    _events(tmp_path, fault)
    row, = feed(web)["items"]
    assert (row["status"], row["operation_id"]) == (("blocked", "first") if fault else ("running", "next"))
    assert any(step["state"] == "failed" for step in row["history"])


@pytest.mark.parametrize("fault", ["", "untrusted", "generation", "run", "parent"])
def test_rejected_gap_preserves_execution_graph_and_plan_history(tmp_path, fault):
    TaskStore(tmp_path / "kanban.json").add(Task(id="T1", title="Current", status="done"))
    events = _events(tmp_path, fault)
    context = SimpleNamespace(state_dir=tmp_path, project_root=tmp_path.parent)
    detail = {"result": {"request_id": "R", "run_id": "run"}}

    def graph(as_of=0):
        inputs = read_workbench_sources(context, detail, all_events=events, as_of=as_of)
        result = build_sdlc_graph(inputs)
        assert len(result["versions"]) == 2
        return next(n for n in result["nodes"] if n["id"] == "task:T1")

    before = next(i for i, e in enumerate(events) if e.type == "plan.artifact_package.rejected")
    assert graph(before)["status"] == "draft"
    node = graph()
    assert node["status"] == ("draft" if fault else "done")
    assert node["data"]["planned"]["title"] == ("Unadmitted" if fault else "Current")
