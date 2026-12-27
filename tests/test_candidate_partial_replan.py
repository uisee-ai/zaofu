"""Candidate rechecks after a bounded revision of an already frozen gap plan."""
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

import pytest

from tests.test_candidate_gap_replay import replay_case
from tests.test_candidate_incremental import _git
from zf.core.events import ZfEvent
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.candidate_retained_tasks import _unchanged_plan_task
from zf.runtime.goal_retained_task_settlement import _task_map
from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package, write_plan_artifact_package


def revision_case(tmp_path, fault, head="b" * 40):
    state, task, parent, events, expected = replay_case(tmp_path, "wave_only", extra_writer=True)
    parent.update(status="frozen", candidate_head_commit=head, candidate_branch="candidate/demo",
                  task_integration_receipt_refs=[{"ref": "existing"}],
                  candidate_ref="refs/heads/candidate/demo", generation_id="batch-2",
                  task_ids=["T1", "OLD", "NEW", "ROOT", "NEXT"], completed_task_ids=["T1", "NEW", "ROOT", "NEXT"])

    def store(body, kind):
        return write_immutable_json_sidecar(state, body, root="fixtures", kind=kind,
                                            schema_version="v1", created_by="test")

    receipt = store(parent, "freeze")
    previous = ZfEvent(type="candidate.ready", origin="agent" if fault == "external" else "kernel",
        payload=dict(parent, freeze_receipt_ref=receipt, freeze_receipt_digest=receipt["sha256"]))
    if fault == "tampered":
        previous.payload["freeze_receipt_digest"] = "x"
    package = deepcopy(hydrate_plan_artifact_package(state, {
        "ref": parent["plan_artifact_package_ref"], "sha256": parent["plan_artifact_package_digest"]}))
    port, data = _task_map(state, package)
    writer = next(r for r in data["tasks"] if r["task_id"] == "ROOT")
    writer.update(base_commit=head, source_refs=["git:" + head], allowed_paths=["root/**"], blocked_by=["NEXT"])
    if fault == "row":
        data["tasks"][0]["title"] = "new obligations"
    if fault == "other_row":
        next(r for r in data["tasks"] if r["task_id"] == "NEW")["title"] = "other change"
    if fault == "base":
        writer["base_commit"] = "a" * 40
    archived = store(data, "task_map")
    port.update(ref=archived["ref"], sha256=archived["sha256"])
    package.update(task_map_generation="g3", plan_revision="g3",
                   supersedes_package_ref=parent["plan_artifact_package_ref"],
                   supersedes_package_digest=parent["plan_artifact_package_digest"])
    if fault == "link":
        package["supersedes_package_digest"] = "0" * 64
    if fault in {"test_matrix", "acceptance_matrix"}:
        item = next(p for p in package["produced"] + package["inherited"] if p["logical_name"] == fault)
        edited = store({"rows": [{"task_id": "T1", "command": "other"}]}, fault)
        item.update(ref=edited["ref"], sha256=edited["sha256"])
    desc = write_plan_artifact_package(state, package)
    readable = json.dumps(data if fault != "map" else {}, indent=2).encode()
    (state / "artifacts/human.json").write_bytes(readable)
    candidate = dict(parent, generation_id="batch-3", task_map_generation="g3",
                     plan_artifact_package_ref=desc["ref"], plan_artifact_package_digest=desc["sha256"],
                     task_map_ref="artifacts/human.json", task_map_digest=hashlib.sha256(readable).hexdigest(),
                     candidate_base_commit=head, candidate_head_commit="c" * 40)
    generation = ZfEvent(type="task.pipeline.generation.admitted", origin="kernel",
        payload=dict(candidate, task_ids=["ROOT"], dispatch_base_commit=head,
                     task_dispatch_base_commits={"ROOT": head}))
    if fault == "selection":
        generation.payload["task_ids"] = ["NEW"]
    if fault == "roster":
        candidate["task_supersession_event_ids"] = ["unrelated"]
    if fault == "run":
        generation.payload["workflow_run_id"] = "other"
    if fault == "history":
        events = []
    events.extend([previous, generation] if fault != "order" else [generation, previous])
    return state, task, candidate, events, expected


