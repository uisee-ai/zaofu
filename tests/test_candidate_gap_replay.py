"""A cancelled predecessor can have a verified replacement in the native freeze."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from tests.test_candidate_incremental import _git
from tests.test_gap_plan_baseline import _two_packages
from zf.core.events import ZfEvent
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.candidate_retained_tasks import _unchanged_plan_task
from zf.runtime.plan_artifact_package import write_plan_artifact_package
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


def replay_case(tmp_path, fault="", *, extra_writer=False):
    args, _, old, new = _two_packages(tmp_path)
    state = args["state_dir"]

    def port(package):
        return next(p for p in package["produced"] if p["logical_name"] == "task_map")

    before = deepcopy(hydrate_sidecar_ref(state, port(old)).payload)
    before["tasks"][0].update(blocked_by=["OLD"])
    before["tasks"].append({"task_id": "OLD", "blocked_by": []})
    after = deepcopy(before)
    after["tasks"][0].update(blocked_by=["NEW"], wave=1)
    after["tasks"][-1] = {"task_id": "NEW", "blocked_by": [],
                          "payload": {"supersedes_task_ids": ["OLD"]}}
    if fault == "wave":
        after["tasks"][0]["wave"] = 42
    if fault == "semantic":
        after["tasks"][0]["allowed_paths"] = ["more/**"]
    if fault == "wave_only":
        before["tasks"][0]["blocked_by"] = after["tasks"][0]["blocked_by"] = ["ROOT"]
        for body in (before, after):
            body["tasks"].append({"task_id": "ROOT", "blocked_by": []})
            if extra_writer:
                body["tasks"].append({"task_id": "NEXT", "blocked_by": [], "allowed_paths": ["next/**"]})
    after["amend"] = {"kind": "goal_gap", "gap_task_ids": ["NEW"], "superseded_task_ids": ["OLD"]}
    bindings = []
    for package, body in [(old, before), (new, after)]:
        if extra_writer:
            for name, field in (("test_matrix", "commands"), ("acceptance_matrix", "acceptance")):
                matrix = next(p for p in package["produced"] + package["inherited"] if p["logical_name"] == name)
                check = {field: [{"task_id": "NEXT", "id": name}]}
                stored = write_immutable_json_sidecar(state, check, root="fixtures", kind=name,
                                                       schema_version="v1", created_by="test")
                matrix.update(ref=stored["ref"], sha256=stored["sha256"])
        if bindings:
            prev = bindings[0]
            after["amend"]["supersedes_task_map_ref"] = prev["task_map_ref"]
            if fault == "map":
                after["amend"]["supersedes_task_map_ref"] = "other"
            package.update(supersedes_package_ref=prev["plan_artifact_package_ref"],
                           supersedes_package_digest=prev["plan_artifact_package_digest"])
            for item in package["inherited"]:
                item.update(source_package_ref=prev["plan_artifact_package_ref"],
                            source_package_digest=prev["plan_artifact_package_digest"])
        ref = write_immutable_json_sidecar(state, body, root="fixtures", kind="task_map",
                                           schema_version="v1", created_by="test")
        port(package).update(ref=ref["ref"], sha256=ref["sha256"])
        desc = write_plan_artifact_package(state, package)
        bindings.append(dict(workflow_run_id="run-1", task_map_generation=package["task_map_generation"],
                             plan_artifact_package_ref=desc["ref"], plan_artifact_package_digest=desc["sha256"],
                             task_map_ref=ref["ref"], task_map_digest=ref["sha256"]))
    prior, candidate = bindings
    task = SimpleNamespace(id="T1", contract=SimpleNamespace(evidence_contract={"source_refs": prior}),
                           blocked_by=after["tasks"][0]["blocked_by"])
    removed = ZfEvent(type="task.superseded", origin="kernel", task_id="OLD", correlation_id="run-1",
                      payload={"workflow_run_id": "run-1", "source": "writer_task_map_adoption",
                               "status": "cancelled", "superseded_by_task_map_ref": candidate["task_map_ref"],
                               "superseded_task_ids": ["OLD"]})
    adoption = ZfEvent(type="task.updated", origin="kernel", task_id="T1", correlation_id="run-1",
        payload={"source": "gap_task_map_dependency_adoption", "task_map_ref": candidate["task_map_ref"],
                 "superseded_task_ids": ["OLD"], "previous_blocked_by": ["OLD"],
                 "updates": {"blocked_by": ["NEW"]}})
    candidate.update(completed_task_ids=["T1", "NEW"], superseded_task_ids=["OLD"],
                     task_supersession_event_ids=[removed.id], schema_version="candidate-freeze-receipt.v1")
    events = [removed] if fault in {"wave_only", "no_adoption"} else [adoption, removed]
    if fault == "actor":
        adoption.origin = "agent"
    if fault == "late":
        events.insert(0, ZfEvent(type="task.pipeline.verify.completed", origin="kernel",
            task_id="T1", payload={"workflow_run_id": "run-1"}))
    if fault == "freeze":
        candidate["task_supersession_event_ids"] = ["unrelated"]
    if fault == "unfinished":
        candidate["completed_task_ids"].remove("NEW")
    if fault == "store":
        task.blocked_by = ["OLD"]
    return state, task, candidate, events, before["tasks"][0]


@pytest.mark.parametrize("fault", ["", "wave_only", "wave", "semantic", "map", "no_adoption",
                                    "actor", "freeze", "unfinished", "store", "late"])
def test_retained_plan_replays_only_the_frozen_adoption(tmp_path, fault):
    state, task, candidate, events, old = replay_case(tmp_path, fault)
    def check():
        return _unchanged_plan_task(state, task, candidate, replacements={}, events=events)
    if fault in {"", "wave_only"}:
        assert check() == old
    else:
        with pytest.raises(ValueError):
            check()


@pytest.mark.parametrize("fault", ["", "scope", "before", "after", "other_source", "unbound", "optional"])
def test_candidate_reverification_requires_the_exact_patch_and_new_target_probes(tmp_path, fault):
    from zf.runtime.candidate_gap_replay import check_reverification

    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.name", "Fixture")
    _git(tmp_path, "config", "user.email", "fixture@example.com")

    def write(contents):
        (tmp_path / "app").mkdir(exist_ok=True)
        (tmp_path / "app/widget").write_text(contents)
        _git(tmp_path, "add", "app/widget")
        _git(tmp_path, "commit", "-qm", "test: " + contents)
        return _git(tmp_path, "rev-parse", "HEAD")

    original = write("first")
    base = write("earlier writer") if fault == "before" else original
    patched = write("verified patch")
    head = write("later writer") if fault == "after" else patched
    patch = {"integration_base_head": base, "new_candidate_head": patched,
             "task_commit": original if fault == "other_source" else patched}
    snapshot = {"acceptance_criteria": [{"acceptance_id": "AC", "mandatory": fault != "optional",
                 "verification_command_ids": [] if fault == "unbound" else ["probe"]}],
                "verification_commands": [{"command_id": "probe", "owner": "task_verify"}]}
    def check():
        check_reverification(tmp_path, original, head, ["app/**"], patch,
                             ["other/**"] if fault == "scope" else ["app/**"], snapshot)
    if not fault:
        check()
    else:
        with pytest.raises(ValueError):
            check()
