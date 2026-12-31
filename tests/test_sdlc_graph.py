from copy import deepcopy
import pytest

from zf.core.events.model import ZfEvent
from zf.core.task.schema import Task, TaskExecutionBinding
from zf.runtime.sdlc_graph import build_sdlc_graph
from zf.runtime.sdlc_graph_timeline import build_timeline
from zf.web.projections.workflow_workbench_sources import scope_events
from tests.test_workflow_preview_review import setup  # noqa: F401


def sources(**changes):
    value = {"scope": {"request_id": "r", "run_id": "run-a", "revision": 1,
                       "historical": False, "source_seq": 0},
             "request": {"confirmed": True}, "requirement": {"objective": "Build a product"},
             "compiled": {"nodes": [{"node_id": "stage:build", "stage_id": "build", "label": "Build"}], "edges": []},
             "events": [], "tasks": {}, "plans": [], "versions": [], "diagnostics": []}
    return {**value, **changes}


def test_scope_excludes_foreign_run_even_with_reused_task_and_causation():
    tasks = [Task(id="T1", title="A", execution_binding=TaskExecutionBinding(workflow_run_id="run-a")),
             Task(id="T2", title="B", execution_binding=TaskExecutionBinding(workflow_run_id="run-b"))]
    first = ZfEvent(id="e1", type="run.started", payload={"workflow_run_id": "run-a"})
    child = ZfEvent(id="e2", type="fanout.started", causation_id="e1")
    events = [first, child, ZfEvent(id="e3", type="verify.passed", task_id="T2", causation_id="e1"),
              ZfEvent(id="e4", type="verify.passed", task_id="T1", payload={"workflow_run_id": "run-b"}),
              ZfEvent(id="e5", type="unrelated", payload={"request_id": "other"}, causation_id="e2"),
              ZfEvent(id="e6", type="task.dispatched", task_id="T1")]
    assert [e.id for _, e in scope_events(events, request_id="r", run_id="run-a", tasks=tasks)] == ["e1", "e2", "e6"]


def test_later_task_rebinding_does_not_erase_explicit_historical_run_events():
    task = Task(id="T1", title="Reused", execution_binding=TaskExecutionBinding(workflow_run_id="run-b"))
    events = [ZfEvent(id="old", type="task.dispatched", task_id="T1", payload={"workflow_run_id": "run-a"}),
              ZfEvent(id="receipt", type="verify.passed", task_id="T1", correlation_id="run-a"),
              ZfEvent(id="new", type="task.dispatched", task_id="T1", payload={"workflow_run_id": "run-b"}),
              ZfEvent(id="ambiguous", type="verify.passed", task_id="T1", causation_id="old")]
    assert [e.id for _, e in scope_events(events, request_id="r", run_id="run-a", tasks=[task])] == ["old", "receipt"]


def test_legacy_candidate_chain_uses_exact_writer_receipts_not_shared_feature_name():
    events = [ZfEvent(id='writer-a', type='dev.build.done', payload={'workflow_run_id': 'run-a'}),
              ZfEvent(id='writer-b', type='dev.build.done', payload={'workflow_run_id': 'run-b'}),
              ZfEvent(id='start-a', type='candidate.integration.started', payload={'pdd_id': 'same'}),
              ZfEvent(id='result-a', type='candidate.quality.failed', causation_id='start-a',
                      payload={'pdd_id': 'same', 'requested_tasks': [{'approval_event_id': 'writer-a'}]}),
              ZfEvent(id='end-a', type='candidate.integration.completed', causation_id='result-a'),
              ZfEvent(id='foreign', type='candidate.quality.failed', causation_id='start-a',
                      payload={'workflow_run_id': 'run-b', 'requested_tasks': [{'approval_event_id': 'writer-a'}]}),
              ZfEvent(id='result-b', type='candidate.quality.failed', payload={'pdd_id': 'same',
                      'requested_tasks': [{'approval_event_id': 'writer-b'}]}),
              ZfEvent(id='mixed', type='candidate.updated', causation_id='start-a', payload={'pdd_id': 'same',
                      'requested_tasks': [{'approval_event_id': 'writer-a'}, {'approval_event_id': 'writer-b'}]})]
    assert [e.id for _, e in scope_events(events, request_id='r', run_id='run-a', tasks=[])] == [
        'writer-a', 'start-a', 'result-a', 'end-a']


def test_shared_task_has_one_identity_and_cross_module_dependency():
    task_map = {"tasks": [{"task_id": "T1", "title": "Shared"}, {"task_id": "T2", "blocked_by": ["T1"]}],
                "modules": [{"module_id": "M1", "title": "Feature A", "task_ids": ["T1"]},
                            {"module_id": "M2", "title": "Feature B", "task_ids": ["T1", "T2"]}]}
    before = deepcopy(task_map)
    graph = build_sdlc_graph(sources(versions=[{"body": task_map}]))
    assert len([n for n in graph["nodes"] if n["id"] == "task:T1"]) == 1
    assert len([e for e in graph["edges"] if e["target"] == "task:T1" and e["relation"] == "contains"]) == 2
    assert any(e["source"] == "task:T1" and e["target"] == "task:T2" and e["relation"] == "depends_on" for e in graph["edges"])
    assert task_map == before


def test_worker_claim_is_not_success_and_production_stays_unknown():
    task = Task(id="T1", title="Task", status="done")
    event = ZfEvent(type="judge.passed", task_id="T1", origin="worker")
    graph = build_sdlc_graph(sources(tasks={task.id: task}, events=[(1, event)]))
    assert next(n for n in graph["nodes"] if n["id"] == "task:T1")["status"] == "evidence_missing"
    assert next(n for n in graph["nodes"] if n["kind"] == "evidence")["status"] == "reported"
    assert graph["capabilities"]["production"]["status"] == "unconnected"
    assert graph["capabilities"]["release"]["status"] == "unknown"


def test_operations_keep_stage_placement_attempts_and_rework_evidence():
    events = [ZfEvent(id="o1", type="workflow.operation.requested", payload={"workflow_run_id": "run-a", "operation_id": "O1", "parent_stage_id": "build"}),
              ZfEvent(id="o2", type="workflow.operation.started", payload={"workflow_run_id": "run-a", "operation_id": "O1", "role_instance": "worker-1", "active_attempt_id": "A1"}),
              ZfEvent(id="o3", type="workflow.operation.failed", payload={"workflow_run_id": "run-a", "operation_id": "O1", "reason": "transport_timeout"}, origin="kernel"),
              ZfEvent(id="o4", type="task.rework.requested", causation_id="o3", origin="kernel"),
              ZfEvent(id="o5", type="codex.hook.pre_tool_use", causation_id="o2", payload={"tool_name": "exec_command"}),
              ZfEvent(id="o6", type="agent.usage", causation_id="o2", payload={"backend": "codex", "model": "provider-selected-model", "context_usage_ratio": 0.315, "model_context_window": 258400})]
    graph = build_sdlc_graph(sources(events=list(enumerate(events, 1))))
    assert next(n for n in graph["nodes"] if n["id"] == "workflow:stage:build")["status"] == "failed"
    assert any(e["source"] == "workflow:stage:build" and e["target"] == "operation:O1" for e in graph["edges"])
    assert any(n["id"] == "attempt:A1" for n in graph["nodes"])
    operation = next(n for n in graph["nodes"] if n["id"] == "operation:O1")
    assert any(e["id"] == "o5" for e in operation["data"]["recent_activity"])
    assert operation['data']['agent_binding']['model'] == 'provider-selected-model'
    assert operation['data']['agent_binding']['source_event_id'] == 'o6'
    assert operation['data']['context_observation'] == {
        'context_usage_ratio': 0.315, 'context_window_tokens': 258400, 'source_event_id': 'o6',
    }
    assert any(e["source"] == "event:o3" and e["target"] == "event:o4" for e in graph["edges"])