@pytest.mark.parametrize("fault", [
    "", "selection", "row", "other_row", "base", "external", "tampered", "order",
    "roster", "run", "link", "map", "history", "test_matrix", "acceptance_matrix",
])
def test_only_a_bound_partial_revision_retains_the_proved_gap(tmp_path, fault):
    state, task, candidate, events, expected = revision_case(tmp_path, fault)

    def check():
        return _unchanged_plan_task(state, task, candidate, replacements={}, events=events)

    if fault:
        with pytest.raises(ValueError):
            check()
    else:
        assert check() == expected

@pytest.mark.parametrize("fault", [
    "", "parallel", "outside", "extra", "different_delta", "skipped", "duplicate",
    "wrong_source_base", "wrong_head", "wrong_order", "optional", "no_command",
])
def test_exact_verified_patch_chain_for_the_new_target(tmp_path, fault):
    from zf.runtime.candidate_partial_replan import check_refresh_chain

    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.name", "Fixture")
    _git(tmp_path, "config", "user.email", "fixture@example.com")

    def commit(name, data):
        (tmp_path / name).write_text(data)
        _git(tmp_path, "add", name)
        _git(tmp_path, "commit", "-qm", name)
        return _git(tmp_path, "rev-parse", "HEAD")

    base = commit("base", "approved")
    one = commit("first", "first patch")
    unrelated = commit("extra", "foreign") if fault == "extra" else one
    combined = commit("second", "combined")
    _git(tmp_path, "checkout", "-q", "--detach", base)
    two = commit("second", "other" if fault == "different_delta" else "combined")
    patches = [
        (dict(task_commit=one, integration_base_head=base, new_candidate_head=one),
         ["outside" if fault == "outside" else "first"]),
        (dict(task_commit=two, integration_base_head=unrelated, new_candidate_head=combined), ["second"]),
    ]
    if fault == "skipped":
        patches.pop(0)
    if fault == "duplicate":
        patches.append(patches[0])
    if fault == "wrong_order":
        patches.reverse()
    if fault == "wrong_source_base":
        patches[1][0]["task_commit"] = combined
    if fault == "wrong_head":
        combined = one
    if not fault:
        patches = patches[:1]
        combined = one
    snapshot = {"acceptance_criteria": [{"mandatory": fault != "optional",
                 "verification_command_ids": ["check"]}],
                "verification_commands": [] if fault == "no_command" else [
                    {"command_id": "check", "owner": "task_verify"}]}
    if fault in {"", "parallel"}:
        check_refresh_chain(tmp_path, base, combined, patches, snapshot)
    else:
        with pytest.raises(ValueError):
            check_refresh_chain(tmp_path, base, combined, patches, snapshot)


