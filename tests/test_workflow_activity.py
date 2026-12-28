"""The latest Task Map can describe just one lane of a running workflow."""

import pytest

from tests.test_main_bot_deliveries import feed, isolated  # noqa: F401
from tests.test_main_bot_recovery import app, bind
from tests.test_workflow_workbench_cache import submit, url
from tests.test_workflow_preview_review import setup  # noqa: F401
from zf.core.events import EventLog, EventWriter
from zf.runtime.long_run_truth import project_long_run_truth
from zf.runtime.workflow_activity import project_workflow_activity


def _admit(writer, generation, *tasks, run="run"):
    return writer.emit("task.pipeline.generation.admitted", payload={
        "workflow_run_id": run, "schema_version": "task-pipeline-generation.v1",
        "task_map_generation": generation, "task_map_ref": f"artifacts/{generation}/task_map.json",
        "task_ids": list(tasks),
    })


def _stage(writer, task, generation, key, *phases, stage="impl", attempt=1, run="run"):
    for phase in phases:
        writer.emit("workflow.operation." + phase, task_id=task, payload={
            "workflow_run_id": run, "task_id": task, "operation_id": key,
            "task_map_generation": generation, "operation_type": "task-stage" if stage else "fanout_writer_child",
            "task_pipeline_stage": stage, "operation_generation": attempt, "parent_stage_id": "impl",
            "active_attempt_id": key + "-attempt", "role_instance": key, "request_hash": "hash-" + key,
        })


def _partial_replan(writer):
    _admit(writer, "G1", "A", "B")
    _stage(writer, "A", "G1", "previous", "requested", "started", "failed")
    _stage(writer, "B", "G1", "parallel", "requested", "started")
    writer.emit("task.superseded", task_id="A", correlation_id="run", payload={
        "workflow_run_id": "run", "source": "writer_task_map_adoption", "status": "cancelled",
        "superseded_by_task_map_ref": "artifacts/G2/task_map.json", "superseded_task_ids": ["A"],
    })
    _admit(writer, "G2", "A2")
    _stage(writer, "A2", "G2", "repair", "requested", "started", stage="verify")


def test_partial_replan_keeps_independent_task_in_main_agent_and_long_run(tmp_path, isolated):
    state = tmp_path / "runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    writer = EventWriter(EventLog(state / "events.jsonl"), default_origin="kernel")
    bind(writer)
    writer.emit("run.started", payload={"workflow_run_id": "run"})
    _partial_replan(writer)
    web = app(state)
    item, = feed(web)["items"]
    activity = item["activity"]
    assert set(activity["active_operation_ids"]) == {"parallel", "repair"}
    assert set(item["active_roles"]) == {"parallel", "repair"}
    assert not activity["blocked_operation_ids"]
    assert activity["task_map_generation"] == "G2"
    assert project_long_run_truth(writer.event_log.read_all())["current"]["activity"] == activity


def test_partial_replan_graph_replays_each_cursor_and_keeps_a_real_stop(setup):
    client, service, binding = setup
    submit(service, binding, run="run")
    writer = EventWriter(EventLog(service.state_dir / "events.jsonl"), default_origin="kernel")
    request = {"workflow_run_id": "run", "request_id": binding["request_id"]}
    writer.emit("workflow.invoke.accepted", payload=request)
    _partial_replan(writer)
    parallel = len(writer.event_log.read_all())
    _stage(writer, "A2", "G2", "repair", "settled", stage="verify")
    _stage(writer, "B", "G1", "parallel", "settled")
    _stage(writer, "B", "G1", "check", "requested", "started", stage="verify")
    writer.emit("run.manager.action.planned", actor="run-manager", payload={
        "workflow_run_id": "run", "action": "orchestrator-rework-triage", "recovery_case_id": "case",
    })
    before_stop = len(writer.event_log.read_all())
    assert client.get(url(binding).removesuffix("/graph")).json()["lifecycle"]["execution_phase"] == "running"
    writer.emit("run.goal.blocked", payload={**request, "reason": "workflow_budget_exceeded:usd"})
    for suffix in ("", "/structure"):
        path = url(binding) + suffix
        live = client.get(path).json()["scope"]["activity"]
        assert live["phase"] == "blocked" and not live["active_operation_ids"]
        for cursor, expected in [(parallel, {"parallel", "repair"}), (before_stop, {"check"})]:
            for _ in range(2):
                past = client.get(path, params={"as_of": cursor}).json()["scope"]["activity"]
                assert past["phase"] == "running" and set(past["active_operation_ids"]) == expected
                assert not past["blocked_operation_ids"]