def test_dag_critical_path_does_not_sum_parallel_tasks():
    ops = [{"operation_id": tid, "task_id": tid, "status": "settled", "started_at": "2026-01-01T00:00:00Z", "finished_at": f"2026-01-01T00:00:{seconds:02d}Z"} for tid, seconds in [("A", 5), ("B", 8), ("C", 2)]]
    nodes = [{"id": "task:" + tid, "kind": "task"} for tid in ("A", "B", "C")]
    edges = [{"source": "task:" + tid, "target": "task:C", "relation": "depends_on"} for tid in ("A", "B")]
    result = build_timeline(ops, nodes, edges)["critical_path"]
    assert result["duration_ms"] == 10_000
    assert result["node_ids"] == ["task:B", "task:C"]
    assert build_timeline(ops[:-1], nodes, edges)["critical_path"]["status"] == "incomplete"
    assert build_timeline(ops, nodes, [*edges, {"source": "task:C", "target": "task:A", "relation": "depends_on"}])["critical_path"]["status"] == "cycle"


def test_workbench_api_uses_proposal_snapshot_and_is_read_only(setup):
    client, service, binding = setup
    url = f"/api/projects/default/workflow-requests/{binding['request_id']}/graph"
    before = service.writer.event_log.read_all()
    first = client.get(url)
    assert first.status_code == 200, first.text
    graph = first.json()
    structure = [n for n in graph["nodes"] if n["kind"] == "workflow"]
    assert structure and graph["scope"]["proposal_digest"] == binding["proposal_digest"]
    service.config_path.write_text(service.config_path.read_text().replace("lanes: 1", "lanes: 2"))
    assert [n for n in client.get(url).json()["nodes"] if n["kind"] == "workflow"] == structure
    assert len(service.writer.event_log.read_all()) == len(before)
    assert client.get(url + "?as_of=1").json()["scope"]["historical"]
    assert client.get(url.replace(binding["request_id"], "missing")).status_code == 404


def test_recovered_run_graph_and_detail_keep_old_block_as_history(setup):
    from zf.runtime.workflow_requests import mark_workflow_request

    client, service, binding = setup
    for status in ["approved", "submitted"]:
        mark_workflow_request(service.state_dir, binding["request_id"],
                              status=status, actor="test", run_id="run-a")
    service.writer.append(ZfEvent(id="blocked", type="run.goal.blocked", origin="kernel",
                                 payload={"workflow_run_id": "run-a"}))
    blocked_seq = len(service.writer.event_log.read_all())
    service.writer.append(ZfEvent(type="run.goal.updated", actor="operator",
                                 payload={"workflow_run_id": "run-a", "status": "active"}))
    before = service.writer.event_log.read_all()
    url = f"/api/projects/default/workflow-requests/{binding['request_id']}"
    graph = client.get(url + "/graph").json()
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert nodes["run:run-a"]["status"] == "running"
    assert not nodes["run:run-a"]["data"].get("terminal_event_id")
    assert nodes["workflow:terminal:done"]["status"] == "pending"
    assert nodes["event:blocked"]["status"] == "blocked"
    detail = client.get(url).json()
    assert detail["lifecycle"]["terminal"] == ""
    assert detail["lifecycle"]["terminal_event_id"] == ""
    historical = client.get(url + f"/graph?as_of={blocked_seq}").json()
    assert next(n for n in historical["nodes"] if n["id"] == "run:run-a")["status"] == "blocked"
    assert len(service.writer.event_log.read_all()) == len(before)


@pytest.mark.parametrize("terminal_type,recovery_run,status", [
    ("run.goal.blocked", "other-run", "blocked"),
    ("run.goal.completed", "run-a", "done"),
    ("run.cancelled", "run-a", "cancelled"),
])
def test_recovery_does_not_reopen_foreign_or_irreversible_terminal(terminal_type, recovery_run, status):
    events = [ZfEvent(id="terminal", type=terminal_type, origin="kernel",
                     payload={"workflow_run_id": "run-a"}),
              ZfEvent(type="run.goal.updated", actor="operator",
                      payload={"workflow_run_id": recovery_run, "status": "active"})]
    graph = build_sdlc_graph(sources(events=list(enumerate(events, 1))))
    run = next(n for n in graph["nodes"] if n["id"] == "run:run-a")
    assert run["status"] == status
    assert run["data"]["terminal_event_id"] == "terminal"


def test_workbench_keeps_pending_plan_when_source_index_omits_authority_refs(setup):
    import hashlib
    import json
    from zf.runtime.workflow_requests import mark_workflow_request

    client, service, binding = setup
    for status in ["approved", "submitted"]:
        mark_workflow_request(service.state_dir, binding["request_id"],
                              status=status, actor="test", run_id="run-a")
    artifacts = service.state_dir / "artifacts"
    artifacts.mkdir(exist_ok=True)
    full = "# Racing plan\n\nRequires explicit owner approval.\n"
    (artifacts / "plan.md").write_text(full)
    (artifacts / "source_index.json").write_text(json.dumps({"tasks": []}))
    service.writer.append(ZfEvent(type="plan.approval.requested", payload={
        "plan_id": "review-plan", "workflow_run_id": "run-a",
        "plan_artifact_ref": "artifacts/plan.md",
        "plan_artifact_digest": hashlib.sha256(full.encode()).hexdigest(),
        "source_index_ref": "artifacts/source_index.json",
    }))
    before = service.writer.event_log.read_all()

    response = client.get(f"/api/projects/default/workflow-requests/{binding['request_id']}/graph")

    assert response.status_code == 200, response.text
    preview = response.json()["plans"][0]
    assert preview["plan_id"] == "review-plan"
    assert preview["status"] == "pending"
    assert preview["markdown"] == full
    assert preview["authority_refs"] == []
    assert len(service.writer.event_log.read_all()) == len(before)


def test_new_candidate_and_generation_cannot_reuse_old_task_success():
    task = Task(id='T1', title='Old', status='done')
    events = [(1, ZfEvent(type='task.done.accepted', task_id='T1', origin='kernel')),
              (2, ZfEvent(type='task.pipeline.generation.admitted', origin='kernel'))]
    graph = build_sdlc_graph(sources(tasks={task.id: task}, events=events))
    assert next(n for n in graph['nodes'] if n['id'] == 'task:T1')['status'] == 'evidence_missing'
    graph = build_sdlc_graph(sources(tasks={task.id: task}, events=events[:1], versions=[{
        'body': {'tasks': [{'task_id': 'T1', 'title': 'New draft'}]}, 'admitted': False, 'seq': 3}]))
    node = next(n for n in graph['nodes'] if n['id'] == 'task:T1')
    assert node['status'] == 'draft' and node['data']['actual']['title'] == 'Old'


@pytest.mark.parametrize('origin,generation,run_id,completed,expected', [
    ('kernel', 'GEN-2', 'run-a', ['T1'], 'done'),
    ('worker', 'GEN-2', 'run-a', ['T1'], 'evidence_missing'),
    ('kernel', 'GEN-1', 'run-a', ['T1'], 'evidence_missing'),
    ('kernel', '', 'run-a', ['T1'], 'evidence_missing'),
    ('kernel', 'GEN-2', 'run-b', ['T1'], 'evidence_missing'),
    ('kernel', 'GEN-2', 'run-a', ['T2'], 'evidence_missing'),
])
def test_task_completion_accepts_exact_current_kernel_run_settlement(origin, generation, run_id, completed, expected):
    task = Task(id='T1', title='Task', status='done')
    terminal = ZfEvent(id='terminal', type='run.goal.completed', origin=origin, payload={
        'workflow_run_id': run_id, 'task_map_generation': generation, 'completed_task_ids': completed})
    graph = build_sdlc_graph(sources(tasks={'T1': task}, events=[(1, terminal)],
                                   versions=[{'body': {}, 'task_map_generation': 'GEN-2'}]))
    node = next(n for n in graph['nodes'] if n['id'] == 'task:T1')
    assert node['status'] == expected
    assert node['data']['accepted_event_ids'] == (['terminal'] if expected == 'done' else [])


