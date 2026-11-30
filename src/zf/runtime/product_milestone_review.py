"""Authorize an independent native Reader on a milestone's pinned integration receipts."""

from collections.abc import Mapping

from zf.core.events.model import ZfEvent
from zf.core.workflow.run_program_schema import digest
from zf.runtime.call_result_envelope import (
    hydrate_call_result_envelope,
    write_immutable_json_sidecar,
)
from zf.runtime.product_acceptance import validate_product_acceptance_report
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_operation import reduce_workflow_operations

STAGE = "product-milestone-review"
REQUESTED = "workflow.program.milestone.review_requested"


def review_result(state, scope, semantic, *, admitted=False):
    value = (semantic.get("outputs") or {}).get("result")
    if not isinstance(value, Mapping):
        raise ValueError(
            "A milestone Reader must submit outputs.result with the observed journeys"
        )
    expected = {
        k: scope[k]
        for k in (
            "workflow_run_id",
            "task_map_generation",
            "target_commit",
            "candidate_ref",
            "product_acceptance_spec_ref",
            "product_acceptance_spec_digest",
        )
    }
    spec = hydrate_sidecar_ref(state, scope["spec_ref"]).payload
    ids = set(scope["journey_ids"])
    scoped = {
        **spec,
        "user_journeys": [
            {**j, "mandatory": True}
            for j in spec["user_journeys"]
            if j["journey_id"] in ids
        ],
    }
    if not ids or {j["journey_id"] for j in scoped["user_journeys"]} != ids:
        raise ValueError("Milestone scope must resolve every assigned journey")
    validate_product_acceptance_report(value, spec=scoped, expected=expected)
    verdict = value["verdict"]
    # The workflow-read scratch uses status/recommendation before the adapter
    # records the canonical verdict. Only an explicit positive vote can pass.
    outer_verdict = semantic.get("verdict")
    voted_pass = outer_verdict == "passed" if outer_verdict is not None else (
        semantic.get("status") == "passed" and semantic.get("recommendation") == "approve"
    )
    if verdict == "passed" and (
        not voted_pass or semantic.get("status") not in (None, "passed")
        or semantic.get("recommendation") not in (None, "approve")
        or semantic.get("execution_status") == "failed"
    ):
        raise ValueError(
            "outputs.result.verdict=passed requires a matching workflow-read vote: "
            "status=passed and recommendation=approve, or an explicit verdict=passed. "
            "Preserve the Reader's own judgment and cite the pinned evidence in each assertion."
        )
    if not admitted and voted_pass and verdict != "passed":
        raise ValueError("The outer workflow-read vote passes but outputs.result.verdict does not")
    if (
        admitted
        and verdict == "passed"
        and semantic.get("execution_status") != "completed"
    ):
        raise ValueError(
            "An incomplete Reader operation cannot establish a passing milestone"
        )
    refs = {(d["ref"], d["sha256"]) for d in scope["target_evidence"]}
    for row in value["journey_results"]:
        for observation in (row, *row.get("assertion_results", [])):
            cited = {
                (d["ref"], d["sha256"]) for d in observation.get("evidence_refs", [])
            }
            if observation["status"] == "passed" and not refs.intersection(cited):
                raise ValueError(
                    "Each passing milestone observation must cite original evidence on the pinned target"
                )
    return verdict


def _submission_scope(state, request):
    ref = request["product_milestone_scope_ref"]
    scope = hydrate_sidecar_ref(state, ref).payload
    if (
        ref.get("kind") != "product_milestone_scope"
        or scope.get("schema_version") != "product-milestone-scope.v1"
        or scope.get("role") != request.get("role_instance")
        or request.get("target_commit") != scope["target_commit"]
        or request.get("workflow_run_id") != scope["workflow_run_id"]
    ):
        raise ValueError(
            "Milestone review has a different Run, target or assigned Reader"
        )
    return scope


def validate_submission(state, request, semantic, *, admitted=False):
    return review_result(state, _submission_scope(state, request), semantic, admitted=admitted)


def admitted_observation_refs(state, request, report):
    """Recover only original scoped receipts cited by the signed journey or assertion."""
    try:
        scope = _submission_scope(state, request)
        review_result(state, scope, report, admitted=True)
        journeys = report["outputs"]["result"]["journey_results"]
        cited = {(ref["ref"], ref["sha256"]) for journey in journeys
                 for observation in (journey, *journey.get("assertion_results", []))
                 for ref in observation.get("evidence_refs", [])}
        return [ref for ref in scope["target_evidence"] if (ref["ref"], ref["sha256"]) in cited]
    except (KeyError, OSError, TypeError, ValueError):
        return []


