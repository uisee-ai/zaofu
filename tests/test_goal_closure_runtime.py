from __future__ import annotations

from types import SimpleNamespace

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime.goal_closure_runtime import process_goal_closure_result
from zf.runtime.terminal_events import is_successful_run_terminal


def _result(verdict: str, action: str) -> dict:
    status = {"passed": "closed", "rejected": "open", "blocked": "blocked"}[verdict]
    return {
        "schema_version": "goal-closure-result.v1",
        "workflow_run_id": "run-1",
        "goal_id": "GOAL-1",
        "flow_kind": "refactor",
        "task_map_generation": "generation-1",
        "target_commit": "a" * 40,
        "objective_ref": "docs/objective.md",
        "goal_claim_set_ref": "goal-closure/claim-sets/claims.json",
        "goal_claim_set_digest": "b" * 64,
        "planning_result_ref": "artifacts/task-map.json",
        "candidate_ref": "candidate/GOAL-1",
        "closure_fact_ref": "goal-closure/facts/fact.json",
        "closure_fact_digest": "c" * 64,
        "input_result_refs": ["call-results/verify.json"],
        "goal_coverage": [{
            "goal_claim_id": "GOAL-AC-1",
            "status": status,
            "supporting_result_refs": (
                ["call-results/verify.json"] if status == "closed" else []
            ),
        }],
        "open_gap_refs": ["gaps/GAP-1.json"] if verdict == "rejected" else [],
        "verdict": verdict,
        "recommended_action": action,
        "summary": "goal closure synthesis",
    }


def _runtime(tmp_path):  # noqa: ANN001
    log = EventLog(tmp_path / "events.jsonl")
    return SimpleNamespace(
        event_log=log,
        event_writer=EventWriter(log),
        config=SimpleNamespace(goal=SimpleNamespace(enabled=False)),
    )


def _source(verdict: str, action: str) -> ZfEvent:
    return ZfEvent(
        id=f"closure-{verdict}",
        type="goal.closure.synthesized",
        correlation_id="run-1",
        payload={
            "workflow_run_id": "run-1",
            "goal_id": "GOAL-1",
            "pdd_id": "GOAL-1",
            "feature_id": "GOAL-1",
            "goal_closure_result": _result(verdict, action),
            "admitted_call_result_ref": {
                "ref": "call-results/judge.json",
                "sha256": "d" * 64,
            },
        },
    )


def test_rejected_result_routes_once_and_projects_legacy_only(tmp_path) -> None:  # noqa: ANN001
    runtime = _runtime(tmp_path)
    source = _source("rejected", "gap_plan")
    runtime.event_log.append(source)

    process_goal_closure_result(runtime, source)
    process_goal_closure_result(runtime, source)

    events = runtime.event_log.read_all()
    types = [event.type for event in events]
    assert types.count("goal.closure.rejected") == 1
    assert types.count("orchestrator.replan_requested") == 1
    assert types.count("judge.failed") == 1
    assert types.count("goal.closure.compat.projected") == 1


def test_passed_compat_projection_is_not_run_terminal(tmp_path) -> None:  # noqa: ANN001
    runtime = _runtime(tmp_path)
    source = _source("passed", "complete")
    runtime.event_log.append(source)

    process_goal_closure_result(runtime, source)

    compat = next(
        event for event in runtime.event_log.read_all()
        if event.type == "judge.passed"
    )
    assert compat.payload["authority"] == "compat_projection"
    assert is_successful_run_terminal(compat) is False
    assert not any(
        event.type == "run.goal.completed"
        for event in runtime.event_log.read_all()
    )


def test_blocked_result_routes_to_run_manager_attention(tmp_path) -> None:  # noqa: ANN001
    runtime = _runtime(tmp_path)
    source = _source("blocked", "human")
    runtime.event_log.append(source)

    process_goal_closure_result(runtime, source)

    attention = next(
        event for event in runtime.event_log.read_all()
        if event.type == "runtime.attention.needed"
    )
    assert attention.payload["owner_route"] == "run_manager"
    assert attention.payload["human_action_required"] is True


