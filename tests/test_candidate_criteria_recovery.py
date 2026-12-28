"""Regression for scoped readers of frozen plans with legacy AC fields."""
import hashlib
import json
from copy import deepcopy

import pytest

from tests import test_product_acceptance as product
from tests.test_candidate_reader_assignments import _assignments
from tests.test_candidate_verification_authority import _runtime, _seed_frozen_candidate
from zf.runtime.candidate_verification_authority import prepare_candidate_verification_authority
from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
from zf.runtime.task_contract_snapshot import (
    criterion_text, hydrate_task_contract_snapshot, normalize_acceptance_criteria,
)
from zf.runtime.writer_fanout_admission import writer_task_items
from zf.runtime.writer_fanout_data import WriterFanoutDataMixin


def _plan():
    return {"tasks": [{
        "id": "TASK-1", "task_id": "TASK-1", "allowed_paths": ["src/pulse.py"],
        "validation": {"commands": [
            {"id": "cmd-1", "command": "pytest -q tests/test_pulse.py", "acceptance_ids": ["AC-1"]},
            {"id": "cmd-extra", "command": "pytest tests/test_other.py", "acceptance_ids": ["AC-2"]},
        ]},
        "acceptance_criteria": [
            {"id": "AC-1", "criteria": "Filter by owner", "verification_command_ids": ["cmd-1"]},
            {"id": "AC-2", "criteria": "Clear the filter", "verification_command_ids": ["cmd-extra"]},
        ],
    }]}


def _summary_plan():
    plan = _plan()
    for row in plan["tasks"][0]["acceptance_criteria"]:
        row.update(acceptance_id=row["id"], summary=row.pop("criteria"),
                   verification_owner="candidate_verify", verification_tier="e2e")
    return plan


def test_bound_summary_survives_both_writer_entry_points():
    plan = _summary_plan()
    rows = plan["tasks"][0]["acceptance_criteria"]
    assert writer_task_items(plan)[0]["acceptance_criteria"] == rows
    assert WriterFanoutDataMixin._writer_acceptance_criteria(rows) == rows
    normalized = normalize_acceptance_criteria(rows, task_id="TASK-1", contract_revision="r1")
    assert [row["statement"] for row in normalized] == ["Filter by owner", "Clear the filter"]
    assert normalized[0]["verification_command_ids"] == ["cmd-1"]
    assert normalized[0]["verification_owner"] == "candidate_verify"
    assert criterion_text({**rows[0], "statement": "full"}) == "full"
    assert not criterion_text({"summary": "unbound"})
    assert not criterion_text({"id": "TASK-1", "summary": "not an AC"})
    assert not criterion_text({"summary": "unbound", "verification_command_ids": ["cmd-1"]})
    assert not criterion_text({**rows[0], "acceptance_id": "AC-9"})
    assert not criterion_text({**rows[0], "verification_command_ids": [None]})
    assert not criterion_text({**rows[0], "summary": ["invalid"]})


def test_writer_admits_structured_criteria_without_losing_bindings():
    plan = _plan()
    rows = plan["tasks"][0]["acceptance_criteria"]
    assert writer_task_items(plan)[0]["acceptance_criteria"] == rows
    assert WriterFanoutDataMixin._writer_acceptance_criteria(rows) == rows
    normalized = normalize_acceptance_criteria(rows, task_id="TASK-1", contract_revision="r1")
    assert [c["statement"] for c in normalized] == ["Filter by owner", "Clear the filter"]
    assert [c["acceptance_id"] for c in normalized] == ["AC-1", "AC-2"]
    assert criterion_text({"criteria": "alias", "statement": "original"}) == "original"
    assert not criterion_text({"criteria": ["invalid"]})


