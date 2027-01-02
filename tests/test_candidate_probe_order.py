"""A signed Candidate verification order must survive aggregation and media recovery."""
from types import SimpleNamespace

import pytest

from tests.test_plan_container_coverage import BROWSER, LOCAL, _plan, _preflight
from zf.runtime import host_verification as host


def _matrix():
    return {"schema_version": "test-matrix.v1", "status": "ready",
            "commands": [{"id": "test-command", "command": LOCAL, "task_id": "TASK-1",
                          "acceptance_ids": ["AC-1"]},
                         {"id": "screen", "command": BROWSER, "task_id": "TASK-1",
                          "acceptance_ids": ["AC-2"]}]}


@pytest.mark.parametrize("order,allowed", [(["test-command", "screen"], True), (["screen"], False),
                                             (["screen", "screen"], False), (["screen", "test-command"], False)])
def test_ordered_probe_preflight(tmp_path, order, allowed):
    harness = _plan(tmp_path)
    harness.config.runtime.host_verification.commands = [LOCAL, BROWSER]
    harness.reports[0]["report"]["plan_ports"] = [{
        "logical_name": "test_matrix", "body": {**_matrix(), "command_order": order},
    }]
    result = _preflight(harness)
    assert [error["code"] for error in result["errors"]] == ([] if allowed else ["candidate_command_order_invalid"])


@pytest.mark.parametrize("mode", ["ordered", "plain", "media", "deferred", "scope", "inverted", "missing"])
def test_host_reconciliation_preserves_order_and_never_skips_a_predecessor(tmp_path, monkeypatch, mode):
    from zf.runtime import candidate_host_production as production, host_verification_handoff as handoff
    from zf.runtime import plan_artifact_package as package, sidecar_refs
    from zf.runtime.task_host_manifest import digest
    from tests.test_host_verification import policy as host_policy
    import hashlib

    policy = host_policy()
    policy.commands = [LOCAL, BROWSER] if mode != "missing" else [BROWSER]
    policy.max_executions_per_run = 2
    run = "run"
    operation = dict(workflow_run_id=run, operation_id="read", status="settled", semantic_verdict="abstained",
                     role_instance="reader")
    source = _matrix()
    if mode != "plain":
        source["command_order"] = ["test-command", "screen"]
    commands = [{"command_id": "first" if command == LOCAL else "last", "command": command,
                 "command_digest": hashlib.sha256(command.encode()).hexdigest(), "source_task_ids": ["TASK-1"]}
                for command in [BROWSER, LOCAL]]
    contract = dict(authority_scope="candidate", verification_commands=commands, workflow_run_id=run,
                    task_map_generation="map", plan_artifact_package_ref="plan", plan_artifact_package_digest="abc")
    contract["acceptance_criteria"] = [{"mandatory": True, "verification_owner": "candidate_verify",
                                        "statement": "在隔离容器内按授权顺序验证"}]
    if mode == "scope":
        commands.pop()
    records = []
    notices = []
    writer = SimpleNamespace(event_log=SimpleNamespace(read_all=lambda: records),
                             emit=lambda *args, **kw: notices.append(kw["payload"]))
    service = SimpleNamespace(state_dir=tmp_path, writer=writer, config=SimpleNamespace(
        runtime=SimpleNamespace(host_verification=policy)))
    monkeypatch.setattr(host, "reduce_workflow_operations", lambda _: {"read": operation})
    monkeypatch.setattr(host, "binding", lambda *_: (None, {"workflow_run_id": run}, contract, tmp_path))
    # Lazy imports during reconciliation must still see the real sidecar reader.
    matrix_ref = sidecar_refs.write_sidecar_json(
        tmp_path, "artifacts/matrix.json", source, kind="test_matrix",
        schema_version="test-matrix.v1", created_by="test",
    )
    monkeypatch.setattr(package, "hydrate_plan_artifact_package", lambda *a, **kw: {
        "workflow_run_id": run, "task_map_generation": "map", "inherited": [],
        "produced": [{**matrix_ref, "logical_name": "test_matrix"}]})
    monkeypatch.setattr(host, "hydrate_sidecar_ref", lambda *_: SimpleNamespace(payload={
        "failure_class": "reader_execution_failure" if mode == "media" else "verifier_execution_failure"}))
    monkeypatch.setattr(production, "missing_host_output_commands",
                        lambda *_: {"last"} if mode == "media" else set())
    monkeypatch.setattr(production, "sibling_host_outputs",
                        lambda *a: production.CandidateOutputRecovery(a[5], set(), {}))
    receipts = {"last": {"sha256": "past"}} if mode == "inverted" else {}
    monkeypatch.setattr(handoff, "completed_reader_probes", lambda *a: (a[-1] or {"first", "last"}, receipts, False))
    monkeypatch.setattr(handoff, "resume_reader_after_probes", lambda *a, **kw: False)
    monkeypatch.setattr(host, "_authorized_host_policy", lambda *a: True)
    seen = []

    def preview(service, *, operation_id, kind, command_id):
        if mode == "deferred" and command_id == "first":
            raise ValueError("not ready")
        return {"manifest_digest": digest(command_id), "command_id": command_id}

    monkeypatch.setattr(host, "preview", preview)
    monkeypatch.setattr(host, "apply", lambda service, manifest, **kw: seen.append(manifest["command_id"]))
    host.reconcile_host_verification(service, media_reader="read" if mode == "media" else None)
    if mode in ("scope", "missing", "inverted"):
        assert not seen and notices
    elif mode == "deferred":
        assert not seen
    else:
        assert seen == (["last"] if mode == "plain" else ["first"])


