import copy

import pytest

from tests.test_plan_artifact_package import _package
from tests.test_workflow_registered_controller import assembly
from zf.core.config.loader import load_config
from zf.core.events.model import ZfEvent
from zf.core.workflow.software_run_program import compile_software_program
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.plan_artifact_package import (
    package_event_payload,
    write_plan_artifact_package,
)
from zf.runtime.software_program_proposal import proposal_software_ref
from zf.runtime.workflow_program_pipeline import (
    PipelineBindingError,
    await_task_pipeline,
    plan_generation,
)
from zf.runtime.workflow_program_proposal import DRAFT_REF, SYNTHESIS_V2, review_program
from zf.runtime.workflow_proposal import materialize_synthesized_workflow_candidate
from zf.runtime.workflow_requests import load_workflow_request
from zf.runtime.workflow_synthesis import run_workflow_synthesis

SOURCE = """async def main(run, request):
    generation = await run.tool("software.plan-generation", step="approved-plan", inputs=[request], output="generation")
    candidate = await run.await_task_pipeline(step="await-integrated-software", generation_ref=generation)
    return {"candidate":candidate}
"""


def test_native_prd_program_is_frozen_and_keeps_controller_and_software_gates(assembly):
    base, state, request, result, writer = assembly
    result["schema_version"] = SYNTHESIS_V2
    result["short_flow_spec"].update(program_ref=DRAFT_REF, intent="software_delivery")
    result["returned_program"] = {"source": SOURCE}
    outcome = run_workflow_synthesis(
        state_dir=state,
        writer=writer,
        project_root=base.parent,
        config=load_config(base),
        request_id=request["request_id"],
        actor="test",
        candidate_result=result,
        operation_context={"author_program": True},
    )
    latest = load_workflow_request(state, request["request_id"])
    info = review_program(state, latest)
    assert info["initial_frontier"]["next_owner"] == "planner"
    assert info["ir"] == compile_software_program(SOURCE)
    from zf.runtime.workflow_synthesis_recovery import read_synthesis_candidate
    recovered = read_synthesis_candidate(state, latest["synthesis_ref"], latest)
    assert recovered["returned_program"]["source"] == SOURCE
    assert recovered["short_flow_spec"]["program_ref"] == DRAFT_REF
    with pytest.raises(ValueError, match="binding is stale"):
        read_synthesis_candidate(state, latest["synthesis_ref"], {**latest, "revision":latest["revision"]+1})
    path = materialize_synthesized_workflow_candidate(
        state,
        request=latest,
        base_config_path=base,
        synthesis_result_ref=outcome.result_ref,
        flow_kind="prd",
    )
    cfg = load_config(path)
    assert cfg.workflow.orchestration.normal_frontier_owner == "wrc"
    from zf.core.config.stage_teams import authorized_judges

    assert authorized_judges(cfg)
    assert {"prd-plan", "prd-lanes-impl", "prd-lanes-verify", "prd-lanes-final"} <= {
        s.id for s in cfg.workflow.stages
    }
    assert info["completion_profile"]["id"] == "software_delivery"
    assert (
        proposal_software_ref(
            state,
            {
                "proposal": {
                    "short_flow_spec_ref": outcome.result["short_flow_spec_ref"],
                    "flow_family": "PrdFlow",
                    "request_id": request["request_id"],
                    "request_revision": latest["revision"],
                    "requirement_spec_digest": latest["requirement_spec_digest"],
                }
            },
        )
        == info["reference"]
    )


@pytest.mark.parametrize(
    "wrong",
    [
        SOURCE.replace("generation_ref=generation", "generation_ref=request"),
        SOURCE.replace(
            'return {"candidate":candidate}', 'return {"candidate":generation}'
        ),
        SOURCE.replace("software.plan-generation", "host.probe"),
    ],
)
def test_software_source_cannot_promise_an_unbound_candidate(wrong):
    with pytest.raises(ValueError):
        compile_software_program(wrong)