def test_each_task_uses_its_own_latest_admission_only(tmp_path):
    log = EventLog(tmp_path / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")
    writer.emit("run.admission.admitted", payload={"workflow_run_id": "run"})
    _admit(writer, "G1", "A", "B", "C")
    _stage(writer, "A", "G1", "old", "requested", "started", attempt=5)
    _stage(writer, "B", "G1", "old-check", "requested", "started", stage="verify")
    _stage(writer, "B", "G1", "check", "requested", "started", stage="verify", attempt=2)
    _stage(writer, "C", "G1", "broken", "requested", "started", "failed")
    _stage(writer, "B", "G1", "fanout", "requested", "started", stage="")
    _admit(writer, "G2", "A")
    _stage(writer, "A", "G2", "new", "requested", "started")
    _admit(writer, "G3", "D")
    _admit(writer, "foreign", "B", run="other")
    _admit(EventWriter(log, default_origin="worker"), "forged", "B")
    _stage(writer, "B", "G3", "wrong-map", "requested", "started", stage="verify", attempt=3)
    _stage(writer, "B", "G1", "foreign", "requested", "started", run="other")
    _stage(writer, "B", "G1", "old-check", "failed", stage="verify")
    activity, _ = project_workflow_activity(log.read_all(), "run")
    assert set(activity["active_operation_ids"]) == {"check", "new"}
    assert activity["blocked_operation_ids"] == ["broken"]
    assert activity["task_map_generation"] == "G3"
    _admit(writer, "full", "A", "B", "C", "D")
    assert project_workflow_activity(log.read_all(), "run")[0]["phase"] == "waiting"


@pytest.mark.parametrize("terminal", ["task.done", "task.cancelled", "legacy"])
def test_partial_admission_does_not_revive_finished_or_unscoped_work(tmp_path, terminal):
    log = EventLog(tmp_path / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")
    writer.emit("run.admission.admitted", payload={"workflow_run_id": "run"})
    _admit(writer, "G1", "A")
    _stage(writer, "A", "G1", "before", "requested", "started")
    if terminal == "legacy":
        writer.emit("task.pipeline.generation.admitted", payload={"workflow_run_id": "run", "task_map_generation": "all"})
    else:
        writer.emit(terminal, task_id="A", payload={"workflow_run_id": "run", "task_map_generation": "G1"})
    _admit(writer, "G2", "B")
    activity, _ = project_workflow_activity(log.read_all(), "run")
    assert activity["phase"] == "waiting" and not activity["active_operation_ids"]


def test_superseded_attempt_does_not_hide_a_later_admission_or_revive_an_older_attempt(tmp_path):
    log = EventLog(tmp_path / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")
    writer.emit("run.admission.admitted", payload={"workflow_run_id": "run"})
    _admit(writer, "G1", "A")
    _stage(writer, "A", "G1", "old", "requested", "started")
    _stage(writer, "A", "G1", "latest", "requested", "started", attempt=2)
    _admit(writer, "G2", "B")
    superseded = {"workflow_run_id": "run", "operation_id": "latest", "attempt_id": "latest-attempt"}
    writer.emit("task.attempt.superseded", task_id="A", payload={**superseded, "attempt_id": "wrong"})
    assert project_workflow_activity(log.read_all(), "run")[0]["active_operation_ids"] == ["latest"]
    writer.emit("task.attempt.superseded", task_id="A", payload=superseded)
    assert project_workflow_activity(log.read_all(), "run")[0]["phase"] == "waiting"
    _admit(writer, "G3", "A")
    _stage(writer, "A", "G3", "resumed", "requested", "started")
    writer.emit("task.done", task_id="A", payload={"workflow_run_id": "run", "task_map_generation": "G1"})
    _admit(writer, "G4", "B")
    assert project_workflow_activity(log.read_all(), "run")[0]["active_operation_ids"] == ["resumed"]


def test_diagnosis_receipt_keeps_case_open_without_counting_active_work(tmp_path):
    from zf.runtime.recovery_case import build_recovery_case_projection

    log = EventLog(tmp_path / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")
    writer.emit("run.admission.admitted", payload={"workflow_run_id": "run"})
    case = {"workflow_run_id": "run", "recovery_case_id": "case"}
    receipt = {**case, "action": "resident-agent-reprompt", "request_kind": "recovery_diagnosis"}
    writer.emit("run.manager.action.effect.pending", payload=receipt)
    pending = log.read_all()
    assert project_workflow_activity(pending, "run")[0]["recovery_case_ids"] == ["case"]
    writer.emit("run.manager.action.effect.passed", payload={**receipt, "workflow_run_id": "other"})
    EventWriter(log, default_origin="worker").emit("run.manager.action.effect.passed", payload=receipt)
    assert project_workflow_activity(log.read_all(), "run")[0]["phase"] == "recovering"
    writer.emit("run.manager.action.effect.passed", payload=receipt)
    writer.emit("task.progress", payload=case)
    events = log.read_all()
    assert build_recovery_case_projection(events)["cases"][0]["status"] == "diagnosing"
    current = project_workflow_activity(events, "run")[0]
    assert current["recovery_case_ids"] == []
    assert current["phase"] == "waiting"
    _stage(writer, "A", "", "broken", "requested", "started", "failed")
    assert project_workflow_activity(log.read_all(), "run")[0]["phase"] == "blocked"
    writer.emit("autoresearch.loop.started", payload={**case, "recovery_case_id": "live"})
    assert project_workflow_activity(log.read_all(), "run")[0]["recovery_case_ids"] == ["live"]
    writer.emit("autoresearch.loop.started", payload=case)
    assert project_workflow_activity(log.read_all(), "run")[0]["recovery_case_ids"] == ["case", "live"]
    writer.emit("run.manager.action.planned", payload=case)
    assert project_workflow_activity(log.read_all(), "run")[0]["phase"] == "recovering"


def test_graph_replays_only_current_diagnosis_work(setup):
    client, service, binding = setup
    submit(service, binding, run="run")
    writer = EventWriter(EventLog(service.state_dir / "events.jsonl"), default_origin="kernel")
    request = {"workflow_run_id": "run", "request_id": binding["request_id"]}
    writer.emit("workflow.invoke.accepted", payload=request)
    case = {**request, "action": "resident-agent-reprompt", "request_kind": "recovery_diagnosis"}
    for index in range(7):
        row = {**case, "recovery_case_id": f"previous-{index}"}
        writer.emit("run.manager.action.effect.pending", payload=row)
        writer.emit("run.manager.action.effect.passed", payload=row)
    current = {**case, "recovery_case_id": "inquiry"}
    writer.emit("run.manager.action.effect.pending", payload=current)
    cursor = len(writer.event_log.read_all())
    writer.emit("run.manager.action.effect.passed", payload=current)
    for suffix in ("", "/structure"):
        path = url(binding) + suffix
        for _ in range(2):
            past = client.get(path, params={"as_of": cursor}).json()["scope"]["activity"]
            assert past["recovery_case_ids"] == ["inquiry"] and past["phase"] == "recovering"
            live = client.get(path).json()["scope"]["activity"]
            assert live["recovery_case_ids"] == [] and live["phase"] == "waiting"
