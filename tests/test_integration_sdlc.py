"""Exercise actual dispatch and delivery boundaries used by integrated work items."""

from pathlib import Path

from tests.test_project_integrations import context
from tests.test_writer_fanout_runtime import _seed_tasks, _start, _state
from zf.runtime.orchestrator_types import OrchestratorDecision


def test_respawn_during_writer_preregistration_keeps_fanout_ownership(
    tmp_path, monkeypatch
):
    state, log, transport, runtime = _state(tmp_path, include_orchestrator=True)
    _seed_tasks(state)
    runtime.config.workflow.flow_metadata = {"result_protocol": {"mode": "blocking"}}
    alive = {"dev-2": False}
    transport.is_alive = lambda name: alive.get(name, True)

    def respawn(role, **kwargs):
        alive[role.instance_id] = True
        return OrchestratorDecision(
            action="respawn", role=role.instance_id, reason="ready on the next check"
        )

    monkeypatch.setattr(runtime, "_respawn_instance", respawn)
    _start(runtime)
    assert alive["dev-2"]
    task = runtime.task_store.get("TASK-2")
    assert task.status == "blocked" and task.blocked_reason.startswith(
        "fanout_dispatch_deferred:"
    )
    runtime.run_once(events=[])
    events = log.read_all()
    assert not [
        e for e in events if e.type == "task.dispatched" and e.task_id == task.id
    ]
    (dispatch,) = [
        e
        for e in events
        if e.type == "fanout.child.dispatched" and e.payload["task_id"] == task.id
    ]
    assert dispatch.payload["operation_id"]
    assert (
        runtime.task_store.get(task.id).active_dispatch_id == dispatch.payload["run_id"]
    )


def test_only_matching_runtime_requeue_retires_the_interrupted_dispatch():
    from zf.core.events.model import ZfEvent
    from zf.runtime.attempt_handoff_reducer import reduce_attempt_handoffs

    def event(kind, **fields):
        return ZfEvent(type=kind, task_id="T-1", actor="zf-cli", payload=fields)

    old = event("task.dispatched", dispatch_id="ordinary", assignee="fix")

    def requeue(dispatch_id):
        return event(
            "task.requeued",
            source="graceful_stop_inflight_cleanup",
            from_dispatch_id=dispatch_id,
            from_status="in_progress",
            from_assignee="fix",
            to_status="backlog",
        )

    def active(*events):
        view = reduce_attempt_handoffs(list(events))
        assert not view["accepted_results"]
        return [
            a["dispatch_id"] for a in view["active_attempts"] if a["status"] == "active"
        ]

    assert active(old, requeue("")) == ["ordinary"]
    assert active(old, requeue("other")) == ["ordinary"]
    assert active(old, event("task.requeued", from_dispatch_id="ordinary")) == [
        "ordinary"
    ]
    wrong_actor = requeue("ordinary")
    wrong_actor.actor = "worker"
    wrong_holder = requeue("ordinary")
    wrong_holder.payload["from_assignee"] = "other"
    assert active(old, wrong_actor, wrong_holder) == ["ordinary"]
    assert active(old, requeue("ordinary")) == []
    new = event("task.dispatched", dispatch_id="replacement", assignee="fix")
    assert active(old, requeue("ordinary"), new, requeue("ordinary")) == ["replacement"]