def test_workbench_uses_latest_kernel_goal_pin_for_the_current_run_generation(setup):
    import hashlib
    import json
    from zf.runtime.call_result_envelope import write_immutable_json_sidecar
    from zf.runtime.goal_claim_set import build_goal_claim_set
    from zf.runtime.workflow_requests import mark_workflow_request
    client, service, binding = setup
    for status in ['approved', 'submitted']:
        mark_workflow_request(service.state_dir, binding['request_id'], status=status, actor='test', run_id='run-a')
    body = {'feature_id': 'planner-name', 'tasks': [], 'goal_claims': [{'id': 'G1', 'text': 'Planned'}]}
    path = service.state_dir / 'artifacts/graph-map.json'
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(body))
    service.writer.append(ZfEvent(type='task_map.admitted', origin='kernel', payload={
        'workflow_run_id': 'run-a', 'task_map_ref': 'artifacts/graph-map.json',
        'task_map_digest': hashlib.sha256(path.read_bytes()).hexdigest(),
        'goal_id': 'preparation-goal', 'task_map_generation': 'GEN-2'}))
    for goal, run, generation, origin in [
        ('preparation-goal', 'run-a', 'GEN-2', 'kernel'),
        ('runtime-goal', 'run-a', 'GEN-2', 'kernel'),
        ('foreign-goal', 'run-b', 'GEN-2', 'kernel'),
        ('old-generation', 'run-a', 'GEN-1', 'kernel'),
        ('worker-claim', 'run-a', 'GEN-2', 'worker'),
    ]:
        claim_set = build_goal_claim_set({**body, 'goal_claims': [*body['goal_claims'],
            {'id': 'ORIGINAL', 'text': 'Original requirement'}]}, workflow_run_id=run,
            goal_id=goal, task_map_generation=generation)
        ref = write_immutable_json_sidecar(service.state_dir, claim_set, root='goal-closure/claim-sets',
            kind='goal_claim_set', schema_version='goal-claim-set.v1', created_by='test')
        service.writer.append(ZfEvent(type='goal.claim_set.pinned', origin=origin, payload={
            'workflow_run_id': run, 'goal_id': goal, 'task_map_generation': generation,
            'goal_claim_set_ref': ref['ref'], 'goal_claim_set_digest': ref['sha256']}))
    response = client.get(f"/api/projects/default/workflow-requests/{binding['request_id']}/graph")
    assert response.status_code == 200, response.text
    coverage = response.json()['goal_coverage']
    assert coverage['identity']['goal_id'] == 'runtime-goal'
    assert coverage['summary']['mandatory_claims'] == 2


def test_uncovered_claims_and_queue_wait_are_explicit():
    graph = build_sdlc_graph(sources(versions=[{'body': {'goal_claims': [
        {'goal_claim_id': 'R1', 'text': 'Billing'}, {'goal_claim_id': 'R2', 'text': 'Accessibility'}],
        'tasks': [{'task_id': 'T1', 'goal_claim_ids': ['R1']}]}}]))
    assert {n['id']: n['status'] for n in graph['nodes'] if n['kind'] == 'claim'} == {
        'claim:R1': 'mapped', 'claim:R2': 'uncovered'}
    timeline = build_timeline([{'operation_id': 'op', 'status': 'running',
        'requested_at': '2026-01-01T00:00:01Z', 'started_at': '2026-01-01T00:00:05Z'}], [], [])
    assert timeline['intervals'][0]['queue_wait_ms'] == 4000
    assert timeline['intervals'][0]['duration_ms'] is None


def test_fanout_execution_is_projected_into_compiled_stage():
    events = [ZfEvent(id='f1', type='fanout.started', payload={
        'workflow_run_id': 'run-a', 'fanout_id': 'fan', 'stage_id': 'build:revision',
        'expected_children': [{'child_id': 'child', 'role': 'scanner', 'role_instance': 'scanner-1'}]}),
        ZfEvent(id='f2', type='fanout.child.dispatched', payload={'fanout_id': 'fan', 'child_id': 'child'})]
    scoped = scope_events(events, request_id='r', run_id='run-a', tasks=[])
    assert len(scoped) == 2
    graph = build_sdlc_graph(sources(events=scoped))
    assert any(e['source'] == 'workflow:stage:build' and e['target'] == 'fanout:fan' for e in graph['edges'])
    assert next(n for n in graph['nodes'] if n['id'] == 'fanout:fan:child:child')['status'] == 'running'


def test_delivery_graph_reuses_currentness_checks_for_old_evidence():
    from tests.test_goal_coverage_graph import _task_map, _tasks, _verification_result, _admission_event
    event = ZfEvent(id='old', type='verify.passed', task_id='TASK-A', origin='worker', payload={
        'verification_result': _verification_result(task_map_generation='GEN-1', target_commit='old123')})
    source = sources(tasks=_tasks(), versions=[{'body': _task_map()}],
                     events=[(1, event), (2, _admission_event('old'))])
    source['scope']['run_id'] = 'RUN-1'
    graph = build_sdlc_graph(source)
    claim = next(n for n in graph['nodes'] if n['id'] == 'claim:CLAIM-A')
    assert claim['status'] == 'stale'
    assert 'delivery' in claim['views']
    assert graph['goal_coverage']['summary']['claims_with_current_results'] == 0
    result = next(n for n in graph['nodes'] if n['kind'] == 'verification_result')
    assert result['data']['coverage']['current'] is False
    assert any(e['source'] == result['id'] and e['target'] == 'task:TASK-A' for e in graph['edges'])


def test_activity_excerpts_do_not_copy_complete_provider_transcripts_into_graph():
    from zf.runtime.sdlc_graph import activity_event
    event = ZfEvent(type='codex.hook.post_tool_use', payload={'tool_response': 'x' * 500_000})
    excerpt = activity_event(event)
    assert excerpt['excerpted'] and len(excerpt['payload']['tool_response']) == 480
    graph = build_sdlc_graph(sources(events=[(1, event)]))
    assert 'payload' not in graph['timeline'][0]
    assert len(event.payload['tool_response']) == 500_000


@pytest.mark.parametrize('admission', ['task.pipeline.generation.admitted', 'task_map.materialization.committed', 'task_map.admitted'])
def test_ready_event_cannot_drop_a_previously_pinned_plan_digest(setup, admission):
    import hashlib
    import json
    client, service, binding = setup
    path = service.state_dir / 'artifacts' / 'graph-map.json'
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({'feature_id': 'planner-feature', 'tasks': [{'task_id': 'T1'}],
                               'goal_claims': [{'id': 'G1', 'text': 'Product requirement'}]}))
    common = {'request_id': binding['request_id'], 'task_map_ref': 'artifacts/graph-map.json'}
    service.writer.append(ZfEvent(type='plan.approval.requested', payload={**common,
        'plan_id': 'P1', 'task_map_digest': hashlib.sha256(path.read_bytes()).hexdigest(),
        'task_map_generation': 'GEN-1', 'goal_id': 'runtime-goal'}))
    service.writer.append(ZfEvent(type='task_map.ready', payload=common))
    service.writer.append(ZfEvent(type=admission, payload=common))
    response = client.get(f"/api/projects/default/workflow-requests/{binding['request_id']}/graph")
    assert response.status_code == 200, response.text
    versions = response.json()['versions']
    assert len(versions) == 2
    assert versions[-1]['admitted']
    assert versions[-1]['digest'] == versions[0]['digest']
    assert versions[-1]['task_map_generation'] == 'GEN-1'
    assert response.json()['goal_coverage']['identity']['goal_id'] == 'runtime-goal'