def prior_reviews(state, events, run):
    ops = reduce_workflow_operations(events, workflow_run_id=run)
    reviews = {}
    for e in events:
        op = ops.get(e.payload.get("operation_id")) or {}
        if (
            e.type != "workflow.call.result.admitted"
            or e.origin != "kernel"
            or e.payload.get("admission_status") != "admitted"
            or e.payload.get("workflow_run_id") != run
            or op.get("parent_stage_id") != STAGE
            or not op.get("request_ref")
        ):
            continue
        request = hydrate_sidecar_ref(state, op["request_ref"]).payload["request"]
        ref = request.get("product_milestone_scope_ref")
        if not ref:
            continue
        envelope = hydrate_call_result_envelope(state, e.payload["envelope_ref"])
        identity = envelope["identity"]
        if (
            e.payload.get("mode") != "blocking"
            or any(
                identity.get(k) != e.payload.get(k)
                for k in (
                    "workflow_run_id",
                    "operation_id",
                    "attempt_id",
                    "request_hash",
                )
            )
            or identity.get("request_hash") != op.get("request_hash")
            or identity.get("producer_role") != request.get("role_instance")
            or identity.get("attempt_id") != request.get("active_attempt_id")
            or any(
                envelope["control_result"].get(k)
                != (e.payload.get("control_result_ref") or {}).get(k)
                for k in ("ref", "sha256", "schema_version")
            )
        ):
            continue
        result = hydrate_sidecar_ref(state, envelope["control_result"]).payload
        verdict = validate_submission(state, request, result, admitted=True)
        scope = hydrate_sidecar_ref(state, ref).payload
        reviews[scope["review_key"]] = {
            "status": verdict,
            "source_event_id": e.id,
            **({"execution_failure": True} if verdict == "blocked" and result.get("execution_status") == "failed"
               and result.get("failure_class") == "reader_execution_failure" else {}),
            "target_commit": scope["target_commit"],
            "envelope_ref": e.payload["envelope_ref"],
            "scope_ref": ref,
        }
    return reviews


