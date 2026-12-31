"""End-to-end boundaries from member contracts and task declarations to model input."""
from dataclasses import replace
from pathlib import Path

import pytest

from zf.core.config.schema import ZfConfig
from zf.core.skills.provenance import build_skill_lock_entries
from zf.core.task.schema import Task
from zf.runtime.channel_context import build_channel_context_pack
from zf.runtime.channel_contracts import (
    active_channel_resolved_skill_refs, validate_channel_member_contract,
)
from zf.runtime.channel_skill_materialization import _materialize_channel_skill_refs
from zf.runtime.sidecar_refs import SidecarRefError
from zf.runtime.skill_briefing import render_skill_briefing_section
from zf.runtime.task_pipeline_runtime import _effective_pipeline_role
from tests.test_role_lifecycle_runtime import _runtime


def write_method(project: Path, name: str, dependencies=()):
    method = project / "skills" / name / "SKILL.md"
    method.parent.mkdir(parents=True, exist_ok=True)
    method.write_text(f"---\nname: {name}\ndescription: Method {name}\ndependencies: {list(dependencies)}\n---\n{name}")
    return method


def test_channel_dependencies_survive_direct_limit(tmp_path):
    direct = [f"skills/m{i}/SKILL.md" for i in range(6)]
    for i in range(9):
        last = write_method(tmp_path, f"m{i}", ["m6", "m7", "m8"] if i == 0 else [])
    state = tmp_path / "state"
    missing, refs = _materialize_channel_skill_refs(
        direct, project_root=tmp_path, state_dir=state, config=ZfConfig(),
    )
    assert not missing and len(refs) == 9
    active = active_channel_resolved_skill_refs(refs, discussion_mode="multi_lens")

    def pack(entries):
        return build_channel_context_pack(
            {"messages": [{"message_id": "m", "thread_id": "main", "role": "user",
                           "text": "review", "refs": {"cross_review_request_id": "x"}}]},
            channel_id="ch", thread_id="main", target_member_id="arch", trigger_message_id="m",
            project_root=tmp_path, state_dir=state, skill_refs=direct, resolved_skill_refs=entries,
        )

    assert len(pack(active)["skill_guidance"]) == 9
    assert pack(active)["skill_guidance"][-1]["content"].endswith("m8")
    last.write_text("drift")
    with pytest.raises(SidecarRefError) as changed:
        pack(active)
    assert changed.value.code == "hash_mismatch"
    with pytest.raises(SidecarRefError) as excess:
        pack(refs * 8)
    assert excess.value.code == "budget_exceeded"


def test_direct_overflow_rejected_before_normalization():
    payload = {"member_id": "agent", "member_type": "provider_agent", "provider": "codex",
               "channel_role": "arch", "skill_refs": [f"m{i}" for i in range(8)]}
    assert not validate_channel_member_contract(payload)
    payload["skill_refs"].append("m8")
    assert "8" in validate_channel_member_contract(payload)


def test_shared_and_stage_requirements_override_lazy_role_only_for_new_binding(tmp_path):
    runtime, base, _ = _runtime(tmp_path)
    for name in ("common", "build", "checks", "optional"):
        write_method(runtime.project_root, name)
    role = replace(base, skills=["optional", "common"], skill_loading={"common": "on_demand"})
    task = Task(id="sample", skills_required=["common"],
                stage_skills_required={"impl": ["build"], "verify": ["checks"]})
    for stage, expected, excluded in (("impl", "build", "checks"), ("verify", "checks", "build")):
        effective = _effective_pipeline_role(
            runtime, role, workflow_run_id="run", task_map_generation="v1",
            policy={}, stage=stage, task=task,
        )
        entries = build_skill_lock_entries(project_root=runtime.project_root, state_dir=runtime.state_dir,
                                           role=effective, config=runtime.config)
        assert {x.name for x in entries if x.auto_inject} == {"common", expected}
        assert {x.name for x in entries if x.load_on_demand} == {"optional"}
        briefing = "\n".join(render_skill_briefing_section(effective, entries))
        required, lazy = briefing.split("### Load-On-Demand Skills")
        assert f"/{expected}" in required and "/common" in required
        assert "/optional" in lazy and f"/{excluded}" not in briefing
    assert role.skill_loading == {"common": "on_demand"}
    from zf.runtime.task_pipeline_runtime import TaskPipelineWaiting

    (runtime.project_root / "skills/common/SKILL.md").unlink()
    with pytest.raises(TaskPipelineWaiting, match="common"):
        _effective_pipeline_role(runtime, role, workflow_run_id="run", task_map_generation="new",
                                 policy={}, stage="verify", task=task)