@pytest.mark.parametrize("change", ["", "run", "source", "admission", "digest", "stale", "no_terminal", "damaged"])
def test_workbench_binds_pipeline_generation_to_the_admitted_map(tmp_path, change):
    import hashlib
    from types import SimpleNamespace
    from zf.core.task.store import TaskStore
    from zf.web.projections.workflow_workbench_sources import read_workbench_sources

    state = tmp_path / "state"
    path = state / "artifacts/graph-map.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"tasks":[{"task_id":"T1"}]}')
    TaskStore(state / "kanban.json").add(Task(id="T1", title="Task", status="done"))
    context = SimpleNamespace(state_dir=state, project_root=tmp_path)
    detail = {"result": {"request_id": "R", "run_id": "run-a"}}
    binding = {"task_map_ref": "artifacts/graph-map.json", "task_map_digest": hashlib.sha256(path.read_bytes()).hexdigest()}
    if change == "damaged":
        path.write_text('{"tasks":[]}')
    admission = ZfEvent(id="map", type="task_map.admitted", origin="kernel", task_id="T1",
                        correlation_id="run-a", payload=binding)
    generation = ZfEvent(id="pipeline", type="task.pipeline.generation.admitted", causation_id=admission.id,
                         origin="worker" if change == "source" else "kernel", payload={
        **binding, "schema_version": "task-pipeline-generation.v1", "task_ids": ["T1"],
        "task_map_admitted_event_id": "other" if change == "admission" else admission.id,
        "workflow_run_id": "run-b" if change == "run" else "run-a", "task_map_generation": "G2",
    })
    if change == "digest":
        generation.payload.pop("task_map_digest")
    events = [admission, generation]
    if change != "no_terminal":
        events.append(ZfEvent(id="goal", type="run.goal.completed", origin="kernel", payload={
            "workflow_run_id": "run-a", "task_map_generation": "G1" if change == "stale" else "G2",
            "completed_task_ids": ["T1"]}))
    before = read_workbench_sources(context, detail, all_events=events, as_of=1)
    if change == "damaged":
        current = read_workbench_sources(context, detail, all_events=events)
        assert not current["versions"] and any("task map unavailable" in row for row in current["diagnostics"])
        return
    assert not before["versions"][-1]["task_map_generation"]
    graph = build_sdlc_graph(read_workbench_sources(context, detail, all_events=events))
    assert len(graph["versions"]) == 1
    task = next(n for n in graph["nodes"] if n["id"] == "task:T1")
    assert task["status"] == ("evidence_missing" if change else "done")
    assert task["data"]["accepted_event_ids"] == ([] if change else ["goal"])


@pytest.mark.parametrize('latest_status', ['settled', 'cancelled', 'superseded'])
def test_rework_updates_stage_without_erasing_failed_operation(latest_status):
    events = []
    for oid, terminal in [('first', 'failed'), ('retry', latest_status)]:
        payload = {'workflow_run_id': 'run-a', 'parent_stage_id': 'build',
                   'operation_id': oid, 'role_instance': 'worker'}
        events.extend([ZfEvent(type='workflow.operation.requested', payload=payload),
                       ZfEvent(type='workflow.operation.' + terminal, payload=payload, origin='kernel')])
    graph = build_sdlc_graph(sources(events=list(enumerate(events, 1))))
    states = {n['id']: n['status'] for n in graph['nodes']}
    assert states['workflow:stage:build'] == latest_status
    assert states['operation:first'] == 'failed'
    assert states['operation:retry'] == latest_status


@pytest.mark.parametrize(('result', 'quality', 'expected'), [
    ('quality_failed', 'failed', 'failed'), ('conflict', '', 'failed'),
    ('stale', '', 'stale'), ('updated', 'passed', 'accepted'), ('', '', 'unknown'),
])
def test_candidate_completed_uses_result_verdict_not_event_suffix(result, quality, expected):
    event = ZfEvent(id='candidate-result', type='candidate.integration.completed', origin='kernel',
                    payload={'status': result, 'quality_status': quality})
    graph = build_sdlc_graph(sources(events=[(1, event)]))
    assert next(n for n in graph['nodes'] if n['id'] == 'event:candidate-result')['status'] == expected
    assert graph['capabilities']['release']['status'] == 'unknown'


@pytest.mark.parametrize('latest_status', ['failed', 'completed', 'cancelled'])
def test_stage_uses_latest_fanout_verdict_even_when_child_operation_settled(latest_status):
    events = [
        ZfEvent(id='old', type='fanout.started', payload={'fanout_id': 'z-old', 'stage_id': 'build'}),
        ZfEvent(id='old-end', type='fanout.aggregate.completed', payload={'fanout_id': 'z-old', 'status': 'completed'}),
        ZfEvent(id='new', type='fanout.started', payload={'fanout_id': 'a-new', 'stage_id': 'build'}),
        ZfEvent(id='op', type='workflow.operation.requested', payload={'workflow_run_id': 'run-a', 'operation_id': 'O', 'parent_stage_id': 'build'}),
        ZfEvent(id='op-end', type='workflow.operation.settled', payload={'workflow_run_id': 'run-a', 'operation_id': 'O'}),
        ZfEvent(id='new-end', type='fanout.aggregate.completed', payload={'fanout_id': 'a-new', 'status': latest_status}),
    ]
    graph = build_sdlc_graph(sources(events=list(enumerate(events, 1))))
    states = {n['id']: n['status'] for n in graph['nodes']}
    assert states['workflow:stage:build'] == latest_status
    assert states['fanout:a-new'] == latest_status
    assert states['fanout:z-old'] == 'completed'


@pytest.mark.parametrize('event_type,status', [
    ('run.goal.completed', 'accepted'), ('run.completed', 'accepted'),
    ('run.goal.blocked', 'blocked'), ('run.failed', 'failed'),
    ('run.cancelled', 'cancelled'), ('run.abandoned', 'abandoned'),
])
def test_terminal_evidence_preserves_non_success_verdict(event_type, status):
    event = ZfEvent(id='terminal', type=event_type, origin='kernel')
    graph = build_sdlc_graph(sources(events=[(1, event)]))
    assert next(n for n in graph['nodes'] if n['id'] == 'event:terminal')['status'] == status


def test_run_terminal_and_release_never_imply_production_health():
    for event in [ZfEvent(type='candidate.integration.completed', origin='kernel'),
                  ZfEvent(type='ship.completed', origin='worker')]:
        assert build_sdlc_graph(sources(events=[(1, event)]))['capabilities']['release']['status'] == 'unknown'
    events = [ZfEvent(type='ship.completed', origin='kernel', payload={'commit': 'abc123'}),
              ZfEvent(type='provider.health.changed', payload={'status': 'healthy'}),
              ZfEvent(id='terminal', type='run.goal.completed', origin='kernel')]
    source = sources(events=list(enumerate(events, 1)))
    source['compiled']['nodes'].append({'node_id': 'terminal:done', 'label': 'Done'})
    graph = build_sdlc_graph(source)
    assert next(n for n in graph['nodes'] if n['id'] == 'workflow:terminal:done')['status'] == 'done'
    assert graph['capabilities']['release']['status'] == 'observed'
    assert graph['capabilities']['production']['status'] == 'unconnected'
    assert any(n['id'] == 'commit:abc123' for n in graph['nodes'])
    events[-1].origin = 'worker'
    assert next(n for n in build_sdlc_graph(source)['nodes'] if n['id'] == 'workflow:terminal:done')['status'] == 'pending'


