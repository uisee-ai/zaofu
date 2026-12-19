"""Terminal PRD task-map references can name a project artifact, not a state sidecar."""

from pathlib import Path

import pytest

from zf.core.events.model import ZfEvent
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.goal_dossier_history import build_goal_dossier_history


@pytest.mark.parametrize("variation", [
    "matched", "wrong_run", "wrong_generation", "other_ref", "changed_digest",
    "untrusted_admission", "missing_admission", "superseded", "corrupt", "explicit_snapshot",
    "admission_run", "admission_generation", "explicit_digest", "absent_generation",
])
def test_dossier_uses_only_the_matching_admitted_task_map(tmp_path: Path, variation: str):
    state = tmp_path / "nested/runtime"
    state.mkdir(parents=True)
    ref = "artifacts/plan/task_map.json"
    source = tmp_path / ref
    source.parent.mkdir(parents=True)
    source.write_text('{"tasks":[{"task_id":"LATER"}]}')
    frozen = write_immutable_json_sidecar(
        state, {"schema_version": "task-map.v1", "tasks": [{"task_id": "ORIGINAL"}]},
        root="attempt-inputs", kind="task_map", schema_version="task-map.v1", created_by="test",
    )
    if variation == "corrupt":
        (state / frozen["ref"]).write_bytes(source.read_bytes())
    package = {
        "workflow_run_id": "other" if variation == "wrong_run" else "run",
        "task_map_generation": "old" if variation == "wrong_generation" else "gen",
        "status": "current", "hydrate_status": "ready",
        "ports": [{"logical_name": "task_map", "ref": frozen["ref"], "sha256": frozen["sha256"]}],
    }
    admitted = ZfEvent(
        type="task_map.admitted", correlation_id="other" if variation == "admission_run" else "run",
        origin="agent" if variation == "untrusted_admission" else "kernel",
        payload={"task_map_ref": "other.json" if variation == "other_ref" else ref,
                 "task_map_digest": "0" * 64 if variation == "changed_digest" else frozen["sha256"]},
    )
    terminal = ZfEvent(
        type="run.goal.completed", correlation_id="run", origin="kernel",
        payload={"workflow_run_id": "run", "task_map_ref": ref, "task_map_generation": "gen",
                 "completed_task_ids": ["ORIGINAL"]},
    )
    if variation == "explicit_snapshot":
        terminal.payload["task_map_snapshot_ref"] = ref
    if variation == "explicit_digest":
        terminal.payload["task_map_digest"] = "2" * 64
    if variation == "admission_generation":
        admitted.payload["task_map_generation"] = "old"
    if variation == "absent_generation":
        terminal.payload.pop("task_map_generation")
    events = [] if variation == "missing_admission" else [admitted]
    if variation == "superseded":
        events.append(ZfEvent(type="task_map.admitted", correlation_id="run", origin="kernel",
                              payload={"task_map_ref": ref, "task_map_digest": "1" * 64}))
    history = build_goal_dossier_history(
        state, run_id="run", goal_id="goal", events=[*events, terminal],
        current_tasks=[], package_roadmap={"current_plan_package": package},
    )
    if variation == "matched":
        assert history["task_map"] == {
            "ref": frozen["ref"], "sha256": frozen["sha256"],
            "source": "plan_artifact_package", "status": "ready",
        }
        assert [t["id"] for t in history["current_generation_tasks"]] == ["ORIGINAL"]
    else:
        assert history["task_map"]["status"] == "unavailable"
        assert any(item["type"] == "task_map_hydrate_failed" for item in history["diagnostics"])
