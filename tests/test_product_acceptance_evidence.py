"""Discovery can read bound observations without inheriting execution authority."""
from dataclasses import replace

import pytest

from tests.test_candidate_host_consumption import consumer_result, evidence  # noqa: F401
from tests.test_plan_completion_reuse import recovery  # noqa: F401
from zf.core.events import ZfEvent
from zf.runtime.artifact_read_policy import reader_stage_input_refs
from zf.runtime.flow_discovery_context import build_flow_discovery_context


def _discover(state, events, profile="product_completeness", **overrides):
    child = next(e for e in events if e.type == "verify.child.completed")
    data = child.payload
    payload = dict(fanout_id=data["fanout_id"], workflow_run_id=data["workflow_run_id"],
                   task_map_generation=data["task_map_generation"], candidate_head_commit=data["target_commit"],
                   evidence_refs=["untrusted", {"ref": "unbound", "sha256": "e" * 64}])
    payload.update(overrides)
    trigger = ZfEvent(type="test.passed", payload=payload)
    return build_flow_discovery_context(
        events, event=trigger, payload=payload, fallback={}, metadata={}, pdd_id="FLOW-ANCHOR",
        feature_id="FLOW-ANCHOR", trace_id="trace", flow_kind="prd",
        discovery_profile=profile, state_dir=state,
    ).request_payload


@pytest.mark.parametrize("evidence,visible", [("", True), ("allowed-scope", False)], indirect=["evidence"])
def test_discovery_proof_is_scoped_to_admitted_consumption(evidence, visible):  # noqa: F811
    runtime, _, _, _, receipt, _ = evidence
    _, _, service, kwargs = consumer_result(evidence)
    assert service.submit(**kwargs).admitted_event_id
    events = runtime.event_log.read_all()
    # The fixture uses the standalone terminal event. Model its fanout equivalent.
    events[-1] = replace(events[-1], type="verify.child.completed")
    state = runtime.state_dir
    body = _discover(state, events)
    refs = reader_stage_input_refs({"trigger_payload": body}, stage_id="prd-discovery")
    assert not any(r["ref"] in {"untrusted", "unbound"} for r in refs)
    host = [r for r in refs if r["source_id"].startswith("verified-host-")]
    if not visible:
        assert not host
        return
    assert receipt["ref"] in {r["ref"] for r in host}, [r["kind"] for r in refs]
    assert {"host_probe_output", "container_media_index", "container_media_projection"} <= {r["kind"] for r in host}
    assert not any(r["kind"] == "container_evidence" for r in host)
    for key in ("workflow_run_id", "task_map_generation", "candidate_head_commit", "fanout_id", "profile"):
        assert not _discover(state, events, **{key: "different"}).get("evidence_refs")
    forged = [replace(e, origin="worker") if e.type == "workflow.call.result.admitted" else e for e in events]
    assert not _discover(state, forged).get("evidence_refs")
    (state / receipt["ref"]).write_bytes(b"changed")
    assert not _discover(state, events).get("evidence_refs")


def test_only_the_module_pinned_by_the_current_contract_can_be_read(tmp_path):
    from zf.runtime.call_result_envelope import write_immutable_json_sidecar

    def freeze(body):
        return write_immutable_json_sidecar(
            tmp_path, body, root="proof", schema_version=body["schema_version"],
            kind="call_control_result", created_by="kernel",
        )

    def completed(kind, identity):
        value = freeze(dict(identity, schema_version="verification-result.v1", verdict="passed"))
        child = ZfEvent(type=kind, payload=dict(identity, status="completed", control_result_ref=value))
        admission = ZfEvent(type="workflow.call.result.admitted", origin="kernel", payload=dict(
            identity, admission_status="admitted", semantic_verdict="passed", source_event_id=child.id,
            control_result_ref=value, control_result_schema="verification-result.v1",
        ))
        return child, admission

    module = dict(task_id="VIEW", workflow_run_id="one", target_commit="module", task_map_generation="gen",
                  operation_id="op", dispatch_id="d", attempt_id="a", request_hash="h",
                  contract_snapshot_digest="source", target_snapshot_digest="target")
    child, receipt = completed("task.pipeline.verify.completed", module)
    ref = child.payload["control_result_ref"]
    pin = dict(module, verification_event_id=child.id, verification_result_ref=ref["ref"],
               verification_result_digest=ref["sha256"])
    contract = freeze(dict(
        schema_version="task-contract-snapshot.v1", workflow_run_id="one", task_id="FLOW-ANCHOR",
        task_map_generation="gen", contract_revision="1", base_commit="base", task_ref="task",
        acceptance_criteria=[dict(acceptance_id="AC-1", statement="view", verification_owner="task_verify",
                                  verification_tier="fast")], child_authorities=[pin],
    ))
    identity = dict(module, task_id="FLOW-ANCHOR", operation_id="candidate-verify", fanout_id="verify",
                    target_commit="integrated", output_profile_id="candidate-verify",
                    contract_snapshot_digest=contract["sha256"], contract_snapshot_ref=contract["ref"])
    reader, admission = completed("verify.child.completed", identity)
    events = [receipt, reader, admission]
    assert _discover(tmp_path, [child, *events])["evidence_refs"] == [
        {**ref, "source_id": "verified-module-" + child.id}]
    for field in ("task_id", "target_commit", "contract_snapshot_digest", "target_snapshot_digest"):
        changed = replace(child, payload={**child.payload, field: "changed"})
        assert not _discover(tmp_path, [changed, *events]).get("evidence_refs")
    assert not _discover(tmp_path, [child, reader, admission]).get("evidence_refs")