@pytest.mark.parametrize("fault", [
    "", "no_proof", "missing_prior", "detached", "premature", "different_receipt", "different_scope",
    "changed_contract", "unverified", "wrong_project", "no_probes",
])
def test_retained_integration_requires_new_writer_proof_and_full_delta(tmp_path, monkeypatch, fault):
    from zf.runtime import candidate_incremental, candidate_retained_tasks, candidate_verification_authority
    from zf.runtime import plan_completion_reuse, task_contract_snapshot

    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "Fixture")
    _git(root, "config", "user.email", "fixture@example.com")
    (root / "root").mkdir()

    def commit(value):
        (root / "root/file").write_text(value)
        _git(root, "add", "root/file")
        _git(root, "commit", "-qm", value)
        return _git(root, "rev-parse", "HEAD")

    base = commit("old")
    head = commit("new")
    state, task, candidate, events, _ = revision_case(tmp_path, "", base)
    candidate["candidate_head_commit"] = head
    old_ref, new_ref = {"ref": "existing"}, {"ref": "new"}
    candidate["task_integration_receipt_refs"] = [old_ref, new_ref]
    _git(root, "update-ref", candidate["candidate_ref"], head)
    _git(root, "update-ref", "refs/heads/task/T1", base)
    _git(root, "update-ref", "refs/heads/task/ROOT", base if fault == "detached" else head)
    info = dict(workflow_run_id="run-1", task_map_generation="g3")
    check = ZfEvent(type="task.pipeline.verify.completed", origin="kernel", task_id="ROOT", payload=info)
    integrated = ZfEvent(type="integration.queue.integrated", origin="kernel", task_id="ROOT",
                          payload=dict(info, receipt_ref=old_ref if fault == "different_receipt" else new_ref))
    done = ZfEvent(type="task.done", origin="kernel", task_id="ROOT", payload=dict(info, integration_receipt_ref=new_ref))
    events.extend([integrated, check, done] if fault == "premature" else [check, integrated, done])
    contract = dict(candidate, contract_revision="r", base_commit=base,
                    allowed_paths=["other"] if fault == "different_scope" else ["root/**"])
    writer = SimpleNamespace(status="done", active_dispatch_id="")
    runtime = SimpleNamespace(state_dir=state, project_root=root,
                              task_store=SimpleNamespace(get=lambda _: writer))
    snapshot = {"allowed_paths": ["root/**"],
                "acceptance_criteria": [{"mandatory": True, "verification_command_ids": ["check"]}],
                "verification_commands": [] if fault == "no_probes" else [{"command_id": "check"}]}
    patch = dict(status="integrated", task_commit=head, task_ref="refs/heads/task/ROOT",
                 contract_revision="other" if fault == "changed_contract" else "r",
                 integration_base_head=base, new_candidate_head=head,
                 candidate_branch="other" if fault == "wrong_project" else "candidate/demo")

    def hydrate(_, ref, **kw):
        if ref == new_ref:
            assert kw["task_id"] == "ROOT" and kw["task_map_generation"] == "g3"
            return patch
        return dict(task_commit=base, task_ref="refs/heads/task/T1", new_candidate_head=base)

    def proof(*args):
        if fault == "no_proof":
            raise ValueError("no proof")
        assert args[-2:] == (done, check)
    monkeypatch.setattr(candidate_incremental, "hydrate_task_integration_receipt", hydrate)
    monkeypatch.setattr(plan_completion_reuse, "_native_proof", proof)
    monkeypatch.setattr(candidate_verification_authority, "_latest_task_verification",
                        lambda *a, **kw: None if fault == "unverified" else check)
    monkeypatch.setattr(task_contract_snapshot, "current_task_contract_identity", lambda _: {})
    monkeypatch.setattr(candidate_retained_tasks, "_verify_snapshots", lambda *a: contract)

    def run():
        return candidate_retained_tasks._checked_integration(
            runtime, {} if fault == "missing_prior" else old_ref, candidate, task, "g1", snapshot, {},
            events=events, commits={"ROOT": head})

    if fault:
        with pytest.raises(ValueError):
            run()
    else:
        result = run()
        assert result["prior_candidate_event_id"] == events[1].id
        assert result["target_commit"] == head and result["prior_target_commit"] == base
        assert result["revision_patches"] == [{"task_id": "ROOT", "integration_event_id": integrated.id,
            "verification_event_id": check.id, "completion_event_id": done.id,
            "integration_receipt_ref": new_ref}]