def _frozen(tmp_path, plan, *, reencode=False, different=False, **changes):
    runtime = _runtime(tmp_path)
    spec = product._spec()
    spec["candidate_reader_assignments"] = _assignments()
    package, _ = product._package(runtime.state_dir, spec=spec, task_map=plan)
    manifest = hydrate_plan_artifact_package(runtime.state_dir, package)
    task_map = next(x for x in manifest["produced"] if x["logical_name"] == "task_map")
    if reencode:
        path = runtime.state_dir / "artifacts" / "original-task-map.json"
        data = json.loads((runtime.state_dir / task_map["ref"]).read_text())
        if different:
            data["tasks"][0]["acceptance_criteria"][0]["criteria"] = "Different requirement"
        path.write_text(json.dumps(data, indent=2))
        changes.update(task_map_ref=path.relative_to(runtime.state_dir).as_posix(),
                       task_map_digest=hashlib.sha256(path.read_bytes()).hexdigest())
    _seed_frozen_candidate(
        runtime, run_id=product.RUN_ID, generation=product.GENERATION, legacy_exit_code=True,
        additional_checks=[("AC-2", "cmd-extra", "pytest tests/test_other.py")],
        package_fields={"task_id": "FLOW-ANCHOR", "plan_artifact_package_id": package["package_id"],
                        "plan_artifact_package_ref": package["ref"],
                        "plan_artifact_package_digest": package["sha256"],
                        "task_map_ref": task_map["ref"], "task_map_digest": task_map["sha256"], **changes},
    )
    return runtime


def _prepare(runtime, role):
    payload = {"role_instance": role, "target_commit": "c" * 40, "workflow_run_id": product.RUN_ID}
    prepare_candidate_verification_authority(
        runtime, payload=payload, workflow_run_id=product.RUN_ID, task_id="FLOW-ANCHOR",
        source_event_id="evt-candidate-ready",
    )
    return hydrate_task_contract_snapshot(runtime.state_dir, {
        "ref": payload["contract_snapshot_ref"], "sha256": payload["contract_snapshot_digest"],
    })


@pytest.mark.parametrize("reencode", [False, True])
@pytest.mark.parametrize("plan_factory", [_plan, _summary_plan])
def test_legacy_freeze_requires_new_scoped_evidence_without_changing_verified_tasks(tmp_path, reencode, plan_factory):
    runtime = _frozen(tmp_path, plan_factory(), reencode=reencode)
    original = deepcopy(runtime.event_log.read_all())
    for role, ac, text in [("reader-a", "AC-1", "Filter by owner"), ("reader-b", "AC-2", "Clear the filter")]:
        contract = _prepare(runtime, role)
        criterion, = contract["acceptance_criteria"]
        assert criterion["source_acceptance_id"] == ac
        assert text in criterion["statement"]
        command, = contract["verification_commands"]
        assert command["acceptance_ids"] == [criterion["acceptance_id"]]
        assert command["reusable"] is False
        assert _prepare(runtime, role) == contract
    assert runtime.event_log.read_all() == original


@pytest.mark.parametrize("fields", [
    {"summary": ""}, {"summary": ["invalid"]}, {"statement": "new obligation"},
    {"criteria": "another alias"}, {"verification_command_ids": []},
    {"acceptance_id": "AC-9"}, {"verification_command_ids": ["cmd-extra"]},
])
def test_summary_recovery_rejects_ambiguous_or_unbound_rows(tmp_path, fields):
    plan = _summary_plan()
    plan["tasks"][0]["acceptance_criteria"][0].update(fields)
    runtime = _frozen(tmp_path, plan)
    with pytest.raises(ValueError):
        _prepare(runtime, "reader-a")


@pytest.mark.parametrize("defect", ["unknown_id", "blank", "other_command", "stale_digest", "not_legacy", "different"])
def test_legacy_freeze_fails_closed(tmp_path, defect):
    plan = _plan()
    row = plan["tasks"][0]["acceptance_criteria"][0]
    changes = {}
    if defect == "unknown_id":
        row["id"] = "AC-9"
    elif defect == "blank":
        row["criteria"] = " "
    elif defect == "other_command":
        row["verification_command_ids"] = ["cmd-extra"]
    elif defect == "different":
        changes.update(reencode=True, different=True)
    elif defect == "not_legacy":
        row["text"] = row.pop("criteria")
    else:
        changes["task_map_digest"] = "f" * 64
    runtime = _frozen(tmp_path, plan, **changes)
    with pytest.raises(ValueError):
        _prepare(runtime, "reader-a")


