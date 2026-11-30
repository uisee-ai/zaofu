"""Two approved journeys share a Run; only actual target-bound evidence can travel between milestones."""

from copy import deepcopy
from unittest.mock import patch
import hashlib
import json
import subprocess

import pytest

from tests.e2e.generic_workflow_complex_support import _RecordingTransport
from tests.e2e.test_software_program_wait_handoff import submitted_software_program
from tests.test_product_acceptance import _spec
from tests.test_workflow_registered_controller import assembly
from zf.core.config.loader import load_config
from zf.core.events.model import ZfEvent
from zf.runtime.artifact_read_capability import (
    authorize_artifact_read_from_environment,
    provision_role_artifact_read_credential,
)
from zf.runtime.artifact_read_ledger import read_attempt_artifact
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.plan_artifact_package import (
    build_plan_artifact_package,
    write_plan_artifact_package,
)
from zf.runtime.product_acceptance import validate_product_acceptance_report
from zf.runtime.product_milestone_frontier import handoff
from zf.runtime.product_milestones import acceptance_signature, check_plan_continuity
from zf.runtime.result_submit import (
    provision_role_submit_credential,
    SemanticResultSubmitService,
)
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


def product_spec(run):
    spec = _spec()
    spec.update(
        workflow_run_id=run,
        plan_revision="r1",
        task_map_generation="g1",
        user_journeys=[],
        candidate_reader_assignments=[],
        product_milestones=[],
    )
    for role, name in (("verify-lane-0", "A"), ("verify-lane-1", "B")):
        spec["user_journeys"].append(
            {
                "journey_id": "J" + name,
                "mandatory": True,
                "title": "Use " + name,
                "verification_tier": "e2e",
                "assertions": [
                    {
                        "assertion_id": name,
                        "statement": "Observe " + name,
                        "observation_kind": "cli",
                        "mandatory": True,
                    }
                ],
            }
        )
        spec["candidate_reader_assignments"].append(
            {
                "role_instance": role,
                "journey_ids": ["J" + name],
                "acceptance": [{"task_id": name, "acceptance_id": name}],
            }
        )
        spec["product_milestones"].append(
            {
                "milestone_id": name,
                "task_ids": [name],
                "journey_ids": ["J" + name],
                "interfaces": {},
            }
        )
    return spec


def test_planner_gets_the_location_of_a_misplaced_reader_assignment():
    from zf.runtime.product_acceptance import validate_product_acceptance_spec

    spec = product_spec("example")
    spec["product_milestones"][1]["reader_role_instance"] = "verify-lane-1"
    detail = r"product_milestones\[1\].*unexpected=.*reader_role_instance.*candidate_reader_assignments"
    with pytest.raises(ValueError, match=detail):
        validate_product_acceptance_spec(spec)
    del spec["product_milestones"][1]["reader_role_instance"]
    validate_product_acceptance_spec(spec)


def put(state, body, kind):
    return write_immutable_json_sidecar(
        state,
        body,
        root="fixture/" + kind,
        kind=kind,
        schema_version=body["schema_version"],
        created_by="fixture",
    )


def evidence(runtime, run, task, head):
    raw = put(
        runtime.state_dir,
        {
            "schema_version": "rolling-smoke-command-receipt.v1",
            "exit_code": 0,
            "target_commit": head,
            "command_registry_digest": "commands",
            "stdout": "Observed " + task,
        },
        "rolling_smoke_command_receipt",
    )
    receipt = put(
        runtime.state_dir,
        {
            "schema_version": "task-integration-receipt.v1",
            "status": "integrated",
            "workflow_run_id": run,
            "task_id": task,
            "task_map_generation": "g1",
            "candidate_branch": "main",
            "new_candidate_head": head,
            "command_registry_digest": "commands",
            "rolling_smoke_receipt_refs": [raw],
        },
        "task_integration_receipt",
    )
    runtime.event_writer.append(
        ZfEvent(
            type="integration.queue.integrated",
            actor="zf-cli",
            origin="kernel",
            task_id=task,
            correlation_id=run,
            payload={
                "workflow_run_id": run,
                "task_map_generation": "g1",
                "receipt_ref": receipt,
            },
        )
    )