def test_stock_flow_checks_every_member_and_preserves_blindness():
    import runpy

    root = Path(__file__).resolve().parents[1]
    study = runpy.run_path(str(root / "scripts/eval-skill-stages.py"))
    for name in ("zf.yaml", "zf-prd-v5.yaml"):
        cfg = study["load_config"](root / name)
        assert cfg.channel.skill_guidance_policy == "phase-v2"
        report = study["evaluate"](cfg)
        assert report["failures"] == 0 and report["outcomes"] is None
        assert len(report["workflow"]) == 4 and len(report["channels"]) == 25 * 6
        for row in report["channels"]:
            if row["template"] == "quick-change":
                candidate = row["candidate"]
                blind = row["phase"] in study["BLIND"]
                assert candidate["quick_controls"]
                assert candidate["quick_synthesis"] is not blind
                assert bool(candidate["quick_source"]) == blind
                if not blind:
                    assert candidate["quick_digest"] == row["full"]["quick_digest"]
                else:
                    assert candidate["quick_digest"] != candidate["quick_source"]
            if row["phase"] == "initial":
                assert not row["full"]["methods"]
                assert row["candidate"]["methods"] and not row["candidate"]["peer_leak"]
            if row["phase"] in ("question_dedup_request_id", "cross_review_request_id"):
                assert row["candidate"]["bytes"] <= row["full"]["bytes"]
                assert "zf-browser-e2e-contract" not in row["candidate"]["methods"]
        for phase in ("question_dedup_request_id", "cross_review_request_id"):
            pairs = [r for r in report["channels"] if r["phase"] == phase]
            assert sum(r["candidate"]["bytes"] for r in pairs) < sum(r["full"]["bytes"] for r in pairs)


def test_quality_requires_independent_paired_receipts(tmp_path):
    import runpy
    import hashlib
    import json

    script = Path(__file__).resolve().parents[1] / "scripts/eval-skill-stages.py"
    review = runpy.run_path(str(script))["reviewed_outcomes"]
    path = tmp_path / "reviews.json"
    arms = {}
    for arm in ("original", "candidate"):
        (tmp_path / arm).write_text(arm)
        arms[arm] = dict(receipt=arm, sha256=hashlib.sha256(arm.encode()).hexdigest(),
                         independent=["a", "a"], detected=["x"], retained=["a"], first_pass=False, rework=1)
    path.write_text(json.dumps([dict(id="a", reviewer="independent", points=["a", "b"], conflicts=["x"], arms=arms)]))
    row, other = review(path)
    assert row["duplicate_rate"] == other["synthesis_omission"] == row["independent_coverage"] == 0.5
    assert row["conflict_recall"] == 1 and row["rework"] == 1
    (tmp_path / "original").write_text("changed")
    with pytest.raises(ValueError, match="receipt"):
        review(path)


