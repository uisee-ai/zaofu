"""An approved, live Run can add future evidence through its configured OA only once."""

import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from tests.e2e.generic_workflow_complex_support import _RecordingTransport
from tests.e2e.test_program_frontier_handoff import SOURCE, answer, setup
from zf.core.config.loader import load_config
from zf.core.workflow.run_program_schema import RunProgramError
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_program_revision_request import revise
from zf.runtime.workflow_program_revisions import ADMITTED, DECISION, admit_revision


def live(root, monkeypatch, revisable=True, origin=None):
    monkeypatch.chdir(root)
    state, path, writer, keys = setup(root, revisable=revisable, origin=origin)
    runtime = Orchestrator(
        state, load_config(path), _RecordingTransport(), project_root=root
    )
    (source,) = writer.event_log.query(type="workflow.invoke.requested")
    assert runtime._on_workflow_invoke_requested(source)
    runtime.run_once(events=[])
    control = runtime.config.workflow.flow_metadata["program_control"]
    return runtime, source.payload["workflow_run_id"], control, keys


def future(roles, label="extra"):
    source = SOURCE.replace(
        "    report =",
        f'    supplemental = await run.agent("agent.read", step="{label}", task="Check bound inventory for independently evidenced omissions", inputs=[diff], output="note")\n    report =',
    )
    source = source.replace(
        "inputs=[diff, reviews]", "inputs=[diff, reviews, supplemental]"
    )
    return {
        "impact": "within_contract",
        "source": source,
        "roles": {**roles, label: "collector-a"},
    }


def child(runtime, event):
    manifest = json.loads(
        (
            runtime.state_dir / "fanouts" / event.payload["fanout_id"] / "manifest.json"
        ).read_text()
    )
    return manifest["children"][0]


def test_revise_with_oa_inherits_admitted_work_and_delivers_once(tmp_path, monkeypatch):
    runtime, run, control, keys = live(tmp_path, monkeypatch)
    writer = runtime.event_writer
    (first,) = writer.event_log.query(type="fanout.child.dispatched")
    cursor = len(writer.event_log.read_all())
    answer(runtime.state_dir, writer, child(runtime, first), 0, keys)
    events = writer.event_log.read_all()
    # Admit the completed result before selecting any later operation.
    assert any(e.type == "workflow.call.result.admitted" for e in events)
    calls = []

    class OA:
        def run_turn(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(ok=True, reply=json.dumps(future(control["roles"])))

    original = control["ir"]["compiled_sha256"]
    result = revise(
        runtime,
        run_id=run,
        parent=original,
        feedback="Add a supplemental evidence check",
        agent=OA(),
    )
    assert result["status"] == "admitted", result
    assert (
        revise(
            runtime,
            run_id=run,
            parent=original,
            feedback="Add a supplemental evidence check",
            agent=OA(),
        )
        == result
    )
    assert len(calls) == 1 and calls[0]["permission_profile"] == "read_only"
    (entry,) = writer.event_log.query(type=ADMITTED)
    assert len(entry.payload["inherited_evidence"]) == 1
    assert entry.payload["changed_steps"] == ["extra", "report"]
    answered = {first.payload["operation_id"]}
    names = ["inventory"]
    runtime = Orchestrator(
        runtime.state_dir, runtime.config, _RecordingTransport(), project_root=tmp_path
    )
    for _ in range(25):
        events = writer.event_log.read_all()
        batch, cursor = events[cursor:], len(events)
        runtime.run_once(events=batch)
        for event in writer.event_log.query(type="fanout.child.dispatched"):
            if event.payload["operation_id"] in answered:
                continue
            item = child(runtime, event)
            pin = hydrate_sidecar_ref(
                runtime.state_dir, item["payload"]["program_step_ref"]
            ).payload
            names.append(pin["stage_id"])
            answer(runtime.state_dir, writer, item, 0, keys)
            answered.add(event.payload["operation_id"])
        if writer.event_log.query(type="run.goal.completed"):
            break
    assert names == ["inventory", "extra", "report", "verify"]
    assert len(writer.event_log.query(type="artifact.delivery.verified")) == 1
    assert len(writer.event_log.query(type="run.goal.completed")) == 1


def test_parent_cas_and_origin_decisions(tmp_path, monkeypatch):
    runtime, run, control, _ = live(tmp_path, monkeypatch)
    parent = control["ir"]["compiled_sha256"]
    roles = control["roles"]

    def submit(draft):
        return admit_revision(
            runtime, run_id=run, parent=parent, feedback="review evidence", draft=draft
        )

    weakened = future(roles)
    weakened["source"] = weakened["source"].replace(
        'if diff["changes"]:', 'if not diff["changes"]:'
    )
    assert submit(weakened)["status"] == "needs_decision"
    denied = {**future(roles), "impact": "expand_effect"}
    prior = submit(denied)
    assert (
        prior["origin_binding"]["surface"] == "cli"
        and prior["next_owner"] == "request_owner"
    )
    assert submit(denied)["decision_token"] == prior["decision_token"]
    assert len(runtime.event_log.query(type=DECISION)) == 2

    def race(label):
        try:
            return submit(future(roles, label))["status"]
        except RunProgramError as exc:
            return str(exc)

    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(race, ["extra", "another"]))
    assert sorted(outcomes) == ["Program revision parent is stale", "admitted"]
    assert len(runtime.event_log.query(type=ADMITTED)) == 1