def submit(runtime, request_event, status):
    state = runtime.state_dir
    scope = hydrate_sidecar_ref(state, request_event.payload["scope_ref"]).payload
    (started,) = [
        e
        for e in runtime.event_log.query(type="fanout.started")
        if e.payload.get("trigger_event_id") == request_event.id
    ]
    (dispatch,) = [
        e
        for e in runtime.event_log.query(type="fanout.child.dispatched")
        if e.payload["fanout_id"] == started.payload["fanout_id"]
    ]
    fanout = json.loads(
        (
            state / "fanouts" / dispatch.payload["fanout_id"] / "manifest.json"
        ).read_text()
    )
    (child,) = fanout["children"]
    p = child["payload"]
    role = scope["role"]
    manifest = hydrate_sidecar_ref(state, p["attempt_source_manifest"]).payload
    token_file = state / "private" / "artifact-read" / "roles" / f"{role}.token"
    with patch.dict("os.environ", {"ZF_ROLE_INSTANCE": role, "ZF_ARTIFACT_READ_TOKEN_FILE": str(token_file)}):
        identity = authorize_artifact_read_from_environment(state, manifest=manifest, event_log=runtime.event_log)
    assert identity["operation_id"] == child["operation_id"] and identity["attempt_id"] == manifest["attempt_id"]
    for row in p["required_reads"]:
        read_attempt_artifact(
            state,
            manifest=manifest,
            source_id=row["source_id"],
            artifact_id=row["artifact_id"],
            json_path=row["json_path"],
            actor=role,
            role=role,
            provider="mock",
        )
    refs = [{k: scope["target_evidence"][0][k] for k in ("ref", "sha256")}]
    mark = {"passed": "passed", "rejected": "failed", "blocked": "blocked"}[status]
    report = {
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
    report.update(
        schema_version="product_acceptance_report.v1",
        verdict=status,
        journey_results=[
            {
                "journey_id": scope["journey_ids"][0],
                "status": mark,
                "evidence_refs": refs,
                "assertion_results": [
                    {
                        "assertion_id": scope["milestone_id"],
                        "status": mark,
                        "evidence_refs": refs,
                    }
                ],
            }
        ],
        provider_qualification_receipts=[],
    )
    semantic = json.loads((state / p["result_scratch_ref"]).read_text())
    semantic.update(
        verdict="passed" if status == "passed" else "advisory",
        summary="Reviewed actual integration output",
        outputs={"result": report},
        evidence_refs=[d["ref"] for d in refs],
    )
    if status == "blocked":
        semantic.update(status="failed", verdict="abstained", recommendation="abstain",
                        execution_status="failed", failure_class="reader_execution_failure")
    api = SemanticResultSubmitService(
        state_dir=state, event_log=runtime.event_log, event_writer=runtime.event_writer
    )
    key = (
        provision_role_submit_credential(state, role, rotate=False).read_text().strip()
    )
    if status == "passed":
        # The native scoped report carries the original receipts beside its observations.
        runtime.config.verification.report_evidence_gate = "fail_closed"
        semantic.pop("evidence_refs", None)
        semantic.pop("verdict")
        semantic.update(status="passed", recommendation="approve")
        for override in ({"recommendation": "abstain"}, {"status": "failed"},
                         {"verdict": "abstained"}, {"execution_status": "failed"}):
            with pytest.raises(ValueError, match="matching workflow-read vote"):
                api.submit(operation_id=child["operation_id"], role_instance=role,
                           credential=key, semantic_result={**semantic, **override})
        checked = api.validate_plan_candidate(operation_id=child["operation_id"], role_instance=role,
                                              credential=key, semantic_result=semantic)
        assert checked["status"] == "passed" and not checked["errors"]
        bad = deepcopy(semantic)
        bad["outputs"]["result"]["journey_results"][0]["assertion_results"][0][
            "evidence_refs"
        ][0]["sha256"] = "d" * 64
        with pytest.raises(ValueError, match="pinned target"):
            api.submit(
                operation_id=child["operation_id"],
                role_instance=role,
                credential=key,
                semantic_result=bad,
            )
    receipt = api.submit(
        operation_id=child["operation_id"],
        role_instance=role,
        credential=key,
        semantic_result=semantic,
    )
    if status == "passed":
        from zf.runtime.report_evidence_gate import fanout_report_evidence_gap

        signed = hydrate_sidecar_ref(state, receipt.control_result_ref).payload
        bound = dict(stage_id="product-milestone-review", event_type="workflow.child.completed",
                     control_schema="workflow-read-result.v1")
        assert fanout_report_evidence_gap(state, signed, request=p, admitted=False, **bound)
        assert fanout_report_evidence_gap(state, signed, request={**p, "target_commit": "0"*40}, admitted=True, **bound)
        wrong = deepcopy(signed)
        wrong["outputs"]["result"]["journey_results"][0]["assertion_results"][0]["evidence_refs"] = []
        assert fanout_report_evidence_gap(state, wrong, request=p, admitted=True, **bound)
    (event,) = [
        e
        for e in runtime.event_log.read_all()
        if e.type in {"workflow.child.completed", "workflow.child.failed"}
        and e.payload.get("operation_id") == child["operation_id"]
    ]
    runtime._maybe_update_reader_fanout(event)
    if status == "passed":
        assert not any(e.payload.get("fanout_id") == event.payload["fanout_id"]
                       for e in runtime.event_log.query(type="stage.report.evidence_missing"))
        assert any(e.payload.get("fanout_id") == event.payload["fanout_id"] and e.payload["status"] == "completed"
                   for e in runtime.event_log.query(type="fanout.aggregate.completed"))
    return report



def check_final_judge_milestone_evidence(runtime, root, generation, head, ready):
    from zf.runtime.goal_judge_admissions import JudgeAdmissionError
    from zf.runtime.goal_milestone_evidence import judge_milestone_evidence

    run = root.payload["workflow_run_id"]
    package = generation["plan_package_ref"]
    receipts = [d for stage in ready["milestones"] for d in stage["integration_refs"]]
    frozen = {"workflow_run_id": run, "task_map_generation": generation["task_map_generation"],
              "candidate_head_commit": head, "plan_artifact_package_digest": package["sha256"],
              "task_integration_receipt_refs": receipts, "schema_version": "candidate-freeze-receipt.v1"}
    descriptor = put(runtime.state_dir, frozen, "candidate_freeze_receipt")
    freeze = ZfEvent(type="candidate.ready", origin="kernel", payload={
        **frozen, "target_commit": head, "freeze_receipt_ref": descriptor})
    bound = ZfEvent(type="workflow.program.candidate.bound", origin="kernel", actor="wrc", causation_id=root.id,
                    payload={"workflow_run_id": run, "candidate_head": head, "generation_ref": generation,
                             "freeze_receipt_ref": descriptor, "software_program_ref": root.payload["software_program_ref"]})
    discovery = ZfEvent(type="flow.discovery.completed", origin="kernel")
    events = [*runtime.event_log.read_all(), freeze, bound, discovery]
    args = dict(source_event=discovery, batch={"candidate_event_id": freeze.id}, run=run,
                generation=generation["task_map_generation"], target=head,
                plan={"plan_artifact_package_ref": package["ref"], "plan_artifact_package_digest": package["sha256"]})

    def read(rows=events, **changes):
        return judge_milestone_evidence(runtime.state_dir, rows, **{**args, **changes})

    proof = read()
    assert proof["candidate_bound_event"] == bound.id
    assert sorted(s["kind"] for s in proof["read_sources"]) == sorted(
        ["task_integration_receipt", "rolling_smoke_command_receipt", "milestone_review_result"] * 2)
    assert all(hydrate_sidecar_ref(runtime.state_dir, d).payload for d in proof["read_sources"])
    assert all(r["readers"][0]["requested_at"] <= r["readers"][0]["admitted_at"] for r in proof["milestones"])
    assert read(events + [deepcopy(bound)]) == proof
    assert read(batch={}) == {}
    assert read(run="unrelated") == {}
    with pytest.raises(JudgeAdmissionError):
        read(generation="stale")
    with pytest.raises(JudgeAdmissionError):
        read(target="b" * 40)
    with pytest.raises(JudgeAdmissionError):
        read([e for e in events if e.id != proof["milestones"][0]["readers"][0]["request_event_id"]])
    with pytest.raises(JudgeAdmissionError):
        read([e for e in events if e.id != proof["handoff_event"]])
    freeze.payload["task_integration_receipt_refs"] = receipts[1:]
    with pytest.raises(JudgeAdmissionError):
        read()

@pytest.mark.parametrize("second_verdict", ["passed", "rejected", "blocked"])
def test_same_run_new_session_preserves_A_and_requires_the_second_journey(
    assembly, monkeypatch, second_verdict
):
    monkeypatch.setattr(
        _RecordingTransport, "spawn", lambda self, role, argv, cwd: None, raising=False
    )
    monkeypatch.setattr(Orchestrator, "_wait_role_ready", lambda self, role: True)
    state, run, source, runtime, base = submitted_software_program(
        assembly, monkeypatch
    )
    cfg = load_config(base)
    ensure_dispatchable = Orchestrator._ensure_fanout_role_dispatchable

    def activate_reader(runtime, *, role, **options):
        ready = ensure_dispatchable(runtime, role=role, **options)
        if ready and not options.get("prepare_only"):
            # With the recording transport, issue the two credentials at real lazy activation time.
            provision_role_artifact_read_credential(state, role.instance_id, role_name=role.name, provider="mock", rotate=False)
            provision_role_submit_credential(state, role.instance_id, rotate=False)
        return ready

    monkeypatch.setattr(Orchestrator, "_ensure_fanout_role_dispatchable", activate_reader)
    spec = product_spec(run)

    def plan_generation(product, interface=None):
        ref = source.payload["run_contract_ref"]
        port = put(state, product, "product_acceptance_spec")
        named = {
            **port,
            "logical_name": "product_acceptance_spec",
            "artifact_kind": "product_acceptance_spec",
            "producer_stage_id": "prd-plan",
        }
        produced = [named]
        if interface:
            produced.append(
                {
                    **interface,
                    "logical_name": "execution_spec",
                    "artifact_kind": "execution_spec",
                    "producer_stage_id": "prd-plan",
                }
            )
        pkg = build_plan_artifact_package(
            workflow_run_id=run,
            flow_kind="prd",
            producer_stage_id="prd-plan",
            run_contract={
                "sha256": hashlib.sha256((state / ref).read_bytes()).hexdigest(),
                "ref": ref,
                "contract_digest": source.payload["run_contract_digest"],
            },
            plan_revision=product["plan_revision"],
            task_map_generation=product["task_map_generation"],
            produced=produced,
            required_ports=["product_acceptance_spec"],
        )
        return {
            "workflow_run_id": run,
            "task_map_generation": product["task_map_generation"],
            "plan_package_ref": write_plan_artifact_package(state, pkg),
        }

    from tests.e2e.test_software_program_wait_handoff import bind_software_plan
    from zf.runtime.workflow_program_pipeline import (
        plan_generation as admitted_generation,
    )

    item = {
        **put(state, spec, "product_acceptance_spec"),
        "logical_name": "product_acceptance_spec",
        "artifact_kind": "product_acceptance_spec",
        "producer_stage_id": "prd-plan",
    }
    bind_software_plan(runtime, source, [{"task_id": "A"}, {"task_id": "B"}], [item])
    generation = admitted_generation(
        state,
        runtime.event_log.read_all(),
        run,
        contract_digest=source.payload["run_contract_digest"],
    )
    head = subprocess.check_output(
        ["git", "-C", str(base.parent), "rev-parse", "HEAD"], text=True
    ).strip()

    def observe(runtime):
        return handoff(runtime, source, runtime.event_log.read_all(), generation)

    evidence(runtime, run, "A", head)
    waiting = observe(runtime)
    assert [r["status"] for r in waiting["milestones"]] == [
        "awaiting_reader",
        "in_progress",
    ]
    (req,) = runtime.event_log.query(type="workflow.program.milestone.review_requested")
    partial = submit(runtime, req, "passed")
    restarted = Orchestrator(
        state, cfg, _RecordingTransport(), project_root=base.parent
    )
    checkpoint = observe(restarted)
    assert [r["status"] for r in checkpoint["milestones"]] == [
        "verified",
        "in_progress",
    ] and checkpoint["status"] == "waiting"
    assert checkpoint["milestones"][0]["reviews"]["verify-lane-0"]["envelope_ref"][
        "sha256"
    ]
    assert not restarted.event_log.query(type="candidate.ready")
    assert (
        len(
            restarted.event_log.query(
                type="workflow.program.milestone.review_requested"
            )
        )
        == 1
    )
    replacement = hydrate_sidecar_ref(state, checkpoint["handoff_ref"]).payload
    assert replacement["milestones"][1]["remaining_tasks"] == ["B"]
    assert (
        replacement["requirement_revision"]
        and "dimensions" in replacement["remaining_budget"]
    )
    with pytest.raises(ValueError, match="misses mandatory"):
        validate_product_acceptance_report(
            partial, spec=spec, expected={"workflow_run_id": run, "target_commit": head}
        )
    evidence(restarted, run, "B", head)
    observe(restarted)
    _, req = restarted.event_log.query(
        type="workflow.program.milestone.review_requested"
    )
    second = submit(restarted, req, second_verdict)
    if second_verdict in {"rejected", "blocked"}:
        from zf.runtime.product_milestone_retry import request_retry

        frontier = observe(restarted)["milestones"][1]
        original = frontier["reviews"]["verify-lane-1"]
        admitted = next(e for e in restarted.event_log.read_all() if e.id == original["source_event_id"])
        args = (state, restarted.event_log, restarted.event_writer, admitted.payload["operation_id"])
        if second_verdict == "rejected":
            with pytest.raises(ValueError, match="execution failure"):
                request_retry(*args, "operator approval", apply=True)
        else:
            assert frontier["status"] == "blocked" and request_retry(*args)["status"] == "eligible"
            with pytest.raises(ValueError, match="approval"):
                request_retry(*args, apply=True)
            opened = request_retry(*args, "operator approval", apply=True)
            assert request_retry(*args, "operator approval", apply=True)["event_id"] == opened["event_id"]
            assert observe(restarted)["milestones"][1]["status"] == "awaiting_reader"
            repeated = restarted.event_log.query(type="workflow.program.milestone.review_requested")[-1]
            assert repeated.id != req.id
            fresh = hydrate_sidecar_ref(state, repeated.payload["scope_ref"]).payload
            old = hydrate_sidecar_ref(state, req.payload["scope_ref"]).payload
            assert fresh["retry_of"] == admitted.id and fresh["target_evidence"] == old["target_evidence"]
            assert fresh["target_commit"] == old["target_commit"] and fresh["role"] == old["role"]
            submit(restarted, repeated, "passed")
            fixed = observe(restarted)
            assert fixed["status"] == "ready"
            assert fixed["milestones"][1]["retried_reviews"]["verify-lane-1"] == original
            assert len(restarted.event_log.query(type="workflow.program.milestone.review_requested")) == 3
            return
    if second_verdict == "passed":
        completed = observe(restarted)
        assert completed["status"] == "ready"
        check_final_judge_milestone_evidence(restarted, source, generation, head, completed)
        interface = put(
            state,
            {
                "schema_version": "task-scoped-plan-input.v1",
                "port": "changed B interface",
            },
            "execution_spec",
        )
        successor = deepcopy(spec)
        successor.update(plan_revision="r2", task_map_generation="g2")
        successor["product_milestones"][1]["interfaces"]["execution_spec"] = interface[
            "sha256"
        ]
        after = handoff(
            restarted,
            source,
            restarted.event_log.read_all(),
            plan_generation(successor, interface),
            dispatch=False,
        )
        assert [m["status"] for m in after["milestones"]] == [
            "verified",
            "awaiting_reader",
        ]
        assert (
            after["milestones"][0]["reviews"] == completed["milestones"][0]["reviews"]
        )
        final = {
            **partial,
            "journey_results": [
                *partial["journey_results"],
                *second["journey_results"],
            ],
        }
        validate_product_acceptance_report(
            final, spec=spec, expected={"workflow_run_id": run, "target_commit": head}
        )
        with pytest.raises(ValueError):
            validate_product_acceptance_report(
                final,
                spec=spec,
                expected={"workflow_run_id": run, "target_commit": "b" * 40},
            )
        waived = deepcopy(final)
        waived["journey_results"][1]["assertion_results"][0]["status"] = "waived"
        with pytest.raises(ValueError, match="passing mandatory"):
            validate_product_acceptance_report(
                waived, spec=spec, expected={"target_commit": head}
            )
        return
    repair = observe(restarted)
    assert (
        repair["milestones"][1]["status"] == "rework_required"
        and repair["next_owner"] == "planner"
    )
    assert not restarted.event_log.query(type="run.goal.completed")
    observe(restarted)
    (gap,) = restarted.event_log.query(type="workflow.program.blocked")
    assert (
        gap.payload["milestone_id"] == "B"
        and gap.payload["reviews"]["verify-lane-1"]["status"] == "rejected"
    )


def test_successor_plan_inherits_only_compatible_journeys(tmp_path):
    spec = product_spec("run")
    spec["product_milestones"][0]["interfaces"] = {"api": "a" * 64}
    ports = {"api": {"sha256": "a" * 64}}
    previous = {
        "produced": [
            {
                "logical_name": "product_acceptance_spec",
                **put(tmp_path, spec, "product_acceptance_spec"),
            }
        ]
    }

    def check(candidate):
        check_plan_continuity(
            tmp_path,
            candidate,
            prior_package=previous,
            ports=ports,
            task_ids=["A", "B"],
            run_id="run",
        )

    check(spec)
    changed = deepcopy(spec)
    changed["product_milestones"][0]["interfaces"]["api"] = "b" * 64
    with pytest.raises(ValueError, match="interface Plan port"):
        check(changed)
    ports["api"] = {"sha256": "b" * 64}
    check(changed)
    assert [
        acceptance_signature(spec, a) == acceptance_signature(changed, b)
        for a, b in zip(spec["product_milestones"], changed["product_milestones"])
    ] == [False, True]
    removed = deepcopy(changed)
    removed["user_journeys"][0]["assertions"] = []
    with pytest.raises(ValueError, match="mandatory assertion"):
        check(removed)
