"""Only an adopted dependency can change under a retained verification."""

from types import SimpleNamespace

import pytest

from tests.test_gap_dependency_continuity import _case
from zf.core.events import ZfEvent
from zf.runtime.candidate_gap_dependencies import admitted_gap_dependencies
from zf.runtime.candidate_retained_tasks import _unchanged_plan_task
from zf.runtime.goal_retained_task_settlement import _task_map
from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package


@pytest.mark.parametrize("fault", ["", "untrusted", "missing_cancel", "late", "wrong_run", "digest",
                                    "unselected", "stale_update", "semantic", "drop", "wave", "wrong_map"])
def test_cross_generation_adoption_requires_exact_order_and_inputs(tmp_path, fault):
    args, packages, _ = _case(tmp_path, fault, bind_map=fault != "wrong_map")
    state = args["state_dir"]

    def admission(event, selected):
        ref, digest = event.payload["package_ref"], event.payload["package_digest"]
        package = hydrate_plan_artifact_package(state, {"ref": ref, "sha256": digest}, validate_ports=False)
        port, _ = _task_map(state, package)
        return ZfEvent(type="task.pipeline.generation.admitted", origin="kernel", payload={
            "workflow_run_id": "run-1", "task_map_generation": package["task_map_generation"],
            "plan_artifact_package_ref": ref, "plan_artifact_package_digest": digest,
            "task_map_ref": port["ref"], "task_map_digest": port["sha256"], "task_ids": selected,
        })

    parent = admission(packages[0], ["DEP", "T1"])
    current = admission(packages[1], ["DEP-A", "DEP-B"])
    plan = current.payload
    dependencies = ["DEP-A", "DEP-B"]
    update = ZfEvent(type="task.updated", origin="kernel", task_id="T1", correlation_id="run-1", payload={
        "source": "gap_task_map_dependency_adoption", "task_map_ref": plan["task_map_ref"],
        "previous_blocked_by": ["DEP"], "updates": {"blocked_by": dependencies},
        "superseded_task_ids": ["DEP", "OLD"],
    })
    cancel = ZfEvent(type="task.superseded", origin="kernel", task_id="DEP", payload={
        "workflow_run_id": "run-1", "source": "writer_task_map_adoption", "status": "cancelled",
        "superseded_by_task_map_ref": plan["task_map_ref"], "superseded_task_ids": ["DEP", "OLD"],
    })
    events = [parent, update, cancel, current]
    if fault == "untrusted":
        update.origin = "worker"
    if fault == "missing_cancel":
        events.remove(cancel)
    if fault == "late":
        events.insert(1, ZfEvent(type="task.pipeline.verify.completed", task_id="T1",
                                 payload={"workflow_run_id": "run-1"}))
    if fault == "wrong_run":
        plan["workflow_run_id"] = "other"
    if fault == "digest":
        plan["task_map_digest"] = "f" * 64
    if fault == "unselected":
        plan["task_ids"] = ["DEP-A"]
    if fault == "stale_update":
        update.payload["previous_blocked_by"] = []
    task = SimpleNamespace(id="T1", blocked_by=dependencies, contract=SimpleNamespace(
        evidence_contract={"source_refs": parent.payload}))
    if fault:
        with pytest.raises(ValueError):
            _unchanged_plan_task(state, task, plan, replacements={}, events=events)
        if fault != "late":
            with pytest.raises(ValueError):
                admitted_gap_dependencies(state, events[:-1], parent.payload, current, "T1")
    else:
        assert admitted_gap_dependencies(state, events[:-1], parent.payload, current, "T1") == dependencies
        assert _unchanged_plan_task(state, task, plan, replacements={}, events=events)["blocked_by"] == ["DEP"]