def test_replay_preserves_verified_candidate_for_integrated_delivery(tmp_path):
    from tests.test_goal_completion_receipt import RUN_ID, TARGET, completion_events
    from zf.core.task.schema import Task, TaskContract, TaskExecutionBinding
    from zf.runtime.integration_tasks import verified

    _, log, _, runtime = _state(tmp_path)
    events = completion_events()
    terminal = events[-1]
    terminal.origin = "kernel"
    terminal.payload.update(
        pdd_id=RUN_ID, feature_id=RUN_ID, completed_task_ids=["TASK-1", "TASK-2"]
    )
    candidate = next(row for row in events if row.type == "candidate.ready")
    candidate.payload.update(
        completed_task_ids=["TASK-1", "TASK-2"], task_map_generation="generation-2"
    )
    candidate.origin = "kernel"
    for e in events:
        log.append(e)
    for number, generation in [(1, "generation-2"), (2, "stale"), (3, "generation-2")]:
        runtime.task_store.add(
            Task(
                id=f"TASK-{number}",
                status="in_progress",
                contract=TaskContract(
                    feature_id=RUN_ID,
                    evidence_contract={"task_map_generation": generation},
                ),
                execution_binding=TaskExecutionBinding(workflow_run_id=RUN_ID),
            )
        )
        runtime.task_store.update(f"TASK-{number}", status="done")

    from dataclasses import replace

    stale = runtime.task_store.get("TASK-1")
    runtime._settle_candidate_tasks_done(replace(terminal, origin="worker"))
    assert runtime.task_store.get("TASK-1").evidence is None
    for _ in range(2):
        runtime._settle_candidate_tasks_done(terminal)
    assert not runtime.task_store.record_terminal_verification(
        stale, commit="b" * 40, verified_at=terminal.ts
    )
    task = runtime.task_store.get("TASK-1")
    assert verified(task) and task.evidence.commit == TARGET
    assert task.evidence.verified_at == terminal.ts
    assert runtime.task_store.get("TASK-2").evidence is None
    assert runtime.task_store.get("TASK-3").evidence is None


def test_reviewed_feature_reaches_planning_with_the_exact_source_body(
    context, monkeypatch
):
    import json

    from tests.test_integration_tasks import prepare
    from zf.runtime.plan_declared_inputs import declared_plan_inputs
    from zf.runtime.workflow_delivery import _submit_payload_to_workflow_invoke
    from zf.runtime.workflow_requests import load_workflow_request

    item, ref, _, body, _ = prepare(context, monkeypatch)
    goal = context.execute(
        {
            **ref,
            "operation": "link",
            "adopt": True,
            "reviewed": True,
            "title": "Calendar",
        }
    )
    proposal = context.execute(body)
    stored = load_workflow_request(context.state, proposal["request_id"])
    manifest = json.loads(Path(stored["workflow_input_manifest_ref"]).read_text())
    refs = {**manifest["source_refs"], "source_ref": manifest["source_ref"]}
    pinned = declared_plan_inputs(
        state_dir=context.state,
        project_root=context.root,
        payload={},
        trigger={},
        source_refs=refs,
        existing=[],
    )
    assert pinned and refs["source_digest"] == pinned[0]["sha256"]
    assert refs["integration_item_digest"] == item["digest"]
    assert (
        _submit_payload_to_workflow_invoke(manifest)["feature_id"] == goal["feature_id"]
    )


def test_terminal_closes_own_anchor_and_linked_feature_only(tmp_path):
    from tests.test_goal_completion_receipt import RUN_ID, completion_events
    from zf.core.feature.schema import Feature
    from zf.core.feature.store import FeatureStore
    from zf.core.task.schema import Task, TaskContract
    from zf.runtime.workflow_anchor import mark_workflow_fanout_anchor

    state, log, _, runtime = _state(tmp_path)
    features = FeatureStore(state / "feature_list.json")
    features.add(Feature(id="F-week", title="Week view"))
    for task_id, run, feature_id in [
        ("PRD-ROOT", RUN_ID, ""),
        ("OTHER", "run-other", "F-other"),
    ]:
        root = Task(
            id=task_id, status="backlog", contract=TaskContract(feature_id=feature_id)
        )
        runtime.task_store.add(mark_workflow_fanout_anchor(root, workflow_run_id=run))
    terminal = completion_events()[-1]
    terminal.origin = "kernel"
    terminal.payload.update(
        pdd_id=RUN_ID, feature_id="F-week", completed_task_ids=["TASK-1"]
    )
    runtime.task_store.add(
        Task(
            id="TASK-1",
            status="in_progress",
            contract=TaskContract(feature_id="F-week"),
        )
    )
    from zf.core.events.model import ZfEvent

    log.append(
        ZfEvent(
            type="workflow.invoke.accepted",
            actor="zf-cli",
            task_id="PRD-ROOT",
            payload={"feature_id": "F-week", "workflow_run_id": RUN_ID},
        )
    )
    log.append(terminal)
    runtime._settle_candidate_tasks_done(terminal)
    assert runtime.task_store.get("OTHER").status == "backlog"
    assert runtime.task_store.get("PRD-ROOT").status == "done"
    assert runtime.task_store.get("TASK-1").status == "done"
    assert features.get("F-week").status == "done"
    from zf.web.projections.summaries import _features

    rows = _features(
        state, [{"id": "F-week", "title": "Internal placeholder", "status": "active"}]
    )
    assert [(f["id"], f["title"], f["status"]) for f in rows] == [
        ("F-week", "Week view", "done")
    ]


