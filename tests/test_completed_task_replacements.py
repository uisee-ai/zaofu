"""A previously completed task can leave the frozen roster only through verified successors."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json

import pytest

from tests.test_plan_artifact_package import _package
from zf.core.events import ZfEvent
from zf.runtime.artifact_read_ledger import materialize_attempt_source_ref
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.completed_task_replacements import completed_task_replacements, validate_completed_task_replacements
from zf.runtime.plan_artifact_package import write_plan_artifact_package
from zf.runtime.task_contract_snapshot import write_task_contract_snapshot


def replacement_case(state, fault="", *, composed=False, retained=None, anchor=None, parallel=False, full=False, project=None):
    events = []
    previous = {}

    def event(kind, body, child=None):
        row = ZfEvent(type=kind, origin="kernel", task_id=child,
                      payload={"workflow_run_id": "run-1", **body})
        events.append(row)
        return row

    def sidecar(body):
        return write_immutable_json_sidecar(state, body, root="fixtures/proofs",
            kind="test", schema_version="test.v1", created_by="test")

    def generation(index, ids, predecessors):
        base = str(index) * 40
        head = str(index + 1) * 40
        generation_id = "g" + str(index)
        rows = [{"task_id": tid, "supersedes_task_ids": predecessors, "base_commit": base,
                 "source_refs": ["git:" + base]} for tid in ids]
        if retained:
            rows.append(retained[index - 1])
        if anchor is not None and index == 2:
            rows.append(anchor)
        if composed and index == 2:
            rows[1]["blocked_by"] = [] if fault == "undeclared_dependency" else ["X"]
            if parallel:
                rows.insert(0, {"task_id": "SIBLING", "blocked_by": []})
                ids = ["SIBLING", *ids]
        amended = ({"supersedes_task_map_ref": previous["task_map_ref"],
                    "superseded_task_ids": [] if fault == "undeclared" and index == 2 else predecessors}
                   if predecessors else {})
        body = {"tasks": rows}
        if not full or fault == "bad_amend":
            body["amend"] = {} if fault == "bad_amend" else amended
        if project and index == 1:
            transport = project / "artifacts/plan/task_map.json"
            transport.parent.mkdir(parents=True)
            transport.write_text(json.dumps(body, indent=2))
            task_map = materialize_attempt_source_ref(state_dir=state, project_root=project,
                ref=transport.relative_to(project).as_posix(), source_id="initial-map")
        else:
            task_map = sidecar(body)
        package = _package(state, generation=generation_id)
        next(port for port in package["produced"] if port["logical_name"] == "task_map").update(
            ref=task_map["ref"], sha256=task_map["sha256"])
        if previous and not (fault == "orphan" and index == 2):
            package.update(supersedes_package_ref=previous["plan_artifact_package_ref"],
                           supersedes_package_digest=previous["plan_artifact_package_digest"])
        pd = write_plan_artifact_package(state, package)
        binding = {"workflow_run_id": "run-1", "generation_id": generation_id,
            "task_map_generation": generation_id, "plan_artifact_package_ref": pd["ref"],
            "plan_artifact_package_digest": pd["sha256"], "task_map_ref": task_map["ref"],
            "task_map_digest": task_map["sha256"], "candidate_ref": "refs/heads/candidate/product"}
        trigger = {}
        if full and predecessors:
            ready = event("task_map.ready", {
                "stage_id": package["producer_stage_id"], "task_map_ref": task_map["ref"],
                "replan_classification": "oa_semantic_return_to_plan", "task_ids": predecessors,
                "source_commit": base})
            ready.actor = "zf-cli"
            trigger = {"trigger_event_id": ready.id}
        if project and index == 1:
            trigger["task_map_ref"] = transport.relative_to(project).as_posix()
        event("task.pipeline.generation.admitted", {**binding, **trigger, "task_ids": ids,
              "task_dispatch_base_commits": {tid: base for tid in ids},
              "schema_version": "task-pipeline-generation.v1"})
        for tid in ids:
            start = "b" * 40 if composed and tid == "Y" else base
            integrated_head = "b" * 40 if composed and tid == "X" else head
            if tid == "SIBLING":
                integrated_head = "d" * 40
            previous_head = "d" * 40 if parallel and tid == "X" else start
            snap = write_task_contract_snapshot(state, {**binding, "schema_version": "task-contract-snapshot.v1",
                "task_id": tid, "task_ref": "task/" + tid, "base_commit": start, "contract_revision": "r",
                "acceptance_criteria": [{"statement":"checked", "acceptance_id":"a", "verification_tier":"task_non_smoke",
                                        "verification_owner":"task_verify"}], "verification_commands": []})
            result = sidecar({"verdict": "passed"})
            call = {"request_hash": "request-" + tid, "operation_id": "op-" + tid, "control_result_ref": result}
            admission = event("workflow.call.result.admitted", {**call, "semantic_verdict": "passed"})
            if not (tid == "Y" and fault == "unverified_cosuccessor"):
                event("task.pipeline.verify.completed", {**binding, **call, "contract_revision":"r",
                    "base_commit":start, "target_commit":head, "semantic_submit_admission_event_id":admission.id,
                    "call_result_envelope_ref": sidecar({"schema_version":"call-result-envelope.v1"}),
                    "contract_snapshot_ref":snap["ref"],"contract_snapshot_digest":snap["sha256"]}, tid)
            receipt = sidecar({**binding, "schema_version":"task-integration-receipt.v1", "task_id":tid,
                               "task_commit":head, "contract_revision":"r", "new_candidate_head":integrated_head,
                               "previous_candidate_head":previous_head, "expected_candidate_head":previous_head,
                               "integration_base_head":"c" * 40 if fault == "gap" and tid == "X" else previous_head,
                               "candidate_branch":"other" if fault == "foreign_branch" else "candidate/product",
                               "status":"integrated"})
            event("task.done", {**binding, "candidate_head":integrated_head, "integration_receipt_ref":receipt}, tid)
        native = {**binding, "schema_version":"candidate-freeze-receipt.v1","status":"frozen",
                  "freeze_id":"freeze-" + generation_id,"candidate_head_commit":head,
                  "completed_task_ids":ids}
        frozen = sidecar(native)
        event("candidate.ready", {**native,"freeze_receipt_digest":frozen["sha256"],"freeze_receipt_ref":frozen})
        previous.update(binding)
        return binding

    generation(1, ["OLD"], [])
    if retained or anchor is not None:
        return generation(2, ["FINAL"], ["OLD"]), events
    generation(2, ["X", "Y"], ["OLD"])
    latest = generation(3, ["FINAL"], ["X", "Y"])
    return latest, events


@pytest.mark.parametrize("change", [
    {}, {"blocked_by": ["OTHER", "FINAL"]}, {"blocked_by": ["FINAL"]},
    {"blocked_by": ["FINAL", "OTHER", "NEW"]}, {"blocked_by": ["NEW", "OTHER"]},
    {"blocked_by": ["FINAL", "OTHER", "FINAL"]}, {"acceptance": "edited"},
    {"verification_read_paths": ["src/ops"]}, {"allowed_paths": ["src/ops"]},
])
def test_retained_plan_accepts_only_verified_dependency_substitution(tmp_path, change):
    from types import SimpleNamespace
    from zf.runtime.candidate_retained_tasks import _unchanged_plan_task

    original = {"task_id": "GATEWAY", "blocked_by": ["OLD", "OTHER"], "allowed_paths": ["gw/"]}
    current = {**original, "blocked_by": ["FINAL", "OTHER"], **change}
    latest, events = replacement_case(tmp_path, retained=(original, current))
    task = SimpleNamespace(id="GATEWAY", contract=SimpleNamespace(
        evidence_contract={"source_refs": events[0].payload}))
    proofs = completed_task_replacements(tmp_path, events, latest, {"OLD", "FINAL"})
    candidate = {**latest, "completed_task_ids": ["FINAL", "GATEWAY"],
                 "superseded_task_ids": ["OLD"], "completed_task_replacements": proofs}
    validate_completed_task_replacements(tmp_path, events, candidate)
    if change:
        with pytest.raises(ValueError, match="refresh required"):
            _unchanged_plan_task(tmp_path, task, candidate, replacements=proofs)
    else:
        assert _unchanged_plan_task(tmp_path, task, candidate, replacements=proofs) == original
        with pytest.raises(ValueError, match="refresh required"):
            _unchanged_plan_task(tmp_path, task, candidate, replacements={})


@pytest.mark.parametrize("fault", ["split", "merge", "chain", "no_verify", "collision", "self"])
def test_retained_dependency_rewrite_preserves_ambiguous_edges_for_refresh(fault):
    from zf.runtime.candidate_retained_tasks import _rebind_dependencies

    original = {"task_id": "GATEWAY", "blocked_by": ["OLD"]}
    current = {"FINAL": {"supersedes_task_ids": ["OLD"]}}
    link = {"edges": {"OLD": ["FINAL"]}, "verification_event_ids": {"FINAL": "verify"}}
    replacements = {"OLD": [link]}
    if fault == "split":
        link["edges"]["OLD"].append("OTHER")
    elif fault == "merge":
        current["FINAL"]["supersedes_task_ids"].append("OTHER")
    elif fault == "chain":
        replacements["OLD"].append({"edges": {"FINAL": ["NEXT"]}})
    elif fault == "no_verify":
        link["verification_event_ids"].clear()
    elif fault == "collision":
        original["blocked_by"].append("FINAL")
    else:
        original["task_id"] = "FINAL"
    assert _rebind_dependencies(original, current, replacements) == original


@pytest.mark.parametrize("fault", [
    "", "edited", "deleted", "tampered", "shadow", "digest", "escape", "wrong_name", "foreign", "untrusted",
])
def test_historical_project_task_map_uses_only_its_pinned_archive(tmp_path, fault):
    project, state = tmp_path / "project", tmp_path / "elsewhere/runtime"
    latest, events = replacement_case(state, project=project)
    source = next(e for e in events if e.type == "task.pipeline.generation.admitted")
    original = project / source.payload["task_map_ref"]
    archive, = (state / "artifacts/attempt-inputs").glob("*-task_map.json")
    assert original.read_bytes() == archive.read_bytes()
    assert not (state / source.payload["task_map_ref"]).exists()
    if fault == "edited":
        original.write_text("{}")
    if fault == "deleted":
        original.unlink()
    if fault == "tampered":
        archive.write_text("{}")
    if fault == "shadow":
        shadow = state / source.payload["task_map_ref"]
        shadow.parent.mkdir(parents=True)
        shadow.write_text("{}")
    if fault == "untrusted":
        source.origin = "agent"
    if fault == "foreign":
        latest["workflow_run_id"] = "other"
        source.payload["workflow_run_id"] = "other"
    source.payload.update({
        "digest": {"task_map_digest": source.payload["task_map_digest"][:16] + "0" * 48},
        "escape": {"task_map_ref": "artifacts/../other/task_map.json"},
        "wrong_name": {"task_map_ref": "artifacts/plan/another.json"},
    }.get(fault, {}))
    done = {"OLD", "X", "Y", "FINAL"}
    if fault not in ("", "edited", "deleted"):
        with pytest.raises(ValueError):
            completed_task_replacements(state, events, latest, done)
        return
    proofs = completed_task_replacements(state, events, latest, done)
    assert proofs["OLD"][0]["edges"] == {"OLD": ["X", "Y"]}
    assert completed_task_replacements(state, events, latest, done) == proofs
    validate_completed_task_replacements(state, events, {
        **latest, "completed_task_ids": ["FINAL"], "superseded_task_ids": sorted(proofs),
        "completed_task_replacements": proofs})


@pytest.mark.parametrize("generation", ["g1", "g2", "g3"])
@pytest.mark.parametrize("fault", ["", "content", "digest", "untrusted"])
def test_admission_can_have_an_independently_pinned_serialization(tmp_path, fault, generation):
    latest, events = replacement_case(tmp_path)
    source = next(e for e in events if e.type == "task.pipeline.generation.admitted"
                  and e.payload["task_map_generation"] == generation)
    original = json.loads((tmp_path / source.payload["task_map_ref"]).read_bytes())
    if fault == "content":
        original["tasks"][0]["title"] = "changed"
    transport = tmp_path / "artifacts" / "fanouts" / "plan" / "task_map.json"
    transport.parent.mkdir(parents=True)
    transport.write_text(json.dumps(original, indent=4))
    digest = hashlib.sha256(transport.read_bytes()).hexdigest()
    assert digest != source.payload["task_map_digest"]
    events[events.index(source)] = replace(source, origin="agent" if fault == "untrusted" else "kernel",
        payload={**source.payload, "task_map_ref": str(transport.relative_to(tmp_path)),
                 "task_map_digest": "a" * 64 if fault == "digest" else digest})
    if generation == "g3":
        latest.update(task_map_ref=str(transport.relative_to(tmp_path)),
                      task_map_digest="a" * 64 if fault == "digest" else digest)
    if fault:
        with pytest.raises(ValueError):
            completed_task_replacements(tmp_path, events, latest, {"OLD", "X", "Y", "FINAL"})
    else:
        assert "OLD" in completed_task_replacements(tmp_path, events, latest, {"OLD", "X", "Y", "FINAL"})


@pytest.mark.parametrize("change", [{}, {"blocked_by": []}, {"allowed_paths": ["src/**"]},
                                    {"blocked_by": ["OTHER"]}, {"write_free": False}])
def test_only_an_unselected_read_only_dependency_anchor_can_stand_for_a_replaced_writer(tmp_path, change):
    row = {"task_id": "OLD", "write_free": True, "allowed_paths": [], "blocked_by": ["FINAL"], **change}
    latest, events = replacement_case(tmp_path, anchor=row)
    if change:
        with pytest.raises(ValueError):
            completed_task_replacements(tmp_path, events, latest, {"OLD", "FINAL"})
    else:
        proofs = completed_task_replacements(tmp_path, events, latest, {"OLD", "FINAL"})
        assert proofs["OLD"][0]["edges"] == {"OLD": ["FINAL"]}
        generation = next(e for e in events if e.type == "task.pipeline.generation.admitted"
                          and e.payload["task_map_generation"] == "g2")
        generation.payload["task_ids"].append("OLD")
        with pytest.raises(ValueError):
            completed_task_replacements(tmp_path, events, latest, {"OLD", "FINAL"})


@pytest.mark.parametrize("change", [{"wave": 4}, {"wave": 4, "allowed_paths": ["new"]}])
def test_retained_task_can_move_to_a_later_wave_without_changing_its_contract(tmp_path, change):
    from types import SimpleNamespace
    from zf.runtime.candidate_retained_tasks import _unchanged_plan_task

    original = {"task_id": "A", "wave": 2, "allowed_paths": ["src/a"]}
    latest, events = replacement_case(tmp_path, retained=(original, {**original, **change}))
    task = SimpleNamespace(id="A", contract=SimpleNamespace(evidence_contract={"source_refs": events[0].payload}))
    if "allowed_paths" in change:
        with pytest.raises(ValueError, match="refresh required"):
            _unchanged_plan_task(tmp_path, task, latest, replacements={}, events=events)
    else:
        assert _unchanged_plan_task(tmp_path, task, latest, replacements={}, events=events) == original


@pytest.mark.parametrize("fault", ["", "gap", "foreign_branch", "undeclared_dependency", "late", "foreign_run"])
def test_successor_snapshot_base_requires_integrated_dependencies_on_the_same_freeze(tmp_path, fault):
    latest, events = replacement_case(tmp_path, fault, composed=True)
    completion = next(e for e in events if e.task_id == "X" and e.type == "task.done")
    if fault == "late":
        events.remove(completion)
        events.append(completion)
    if fault == "foreign_run":
        completion.payload["workflow_run_id"] = "another"
    if fault:
        with pytest.raises(ValueError):
            completed_task_replacements(tmp_path, events, latest, {"OLD", "X", "Y", "FINAL"})
    else:
        proofs = completed_task_replacements(tmp_path, events, latest, {"OLD", "X", "Y", "FINAL"})
        assert proofs["OLD"][0]["edges"] == {"OLD": ["X", "Y"]}


@pytest.mark.parametrize("fault", ["", "unselected", "missing_verify", "foreign", "gap", "broken_receipt"])
def test_composed_base_must_prove_parallel_sibling_before_dependency(tmp_path, fault):
    latest, events = replacement_case(tmp_path, fault, composed=True, parallel=True)
    sibling = next(e for e in events if e.type == "task.done" and e.task_id == "SIBLING")
    if fault == "unselected":
        next(e for e in events if e.type == "task.pipeline.generation.admitted"
             and e.payload["task_map_generation"] == "g2").payload["task_ids"].remove("SIBLING")
    if fault == "missing_verify":
        events.remove(next(e for e in events if e.type == "task.pipeline.verify.completed"
                           and e.task_id == "SIBLING"))
    if fault == "foreign":
        sibling.payload["workflow_run_id"] = "other"
    if fault == "broken_receipt":
        sibling.payload["integration_receipt_ref"]["sha256"] = "f" * 64
    done = {"OLD", "X", "Y", "FINAL"}
    if fault:
        with pytest.raises(ValueError):
            completed_task_replacements(tmp_path, events, latest, done)
    else:
        assert completed_task_replacements(tmp_path, events, latest, done)["OLD"][0]["edges"] == {"OLD": ["X", "Y"]}


def test_split_merge_replacement_keeps_all_historical_edges(tmp_path):
    latest, events = replacement_case(tmp_path)
    every = {"OLD", "X", "Y", "FINAL"}
    proofs = completed_task_replacements(tmp_path, events, latest, every)
    assert set(proofs) == {"OLD", "X", "Y"}
    assert [link["edges"] for link in proofs["OLD"]] == [
        {"OLD":["X","Y"]}, {"X":["FINAL"],"Y":["FINAL"]}]
    candidate = {**latest, "completed_task_ids":["FINAL"], "superseded_task_ids":sorted(proofs),
                 "completed_task_replacements":proofs}
    validate_completed_task_replacements(tmp_path, events, candidate)
    with pytest.raises(ValueError, match="frozen roster"):
        validate_completed_task_replacements(tmp_path, events, {
            **candidate, "completed_task_ids":[], "superseded_task_ids":sorted(every)})
    wrong = deepcopy(candidate)
    del wrong["completed_task_replacements"]["OLD"]
    with pytest.raises(ValueError, match="frozen roster"):
        validate_completed_task_replacements(tmp_path, events, wrong)
    with pytest.raises(ValueError, match="frozen roster"):
        validate_completed_task_replacements(tmp_path, events, {**candidate, "completed_task_ids":sorted(every)})


@pytest.mark.parametrize("fault", ["undeclared", "orphan", "unverified_cosuccessor", "foreign_base", "damaged_freeze"])
def test_invalid_lineage_never_drops_historical_acceptance(tmp_path, fault):
    latest, events = replacement_case(tmp_path, fault)
    oldest = next(e for e in events if e.type == "candidate.ready")
    if fault == "foreign_base":
        events[events.index(oldest)] = replace(oldest, payload={**oldest.payload,"workflow_run_id":"another"})
    if fault == "damaged_freeze":
        (tmp_path / oldest.payload["freeze_receipt_ref"]["ref"]).write_text("{}")
    with pytest.raises(ValueError):
        completed_task_replacements(tmp_path, events, latest, {"OLD","X","Y","FINAL"})


def test_refreeze_surfaces_one_bound_diagnostic_and_preserves_original_receipt(tmp_path, monkeypatch):
    from tests.test_candidate_freeze_receipts import mixed_generation_freeze_case
    from zf.runtime import completed_task_replacements as resolver
    from zf.runtime.task_pipeline_contexts import task_pipeline_generation_contexts
    from zf.runtime.task_pipeline_terminal import reconcile_task_pipeline_freeze

    runtime = mixed_generation_freeze_case(tmp_path)
    contexts = task_pipeline_generation_contexts(runtime.event_log.read_all())
    before = next(e for e in runtime.event_log.read_all() if e.type == "candidate.ready")
    def fault(*args, **kwargs):
        raise ValueError("missing immutable parent Task Map")
    monkeypatch.setattr(resolver, "completed_task_replacements", fault)
    for _ in range(2):
        assert not reconcile_task_pipeline_freeze(runtime, generation_contexts=contexts)
    events = runtime.event_log.read_all()
    assert [e for e in events if e.type == "candidate.ready"] == [before]
    blocked, = [e for e in events if e.type == "candidate.freeze.blocked"]
    assert blocked.correlation_id == "run-1" and blocked.causation_id == contexts["TASK-B"]["generation_admitted_event_id"]
    assert blocked.payload["candidate_head_commit"] == before.payload["candidate_head_commit"]
    assert blocked.payload["diagnosis_owner"] == "run_manager" and blocked.payload["reason"] == "missing immutable parent Task Map"

@pytest.mark.parametrize("fault", [
    "", "bad_amend", "missing_trigger", "foreign", "untrusted", "other_map", "wrong_base",
    "other_scope", "other_kind", "unselected", "unverified_cosuccessor", "orphan", "missing_freeze",
])
def test_full_replan_requires_admitted_scope_and_verified_lineage(tmp_path, fault):
    latest, events = replacement_case(tmp_path, fault, full=True)
    trigger = next(e for e in events if e.type == "task_map.ready")
    admission = next(e for e in events if e.payload.get("trigger_event_id") == trigger.id)
    if fault == "missing_trigger":
        events.remove(trigger)
    if fault == "missing_freeze":
        events.remove(next(e for e in events if e.type == "candidate.ready"))
    if fault == "untrusted":
        trigger.origin = "agent"
    if fault == "unselected":
        admission.payload["task_ids"] = ["X"]
    trigger.payload.update({
        "foreign": {"workflow_run_id": "other"},
        "other_map": {"task_map_ref": "elsewhere"},
        "wrong_base": {"source_commit": "a" * 40},
        "other_scope": {"task_ids": ["UNRELATED"]},
        "other_kind": {"replan_classification": "gap"},
    }.get(fault, {}))
    done = {"OLD", "X", "Y", "FINAL"}
    if fault:
        with pytest.raises(ValueError):
            completed_task_replacements(tmp_path, events, latest, done)
    else:
        proof = completed_task_replacements(tmp_path, events, latest, done)
        assert len(proof["OLD"]) == 2
        validate_completed_task_replacements(tmp_path, events, {
            **latest, "completed_task_ids": ["FINAL"], "superseded_task_ids": ["OLD", "X", "Y"],
            "completed_task_replacements": proof})
