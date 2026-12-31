"""Receipt attribution for the external Spec 218 team qualification."""

import json
import runpy
from pathlib import Path

from zf.core.events.model import ZfEvent
from zf.runtime.sidecar_refs import write_sidecar_text


def test_audit_requires_the_matching_provider_observation_in_the_signers_sealed_attempt(tmp_path):
    ledger_reads = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/audit-218-oa-verify-team.py"))["ledger_reads"]
    digest = "f" * 64
    good = {"source_id": "specialist-compat", "artifact_sha256": digest, "workflow_run_id": "this-run",
            "consumer_actor": "verifier", "consumer_purpose": "task-verify", "operation_id": "signing-op",
            "attempt_id": "signed-attempt", "status": "read", "provider_delivery_status": "observed_in_transcript",
            "returned_bytes": 200}
    variants = ({"workflow_run_id": "earlier-run"}, {"source_id": "other-source"}, {"artifact_sha256": "0" * 64},
                {"consumer_actor": "the-specialist"}, {"operation_id": "sibling-op"}, {"attempt_id": "retired-attempt"},
                {"status": "denied"}, {"provider_delivery_status": "unconfirmed"}, {"returned_bytes": 0})
    def matches(rows):
        ledger = write_sidecar_text(tmp_path, "artifacts/attempt/reads.jsonl", "\n".join(json.dumps(r) for r in rows),
                                    kind="artifact_read_ledger", schema_version="artifact-read-ledger.v1", created_by="test")
        event = ZfEvent(type="workflow.call.result.admitted", origin="kernel", payload={
            "workflow_run_id": "this-run", "operation_id": "signing-op", "attempt_id": "signed-attempt", "read_ledger_ref": ledger})
        return ledger_reads(tmp_path, event, source="specialist-compat", digest=digest, consumer="verifier")

    decoys = [{**good, **changes} for changes in variants]
    assert matches(decoys) == []
    admitted, = matches([*decoys, good])
    assert (admitted["artifact_sha256"], admitted["consumer_actor"], admitted["returned_bytes"]) == (digest, "verifier", 200)


def test_judge_must_read_the_frozen_teams_originals_in_its_own_attempt(tmp_path):
    from zf.runtime.call_result_envelope import write_immutable_json_sidecar

    judge_team_receipt = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/audit-218-oa-verify-team.py"))["judge_team_receipt"]
    def sidecar(value):
        return write_immutable_json_sidecar(tmp_path, value, root="fixtures", kind="fixture", schema_version="fixture.v1", created_by="test")

    identity = {"workflow_run_id": "run", "plan_artifact_package_digest": "a"*64, "task_map_generation": "gen"}
    freeze = ZfEvent(type="candidate.ready", origin="kernel", payload={
        **identity, "candidate_head_commit": "f"*40, "completed_task_ids": ["A"]})
    signer = ZfEvent(id="signer", type="workflow.call.result.admitted", payload={
        "control_result_ref": sidecar({"fixture": "formal result"}), "control_result_schema": "verification-result.v1"})
    oa = ZfEvent(id="oa", type="workflow.call.result.admitted", payload={
        "control_result_ref": sidecar({"fixture": "oa decision"}), "control_result_schema": "orchestration-decision.v1"})
    raw_opinion = sidecar({"fixture": "specialist opinion"})
    plan = {"applied": True, "package_sha256": identity["plan_artifact_package_digest"], "operation": "oa-op",
            "plan_admission": "plan", "semantic_result": oa.id, "execution_plan_sha256": "b"*64,
            "scope_sha256": "c"*64, "checkpoint_request": "req", "verify_units": [{"task_ids": ["A"]}]}
    transfer = {"child_identity_bound": True, "returned_by_parent": True, "sealed_reads": [{"returned_bytes": 40}],
                "signer_result": signer.id, "opinion_result": "child", "opinion_sha256": raw_opinion["sha256"]}
    expected = {"task-verify-A": signer.payload["control_result_ref"]["sha256"], "verify-team-opinion-child": raw_opinion["sha256"],
                "verify-team-plan-plan": plan["execution_plan_sha256"], "verify-team-scope-req": plan["scope_sha256"],
                "verify-team-decision-oa": oa.payload["control_result_ref"]["sha256"]}
    grant = [{"source_id": k, "sha256": v} for k, v in expected.items()]
    fact = sidecar({**identity, "candidate_head_commit": freeze.payload["candidate_head_commit"],
                    "task_verify_evidence": [{"task_id": "A", "operation_id": "formal-op", "admitted_event_id": signer.id}],
                    "task_verify_team_evidence": {"read_sources": grant}})
    invocation = {**identity, "operation_id": "judge-op", "attempt_id": "judge-attempt", "request_hash": "d"*64}
    signed = sidecar({**invocation, "target_commit": freeze.payload["candidate_head_commit"], "role_instance": "judge",
                      "closure_fact_ref": fact["ref"], "closure_fact_digest": fact["sha256"], "verdict": "passed", "summary": "reviewed"})
    event = ZfEvent(type="workflow.call.result.admitted", origin="kernel", payload={
        **invocation, "control_result_schema": "goal-closure-result.v1", "control_result_ref": signed})
    reads = [{**invocation, "consumer_actor": "judge", "consumer_purpose": "thin-judge-goal-closure", "source_id": k,
              "artifact_sha256": v, "json_path": "$", "provider_delivery_status": "observed_in_transcript", "returned_bytes": 40,
              "page_start": 0, "page_end": 40, "page_total": 40, "status": "read"}
             for k, v in expected.items()]
    def audit():
        event.payload["read_ledger_ref"] = write_sidecar_text(tmp_path, "artifacts/test/reads.jsonl",
            "\n".join(json.dumps(row) for row in reads), kind="artifact_read_ledger", schema_version="artifact-read-ledger.v1", created_by="test")
        return judge_team_receipt(tmp_path, [freeze, oa, signer, event], {"oa-op": oa, "formal-op": signer, "judge-op": event},
                                  {"plan": plan}, [{"task": "A", "transfers": [transfer]}], "run")

    assert audit()["all_originals_read_in_full"]
    reads[-1]["page_end"] = 32
    partial = audit()
    assert partial["all_originals_read"] and not partial["all_originals_read_in_full"]
    reads[-1]["page_end"] = 40
    reads[-1]["json_path"] = "$.summary"
    assert not audit()["all_originals_read"]
    reads[-1]["json_path"] = "$"
    reads[-1]["consumer_purpose"] = "task-verify"
    assert not audit()["all_originals_read"]
    reads[-1]["consumer_purpose"] = "thin-judge-goal-closure"
    transfer["signer_result"] = "different-signature"
    assert not audit()["all_originals_read"]
    transfer["signer_result"] = signer.id
    freeze.payload["candidate_head_commit"] = "0"*40
    assert not audit()["all_originals_read"]