def test_runtime_fanout_anchor_is_not_counted_as_product_work():
    from zf.core.task.schema import TaskContract
    anchor = Task(id='ANCHOR', title='Runtime anchor', contract=TaskContract(
        evidence_contract={'workflow_fanout_anchor': True}))
    graph = build_sdlc_graph(sources(tasks={anchor.id: anchor}))
    node = next(n for n in graph['nodes'] if n['id'] == 'task:ANCHOR')
    assert node['kind'] == 'run_anchor'
    assert 'modules' not in node['views'] and 'lifecycle' not in node['views']


def test_partial_generation_preserves_completion_only_for_the_unchanged_task_contract():
    from zf.runtime.task_contract_snapshot import effective_contract_revision
    tasks = {t: Task(id=t, title=t, status="done") for t in ["A","B"]}
    revisions = {t: effective_contract_revision(task) for t, task in tasks.items()}
    def event(kind, task=None, **payload):
        return ZfEvent(type=kind, task_id=task, origin="kernel", correlation_id="run-a", payload=payload)
    def gen(ids, generation):
        return event("task.pipeline.generation.admitted", schema_version="task-pipeline-generation.v1",
                     workflow_run_id="run-a",task_ids=ids,task_map_generation=generation,
                     task_contract_revisions={t: revisions[t] for t in ids})
    def status(receipts):
        graph = build_sdlc_graph(sources(tasks=tasks, events=list(enumerate(receipts,1))))
        return {n["id"]:(n["status"],n["data"]["accepted_event_ids"]) for n in graph["nodes"] if n["kind"]=="task"}
    good = event("task.done.accepted","A")  # Completion audit's Task + Run + immutable admission window.
    stale = event("task.done.accepted","B",task_map_generation="G1")
    before = [gen(["A","B"],"G1"),good,stale]
    assert status(before) == {"task:A":("done",[good.id]),"task:B":("done",[stale.id])}
    late = event("task.done.accepted","B",task_map_generation="G1")
    current = [*before,gen(["B"],"G2"),late]
    assert status(current) == {"task:A":("done",[good.id]),"task:B":("evidence_missing",[])}
    settled = event("run.goal.completed", workflow_run_id="run-a", task_map_generation="G1",
                    completed_task_ids=["A","B"])
    settled_only = [before[0],settled,current[-2]]
    assert status(settled_only) == {"task:A":("done",[settled.id]),"task:B":("evidence_missing",[])}
    tasks["A"].contract.behavior = "new acceptance obligation"
    assert status(settled_only)["task:A"] == ("evidence_missing",[])
    assert status(current)["task:A"] == ("evidence_missing",[])


def _pipeline_completion(tmp_path, fault):
    from zf.core.task.store import TaskStore
    from zf.runtime.call_result_envelope import write_immutable_json_sidecar
    from zf.runtime.task_contract_snapshot import effective_contract_revision

    task = Task(id="T1", title="Build", status="done")
    TaskStore(tmp_path / "kanban.json").add(task)
    run = {"workflow_run_id": "run-a", "task_map_generation": "gen-1"}
    generation = ZfEvent(type="task.pipeline.generation.admitted", origin="kernel", payload={
        **run, "schema_version": "task-pipeline-generation.v1", "task_ids": ["T1"]})
    common = {**run, "candidate_generation": "cg-1"}
    receipt = {**common, "schema_version": "task-integration-receipt.v1", "task_id": "T1",
               "new_candidate_head": "c" * 40, "task_commit": "d" * 40, "status": "integrated",
               "contract_revision": "other" if fault == "changed_contract" else effective_contract_revision(task)}
    ref = write_immutable_json_sidecar(tmp_path, receipt, root="task-integration-receipts",
        kind="task_integration_receipt", schema_version=receipt["schema_version"], created_by="candidate-integrator")
    integration = ZfEvent(type="integration.queue.integrated", task_id="T2" if fault == "foreign_task" else "T1",
        origin="worker" if fault == "worker" else "kernel", payload={
            **common, "task_id": "T1", "schema_version": receipt["schema_version"], "task_commit": "d" * 40,
            "workflow_run_id": "run-b" if fault == "foreign_run" else "run-a", "candidate_head": "c" * 40,
            "receipt_ref": ref, "receipt_digest": ref["sha256"], "status": "integrated"})
    done = ZfEvent(type="task.done", task_id="T1", origin="kernel", causation_id=integration.id, payload={
        **common, "authority": "task_integration_receipt", "integration_receipt_ref": ref,
        "integration_receipt_digest": "0" * 64 if fault == "wrong_digest" else ref["sha256"],
        "candidate_head": "b" * 40 if fault == "foreign_head" else "c" * 40,
        "integration_event_id": "unrelated" if fault == "unbound" else integration.id})
    if fault == "changed_receipt":
        (tmp_path / ref["ref"]).write_text("{}")
    if fault == "missing_receipt":
        (tmp_path / ref["ref"]).unlink()
    events = [integration, done] if fault == "unadmitted" else [generation, integration, done]
    if fault == "out_of_order":
        events = [generation, done, integration]
    if fault in {"partial", "stale"}:
        events.append(ZfEvent(type=generation.type, origin="kernel", payload={
            **generation.payload, "task_map_generation": "gen-2", "task_ids": ["T1" if fault == "stale" else "T2"]}))
    return events, done, tmp_path / ref["ref"]


@pytest.mark.parametrize("fault", [
    "", "partial", "worker", "foreign_run", "foreign_task", "unbound", "wrong_digest", "changed_receipt",
    "missing_receipt", "foreign_head", "stale", "unadmitted", "changed_contract", "out_of_order",
])
def test_workbench_task_pipeline_completion_requires_bound_integration(tmp_path, fault):
    from types import SimpleNamespace
    from zf.web.projections.workflow_workbench_sources import read_workbench_sources

    events, done, _ = _pipeline_completion(tmp_path, fault)
    source = read_workbench_sources(SimpleNamespace(state_dir=tmp_path, project_root=tmp_path),
        {"result": {"request_id": "req", "run_id": "run-a"}}, all_events=events)
    node = next(n for n in build_sdlc_graph(source)["nodes"] if n["id"] == "task:T1")
    valid = fault in {"", "partial"}
    assert node["status"] == ("done" if valid else "evidence_missing")
    assert node["data"]["accepted_event_ids"] == ([done.id] if valid else [])


def test_graph_etag_tracks_reopened_task_over_its_audit_archive(setup):
    from zf.core.task.store import TaskStore
    from tests.test_workflow_workbench_cache import submit, url

    client, service, binding = setup
    submit(service, binding)
    events, _, _ = _pipeline_completion(service.state_dir, "stale")
    store = TaskStore(service.state_dir / "kanban.json")
    store.update("T1", status="done")
    for event in events:
        service.writer.append(event)
    headers = {}
    for status in ("evidence_missing", "in_progress", "evidence_missing"):
        if status == "in_progress":
            store.reopen(Task(id="T1", title="Fix", status=status,
                              execution_binding=TaskExecutionBinding(workflow_run_id="run-a")))
        elif headers:
            store.update("T1", status="done")
        response = client.get(url(binding), headers=headers)
        assert response.status_code == 200
        node = next(n for n in response.json()["nodes"] if n["id"] == "task:T1")
        assert node["status"] == status
        assert node["data"]["actual"]["title"] == store.get("T1").title
        assert not node["data"]["accepted_event_ids"]
        headers = {"If-None-Match": response.headers["etag"]}