def reviewed_submission(context, root, kind):
    from tests.test_project_integrations import Fake, bind
    from zf.cli.main import main
    from zf.core.config.loader import load_config
    from zf.core.events.factory import event_log_from_project
    from zf.runtime.integration_delivery import available
    from zf.runtime.project_integrations import ProjectIntegrations

    assert (
        main(
            [
                "project",
                "init",
                "--name",
                "calendar",
                "--root",
                str(root),
                "--create",
                "--git-init",
                "--backend",
                "mock",
                "--skip-instruction-docs",
                "--no-workspace-register",
            ]
        )
        == 0
    )
    config = load_config(root / "zf.yaml")
    s = ProjectIntegrations(
        root,
        root / config.project.state_dir,
        "calendar",
        context.actor,
        config=config,
        client=Fake(),
    )
    bind(s)
    item = s.view()["items"][0]
    ref = {"key": item["key"], "digest": item["digest"]}
    route = next(r["route_id"] for r in available(config) if r["kind"] == kind)
    feature_id = ""
    if kind == "prd":
        s.execute({**ref, "operation": "override", "kind": "feat"})
        feature_id = s.execute(
            {
                **ref,
                "operation": "link",
                "adopt": True,
                "reviewed": True,
                "title": "Week view",
            }
        )["feature_id"]
    prepared = s.execute(
        {
            **ref,
            "operation": "prepare",
            "reviewed": True,
            "route": route,
            "objective": "Select a date",
            "scope": "calendar_app.py\ntests/test_calendar_app.py",
            "acceptance": "Keep the selection\nShow the dates",
            "reproducer": "Change months",
        }
    )
    s.execute(
        {
            **ref,
            "operation": "review",
            "request_id": prepared["request_id"],
            "confirmed": True,
        }
    )
    log = event_log_from_project(s.state, config=config)
    (invoke,) = [
        event for event in log.read_all() if event.type == "workflow.invoke.requested"
    ]
    return s, log, invoke, feature_id


def test_issue_uses_confirmed_scope_and_rejects_stale_requirement(context, tmp_path):
    import json
    from zf.core.events.model import ZfEvent
    from zf.core.events.writer import EventWriter
    from zf.runtime.light_flow import maybe_synthesize_light_task_map

    s, log, invoke, _ = reviewed_submission(context, tmp_path / "calendar", "issue")

    def run(entry):
        return maybe_synthesize_light_task_map(
            event=ZfEvent(type=invoke.payload["light_entry_trigger"], payload=entry),
            config=s.config,
            state_dir=s.state,
            event_writer=EventWriter(log),
            events=[],
        )

    entry = invoke.payload["light_entry_payload"]
    ready = run(entry)
    assert ready.type == "task_map.ready"
    task = json.loads((s.state / ready.payload["task_map_ref"]).read_text())["tasks"][0]
    assert task["allowed_paths"] == ["calendar_app.py", "tests/test_calendar_app.py"]
    assert task["acceptance_criteria"] == ["Keep the selection", "Show the dates"]
    assert (
        run({**entry, "requirement_spec_digest": "a" * 64}).type == "run.goal.blocked"
    )


def test_adopted_feature_survives_actual_workflow_admission(context, tmp_path):
    from tests.test_writer_fanout_runtime import _RecordingTransport
    from zf.runtime.orchestrator import Orchestrator

    s, log, invoke, feature = reviewed_submission(context, tmp_path / "calendar", "prd")
    runtime = Orchestrator(
        s.state, s.config, _RecordingTransport(), project_root=s.root
    )
    runtime.run_once(events=[invoke])
    admitted = next(e for e in log.read_all() if e.type == "workflow.invoke.accepted")
    assert admitted.payload["feature_id"] == feature
    assert admitted.payload["pdd_id"] == invoke.payload["request_id"]
    requested = next(
        e for e in log.read_all() if e.id == admitted.payload["fanout_request_event_id"]
    )
    assert requested.payload["feature_id"] == feature