def _next_revision(state, parent, events, *, fault="", replace_completed=False, number=4, source="NEXT"):
    version = f"g{number}"
    def store(body, kind):
        return write_immutable_json_sidecar(state, body, root="fixtures", kind=kind,
                                            schema_version="v1", created_by="test")

    freeze = store(parent, "freeze")
    previous = ZfEvent(type="candidate.ready", origin="kernel",
        payload=dict(parent, freeze_receipt_ref=freeze, freeze_receipt_digest=freeze["sha256"]))
    if fault == "broken_freeze":
        previous.payload["freeze_receipt_digest"] = "other"
    package = deepcopy(hydrate_plan_artifact_package(state, {
        "ref": parent["plan_artifact_package_ref"], "sha256": parent["plan_artifact_package_digest"]}))
    port, data = _task_map(state, package)
    head = parent["candidate_head_commit"]
    writer_id = "ROOT" if fault == "reused_writer" else source
    writer = next(r for r in data["tasks"] if r["task_id"] == writer_id)
    refs = [*writer.get("source_refs", []), "git:" + head] if number > 4 else ["git:" + head]
    writer.update(base_commit=head, source_refs=refs, allowed_paths=["next/**"])
    if replace_completed:
        writer_id = f"NEXT-R{number-3}"
        writer.update(task_id=writer_id, supersedes_task_ids=[source], payload={"supersedes_task_ids": [source]})
        root = next(r for r in data["tasks"] if r["task_id"] == "ROOT")
        root["blocked_by"] = [] if fault == "drop_dependency" else [writer_id]
        data["amend"] = dict(kind="module_parity_gap", gap_task_ids=[writer_id], superseded_task_ids=[source],
                             supersedes_task_map_ref="other" if fault == "wrong_map" else port["ref"])
        if fault == "scope":
            writer["allowed_paths"] = ["**"]
        if fault == "alias":
            writer["id"] = "NEXT"
        for name, field in (("test_matrix", "commands"), ("acceptance_matrix", "acceptance")):
            matrix = next(p for p in package["produced"] + package["inherited"] if p["logical_name"] == name)
            check = {"task_id": writer_id, "id": "changed" if name == fault else name}
            stored = store({field: [check]}, name)
            matrix.update(ref=stored["ref"], sha256=stored["sha256"])
    archived = store(data, "task_map")
    port.update(ref=archived["ref"], sha256=archived["sha256"])
    package.update(task_map_generation=version, plan_revision=version,
                   supersedes_package_ref=parent["plan_artifact_package_ref"],
                   supersedes_package_digest=parent["plan_artifact_package_digest"])
    desc = write_plan_artifact_package(state, package)
    candidate = dict(parent, generation_id=f"batch-{number}", task_map_generation=version,
                     plan_artifact_package_ref=desc["ref"], plan_artifact_package_digest=desc["sha256"],
                     task_map_ref=archived["ref"], task_map_digest=archived["sha256"],
                     candidate_base_commit=head, candidate_head_commit="d" * 40)
    generation = ZfEvent(type="task.pipeline.generation.admitted", origin="kernel",
        payload=dict(candidate, task_ids=[writer_id], dispatch_base_commit=head,
                     task_dispatch_base_commits={writer_id: head}))
    if replace_completed:
        link = dict(generation_event_id=generation.id, package_digest=desc["sha256"],
                    edges={source: [writer_id]}, verification_event_ids={writer_id: "verify"})
        candidate.update(task_ids=sorted(parent["task_ids"] + [writer_id]),
                         completed_task_ids=sorted(set(parent["completed_task_ids"]) - {source} | {writer_id}),
                         superseded_task_ids=sorted(parent["superseded_task_ids"] + [source]),
                         task_supersession_event_ids=parent["task_supersession_event_ids"] + [generation.id],
                         completed_task_replacements={source: [link], **{
                             k: v + [link] for k, v in parent.get("completed_task_replacements", {}).items()}})
        if fault == "extra_edge":
            link["edges"]["NEXT"].append("ANOTHER")
        if fault == "wrong_admission":
            link["generation_event_id"] = "other"
        if fault == "ledger":
            candidate["task_supersession_event_ids"] = [generation.id]
        if fault == "roster":
            candidate["completed_task_ids"].append("NEXT")
    events.extend([previous, generation])
    return candidate


@pytest.mark.parametrize("fault", ["", "drop_dependency", "wrong_map", "scope", "alias", "extra_edge",
                                   "wrong_admission", "ledger", "roster", "broken_freeze",
                                   "test_matrix", "acceptance_matrix"])
def test_completed_replacement_preserves_earlier_gap_only_with_the_exact_rebinding(tmp_path, fault):
    state, task, first, events, expected = revision_case(tmp_path, "")
    candidate = _next_revision(state, first, events, fault=fault, replace_completed=True)

    def check():
        return _unchanged_plan_task(state, task, candidate, replacements=candidate["completed_task_replacements"],
                                    events=events)

    if fault:
        with pytest.raises(ValueError):
            check()
    else:
        assert check() == expected


@pytest.mark.parametrize("fault", [
    "", "broken_freeze", "link", "row", "order", "test_matrix", "external", "reused_writer",
])
def test_gap_adoption_survives_only_a_contiguous_series_of_replans(tmp_path, fault):
    state, task, first, events, expected = revision_case(tmp_path, fault)
    candidate = _next_revision(state, first, events, fault=fault)

    def check():
        return _unchanged_plan_task(state, task, candidate, replacements={}, events=events)

    if fault:
        with pytest.raises(ValueError):
            check()
    else:
        assert check() == expected


