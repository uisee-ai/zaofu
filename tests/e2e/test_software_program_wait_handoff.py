"""A proposed program waits on the native Plan and resumes a candidate created during an offline interval."""

import hashlib
from pathlib import Path
from types import SimpleNamespace

from tests.e2e.generic_workflow_complex_support import (
    _RecordingTransport,
    _execute_action,
)
from tests.test_plan_artifact_package import _fixture_port
from tests.test_software_program_pipeline import SOURCE
from tests.test_workflow_registered_controller import assembly
from zf.cli.flow import build_flow_intake, build_flow_submit_preview
from zf.core.config.loader import load_config
from zf.core.events.model import ZfEvent
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.control_actions import ControlledActionService
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.plan_admission import emit_task_map_admitted
from zf.runtime.plan_artifact_package import (
    build_plan_artifact_package,
    package_event_payload,
    write_plan_artifact_package,
)
from zf.runtime.software_program_wait import reconcile
from zf.runtime.task_pipeline_runtime import admit_task_pipeline_generation
from zf.runtime.workflow_program_proposal import DRAFT_REF, SYNTHESIS_V2
from zf.runtime.workflow_requests import revise_workflow_request
from zf.runtime.workflow_synthesis import run_workflow_synthesis


def submitted_software_program(
    assembly, monkeypatch, *, allow_revision=False, runtime_factory=None
):
    base, state, _, body, writer = assembly
    root = base.parent
    monkeypatch.chdir(root)
    run = "parcel-integration"
    intake = build_flow_intake(
        kind="prd",
        source_ref="prd.md",
        target_root=".",
        objective="Ship the parcel utility",
        source="cli",
        project_id="demo",
        request_id=run,
        project_root=root,
        output=root / "docs" / "parcel.md",
    )
    request = revise_workflow_request(
        state,
        Path(intake["workflow_input_manifest_ref"]),
        actor="operator",
        confirm=True,
        writer=writer,
    )
    body.update(
        schema_version=SYNTHESIS_V2,
        request_id=request["request_id"],
        request_revision=request["revision"],
        requirement_ref=request["requirement_spec_ref"],
        requirement_digest=request["requirement_spec_digest"],
        returned_program={"source": SOURCE},
    )
    body["short_flow_spec"].update(program_ref=DRAFT_REF, intent="software_delivery")
    synthesized = run_workflow_synthesis(
        state_dir=state,
        writer=writer,
        project_root=root,
        config=load_config(base),
        request_id=run,
        actor="test",
        candidate_result=body,
        operation_context={
            "author_program": True,
            "allow_program_revision": allow_revision,
        },
    )
    preview = build_flow_submit_preview(
        config_path=base,
        intake_path=Path(intake["intake_ref"]),
        flow_kind="prd",
        allow_missing_env=True,
        synthesis_result_ref=synthesized.result_ref,
    )
    assert preview["proposal"]["approval_status"] == "approvable", preview["proposal"][
        "blockers"
    ]
    svc = ControlledActionService(
        state,
        writer,
        config=load_config(base),
        project_root=root,
        actor="owner",
        source="test",
        surface="test",
    )
    proposal = preview["proposal"]
    refs = {
        "proposal_ref": preview["proposal_ref"],
        "proposal_digest": proposal["proposal_digest"],
    }
    assert _execute_action(
        svc,
        writer,
        "workflow-config-apply",
        {
            **refs,
            "proposal_id": proposal["proposal_id"],
            "validation_result_ref": proposal["validation_result_ref"],
            "approval_ref": "owner:parcel",
            "idempotency_key": run,
        },
    )["ok"]
    for name in ("kanban.json", "feature_list.json"):
        if not (state / name).exists():
            (state / name).write_text("[]")
    # The test transport is synchronous; register the provisioned local watcher as in the live qualification.
    from tests.e2e.program_real_provider_drill import own_watcher

    own_watcher(state, load_config(base))
    submitted = _execute_action(
        svc,
        writer,
        "workflow-submit",
        {
            **refs,
            "request_id": run,
            "intake_ref": intake["intake_ref"],
            "kind": "prd",
            "allow_missing_env": True,
            "reason": "parcel integration",
        },
    )
    assert submitted["ok"], submitted
    (inv,) = writer.event_log.query(type="workflow.invoke.requested")
    config = load_config(base)
    runtime = (
        runtime_factory(state, config, root)
        if runtime_factory
        else Orchestrator(state, config, _RecordingTransport(), project_root=root)
    )
    runtime._on_workflow_invoke_requested(inv)
    assert inv.origin != "kernel"
    assert reconcile(runtime) and not writer.event_log.query(
        type="workflow.program.plan.bound"
    )
    return state, run, inv, runtime, base