def test_frozen_binary_attachment_supports_complete_paged_reads(tmp_path):
    import base64
    import hashlib

    from zf.runtime.artifact_read_ledger import ArtifactReadError, read_attempt_artifact

    body = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 36
    path = tmp_path / "artifacts" / "screen.png"
    path.parent.mkdir()
    path.write_bytes(body)
    digest = hashlib.sha256(body).hexdigest()
    source = dict(kind="container_media_projection", ref="artifacts/screen.png", sha256=digest,
                  source_id="verified-host-file-evt-a-0", artifact_id="screen.png", allowed_paths=["$"])
    manifest = dict(attempt_id="read-preview", sources=[source])

    def page(offset=0, selector="$"):
        return read_attempt_artifact(tmp_path, manifest=manifest, source_id=source["source_id"],
                                     artifact_id=source["artifact_id"], artifact_sha256=digest,
                                     json_path=selector, page_start=offset, page_size=8192)

    first = page()
    last = page(first["read"]["page_end"])
    assert last["read"]["page_end"] == first["read"]["page_total"]
    assert first["read"]["artifact_sha256"] == last["read"]["artifact_sha256"] == digest
    uri = first["content"] + last["content"]
    assert uri.startswith("data:image/png;base64,")
    assert base64.b64decode(uri.split(",", 1)[1], validate=True) == body
    with pytest.raises(ArtifactReadError):
        page(selector="$.preview")
    source["access_scope"] = {"roles": ["someone-else"]}
    with pytest.raises(ArtifactReadError, match="not authorized"):
        page()
    del source["access_scope"]
    source["source_id"] = "other-input"
    with pytest.raises(ArtifactReadError, match="UTF-8"):
        page()


def test_discovery_revalidates_reviewed_plan_reuse(recovery):  # noqa: F811
    from tests.test_plan_completion_reuse import action, reviewed
    from zf.runtime.candidate_verification_authority import prepare_candidate_verification_authority

    r = recovery
    assert action(r, reviewed_digest=reviewed(r), approval_ref="owner:review",
                  reuse_rationale="The retained module has the same verified behavior.")["ok"]
    r.emit("candidate.ready", {**r.candidate.payload, **r.source.payload})
    run = r.source.correlation_id
    fields = prepare_candidate_verification_authority(
        r.runtime, payload={}, workflow_run_id=run, task_id="FLOW-ANCHOR",
    )
    assert fields["task_map_generation"] != r.verify.payload["task_map_generation"]
    # Supply the fanout envelope fields omitted by the minimal Plan recovery fixture.
    module = replace(r.verify, payload=dict(r.verify.payload, status="completed", task_id="TASK-1",
                                           dispatch_id="previous-dispatch", attempt_id="previous-attempt"))
    identity = dict(fields, operation_id="verify-new", workflow_run_id=run, request_hash="current",
                    attempt_id="attempt", dispatch_id="dispatch", fanout_id="verify", status="completed",
                    output_profile_id="candidate-verify")
    result = r.sidecar(dict(identity, schema_version="verification-result.v1", verdict="passed"))
    candidate = ZfEvent(type="verify.child.completed", payload=dict(identity, control_result_ref=result))

    def admission(event):
        return ZfEvent(type="workflow.call.result.admitted", origin="kernel", payload=dict(
            event.payload, source_event_id=event.id, admission_status="admitted",
            semantic_verdict="passed", control_result_schema="verification-result.v1",
        ))

    events = [module if x.id == module.id else x for x in r.runtime.event_log.read_all()]
    events.extend([admission(module), candidate, admission(candidate)])
    state = r.runtime.state_dir
    assert _discover(state, events).get("evidence_refs") == [
        {**module.payload["control_result_ref"], "source_id": "verified-module-" + module.id}]
    without_reuse = [e for e in events if not (
        e.type == "task.status_changed" and e.payload.get("completion_reuse_ref"))]
    assert len(without_reuse) < len(events)
    assert not _discover(state, without_reuse).get("evidence_refs")