def test_rebound_task_preserves_explicit_history_without_adopting_unscoped_events(tmp_path):
    from types import SimpleNamespace
    from zf.core.task.store import TaskStore
    from zf.web.projections.workflow_workbench_sources import read_workbench_sources

    store = TaskStore(tmp_path / "kanban.json")
    store.add(Task(id="T1", title="First", execution_binding=TaskExecutionBinding(workflow_run_id="run-a")))
    store.update("T1", status="done")
    store.reopen(Task(id="T1", title="Next", status="in_progress",
                      execution_binding=TaskExecutionBinding(workflow_run_id="run-b")))
    events = [ZfEvent(id="old", type="task.dispatched", task_id="T1", payload={"workflow_run_id": "run-a"}),
              ZfEvent(id="current", type="task.dispatched", task_id="T1")]
    for run_id, expected, title in [("run-a", "old", "First"), ("run-b", "current", "Next")]:
        source = read_workbench_sources(SimpleNamespace(state_dir=tmp_path, project_root=tmp_path),
            {"result": {"request_id": "req", "run_id": run_id}}, all_events=events)
        assert [e.id for _, e in source["events"]] == [expected]
        assert source["tasks"]["T1"].title == title


def test_graph_etag_tracks_integration_receipt_damage_and_repair(setup):
    from tests.test_workflow_workbench_cache import submit, url

    client, service, binding = setup
    submit(service, binding)
    events, done, path = _pipeline_completion(service.state_dir, "")
    for event in events:
        service.writer.append(event)
    raw = path.read_bytes()
    headers = {}
    for content, status in [(raw, "done"), (b"{}", "evidence_missing"), (raw, "done")]:
        path.write_bytes(content)
        result = client.get(url(binding), headers=headers)
        assert result.status_code == 200
        node = next(n for n in result.json()["nodes"] if n["id"] == "task:T1")
        assert node["status"] == status
        assert node["data"]["accepted_event_ids"] == ([done.id] if status == "done" else [])
        headers = {"If-None-Match": result.headers["etag"]}


def _workflow_parent_receipts():
    run = {"workflow_run_id": "run-a"}
    link = {**run, "source": "workflow_run_terminal", "trigger_event": "run.goal.completed",
            "trigger_event_id": "terminal"}
    return [
        ZfEvent(id="parent-admit", type="run.admission.admitted", origin="kernel", task_id="PRD", payload=run),
        ZfEvent(id="terminal", type="run.goal.completed", origin="kernel", payload={
            **run, "pdd_id": "default", "feature_id": "default", "task_map_generation": "G2",
            "completed_task_ids": ["T1"]}),
        ZfEvent(id="status", type="task.status_changed", origin="kernel", task_id="PRD", correlation_id="run-a",
                causation_id="terminal", payload={**link, "from": "in_progress", "to": "done"}),
        ZfEvent(id="proof", type="task.done.evidence", origin="kernel", task_id="PRD", correlation_id="run-a",
                causation_id="status", payload={**link, "evidence_refs": ["terminal"]}),
    ]


@pytest.mark.parametrize("fault", [
    "", "worker", "missing", "missing_status", "unbound", "wrong_trigger", "foreign", "wrong_task",
    "stale", "blocked", "missing_reference", "wrong_source", "swapped", "conflict", "request", "revision",
    "rebound", "unmanaged", "reopened",
])
def test_goal_receipt_follows_only_the_actual_workflow_parent(fault):
    from dataclasses import replace

    task = Task(id="PRD", status="done", execution_binding=TaskExecutionBinding(
        owner="workflow", request_id="r", request_revision=1))
    events = _workflow_parent_receipts()
    if fault == "worker":
        events[-1] = replace(events[-1], origin="worker")
    elif fault == "missing":
        events.pop()
    elif fault == "missing_status":
        events.pop(2)
    elif fault == "unbound":
        events[-1] = replace(events[-1], causation_id="other")
    elif fault == "wrong_trigger":
        events[-2].payload["trigger_event_id"] = "old"
    elif fault == "foreign":
        events[-1].payload["workflow_run_id"] = "run-b"
    elif fault == "wrong_task":
        events[-2] = replace(events[-2], task_id="T1")
    elif fault == "stale":
        events[1].payload["task_map_generation"] = "G1"
    elif fault == "blocked":
        events[-2].payload["to"] = "blocked"
    elif fault == "missing_reference":
        events[-1].payload["evidence_refs"] = ["another"]
    elif fault == "wrong_source":
        events[-1].payload["source"] = "other"
    elif fault == "swapped":
        events[-1], events[-2] = events[-2], events[-1]
    elif fault == "conflict":
        events.insert(1, replace(events[0], id="different", task_id="T1"))
    elif fault == "request":
        task.execution_binding.request_id = "other"
    elif fault == "revision":
        task.execution_binding.request_revision = 2
    elif fault == "rebound":
        task.execution_binding.workflow_run_id = "run-b"
    elif fault == "unmanaged":
        task.execution_binding.owner = ""
    elif fault == "reopened":
        events.append(replace(events[-2], id="reopen", payload={"to": "in_progress"}))
    graph = build_sdlc_graph(sources(tasks={"PRD": task}, events=list(enumerate(events, 1)),
                                     versions=[{"body": {}, "task_map_generation": "G2"}]))
    node = next(n for n in graph["nodes"] if n["id"] == "task:PRD")
    assert node["status"] == ("evidence_missing" if fault else "done")
    assert node["data"]["accepted_event_ids"] == ([] if fault else ["terminal", "proof"])


def test_module_graph_updates_on_workflow_parent_evidence_and_respects_as_of(setup):
    import hashlib
    from zf.core.task.store import TaskStore
    from tests.test_workflow_workbench_cache import submit, url

    client, service, binding = setup
    submit(service, binding)
    parent = Task(id="PRD", status="done", execution_binding=TaskExecutionBinding(
        owner="workflow", request_id=binding["request_id"], request_revision=binding["revision"]))
    TaskStore(service.state_dir / "kanban.json").add(parent)
    task_map = service.state_dir / "artifacts/parent-map.json"
    task_map.parent.mkdir(exist_ok=True)
    task_map.write_text('{"tasks":[{"task_id":"T1"}]}')
    events = _workflow_parent_receipts()
    events.insert(1, ZfEvent(id="map", type="task_map.admitted", origin="kernel", payload={
        "workflow_run_id": "run-a", "task_map_generation": "G2", "task_map_ref": "artifacts/parent-map.json",
        "task_map_digest": hashlib.sha256(task_map.read_bytes()).hexdigest()}))
    for e in events[:-1]:
        service.writer.append(e)

    def parent_node(response):
        assert response.status_code == 200
        return next(n for n in response.json()["nodes"] if n["id"] == "task:PRD")

    first = client.get(url(binding))
    assert parent_node(first)["status"] == "evidence_missing"
    cursor = first.json()["scope"]["head_seq"]
    service.writer.append(events[-1])
    current = parent_node(client.get(url(binding), headers={"If-None-Match": first.headers["etag"]}))
    assert current["status"] == "done"
    assert current["data"]["accepted_event_ids"] == ["terminal", "proof"]
    past = parent_node(client.get(url(binding), params={"as_of": cursor}))
    assert past["status"] != "done" and past["data"]["accepted_event_ids"] == []


