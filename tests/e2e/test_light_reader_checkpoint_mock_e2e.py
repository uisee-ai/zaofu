"""A Light Verify reader checkpoints the integrated head under its own Task contract."""
import json
import os
import subprocess
import sys
from dataclasses import replace

import pytest

from tests.e2e.test_agent_owned_verification_mock_e2e import test_light_profile_mock_e2e_exact_verify as run_light
from zf.core.events import ZfEvent
from zf.runtime.artifact_input_lifecycle import input_lifecycle
from zf.runtime.artifact_read_capability import (
    bind_attempt_artifact_read_capability,
    provision_role_artifact_read_credential,
)
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.work_record import current_work_record, publish_work_record


@pytest.mark.mock_e2e
def test_light_verify_reopens_same_checkpoint_before_formal_submit(tmp_path, monkeypatch):
    checked = set()

    def checkpoint(runtime, payload, token):
        state = runtime.state_dir
        manifest = hydrate_sidecar_ref(state, payload["attempt_source_manifest"]).payload
        actor = payload["role_instance"]
        checked.add(actor)
        assert manifest["handoff_authority_contract"]["output_profile_id"] == "candidate-verify"
        contract = json.loads((state / payload["contract_snapshot_ref"]).read_text())
        assert not contract.get("authority_scope")
        before = runtime.event_log.read_all()
        assert input_lifecycle(manifest, before, state_dir=state)["status"] == "current"
        saved = publish_work_record(
            state_dir=state, event_log=runtime.event_log, operation_id=payload["operation_id"],
            role=actor, credential=token, request_id="light-checkpoint-" + actor,
            record_body={"completed_actions": ["Reviewed the assigned file."], "pending": ["Verify order."],
                         "next_step": "Run the pinned verification command.", "evidence_files": []},
        )
        # A fresh CLI process has no in-memory reader or controller state.
        credential = provision_role_artifact_read_credential(state, actor, role_name=actor, provider="mock")
        bind_attempt_artifact_read_capability(state, operation_id=payload["operation_id"],
            attempt_id=manifest["attempt_id"], role_instance=actor, manifest=manifest)
        readback = subprocess.run(
            [sys.executable, "-m", "zf.cli.main", "artifact", "recover",
             "--attempt", manifest["attempt_id"], "--state-dir", str(state)],
            cwd=tmp_path, capture_output=True, text=True, timeout=30,
            env={**os.environ, "ZF_ROLE_INSTANCE": actor, "ZF_ARTIFACT_READ_TOKEN_FILE": str(credential)},
        )
        assert readback.returncode == 0, readback.stderr
        restored = json.loads(readback.stdout)["work_record"]
        assert restored["work_record_ref"] == saved["work_record_ref"]
        events = runtime.event_log.read_all()
        record = current_work_record(state, events, manifest, actor)
        assert record["status"] == "bound" and not record["authorizes_execution"]
        assert not any(e.type in {"fanout.child.dispatched", "workflow.call.result.admitted"} for e in events[len(before):])

        def stale(history):
            assert input_lifecycle(manifest, history, state_dir=state)["requires_rebind"]
            assert current_work_record(state, history, manifest, actor)["status"] == "unavailable"

        ready = next(e for e in events if e.id == manifest["candidate_event_id"])
        stale([*events, replace(ready, id="new-ready-same-head")])
        stale([*events, ZfEvent(type="candidate.integration.started", origin="kernel",
                               payload={"workflow_run_id": manifest["workflow_run_id"]})])
        for changed in (
            replace(ready, origin="worker"),
            replace(ready, payload={**ready.payload, "completed_task_ids": ["other-task"]}),
            replace(ready, payload={**ready.payload, "completed_task_ids": manifest["task_id"]}),
            replace(ready, payload={**ready.payload, "candidate_head_commit": "f" * 40}),
            replace(ready, payload={**ready.payload, "candidate_ref": "candidate/replaced"}),
            replace(ready, payload={**ready.payload, "workflow_run_id": "another-run"}),
            replace(ready, payload={**ready.payload, "task_map_generation": "replaced"}),
        ):
            stale([changed if e.id == ready.id else e for e in events])
        for ref in ("contract_snapshot_ref", "target_snapshot_ref", "plan_artifact_package_ref"):
            path = state / payload[ref]
            original = path.read_bytes()
            try:
                path.write_bytes(b"{}")
                stale(events)
            finally:
                path.write_bytes(original)

    run_light(tmp_path, monkeypatch, False, verify_checkpoint_hook=checkpoint)
    assert checked == {"verify-lane-0", "verify-lane-1"}