def test_light_judge_gap_retries_only_the_verified_task_once(tmp_path):
    from copy import deepcopy

    from zf.runtime.candidate_rework import plan_candidate_rework
    from zf.runtime.goal_task_verify_evidence import light_review_candidate

    runtime = _runtime(tmp_path)
    runtime.event_writer = EventWriter(runtime.event_log, default_origin="kernel")
    config = SimpleNamespace(workflow=SimpleNamespace(flow_metadata={"topology": "light", "flow_kind": "issue"}))
    source = _source("rejected", "gap_plan")
    source.origin = "kernel"
    source.payload["flow_kind"] = "issue"
    result = source.payload["goal_closure_result"]
    result.update(flow_kind="issue", summary="Add the missing before and after regression cases.")
    common = {"workflow_run_id": "run-1", "flow_kind": "issue", "pdd_id": "GOAL-1"}

    def emit(kind, **fields):
        return runtime.event_writer.append(ZfEvent(type=kind, actor="zf-cli", origin="kernel",
                                                   correlation_id="run-1", payload={**common, **fields}))

    plan = emit("task_map.ready", source="light_flow_kernel", task_map_ref="map.json")
    emit("plan.artifact_package.admitted", package_slot="execution_plan", source_event_id=plan.id,
         package_digest="pkg", task_map_generation="generation-1")
    pins = {k: result[k] for k in ("candidate_ref", "target_commit", "task_map_generation",
                                    "goal_claim_set_digest", "closure_fact_digest")}
    target = result["target_commit"]
    candidate = emit("candidate.ready", **pins, plan_artifact_package_digest="pkg",
                     commit=target, candidate_head_commit=target, status="completed", completed_task_ids=["T"])
    batch = {"candidate_event_id": candidate.id}
    emit("flow.goal.closed", **pins, judge_batch_admissions=batch)
    runtime.event_log.append(source)
    process_goal_closure_result(runtime, source)
    events = runtime.event_log.read_all()
    rejection = next(e for e in events if e.type == "goal.closure.rejected")
    retry, = plan_candidate_rework(events, config=config)
    assert (retry.source_event_id, retry.failed_task_ids, retry.feedback) == (rejection.id, ("T",), (result["summary"],))
    assert retry.action == "retrigger" and retry.attempt == 1
    assert plan_candidate_rework(events, config=config, max_attempts=0)[0].action == "escalate"
    for kind, key, value in (("candidate.ready", "completed_task_ids", ["T", "U"]),
                             ("flow.goal.closed", "closure_fact_digest", "other"),
                             ("goal.closure.rejected", "source_event_id", "wrong"),
                             ("goal.closure.synthesized", "admitted_call_result_ref", {}),
                             ("goal.closure.rejected", "task_map_generation", "old")):
        altered = deepcopy(events)
        next(e for e in altered if e.type == kind).payload[key] = value
        assert not plan_candidate_rework(altered, config=config)
    hold = ZfEvent(type="goal.closure.blocked", origin="kernel", payload=common)
    assert not plan_candidate_rework([*events, hold], config=config)
    prior = ZfEvent(type="task_map.ready", origin="kernel", payload={
        **common, "rework_of": "older-gap", "rework_source": rejection.type, "rework_attempt": 1,
    })
    config.goal = SimpleNamespace(rework_fingerprint=True)
    assert plan_candidate_rework([prior, *events], config=config, max_attempts=1)[0].action == "escalate"
    config.workflow.admission_replan = SimpleNamespace(enabled=True, resynth_trigger="issue.replan")
    assert not plan_candidate_rework(events, config=config)
    config.workflow.admission_replan.enabled = False
    replay = emit("task_map.ready", source="run_manager_candidate_rework", task_map_ref="map.json",
                  rework_of=rejection.id, rework_attempt=1, rework_source=rejection.type,
                  plan_artifact_package_digest="pkg", task_map_generation="generation-1")
    replay.causation_id = rejection.id
    assert not plan_candidate_rework([*events, replay], config=config)
    assert not light_review_candidate([*events, replay], batch, "run-1", "generation-1", target)
    fresh = deepcopy(candidate)
    fresh.id = "new-candidate"
    fresh.payload.update(commit="f" * 40, candidate_head_commit="f" * 40)
    assert light_review_candidate([*events, replay, fresh], {"candidate_event_id": fresh.id},
                                  "run-1", "generation-1", "f" * 40) is fresh