def schedule(runtime, events, scope):
    from zf.runtime.call_result_runtime import prepare_call_operation
    from zf.runtime.fanout import FanoutContext
    from zf.runtime.recovery_authorization import current_run_grant

    run, owner = scope["workflow_run_id"], scope["role"]
    _, err = current_run_grant(runtime.config, events, run)
    if err:
        return
    role = next(
        (
            r
            for r in runtime.config.roles
            if (r.instance_id or r.name) == owner and r.role_kind == "reader"
        ),
        None,
    )
    if not role:
        raise ValueError(
            "The Plan's milestone owner must be a registered independent Reader"
        )
    ref = write_immutable_json_sidecar(
        runtime.state_dir,
        scope,
        root="workflow/program/milestones/scopes",
        kind="product_milestone_scope",
        schema_version="product-milestone-scope.v1",
        created_by="wrc",
    )
    identity = "evt-milestone-request-" + digest([run, scope["review_key"]])[:32]
    req = next(
        (
            e
            for e in events
            if e.id == identity and e.origin == "kernel" and e.actor == "wrc"
        ),
        None,
    )
    if not req:
        req = runtime.event_writer.append(
            ZfEvent(
                id=identity,
                type=REQUESTED,
                origin="kernel",
                actor="wrc",
                causation_id=scope["source_event_id"],
                correlation_id=run,
                payload={
                    "workflow_run_id": run,
                    "scope_ref": ref,
                    "milestone_id": scope["milestone_id"],
                    "target_commit": scope["target_commit"],
                    "next_owner": owner,
                },
            )
        )
    else:
        ref = req.payload["scope_ref"]
        scope = hydrate_sidecar_ref(runtime.state_dir, ref).payload
    context = FanoutContext.create(
        stage_id=STAGE,
        topology="fanout_reader",
        trace_id=run,
        trigger_event_id=req.id,
        target_ref=scope["target_commit"],
        role_instances=[owner],
        identity_scope=req.id,
    )
    child = context.expected_children[0]
    dispatch_id = f"run-{context.fanout_id}-{child.child_id}"
    if any(
        e.type == "fanout.child.dispatched"
        and e.origin == "kernel"
        and e.payload.get("fanout_id") == context.fanout_id
        for e in events
    ):
        return
    if not runtime._ensure_fanout_role_dispatchable(
        role=role,
        fanout_id=context.fanout_id,
        stage_id=STAGE,
        child_id=child.child_id,
        run_id=dispatch_id,
        trace_id=run,
        task_id=scope["pdd_id"],
        causation_id=req.id,
        prepare_only=True,
    ):
        return
    inputs = [
        {
            **d,
            "source_id": "milestone-" + str(i),
            "artifact_id": d["kind"] + ".json",
            "allowed_paths": ["$"],
        }
        for i, d in enumerate([ref, scope["spec_ref"], *scope["raw_evidence"]])
    ]
    required = [
        {k: v[k] for k in ("source_id", "artifact_id")}
        | {
            "artifact_sha256": v["sha256"],
            "json_path": "$",
            "min_returned_bytes": 1,
            "allow_truncated": False,
        }
        for v in inputs
    ]
    from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package

    plan_ref = scope["plan_package_ref"]
    package = hydrate_plan_artifact_package(runtime.state_dir, plan_ref)
    child.payload.update(
        workflow_run_id=run,
        plan_artifact_package_ref=plan_ref["ref"],
        plan_artifact_package_digest=plan_ref["sha256"],
        plan_artifact_package_id="planpkg-" + plan_ref["sha256"],
        plan_revision=package["plan_revision"],
        run_contract_ref=package["run_contract_ref"],
        run_contract_digest=package["run_contract_digest"],
        flow_kind="prd",
        task_id=scope["pdd_id"],
        pdd_id=scope["pdd_id"],
        role_instance=owner,
        stage_id=STAGE,
        child_id=child.child_id,
        fanout_id=context.fanout_id,
        run_id=dispatch_id,
        task_map_generation=scope["task_map_generation"],
        target_ref=scope["target_commit"],
        target_commit=scope["target_commit"],
        input_refs=inputs,
        required_reads=required,
        output_profile_id="workflow-read",
        canonical_success_event="workflow.child.completed",
        canonical_failure_event="workflow.child.failed",
        skills=list(role.skills),
        product_milestone_scope_ref=ref,
        instruction="Check only the pinned milestone journeys against the original integration and smoke receipts. "
        "Return outputs.result as a product_acceptance_report.v1 for the supplied Run, target, specification and assigned journeys. "
        "Copy workflow_run_id, task_map_generation, candidate_ref, target_commit, product_acceptance_spec_ref and "
        "product_acceptance_spec_digest from the scope. Every journey_results item and each nested assertion_results "
        "item needs its own evidence_refs array of {ref, sha256} objects; passing items cite the original target_evidence. "
        "When the evidence passes, return the matching workflow-read status=passed and recommendation=approve. "
        "Report an observed counterexample as rejected, and missing business evidence as blocked. Cite the original receipts.",
    )
    prepared = prepare_call_operation(
        runtime,
        payload=child.payload,
        operation_type="fanout_reader_child",
        operation_key=req.id,
        stage_id=STAGE,
        task_id=scope["pdd_id"],
        dispatch_id=dispatch_id,
        causation_id=req.id,
        correlation_id=run,
    )
    if not prepared.should_dispatch:
        return
    aggregate = {
        "mode": "wait_for_all",
        "child_success_event": "workflow.child.completed",
        "child_failure_event": "workflow.child.failed",
        "success_event": "workflow.program.milestone.reviewed",
        "failure_event": "workflow.program.milestone.unresolved",
    }
    if not any(
        e.type == "fanout.started" and e.payload.get("fanout_id") == context.fanout_id
        for e in events
    ):
        started = context.started_event()
        started.origin = "kernel"
        started.payload.update(
            workflow_run_id=run, pdd_id=scope["pdd_id"], aggregate=aggregate
        )
        runtime.event_writer.append(started)
    runtime._dispatch_reader_fanout_child(
        context=context,
        child=child,
        role=role,
        aggregate=aggregate,
        causation_id=req.id,
        prepared_dispatch={
            "prepared_call": prepared,
            "skill_entries": runtime._record_skill_provenance(
                role=role, task_id=scope["pdd_id"]
            ),
        },
    )