@pytest.mark.parametrize("fault", [
    "", "missing_verification", "changed_patch", "foreign_run", "lost_receipt", "missing_base", "no_probes",
    "wrong_verify",
])
@pytest.mark.parametrize("replace_completed", [False, True])
def test_each_partial_replan_proves_its_own_patch_before_next_freeze(tmp_path, monkeypatch, fault, replace_completed):
    from zf.runtime import candidate_gap_replay, candidate_incremental, candidate_retained_tasks

    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "Fixture")
    _git(root, "config", "user.email", "fixture@example.com")

    def commit(folder):
        (root / folder).mkdir()
        (root / folder / "file").write_text(folder)
        _git(root, "add", folder)
        _git(root, "commit", "-qm", folder)
        return _git(root, "rev-parse", "HEAD")

    base, mid, head = [commit(folder) for folder in ("original", "root", "next")]
    state, task, first, events, _ = revision_case(tmp_path, "", base)
    ref = {"ref": "existing"}
    first.update(candidate_head_commit=mid, task_integration_receipt_refs=[] if fault == "lost_receipt" else [ref])
    checks = {}

    def integrate(task_id, body):
        info = dict(workflow_run_id="run-1", task_map_generation=body["task_map_generation"])
        check, integrated, done = [ZfEvent(type=kind, origin="kernel", task_id=task_id, payload=dict(info))
                                   for kind in ("task.pipeline.verify.completed", "integration.queue.integrated", "task.done")]
        descriptor = {"ref": task_id}
        integrated.payload["receipt_ref"] = descriptor
        body["task_integration_receipt_refs"].append(descriptor)
        if fault == "foreign_run" and task_id == "ROOT":
            integrated.payload["workflow_run_id"] = "other"
        events.extend([check, integrated, done])
        checks[task_id] = (check, done, descriptor)

    integrate("ROOT", first)
    candidate = _next_revision(state, first, events, replace_completed=replace_completed)
    candidate.update(candidate_head_commit=head, task_integration_receipt_refs=[ref, {"ref": "ROOT"}])
    successor = "NEXT-R1" if replace_completed else "NEXT"
    integrate(successor, candidate)
    if replace_completed:
        link = candidate["completed_task_replacements"]["NEXT"][0]
        link["verification_event_ids"][successor] = checks[successor][0].id
        if fault == "wrong_verify":
            link["verification_event_ids"][successor] = checks["ROOT"][0].id
    if fault == "missing_base":
        events.pop(1)
    _git(root, "update-ref", candidate["candidate_ref"], head)
    _git(root, "update-ref", "refs/heads/task/T1", base)
    snapshot = {"allowed_paths": ["root/**", "next/**"],
                "acceptance_criteria": [{"mandatory": True, "verification_command_ids": ["probe"]}],
                "verification_commands": [] if fault == "no_probes" else [{"command_id": "probe"}]}

    def verified(_runtime, _repo, history, target, _commits, row):
        key = row["task_id"]
        check, done, descriptor = checks[key]
        assert check in history and done in history
        if fault == "wrong_verify" and not replace_completed and key == successor:
            return None
        assert target["task_map_generation"] == check.payload["task_map_generation"]
        if key == "ROOT":
            assert checks[successor][0] not in history
            if fault == "missing_verification":
                return None
        tip = target["candidate_head_commit"]
        return (dict(task_commit=head if fault == "changed_patch" and key == "ROOT" else tip,
                     integration_base_head=target["candidate_base_commit"], new_candidate_head=tip),
                dict(verification_event_id=check.id, completion_event_id=done.id, integration_receipt_ref=descriptor))

    monkeypatch.setattr(candidate_gap_replay, "verified_patch", verified)
    monkeypatch.setattr(candidate_incremental, "hydrate_task_integration_receipt",
        lambda *a, **kw: dict(task_commit=base, task_ref="refs/heads/task/T1", new_candidate_head=base))

    def run():
        return candidate_retained_tasks._checked_integration(
            SimpleNamespace(state_dir=state, project_root=root), ref, candidate, task, "g1", snapshot, {},
            events=events, commits={"ROOT": mid, successor: head})

    if fault:
        with pytest.raises(ValueError):
            run()
    else:
        result = run()
        prior = result["prior_reverification"]
        assert [prior["target_commit"], result["target_commit"]] == [mid, head]
        assert [step["revision_patches"][0]["task_id"] for step in (prior, result)] == ["ROOT", successor]