def test_frozen_run_never_contacts_oa_for_revision(tmp_path, monkeypatch):
    runtime, run, control, _ = live(tmp_path, monkeypatch, revisable=False)
    with pytest.raises(RunProgramError, match="frozen"):
        revise(
            runtime,
            run_id=run,
            parent=control["ir"]["compiled_sha256"],
            feedback="add check",
            agent=object(),
        )


@pytest.mark.parametrize(
    "origin",
    [
        {"channel_id": "parcels", "thread_id": "owner-thread"},
        {"conversation_id": "parcel-chat", "thread_key": "owner-thread"},
    ],
)
def test_material_changes_return_to_exact_original_thread(
    tmp_path, monkeypatch, origin
):
    from zf.runtime.workflow_program_decisions import add_program_nodes
    from zf.web.agent_conversation_store import AgentConversationStore

    runtime, run, control, _ = live(tmp_path, monkeypatch, origin=origin)
    draft = {**future(control["roles"]), "impact": "change_goal"}
    args = {
        "run_id": run,
        "parent": control["ir"]["compiled_sha256"],
        "feedback": "ship new target",
        "draft": draft,
    }
    first = admit_revision(runtime, **args)
    assert first == admit_revision(runtime, **args)
    assert len(runtime.event_log.query(type=ADMITTED)) == 0
    (notice,) = runtime.event_log.query(type=DECISION)
    nodes = {}

    def node(identity, kind, label, **options):
        nodes[identity] = options
        return identity

    add_program_nodes(
        node,
        lambda *a, **kw: None,
        "run:" + run,
        run,
        list(enumerate(runtime.event_log.read_all())),
    )
    projected = nodes["program:" + notice.id]
    assert (
        projected["next_owner"] == "request_owner"
        and projected["origin_binding"] == first["origin_binding"]
    )
    if "channel_id" in origin:
        (notice,) = runtime.event_log.query(type="channel.state_update.posted")
        assert (notice.payload["channel_id"], notice.payload["thread_id"]) == (
            "parcels",
            "owner-thread",
        )
    else:
        store = AgentConversationStore(runtime.state_dir)
        messages = store.list_messages(
            project_id="demo", conversation_id="parcel-chat", thread_id="owner-thread"
        )["items"]
        assert len(messages) == 1 and first["decision_token"] in messages[0]["content"]
        assert not store.list_messages(
            project_id="demo", conversation_id="parcel-chat", thread_id="wrong"
        )["items"]


def test_unknown_host_effect_keeps_original_operation(tmp_path, monkeypatch):
    from zf.runtime.workflow_operation import WorkflowOperationService

    runtime, run, control, _ = live(tmp_path, monkeypatch)
    svc = WorkflowOperationService(
        state_dir=runtime.state_dir,
        event_log=runtime.event_log,
        event_writer=runtime.event_writer,
    )
    op = svc.ensure_operation(
        workflow_run_id=run,
        operation_id="pending-host",
        operation_type="host.probe",
        role_instance="workflow-host",
        parent_stage_id="pending-probe",
        active_attempt_id="attempt-1",
        request={"scope": "preauthorized"},
    )
    svc.mark_started(
        operation_id="pending-host",
        workflow_run_id=run,
        request_hash=op.request_hash,
        active_attempt_id="attempt-1",
        dispatch_id="host-once",
        role_instance="workflow-host",
    )
    args = {
        "run_id": run,
        "parent": control["ir"]["compiled_sha256"],
        "feedback": "another check",
        "draft": future(control["roles"]),
    }
    result = admit_revision(runtime, **args)
    assert result["status"] == "needs_decision" and "pending-host" in result["reason"]
    assert admit_revision(runtime, **args) == result
    assert not runtime.event_log.query(type=ADMITTED)
    assert (
        sum(
            e.payload.get("operation_id") == "pending-host"
            for e in runtime.event_log.query(type="workflow.operation.started")
        )
        == 1
    )