def bind_software_plan(runtime, inv, tasks, extra_ports=()):
    state, run = runtime.state_dir, inv.payload["workflow_run_id"]
    contract = inv.payload["run_contract_ref"]
    port = _fixture_port(state, "task_map", {"tasks": tasks})
    package = build_plan_artifact_package(
        workflow_run_id=run,
        flow_kind="prd",
        producer_stage_id="prd-plan",
        run_contract={
            "ref": contract,
            "sha256": hashlib.sha256((state / contract).read_bytes()).hexdigest(),
            "contract_digest": inv.payload["run_contract_digest"],
        },
        plan_revision="r1",
        task_map_generation="g1",
        produced=[port, *extra_ports],
        required_ports=["task_map"],
    )
    ref = write_plan_artifact_package(state, package)
    writer = runtime.event_writer
    writer.append(
        ZfEvent(
            type="plan.artifact_package.admitted",
            actor="zf-cli",
            origin="kernel",
            correlation_id=run,
            payload={
                **package_event_payload(package, ref, status="admitted"),
                "mode": "blocking",
                "source_event_id": inv.id,
            },
        )
    )
    context = {
        "workflow_run_id": run,
        "flow_kind": "prd",
        "task_map_ref": port["ref"],
        "source_index_ref": port["ref"],
        "task_map_generation": "g1",
        "plan_artifact_package_id": ref["package_id"],
        "plan_artifact_package_ref": ref["ref"],
        "plan_artifact_package_digest": ref["sha256"],
    }
    trigger = writer.append(
        ZfEvent(
            type="task_map.ready",
            actor="zf-cli",
            origin="kernel",
            correlation_id=run,
            payload=context,
        )
    )
    data = SimpleNamespace(task_map_ref=port["ref"], task_map_path=state / port["ref"])
    args = {
        "trigger_event": trigger,
        "stage_id": "prd-lanes-impl",
        "trace_id": run,
        "loaded": data,
        "task_items": tasks,
    }
    mapping = emit_task_map_admitted(runtime, **args)
    gen = admit_task_pipeline_generation(
        runtime, task_map_admitted_event=mapping, **args
    )
    assert gen is not None
    return context, gen, port


def test_submitted_software_program_joins_native_plan_and_late_candidate(
    assembly, monkeypatch
):
    state, run, inv, runtime, base = submitted_software_program(assembly, monkeypatch)
    root = base.parent
    context, gen, port = bind_software_plan(runtime, inv, [{"task_id": "PARCEL-A"}])
    writer = runtime.event_writer
    assert reconcile(runtime)
    (bound,) = writer.event_log.query(type="workflow.program.plan.bound")
    assert bound.payload["generation_ref"]["generation_event_id"] == gen.id
    receipt = write_immutable_json_sidecar(
        state,
        {"task_id": "PARCEL-A", "workflow_run_id": run},
        root="integration-receipts",
        kind="task_integration_receipt",
        schema_version="task-integration-receipt.v1",
        created_by="integration",
    )
    writer.append(
        ZfEvent(
            type="integration.queue.integrated",
            actor="zf-cli",
            origin="kernel",
            task_id="PARCEL-A",
            correlation_id=run,
            payload={"workflow_run_id": run, "receipt_ref": receipt},
        )
    )
    head = gen.payload["dispatch_base_commit"]
    frozen = {
        **context,
        "schema_version": "candidate-freeze-receipt.v1",
        "status": "frozen",
        "candidate_head_commit": head,
        "fanout_id": "parcel-candidate",
        "candidate_ref": "refs/heads/main",
        "candidate_base_commit": head,
        "generation_id": gen.payload["generation_id"],
        "task_map_digest": port["sha256"],
        "task_ids": ["PARCEL-A"],
        "completed_task_ids": ["PARCEL-A"],
        "superseded_task_ids": [],
        "task_integration_receipt_refs": [receipt],
    }
    desc = write_immutable_json_sidecar(
        state,
        frozen,
        root="candidate-freeze-receipts",
        kind="candidate_freeze_receipt",
        schema_version=frozen["schema_version"],
        created_by="task-pipeline-freezer",
    )
    candidate = writer.append(
        ZfEvent(
            type="candidate.ready",
            actor="zf-cli",
            origin="kernel",
            correlation_id=run,
            payload={
                **frozen,
                "target_commit": frozen["candidate_head_commit"],
                "freeze_receipt_ref": desc,
                "freeze_receipt_digest": desc["sha256"],
            },
        )
    )
    restarted = Orchestrator(
        state, load_config(base), _RecordingTransport(), project_root=root
    )
    assert reconcile(restarted, candidate=candidate) and reconcile(
        restarted, candidate=candidate
    )
    (result,) = writer.event_log.query(type="workflow.program.candidate.bound")
    assert result.payload["candidate_event_id"] == candidate.id
    assert result.payload["freeze_receipt_ref"] == desc
    # The WRC tick redelivers the original candidate after downtime, then observes its native fanout.
    released = []
    monkeypatch.setattr(
        restarted, "_fanout_stage_matches_trigger_event", lambda *_: True
    )

    def start(original):
        released.append(original.id)
        assert reconcile(restarted, candidate=original)
        for stage in restarted.config.workflow.stages:
            if stage.trigger == "candidate.ready" and stage.topology == "fanout_reader":
                writer.append(
                    ZfEvent(
                        type="fanout.started",
                        origin="kernel",
                        actor="zf-cli",
                        payload={"stage_id": stage.id, "trigger_event_id": original.id},
                    )
                )

    monkeypatch.setattr(restarted, "_maybe_start_reader_fanout", start)
    assert reconcile(restarted, resume_readers=True) and reconcile(
        restarted, resume_readers=True
    )
    assert released == [candidate.id]