@pytest.mark.parametrize("fault", ["", "splice", "reuse_generation", "reuse_root_id", "lost_parent"])
def test_repeated_completed_replacement_replays_every_ancestor(tmp_path, fault):
    from zf.runtime.candidate_partial_replan import frozen_partial_replan, replan_history
    from zf.runtime.candidate_retained_tasks import _rebind_dependencies

    state, task, candidate, events, expected = revision_case(tmp_path, "")
    source = "NEXT"
    for number in range(4, 12):
        candidate = _next_revision(state, candidate, events, source=source, number=number, replace_completed=True)
        candidate["candidate_head_commit"] = f"{number:040x}"
        source = f"NEXT-R{number-3}"
    ledger = candidate["completed_task_replacements"]
    if fault == "splice":
        ledger["NEXT"] = ledger["NEXT"][1:]
    if fault == "lost_parent":
        events.pop(-4)
    if fault == "reuse_generation":
        events[-1].payload["task_map_generation"] = "g5"
    if fault == "reuse_root_id":
        candidate["generation_id"] = events[-1].payload["generation_id"] = "batch-2"
    if fault:
        with pytest.raises(ValueError):
            _unchanged_plan_task(state, task, candidate, replacements=ledger, events=events)
        return
    revision = frozen_partial_replan(state, events, candidate, task.id)
    assert len(list(replan_history(state, revision, task.id))) == 9
    assert _unchanged_plan_task(state, task, candidate, replacements=ledger, events=events) == expected
    rows = {source: {"supersedes_task_ids": ["NEXT-R7"]}}
    row = {"task_id": "ROOT", "blocked_by": ["NEXT"]}
    assert _rebind_dependencies(row, rows, ledger)["blocked_by"] == [source]


def test_same_writer_must_prove_all_revisions_independently(tmp_path, monkeypatch):
    from zf.runtime import candidate_gap_replay, candidate_partial_replan as replay

    state, task, body, events, _ = revision_case(tmp_path, "")
    descriptor = {"ref": "existing"}
    for number in range(3, 15):
        if number > 3:
            body = _next_revision(state, body, events, number=number, fault="reused_writer")
        body.update(candidate_head_commit=f"{number:040x}", task_integration_receipt_refs=[descriptor])
        for kind in ("task.pipeline.verify.completed", "integration.queue.integrated", "task.done"):
            events.append(ZfEvent(type=kind, task_id="ROOT", origin="kernel", payload={
                "workflow_run_id": "run-1", "task_map_generation": f"g{number}",
                "integration_receipt_ref": {"ref": str(number)}, "receipt_ref": {"ref": str(number)}}))

    def verify(runtime, repo, prefix, candidate, commits, row, *, historical=False):
        check, integrated, done = prefix[-3:]
        assert historical == (candidate["task_map_generation"] != "g14")
        assert check.payload["task_map_generation"] == candidate["task_map_generation"]
        return {}, {"integration_receipt_ref": integrated.payload["receipt_ref"],
                    "verification_event_id": check.id, "completion_event_id": done.id}

    monkeypatch.setattr(candidate_gap_replay, "verified_patch", verify)
    monkeypatch.setattr(replay, "check_refresh_chain", lambda *a: None)
    monkeypatch.setattr("zf.runtime.workflow_git_readiness.git_read", lambda *a: SimpleNamespace(returncode=0))
    revision = replay.frozen_partial_replan(state, events, body, task.id)
    proof = replay.partial_reverification(SimpleNamespace(state_dir=state), SimpleNamespace(project_root=tmp_path),
        events, body, {}, task, {}, descriptor, {"new_candidate_head": "root"}, ["path"], revision)
    chain = [proof, proof["prior_reverification"], *proof["earlier_revisions"]]
    assert [p["task_map_generation"] for p in chain] == [f"g{n}" for n in reversed(range(3, 15))]