def test_studio_timeline_exposes_only_scoped_attempt_and_plan_facts():
    identity = {"attempt_id": "attempt-1", "workflow_run_id": "run-a", "lease_id": "private"}
    contract = {"scope": ["src"], "behavior": "save", "verification": "check", "notes": "private"}
    rows = [
        ZfEvent(type="task.created", task_id="C", payload={
            "task": {"contract": contract, "blocked_by": ["P"], "title": "private"}}),
        ZfEvent(type="task.updated", task_id="C", payload={"updates": {"blocked_by": [], "notes": "private"}}),
        ZfEvent(type="task.contract.update", task_id="C", payload={
            "contract": contract, "contract_authority_sequence": 2, "reopened_from_terminal": True}),
        ZfEvent(type="task_map.admitted", payload={
            "task_ids": ["C"], "task_map_digest": "digest", "task_map": "private"}),
        ZfEvent(type="task.attempt.started", task_id="C", origin="kernel", payload=identity),
        ZfEvent(type="task.attempt.succeeded", task_id="C", origin="kernel", payload=identity, causation_id="op-end"),
        ZfEvent(type="task.attempt.started", task_id="C", origin="worker", payload=identity),
        ZfEvent(type="task.attempt.failed", task_id="C", payload={**identity, "workflow_run_id": "other"}),
        ZfEvent(type="task.attempt.failed", task_id="C", payload={**identity, "task_id": "other"}),
        ZfEvent(type="task.attempt.heartbeat", task_id="C", payload=identity),
    ]
    inputs = sources(events=list(enumerate(rows, 1)))
    headers = build_sdlc_graph(inputs)["timeline"]
    assert all(set(e) == {"seq", "id", "ts", "type", "task_id", "actor", "origin"} for e in headers)
    timeline = build_sdlc_graph(inputs, studio=True)["timeline"]
    assert "private" not in repr(timeline)
    assert all("payload" not in e for e in timeline)
    assert timeline[0]["plan"]["task"] == {
        "blocked_by": ["P"], "contract": {"scope": ["src"], "behavior": "save", "verification": "check"}}
    assert timeline[1]["plan"] == {"updates": {"blocked_by": []}}
    assert timeline[2]["plan"] == {"contract": timeline[0]["plan"]["task"]["contract"],
                                   "contract_authority_sequence": 2, "reopened_from_terminal": True}
    assert timeline[3]["plan"] == {"task_ids": ["C"], "task_map_digest": "digest"}
    assert timeline[4]["attempt_id"] == timeline[5]["attempt_id"] == "attempt-1"
    assert timeline[5]["workflow_run_id"] == "run-a"
    assert timeline[5]["causation_id"] == "op-end"
    assert all("attempt_id" not in e for e in timeline[6:])
    assert "notes" in contract


@pytest.mark.parametrize("key", ["operation_id", "lease_id", "dispatch_id", "workflow_run_id", "task_id"])
def test_studio_rejects_conflicting_late_terminal_and_keeps_redispatch(key):
    identity = {key: "private-old", "attempt_id": "A", "workflow_run_id": "run-a", "task_id": "T"}
    retry = {**identity, "attempt_id": "B", "lease_id": "private-retry"}
    events = [
        ("started", identity), ("started", retry), ("succeeded", {k: v for k, v in retry.items() if k != "lease_id"}),
        ("failed", {**identity, key: "private-new"}),
    ]
    rows = [ZfEvent(id=f"e{i}", type=f"task.attempt.{kind}", task_id="T", origin="kernel", payload=p)
            for i, (kind, p) in enumerate(events, 1)]
    timeline = build_sdlc_graph(sources(events=list(enumerate(rows, 1))), studio=True)["timeline"]
    assert timeline[0]["attempt_conflict"] and timeline[3]["attempt_conflict"]
    assert timeline[2]["attempt_start_id"] == "e2"
    assert "private-" not in repr(timeline)


@pytest.mark.parametrize("kinds", [("started", "started", "succeeded"), ("started", "failed", "succeeded"),
                                   ("started", "superseded", "failed"), ("started", "deadlettered", "succeeded"),
                                   ("failed", "started")])
def test_studio_ambiguous_attempts_are_never_paired(kinds):
    rows = [ZfEvent(type=f"task.attempt.{kind}", task_id="T", origin="kernel",
                    payload={"attempt_id": "A", "workflow_run_id": "run-a"}) for kind in kinds]
    timeline = build_sdlc_graph(sources(events=list(enumerate(rows, 1))), studio=True)["timeline"]
    assert all(row.get("attempt_conflict") and "attempt_start_id" not in row for row in timeline)


def shadow_expiry_rows():
    identity = {"attempt_id": "A", "workflow_run_id": "run-a", "run_id": "run-a", "task_id": "T",
                "operation_id": "op", "lease_id": "private-lease", "dispatch_id": "private-dispatch"}
    return [
        (38834, ZfEvent(id="start", type="task.attempt.started", origin="kernel", task_id="T",
                        payload=identity)),
        (40295, ZfEvent(id="expiry", type="task.attempt.failed", origin="kernel", task_id="T",
                        payload={**identity, "mode": "shadow", "shadow_only": True,
                                 "failure_class": "lease_expired"})),
        (40750, ZfEvent(id="admission", type="workflow.operation.settled", origin="kernel", task_id="T",
                        payload={"workflow_run_id": "run-a", "operation_id": "op", "task_id": "T",
                                 "admitted_call_result_ref": {"source_event_id": "source"}})),
        (40792, ZfEvent(id="receipt", type="task.attempt.succeeded", origin="kernel", task_id="T",
                        causation_id="admission", payload={
                            **identity, "reconciled_shadow_expiry": True, "status": "succeeded",
                            "source_event_type": "flow.discovery.child.completed", "source_event_id": "source",
                            "admission_event_id": "admission", "failure_class": ""})),
    ]


def test_studio_preserves_shadow_expiry_but_pairs_the_admitted_result_only_after_its_receipt():
    rows = shadow_expiry_rows()
    before = build_sdlc_graph(sources(events=rows[:3]), studio=True)["timeline"]
    assert before[1]["attempt_start_id"] == "start"
    assert "attempt_reconciled_by" not in before[1]
    timeline = build_sdlc_graph(sources(events=rows), studio=True)["timeline"]
    assert [r["id"] for r in timeline] == ["start", "expiry", "admission", "receipt"]
    assert timeline[1]["attempt_reconciled_by"] == "receipt"
    assert "attempt_start_id" not in timeline[1]
    assert timeline[-1]["attempt_start_id"] == "start"
    assert not any(r.get("attempt_conflict") for r in timeline)
    assert "private-" not in repr(timeline)


def test_studio_does_not_turn_an_admitted_semantic_failure_into_success():
    rows = shadow_expiry_rows()
    receipt = rows[-1][1]
    receipt.type = "task.attempt.failed"
    receipt.payload.update(status="failed", source_event_type="flow.discovery.child.failed",
                           failure_class="semantic_result_failed")
    timeline = build_sdlc_graph(sources(events=rows), studio=True)["timeline"]
    assert timeline[1]["attempt_reconciled_by"] == "receipt"
    assert timeline[-1]["type"] == "task.attempt.failed"
    assert timeline[-1]["attempt_start_id"] == "start"


@pytest.mark.parametrize("index,field,value", [
    (0, "dispatch_id", "other"), (1, "mode", "enforce"), (1, "shadow_only", 1),
    (1, "failure_class", "semantic_result_failed"), (1, "lease_id", "other"),
    (1, "workflow_run_id", "other"), (1, "task_id", "other"), (1, "operation_id", ""),
    (2, "admitted_call_result_ref", {"source_event_id": "other"}), (2, "operation_id", "other"),
    (3, "status", "failed"), (3, "reconciled_shadow_expiry", False),
    (3, "admission_event_id", "other"), (3, "dispatch_id", "other"),
    (3, "source_event_type", "flow.discovery.child.failed"), (3, "run_id", "other"),
])
def test_studio_rejects_unproven_expiry_reconciliation(index, field, value):
    rows = shadow_expiry_rows()
    rows[index][1].payload[field] = value
    timeline = build_sdlc_graph(sources(events=rows), studio=True)["timeline"]
    assert all(r.get("attempt_conflict") and "attempt_start_id" not in r
               and "attempt_reconciled_by" not in r for r in timeline if r["type"].startswith("task.attempt."))


