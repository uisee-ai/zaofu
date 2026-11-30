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