def test_explicitly_assigned_exit_check_is_not_rewritten(tmp_path):
    from zf.runtime.candidate_criteria_recovery import recover_candidate_criteria

    criteria = normalize_acceptance_criteria(["exit_code=0"], task_id="T", contract_revision="r1")
    snapshots = [{"task_id": "T", "contract_revision": "r1", "acceptance_criteria": criteria}]
    spec = {"candidate_reader_assignments": [{"acceptance": [
        {"task_id": "T", "acceptance_id": criteria[0]["acceptance_id"]},
    ]}]}
    freeze = {"task_map_ref": "unused", "task_map_digest": "unused"}
    assert recover_candidate_criteria(tmp_path, freeze, spec, snapshots) is snapshots


@pytest.mark.parametrize("fault", ["", "run", "digest", "missing", "generation", "task"])
def test_retained_legacy_criteria_require_the_previously_proved_plan_binding(tmp_path, fault):
    from zf.runtime.candidate_criteria_recovery import recover_candidate_criteria
    from zf.runtime.candidate_reader_assignments import assigned_spec
    from zf.runtime.task_contract_snapshot import descriptor_from_payload

    runtime = _frozen(tmp_path, _summary_plan())
    events = runtime.event_log.read_all()
    freeze = next(e.payload for e in events if e.type == "candidate.ready")
    verify = next(e.payload for e in events if e.type == "task.pipeline.verify.completed")
    snapshot = hydrate_task_contract_snapshot(runtime.state_dir, descriptor_from_payload(verify))
    prior = {"task_map_generation": "original", "plan_artifact_package_ref": "original-plan",
             "plan_artifact_package_digest": "b" * 64}
    snapshot.update(prior)
    if fault == "run":
        snapshot["workflow_run_id"] = "foreign"
    if fault == "digest":
        snapshot["plan_artifact_package_digest"] = "c" * 64
    if fault == "generation":
        snapshot["task_map_generation"] = freeze["task_map_generation"]
    retained = {} if fault == "missing" else {"other" if fault == "task" else "TASK-1": prior}
    spec = assigned_spec(runtime.state_dir, freeze)
    if fault:
        with pytest.raises(ValueError, match="mix task and plan"):
            recover_candidate_criteria(runtime.state_dir, freeze, spec, [snapshot], retained_plans=retained)
    else:
        restored, = recover_candidate_criteria(runtime.state_dir, freeze, spec, [snapshot], retained_plans=retained)
        assert [row["acceptance_id"] for row in restored["acceptance_criteria"]] == ["AC-1", "AC-2"]
        assert snapshot["acceptance_criteria"][0]["statement"] == "exit_code=0"


@pytest.mark.parametrize("fault", ["", "wrong_edge", "not_verified", "writer", "unbound", "incomplete"])
def test_dependency_anchor_preserves_its_own_fresh_candidate_obligations(tmp_path, fault):
    from zf.runtime.candidate_criteria_recovery import recover_candidate_criteria

    plan = _plan()
    anchor = plan["tasks"][0]
    anchor.update(write_free=True, allowed_paths=[], blocked_by=["NEXT"])
    if fault == "writer":
        anchor["allowed_paths"] = ["src/**"]
    if fault == "unbound":
        anchor["acceptance_criteria"][0]["verification_command_ids"] = ["other"]
    runtime = _frozen(tmp_path, plan)
    freeze = next(e.payload for e in runtime.event_log.read_all() if e.type == "candidate.ready")
    freeze.update(completed_task_ids=["NEXT"] if fault != "incomplete" else [],
                  superseded_task_ids=["TASK-1"], completed_task_replacements={"TASK-1": [{
                      "edges": {"TASK-1": ["OTHER" if fault == "wrong_edge" else "NEXT"]},
                      "verification_event_ids": {} if fault == "not_verified" else {"NEXT": "verify"},
                  }]})
    if fault:
        with pytest.raises(ValueError):
            recover_candidate_criteria(runtime.state_dir, freeze, {}, [])
    else:
        extra, = recover_candidate_criteria(runtime.state_dir, freeze, {}, [])
        assert extra["task_id"] == "TASK-1"
        assert [c["acceptance_id"] for c in extra["acceptance_criteria"]] == ["AC-1", "AC-2"]
        assert [c["command_id"] for c in extra["verification_commands"]] == ["cmd-1", "cmd-extra"]
        assert freeze["completed_task_ids"] == ["NEXT"]