@pytest.mark.parametrize("fault", ["missing_admission", "missing_expiry", "foreign", "early", "duplicate"])
def test_studio_rejects_incomplete_or_ambiguous_expiry_evidence(fault):
    rows = shadow_expiry_rows()
    if fault == "missing_admission":
        rows.pop(2)
    elif fault == "missing_expiry":
        rows.pop(1)
    elif fault == "foreign":
        rows[2][1].origin = "worker"
    elif fault == "early":
        rows[2] = (40793, rows[2][1])
    else:
        duplicate = deepcopy(rows[3][1])
        duplicate.id = "other"
        rows.append((40793, duplicate))
    timeline = build_sdlc_graph(sources(events=rows), studio=True)["timeline"]
    assert all(r.get("attempt_conflict") and "attempt_start_id" not in r
               and "attempt_reconciled_by" not in r for r in timeline if r["type"].startswith("task.attempt."))


def test_studio_parallel_reviews_require_the_current_running_operation():
    rows = []

    def emit(kind, event_id, **payload):
        rows.append(ZfEvent(type=kind, id=event_id, origin="kernel", task_id="P", payload=payload))

    for lane in ("a", "b", "ended", "foreign", "stale", "wrong-lease", "dup", "missing", "premature"):
        operation = dict(workflow_run_id="run-a", operation_id=lane, task_id="P", dispatch_id="dispatch-" + lane)
        attempt = dict(**operation, attempt_id="attempt-" + lane, lease_id="private-" + lane)
        if lane == "premature":
            emit("task.attempt.sent", "early", **attempt, role_instance=lane)
        emit("task.attempt.started", "start-" + lane, **attempt, instance_id=lane)
        sent = {**attempt, "lease_id": "wrong"} if lane == "wrong-lease" else attempt
        if lane not in {"missing", "premature"}:
            emit("task.attempt.sent", "sent-" + lane, **sent, role_instance=lane)
        if lane == "dup":
            emit("task.attempt.sent", "repeated", **sent, role_instance=lane)
        # Fanout operations use the dispatch as their own attempt and lease.
        dispatch = operation["dispatch_id"]
        emit("workflow.operation.started", "running-" + lane, **operation,
             role_instance="other" if lane == "foreign" else lane, active_attempt_id=dispatch, lease_id=dispatch)
        if lane == "ended":
            emit("workflow.operation.failed", "failure", **operation)
        if lane == "stale":
            emit("task.attempt.started", "retry", **operation, attempt_id="new", instance_id=lane, lease_id="new")

    timeline = build_sdlc_graph(sources(events=list(enumerate(rows, 1))), studio=True)["timeline"]
    pending = {row["id"]: row["running_operation_start_id"] for row in timeline if "running_operation_start_id" in row}
    assert pending == {"start-a": "running-a", "start-b": "running-b"}
    assert "private-" not in repr(timeline)


@pytest.mark.parametrize("ending", ["superseded", "deadlettered"])
@pytest.mark.parametrize("changed_lease", [False, True])
def test_studio_pairs_single_attempt_terminal_only_with_matching_bindings(ending, changed_lease):
    binding = dict(attempt_id="A", workflow_run_id="run-a", lease_id="private-1",
                   operation_id="private-op", dispatch_id="private-dispatch")
    final = {**binding, "lease_id": "private-2"} if changed_lease else binding
    events = [ZfEvent(id=key, type=f"task.attempt.{key}", task_id="T", origin="kernel", payload=data)
              for key, data in [("started", binding), (ending, final)]]
    timeline = build_sdlc_graph(sources(events=list(enumerate(events, 1))), studio=True)["timeline"]
    assert len(timeline) == 2
    assert "private-" not in repr(timeline)
    if changed_lease:
        assert all(row["attempt_conflict"] and "attempt_start_id" not in row for row in timeline)
    else:
        assert timeline[1]["attempt_start_id"] == "started"
        assert all(row["attempt_id"] == "A" and not row.get("attempt_conflict") for row in timeline)


@pytest.fixture
def exhausted_attempt(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from zf.core.events.log import EventLog
    from zf.core.events.writer import EventWriter
    from zf.runtime import task_attempt_runtime as attempts

    row = dict(task_id="T", attempt_id="A", run_id="run-a", ordinal=3,
               operation_id="private-op", dispatch_id="private-dispatch", lease_id="private-lease")
    log = EventLog(tmp_path / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")
    workflow = SimpleNamespace(task_attempt=SimpleNamespace(mode="enforce", max_attempts=3))
    runtime = SimpleNamespace(event_log=log, event_writer=writer, config=SimpleNamespace(workflow=workflow))
    monkeypatch.setattr(attempts, "task_attempt_store", lambda _: SimpleNamespace(update=lambda *a, **kw: None))
    writer.append(ZfEvent(type="task.attempt.started", actor="orchestrator", task_id="T",
                          correlation_id="run-a", payload=attempts.task_attempt_identity(row)))
    attempts._emit_attempt_failure(runtime, row, reason="lease_expired")
    return log.read_all()


def test_studio_keeps_failed_attempt_and_raw_evidence_after_enforced_deadletter(exhausted_attempt):
    start, failure, deadletter = exhausted_attempt
    inputs = sources(events=list(enumerate(exhausted_attempt, 1)))
    studio = build_sdlc_graph(inputs, studio=True)["timeline"]
    assert [row["id"] for row in studio] == [start.id, failure.id]
    assert studio[1]["type"] == "task.attempt.failed" and studio[1]["seq"] == 2
    assert studio[1]["attempt_start_id"] == start.id
    assert studio[1]["deadletter_event_id"] == deadletter.id
    assert "private-" not in repr(studio) and not any(row.get("attempt_conflict") for row in studio)
    full = build_sdlc_graph(inputs)["timeline"]
    assert [row["id"] for row in full] == [start.id, failure.id, deadletter.id]
    assert "deadletter_event_id" not in full[1]


@pytest.mark.parametrize("fault", [
    "lease_id", "operation_id", "dispatch_id", "workflow_run_id", "task_id",
    "missing", "retryable", "shadow", "actor", "origin", "owner", "reversed", "duplicate",
    "cause", "failure_class", "placement_epoch", "reconciled_shadow_expiry",
])
def test_studio_does_not_fold_a_conflicting_deadletter(exhausted_attempt, fault):
    start, failure, deadletter = exhausted_attempt
    if fault == "missing":
        start.payload.pop("lease_id")
    elif fault == "reconciled_shadow_expiry":
        failure.payload["reconciled_shadow_expiry"] = True
    elif fault == "retryable":
        failure.payload["retryable"] = True
    elif fault == "shadow":
        failure.payload["mode"] = "shadow"
    elif fault == "actor":
        deadletter.actor = "other"
    elif fault == "origin":
        deadletter.origin = "worker"
    elif fault == "cause":
        deadletter.causation_id = start.id
    elif fault == "owner":
        deadletter.payload["recovery_owner"] = "scheduler"
    elif fault == "reversed":
        exhausted_attempt.reverse()
    elif fault == "duplicate":
        exhausted_attempt.append(deepcopy(deadletter))
    else:
        deadletter.payload[fault] = "different"
    studio = build_sdlc_graph(sources(events=list(enumerate(exhausted_attempt, 1))), studio=True)["timeline"]
    assert len(studio) == len(exhausted_attempt)
    assert any(row.get("attempt_conflict") for row in studio)
    assert all("deadletter_event_id" not in row for row in studio)