def events_for(state):
    package = _package(state)
    descriptor = write_plan_artifact_package(state, package)
    mapping = next(p for p in package["produced"] if p["logical_name"] == "task_map")

    def event(kind, body, **kwargs):
        return ZfEvent(
            type=kind,
            actor="zf-cli",
            origin="kernel",
            correlation_id="run-1",
            payload=body,
            **kwargs,
        )

    admitted = event(
        "plan.artifact_package.admitted",
        package_event_payload(package, descriptor, status="admitted"),
    )
    mapping = event(
        "task_map.admitted",
        {
            "task_ids": ["A", "B"],
            "task_map_ref": mapping["ref"],
            "task_map_digest": mapping["sha256"],
            "trigger_event_id": "plan-trigger",
        },
    )
    gen = event(
        "task.pipeline.generation.admitted",
        {
            **mapping.payload,
            "schema_version": "task-pipeline-generation.v1",
            "workflow_run_id": "run-1",
            "flow_kind": "prd",
            "frontier_owner": "wrc",
            "generation_id": "generation-1",
            "task_map_generation": "g1",
            "task_map_admitted_event_id": mapping.id,
            "plan_artifact_package_ref": descriptor["ref"],
            "plan_artifact_package_digest": descriptor["sha256"],
            "plan_artifact_package_id": descriptor["package_id"],
        },
        causation_id=mapping.id,
    )
    events = [admitted, mapping, gen]
    refs = []
    for task in ("A", "B"):
        receipt = write_immutable_json_sidecar(
            state,
            {
                "schema_version": "task-integration-receipt.v1",
                "workflow_run_id": "run-1",
                "task_id": task,
            },
            root="integration-receipts",
            kind="task_integration_receipt",
            schema_version="task-integration-receipt.v1",
            created_by="candidate-integration",
        )
        refs.append(receipt)
        events.append(
            event(
                "integration.queue.integrated",
                {"workflow_run_id": "run-1", "receipt_ref": receipt},
                task_id=task,
            )
        )
    expected = {
        k: gen.payload[k]
        for k in (
            "workflow_run_id",
            "generation_id",
            "task_map_generation",
            "task_map_digest",
            "plan_artifact_package_ref",
            "plan_artifact_package_digest",
            "task_ids",
        )
    }
    frozen = {
        "schema_version": "candidate-freeze-receipt.v1",
        **expected,
        "status": "frozen",
        "candidate_head_commit": "a" * 40,
        "completed_task_ids": ["A", "B"],
        "superseded_task_ids": [],
        "task_integration_receipt_refs": refs,
    }

    def ready(body):
        receipt = write_immutable_json_sidecar(
            state,
            body,
            root="candidate-freeze-receipts",
            kind="candidate_freeze_receipt",
            schema_version=body["schema_version"],
            created_by="task-pipeline-freezer",
        )
        return event(
            "candidate.ready",
            {
                **body,
                "target_commit": body["candidate_head_commit"],
                "freeze_receipt_ref": receipt,
                "freeze_receipt_digest": receipt["sha256"],
            },
        )

    return package["run_contract_digest"], events, frozen, ready


def test_pipeline_wait_is_order_independent_and_rejects_cross_scope_and_partial_freezes(
    tmp_path,
):
    digest, events, body, ready = events_for(tmp_path)
    current = plan_generation(tmp_path, events, "run-1", contract_digest=digest)

    def wait(stream, ref=current):
        return await_task_pipeline(tmp_path, stream, run_id="run-1", generation_ref=ref)

    assert wait(events)["status"] == "waiting"
    frozen = ready(body)
    assert wait([*events, frozen]) == wait([*events, frozen, frozen])
    assert wait([*events, frozen])["candidate_event_id"] == frozen.id
    for diff in ({"workflow_run_id": "other"}, {"generation_id": "old"}):
        assert wait([*events, ready({**body, **diff})])["status"] == "waiting"
        with pytest.raises(PipelineBindingError):
            wait(events, {**current, **diff})
    for diff in (
        {"completed_task_ids": ["A"]},
        {"task_map_generation": "old"},
        {"task_integration_receipt_refs": []},
    ):
        with pytest.raises(PipelineBindingError):
            wait([*events, ready({**body, **diff})])
    stale = copy.deepcopy(events[2])
    stale.payload.update(generation_id="generation-2", frontier_owner="run_manager")
    with pytest.raises(PipelineBindingError):
        wait([*events, frozen, stale])


def test_no_generation_before_formal_plan_and_owner_binding(tmp_path):
    digest, events, _, _ = events_for(tmp_path)
    assert (
        plan_generation(tmp_path, events[:2], "run-1", contract_digest=digest) is None
    )
    with pytest.raises(PipelineBindingError):
        plan_generation(tmp_path, events[1:], "run-1", contract_digest=digest)
    with pytest.raises(PipelineBindingError):
        plan_generation(tmp_path, events, "run-1", contract_digest="wrong")


@pytest.mark.parametrize("change", ["format", "content", "digest"])
def test_pipeline_validates_original_map_and_archived_port(tmp_path, change):
    import hashlib
    import json

    digest, events, _, _ = events_for(tmp_path)
    spec = json.loads((tmp_path / events[2].payload["task_map_ref"]).read_bytes())
    if change == "content":
        spec["extra"] = 1
    target = tmp_path / "artifacts" / "fanouts" / "plan" / "task_map.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps(spec, indent=4))
    sha = hashlib.sha256(target.read_bytes()).hexdigest()
    for e in events[1:3]:
        e.payload.update(task_map_ref=str(target.relative_to(tmp_path)),
                         task_map_digest="a" * 64 if change == "digest" else sha)
    if change == "format":
        current = plan_generation(tmp_path, events, "run-1", contract_digest=digest)
        assert current["task_map_digest"] == sha
    else:
        with pytest.raises(PipelineBindingError):
            plan_generation(tmp_path, events, "run-1", contract_digest=digest)