def test_quick_change_role_lenses_and_synthesis_survive_projection():
    from zf.runtime.channel_method_policy import _QUALIFIED

    source = Path(__file__).resolve().parents[1] / "yoke/zf-channel-quick-change/SKILL.md"
    method = " ".join(source.read_text().split())
    assert all(s in method for s in ("ownership boundary", "counterexample", "minimal pair",
                                     "absent, malformed and conflicting", "unresolved", "acceptance_criteria",
                                     "including minority cases"))
    assert {"886c48210cea7180f6fbfdf0078c310fdfdc1f8aca593b4c0d4d2ca5db25b566",
            "b2047664d4ac5608b9f4bda0a07344e08fdb067d6e4df07e930894ae782a2acf",
            "e23a74ed1e9988eb7d429c0df74a3cc86d862bca9844c97125a85e6d0ef7109b",
            "a548d92475d95b3190426f757c96c2997be5ea8b7cd401468518fdcd9b6e1544",
            "635f37d296b5f1d1ab5e107f4e53cf75fa87d4c3899f02a690ca74774e7b035d",
            "cdbd46112a077e19cf33c84e9cd53c5519fa4123663cc10f7ff08f628eb63d1e"} <= _QUALIFIED


def test_project_pairs_require_distinct_bound_evidence_and_preserve_failures(tmp_path):
    import hashlib
    import json
    import runpy

    review = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/eval-skill-stages.py"))["reviewed_outcomes"]

    def save(obj, key="ref"):
        raw = json.dumps(obj).encode()
        digest = hashlib.sha256(raw).hexdigest()
        (tmp_path / digest).write_bytes(raw)
        return {key: digest, "sha256": digest}

    def pair(project, repeat):
        source = save("source")
        case = dict(project=project, repeat=repeat, id="fix", reviewer="reviewer", expected_skills=["method"],
                    input_sha256=source["sha256"], points=["x", "y", "z"], conflicts=[], arms={})
        for arm in ("original", "candidate"):
            passed = arm == "original"
            run = [project, repeat, arm]
            files = {k: save([*run, k]) for k in ("member/qa", "member/dev", "synthesis", "log")}
            files["input"] = source
            files["trace"] = save(dict(run=run, subject="rev", scope_ok=True, reads=[
                dict(skill="method", sha256=hashlib.sha256(b"text").hexdigest(), body="text",
                     output="text" if passed else "title", exit_code=0)]))
            files["checks"] = save(dict(subject="rev", exit_code=int(not passed), digest=files["log"]["sha256"]))
            files["verification"] = save(dict(run=run, file_sha="rev", answer="PASS" if passed else "FAIL",
                                               changes=[], scope_ok=True))
            receipt = save(dict(project=project, repeat=repeat, arm=arm, case="fix",
                                input_sha256=source["sha256"], artifacts=files), "receipt")
            case["arms"][arm] = dict(**receipt, independent_by_member=dict(dev=["x"], qa=["y", "x"]),
                                     first_pass=passed, rework=0, retained=["x"], detected=[],
                                     independent=["x", "x", "y"])
        return case

    path = tmp_path / "reviews.json"
    cases = [pair("first", 1), pair("first", 2), pair("second", 1)]

    def run():
        path.write_text(json.dumps(cases))
        return review(path)

    rows = run()
    assert len(rows) == 6
    assert rows[0]["unique_by_member"] == {"qa": ["y"], "dev": []}
    assert rows[0]["loss_rate"] == .5 and rows[0]["final_coverage_gap"] == 2 / 3
    assert rows[0]["skill_hits"] == 1 and rows[1]["skill_hits"] == 0 and not rows[1]["first_pass"]
    a, b = cases[0]["arms"].values()
    b["first_pass"] = True
    with pytest.raises(ValueError, match="first pass"):
        run()
    b["first_pass"] = False
    b["independent_by_member"]["qa"] = ["x", "x"]
    with pytest.raises(ValueError, match="duplicate labels"):
        run()
    b["independent_by_member"]["qa"] = ["x", "y"]
    original, candidate = [json.loads((tmp_path / x["receipt"]).read_text()) for x in (a, b)]
    candidate["artifacts"]["trace"] = original["artifacts"]["trace"]
    b.update(save(candidate, "receipt"))
    with pytest.raises(ValueError, match="reused evidence"):
        run()
    (tmp_path / original["artifacts"]["trace"]["ref"]).write_text("changed")
    with pytest.raises(ValueError, match="receipt"):
        run()