@pytest.mark.parametrize("mode", ["overlap", "next", "missing_start", "different_dispatch"])
def test_receipt_prefix_is_serialized_at_start_time(mode):
    from zf.runtime.candidate_probe_order import next_probe

    def event(stage, name):
        payload = dict(action="task-host-assist", kind="verify", manifest_digest=name, workflow_run_id="run",
                       operation_id="reader", request_hash="request", dispatch_id="dispatch")
        if stage == "completed":
            payload["receipt_ref"] = {"sha256": name}
            if mode == "different_dispatch":
                payload["dispatch_id"] = "other"
        return SimpleNamespace(type=f"runtime.action.attempt.{stage}", origin="kernel", payload=payload)

    records = [event("started", "a"), event("completed", "a"), event("started", "b"), event("completed", "b")]
    if mode == "overlap":
        records[1], records[2] = records[2], records[1]
    if mode == "missing_start":
        records.pop(0)
    receipts = {k: {"sha256": k} for k in ["a", "b"]}
    if mode == "next":
        assert next_probe(["a", "b", "c"], receipts, records) == "c"
    else:
        with pytest.raises(ValueError):
            next_probe(["a", "b", "c"], receipts, records)


@pytest.mark.parametrize("mode", ["ordered", "ordinary", "tampered", "mismatch"])
def test_plan_preview_exposes_only_bound_order(tmp_path, mode):
    from tests.test_operator_plan_preview import _artifacts, _preview
    import hashlib
    import json

    state, _, payload = _artifacts(tmp_path)
    matrix = _matrix()
    if mode != "ordinary":
        matrix["command_order"] = ["test-command", "screen"] if mode != "mismatch" else ["screen"]
    path = state / "artifacts/test-matrix.json"
    path.write_text(json.dumps(matrix))
    bundle = {"schema_version": "plan-preview-bundle.v1", "artifacts": [
        {"name": "test_matrix", "ref": "artifacts/test-matrix.json", "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}]}
    preview = state / "artifacts/preview.json"
    preview.write_text(json.dumps(bundle))
    payload.update(plan_preview_bundle_ref="artifacts/preview.json",
                   plan_preview_bundle_digest=hashlib.sha256(preview.read_bytes()).hexdigest())
    if mode == "tampered":
        path.write_text("{}")
    result = _preview(state, payload)
    if mode == "ordered":
        assert result["command_order"] == [{"id": "test-command", "command": LOCAL}, {"id": "screen", "command": BROWSER}]
    else:
        assert "command_order" not in result
    if mode in ("tampered", "mismatch"):
        assert result["artifacts_error"]


@pytest.mark.parametrize("mode", ["local", "no_reader", "partial", "mixed_assignment", "host_reversed"])
def test_preflight_requires_an_existing_full_container_route(tmp_path, mode):
    from tests.test_plan_candidate_preflight import _product_acceptance_spec

    harness = _plan(tmp_path)
    if mode != "partial":
        harness.config.runtime.host_verification.commands = [BROWSER, LOCAL]
    ports = [{"logical_name": "test_matrix", "body": {**_matrix(), "command_order": ["test-command", "screen"]}}]
    harness.reports[0]["report"]["plan_ports"] = ports
    if mode == "no_reader":
        harness.config.workflow.stages.pop()
    if mode == "local":
        harness.config.runtime.execution_preflight.container_commands.clear()
    if mode == "mixed_assignment":
        readers = [
            {"role_instance": "local-review", "journey_ids": [], "acceptance": [
                {"task_id": "TASK-1", "acceptance_id": "AC-1"}]},
            {"role_instance": "browser-review", "journey_ids": ["journey-cli"], "acceptance": [
                {"task_id": "TASK-1", "acceptance_id": "AC-2"}]},
        ]
        ports.append({"logical_name": "product_acceptance_spec",
                      "body": {**_product_acceptance_spec(), "candidate_reader_assignments": readers}})
    result = _preflight(harness)
    assert [e["code"] for e in result["errors"]] == (
        [] if mode == "host_reversed" else ["candidate_command_order_invalid"])


def test_planner_sees_explicit_order_guidance_only_for_host_handoff(tmp_path):
    from zf.runtime.plan_execution_review import planning_execution_context

    harness = _plan(tmp_path)
    briefing = "\n".join(planning_execution_context(harness.config, flow_kind="issue"))
    assert "test_matrix.command_order" in briefing and "allowlist" in briefing
    harness.config.runtime.execution_preflight.container_commands.clear()
    assert "test_matrix.command_order" not in "\n".join(planning_execution_context(harness.config, flow_kind="issue"))