def test_counterexample_conversion_requires_bound_structured_acceptance():
    import hashlib
    import json
    import runpy

    stage = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/eval-skill-stages.py"))
    transfer = stage["acceptance_transfer"]
    criterion = dict(id="AC-1", statement="Keep the prior result for unchanged inputs", evidence_method="replay")
    body = json.dumps({"channel_synthesis": {"acceptance_criteria": [criterion]}})
    packet, _ = stage["acceptance_packet"](body)
    prompt = ("Task\n" + packet).encode()
    digest = hashlib.sha256(prompt).hexdigest()
    call = dict(completed=True, prompt_sha=digest, answer_sha=hashlib.sha256(b"done").hexdigest())
    impl = dict(synthesis_sha256="summary", acceptance_packet_sha256=hashlib.sha256(packet.encode()).hexdigest(),
                ac_ids=["AC-1"], answer="done", file_sha="tested")
    files = dict(synthesis=("summary", body.encode()), implementation_prompt=(digest, prompt),
                 trace=("trace", b'{"subject":"tested"}'), implementation=("impl", json.dumps(impl).encode()),
                 implementation_call=("record", json.dumps(call).encode()))
    labels = dict(independent=["x", "x", "y"], retained=["x"], acceptance_ids_by_point={"x": ["AC-1"]})
    observed = transfer(files, labels)
    assert observed["delivered_points"] == ["x"] and observed["acceptance_conversion"] == .5
    for key in ("synthesis_sha256", "acceptance_packet_sha256", "ac_ids", "answer", "file_sha"):
        swapped = json.dumps({**impl, key: "different"}).encode()
        with pytest.raises(ValueError, match="implementation result"):
            transfer(dict(files, implementation=("changed", swapped)), labels)
    for wrong in ({}, {"x": []}, {"x": ["AC-2"]}):
        with pytest.raises(ValueError):
            transfer(files, dict(labels, acceptance_ids_by_point=wrong))
    with pytest.raises(ValueError, match="prompt"):
        transfer(dict(files, implementation_prompt=(digest, b"refer to the PRD")), labels)
    with pytest.raises(ValueError, match="prompt"):
        transfer(dict(files, implementation_prompt=("another", prompt)), labels)
    with pytest.raises(ValueError, match="duplicate"):
        stage["acceptance_packet"](json.dumps({"channel_synthesis": {"acceptance_criteria": [criterion, criterion]}}))


def test_quick_change_projection_matches_experiment_and_preserves_previous_snapshots():
    import hashlib
    import runpy
    from zf.runtime.channel_method_policy import project_selected_guidance

    root = Path(__file__).resolve().parents[1]
    ref = "skills/zf-channel-quick-change/SKILL.md"
    source = (root / "yoke" / Path(ref).relative_to("skills")).read_text()
    current = dict(logical_ref=ref, content=source, sha256=hashlib.sha256(source.encode()).hexdigest())
    selected = project_selected_guidance([current], {ref}, blind=True, triggers={})[0]
    study = runpy.run_path(str(root / "scripts/eval-skill-ablation.py"))
    assert selected["content"] == study["channel_variant"](source, True)
    assert selected["sha256"] == hashlib.sha256(selected["content"].encode()).hexdigest()
    assert selected["source_sha256"] == current["sha256"]
    assert "Do not edit code" in selected["content"] and "controlled proposal" in selected["content"]
    assert project_selected_guidance([current], {ref}, blind=False, triggers={}) == [current]
    original = source[:source.index("In a blind turn, give")] + source[source.index("## Method"):]
    original = original.replace("JSON contract.", "JSON contract. Use the acceptance check below.")
    previous = dict(current, content=original, sha256=hashlib.sha256(original.encode()).hexdigest())
    assert previous["sha256"] == "0a4e6d49e4631c9637edbe413d6aa4d78326609616c1b3b15398da1354879b88"
    assert project_selected_guidance([previous], {ref}, blind=True, triggers={}) == [previous]
