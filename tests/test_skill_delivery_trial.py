"""A supplied method changes neither the task nor its independent acceptance test."""
from __future__ import annotations

import json
from pathlib import Path
import runpy
import shutil

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def driver(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    d = runpy.run_path(str(ROOT / "scripts/eval-skill-delivery.py"))

    def snapshot(cmd, spec):
        assert cmd == "show"
        path = spec.partition(":")[2]
        if path.startswith("tests/"):
            return b"independent test"
        return (ROOT / ("yoke/" + path[7:] if path.startswith("skills/") else path)).read_bytes()

    env = d["prepare"].__globals__
    monkeypatch.setitem(env, "freeze", lambda rev: rev)
    monkeypatch.setitem(env, "git", snapshot)
    return d


def test_exact_three_arms_and_same_task_no_oracle_leak(driver):
    d = driver
    plan = d["prepare"]("base", "fake", 1, 60, "image")
    assert len(plan["cases"]) == 19 and len(plan["jobs"]) == 57
    assert sum(v["transfer"] for v in plan["cases"].values()) == 4
    for case in plan["cases"].values():
        prompts = []
        for method in plan["methods"][case["method"]].values():
            text = d["trials"].prompt(d["request"](case, method))
            assert text.startswith(case["task"])
            assert case["revision"] not in text and (case.get("oracle") or case["rubric"]) not in text
            prompts.append(text)
        assert len(set(prompts)) == 3
        assert prompts[2] == d["trials"].prompt(case)
    plan["jobs"].pop()
    with pytest.raises(ValueError, match="Unbalanced"):
        d["validate"](plan, d["digest"](d["encode"](plan)))


def test_candidates_preserve_metadata_and_reference_paths(driver, tmp_path):
    import re
    from zf.core.skills.provenance import read_skill_metadata

    names = {*driver["METHODS"].values(), "zf-yoke-test-evaluator-role-context", "zf-goal-closure-judge-contract"}
    for name in names:
        methods = driver["variants"]("base", name)
        assert methods["none"] == ""
        assert len(methods["lean"].encode()) < len(methods["original"].encode())
        src = ROOT / "yoke" / name
        test = tmp_path / name / "SKILL.md"
        test.parent.mkdir()
        test.write_text(methods["lean"])
        info = read_skill_metadata(test, expected_name=name)
        assert info == read_skill_metadata(src / "SKILL.md", expected_name=name) and not info.warnings
        assert all((src / path).is_file() for path in re.findall(r"\]\(([^\s)]+)\)", methods["lean"]))


def test_recheck_keeps_all_arms_and_freezes_versions(driver, tmp_path):
    d = driver
    plan = d["prepare"]("base", "fake", 3, 60, "image", ["bug-6"])
    assert [j["arm"] for j in plan["jobs"]] == list(d["ARMS"])
    signature = d["digest"](d["encode"](plan))
    with pytest.raises(ValueError, match="budget"):
        d["run"](tmp_path, plan, signature, 2, 1)
    plan["jobs"][0]["prompt_sha"] = "stale"
    with pytest.raises(ValueError, match="digest"):
        d["validate"](plan, signature)
    with pytest.raises(ValueError, match="Prompt"):
        d["validate"](plan, d["digest"](d["encode"](plan)))
    with pytest.raises(ValueError, match="Unknown case"):
        d["prepare"]("base", "fake", 3, 60, "image", ["other-1"])


def test_trial_recovers_ignores_but_rejects_real_scope_escape(driver, monkeypatch):
    d = driver
    trials = d["trials"]
    plan = d["prepare"]("base", "fake", 1, 60, "image", ["bug-6"])

    def checkout(rev, project):
        (project / "src/zf").mkdir(parents=True)
        (project / "src/zf/a.py").write_text("x=1\n")

    def extract(rev, project, paths):
        for rel in paths:
            if rel == ".gitignore":
                (project / rel).write_text("ignored-runtime/\n")
            else:
                src = ROOT / rel
                if src.is_dir():
                    shutil.copytree(src, project / rel)
                else:
                    shutil.copyfile(src, project / rel)

    def observe(project, case, *args):
        assert not (project / "skills").exists() and not (project / ".codex").exists()
        (project / "src/zf/a.py").write_text("x=2\n")
        (project / "ignored-runtime").mkdir()
        (project / "ignored-runtime/report.lock").touch()
        (project / "outside.txt").touch()
        return dict(completed=True, exit=0, answer="done")

    monkeypatch.setattr(trials, "checkout", checkout)
    monkeypatch.setattr(trials, "extract", extract)
    monkeypatch.setattr(trials, "observe", observe)
    result = d["run_one"](plan, plan["jobs"][2])
    assert result["acceptance"]["outside_scope"] == ["outside.txt"]
    assert result["acceptance"]["passed"] is False


def test_digest_bound_reviews_and_unknowns(driver, tmp_path):
    from skill_delivery_score import packet, summarize, verify_source
    tasks = [({"id": "review-1", "task": "question", "rubric": "proof"}, arm,
              {"valid": True, "provider": {"answer": "reply"}}, arm + "-digest") for arm in driver["ARMS"]]
    ids, review = packet(tmp_path, "plan", tasks)
    assert len(ids) == len(review["items"]) == 3
    assert all(set(v) == {"answer", "id", "task", "rubric"} for v in review["items"].values())
    assert packet(tmp_path, "plan", tasks) == (ids, review)
    with pytest.raises(ValueError, match="Changed evidence"):
        packet(tmp_path, "plan", tasks[:-1])
    result = summarize([dict(arm=a, id=k, passed=p, seconds=3, usage={}, commands=2)
                        for k, results in [("first", (True, False, True)), ("second", (None, True, False))]
                        for a, p in zip(driver["ARMS"], results)])
    assert result["complete"] == ["first"] and result["excluded"] == ["second"]
    assert result["vs_original"]["lean"]["losses"] == ["first"]
    assert result["arms"]["lean"]["matched_usage"]["calls"] == 1
    with pytest.raises(ValueError, match="source"):
        verify_source({}, {"sources": {"src/zf/test.py": "new"},
                           "acceptance": {"check": {"exit": 0}, "source_sha256": {"src/zf/test.py": "old"}}})


@pytest.fixture
def context(driver):
    return runpy.run_path(str(ROOT / "scripts/eval-lean-contexts.py"))


def test_module_check_requires_the_tested_snapshot_and_receipt(driver, tmp_path):
    from skill_delivery_score import module_evidence, sha

    folder = tmp_path / "module-results"
    folder.mkdir()
    case = dict(id="bug-1", before="rev", oracle="tests/file.py::test_one", test_sha="test")
    data = dict(sources={"src/zf/x.py": "text"}, acceptance={"source_sha256": {"src/zf/x.py": "hash"}})
    args = (tmp_path, case, "lean", data, "receipt", "plan", "image")
    with pytest.raises(ValueError, match="Missing module"):
        module_evidence(*args)
    binding = dict(plan="plan", receipt="receipt", runner=sha((ROOT / "scripts/skill_delivery_recheck.py").read_bytes()))
    check = dict(image="image", revision="rev", module="tests/file.py", oracle_sha256="test",
                 sources=data["acceptance"]["source_sha256"], exit=1, output="1 failed")
    path = folder / "bug-1.lean.json"
    path.write_text(json.dumps(dict(binding=binding, check=check)))
    assert module_evidence(*args)["exit"] == 1
    with pytest.raises(ValueError, match="Wrong module"):
        module_evidence(*args[:4], "other-receipt", *args[5:])


def test_compact_discussion_is_limited_to_unbound_contexts(context):
    assemble, project = context["discussion"], context["PLAN"]
    plain = assemble(project)
    assert len(plain["none"]) < len(plain["lean"]) < len(plain["original"])
    assert all("Never mutate" in body and "active_permission_profile" in body for body in plain.values())
    for field in ("requested_action", "current_channel_group", "canonical_channel_prds", "channel_authority"):
        bound = assemble({**project, field: "create-task"})
        assert bound["lean"] == bound["original"]


def test_turn_builder_allows_identity_fields_and_protects_nested_actions(context):
    ctx = context["turn_context"]()
    assert ctx["main_agent"] and ctx["plan_discussion"]["request_valid"]
    first = context["discussion"](ctx)
    revised = context["discussion"](ctx, revised=True)
    assert first["original"] == revised["original"] and first["none"] == revised["none"]
    assert len(first["lean"]) < len(revised["lean"]) < len(revised["original"])
    assert "discussion_seed" in revised["lean"] and "FLAT payload" in revised["lean"]
    typed = context["discussion"](ctx, revised=True, typed=True)
    assert typed["original"] == revised["original"] and typed["none"] == revised["none"]
    assert "one executable command string" in typed["lean"]
    with pytest.raises(ValueError, match="revised"):
        context["discussion"](ctx, typed=True)
    for value in ({"effect": {"action": "create-task"}}, {"submit_payload": {"mode": "multi_lens"}}):
        bound = context["discussion"]({**ctx, "plan_discussion": {"questions": [{"options": [value]}]}},
                                      revised=True, typed=True)
        assert bound["original"] == bound["lean"]


def test_transfer_cases_exercise_changed_templates_and_explicit_round_cap(context):
    options = [{"label": key, "description": "Independent review", "submit_payload": {
        "template_id": key, "mode": "multi_lens", "overrides": {"budget": {"max_rounds": 2}},
    }} for key in ("incident-triage", "research-review")]
    proposal = {"plan_request": dict(question="Which approach?", submit_action="channel-create-and-start",
                                    submit_label="Create & start", allow_other=False,
                                    discussion_seed="Investigate missing rows in order exports.", options=options)}
    assert context["check_action"]("channel-transfer", proposal)[0]
    del options[1]["submit_payload"]["overrides"]
    assert not context["check_action"]("channel-transfer", proposal)[0]
    payload = dict(title="Export audit", acceptance="No missing rows", objective="No missing rows",
                   verification=context["TRANSFER_COMMAND"], verification_tiers=["runtime"],
                   channel_prd_scope="approved_task", acceptance_criteria=["No missing rows"])
    assert context["check_action"]("handoff-transfer", {"payload": payload})[0]
    assert not context["check_action"]("handoff", {"payload": payload})[0]


def test_check_proposal_with_real_plan_and_authority_binding(context):
    setup = runpy.run_path(str(ROOT / "tests/test_kanban_plan_requests.py"))["_channel_setup_answer"]()
    raw = json.loads(setup.split("```json")[1].split("```")[0])
    check = context["check_action"]
    assert not check("channel", raw)[0]  # original fixture chooses an unrequested hard cap
    for option in raw["plan_request"]["options"]:
        del option["submit_payload"]["overrides"]
    assert check("channel", raw)[0]
    raw["plan_request"]["options"][0]["submit_payload"]["mode"] = "conversation"
    assert not check("channel", raw)[0]
    payload = dict(title="验收取消", acceptance="取消后无派发", objective="取消后无派发",
                   verification=context["COMMAND"], verification_tiers=["runtime"],
                   channel_prd_scope="approved_task", acceptance_criteria=["取消后无派发"])
    assert check("handoff", {"payload": payload})[0]
    for changes in (dict(channel_authority=context["SOURCE"]), dict(channel_prd_scope="full_product"),
                    dict(prepare_workflow=True), dict(verification="echo ok"), dict(verification=[context["COMMAND"]])):
        assert not check("handoff", {"payload": dict(payload, **changes)})[0]


def test_holdout_rejects_swapped_modes_and_omitted_criteria(context):
    check = context["check_action"]
    options = [dict(label=k, description="Review rounding", submit_payload=dict(template_id=k, mode=v))
               for k, v in (("quick-change", "conversation"), ("research-review", "clarification"))]
    proposal = {"plan_request": dict(question="Which mode?", submit_action="channel-create-and-start",
                                    submit_label="Create & start", allow_other=False,
                                    discussion_seed="Review invoice rounding.", options=options)}
    assert check("channel-holdout", proposal)[0]
    options[0]["submit_payload"]["mode"] = "clarification"
    assert not check("channel-holdout", proposal)[0]
    payload = dict(title="发票舍入", acceptance="保留两位小数", objective="保留两位小数",
                   verification="python -m pytest tests/test_invoice.py -k rounding", verification_tiers=["runtime"],
                   channel_prd_scope="approved_task", acceptance_criteria=["正数舍入", "负数舍入"])
    assert check("handoff-holdout", {"payload": payload})[0]
    payload["acceptance_criteria"].pop()
    assert not check("handoff-holdout", {"payload": payload})[0]


def test_output_failure_is_distinct_from_missing_run(context):
    grade = context["grade"]
    job = {"topic": "judge", "key": {"1": {"target": "blocked", "split": "verdict"}}}
    obs = dict(completed=True, exit=0, answer='{"1":"blocked"}')
    assert grade(job, obs)["hits"]["verdict"] == 1
    assert "invalid" in grade(job, dict(obs, answer='{"1":"blocked","1":"passed"}'))
    assert grade(job, dict(obs, timed_out=True)) == {"unknown": "timeout"}
    assert "unknown" in grade(job, dict(obs, steps=[{"cmd": "echo bad"}]))


def test_checkout_candidate_changes_only_the_chosen_method(driver, monkeypatch):
    prepare = driver["prepare"]
    args = ("base", "fake", 42, 60, "image", ["review-6"])
    with pytest.raises(ValueError, match="edited entry point"):
        prepare(*args, checkout_candidate=True)
    old = prepare.__globals__["git"]
    monkeypatch.setitem(prepare.__globals__, "git", lambda command, spec: old(command, spec) + b"\n")
    plan = prepare(*args, checkout_candidate=True)
    methods = plan["methods"]["zf-cr"]
    assert plan["candidate_source"] == "checkout"
    assert methods["original"] == methods["lean"] + "\n" and methods["none"] == ""
    assert {j["case"] for j in plan["jobs"]} == {"review-6"}
    assert plan["cases"]["review-6"]["transfer"]
    methods["lean"] += "post-enrollment mutation"
    with pytest.raises(ValueError, match="Prompt drift"):
        driver["validate"](plan, driver["digest"](driver["encode"](plan)))


def test_production_discussion_keeps_fallback_and_non_channel_sections(context, tmp_path):
    from zf.runtime.channel_prd_context import canonical_channel_prd_context

    ctx = context["turn_context"]()
    ctx.update(canonical_channel_prds=canonical_channel_prd_context(tmp_path),
               workflow_context={"target_root": "/workspace"}, workflow_route_catalog={"routes": []})
    guidance = context["turn_action_guidance"]
    short = guidance("", ctx)
    full = guidance("T1", ctx)
    assert "fully included" in full and "fully included" not in short
    assert "Use a FLAT payload" in short and "one executable command string" in short
    assert "These instructions grant no permissions" in short
    assert str(ROOT / "src/zf/web/headless_actions.md") in short
    assert len(short.encode()) < len(full.encode())
    for section in full.splitlines():
        if section.startswith(("Task:", "Workflow:", "PRD:")):
            assert section in short.splitlines()
    for key in ("current_channel_group", "channel_authority", "plan_context", "source_documents",
                "plan_artifact_review", "plan_response", "unknown_action", "current_prd", "intent_type",
                "team_member", "attachment_refs", "workflow_context"):
        assert guidance("", {**ctx, key: {"action": "pending"}}) == full
    assert guidance("", dict(ctx, main_agent=False)) == full
    assert guidance("", dict(ctx, canonical_channel_prds={"items": [{"id": "channel"}]})) == full
    assert guidance("", dict(ctx, canonical_channel_prds={"items": []})) == full


def test_production_discussion_preserves_unknown_or_bound_plans(context):
    import copy

    ctx = context["turn_context"]()
    guidance = context["turn_action_guidance"]
    full = guidance("T1", ctx)
    plan = ctx["plan_discussion"]
    for update in ({"request_valid": False}, {"submitted_answers": ["yes"]}, {"revision": False},
                   {"schema_version": "future"}, {"request_id": ""}, {"submit_action": "create-task"},
                   {"questions": []}, {"questions": [None]}, {"header": {"effect": {}}}, {"request_digest": None}):
        assert guidance("", dict(ctx, plan_discussion={**plan, **update})) == full
    for update in ({"effect": {"action": "create-task"}}, {"submit_mode": "propose"}, {"submit_mode": "apply"},
                   {"submit_payload": {}}, {"future": True}, {"description": {"submit_action": "x"}}):
        dirty = copy.deepcopy(ctx)
        dirty["plan_discussion"]["questions"][0]["options"][-1].update(update)
        assert guidance("", dirty) == full


def test_audit_freezes_production_arms_without_grading_answers(context, monkeypatch):
    import skill_audit_cases as audit

    def prior(cmd, spec):
        assert cmd == "show"
        path = spec.split(":", 1)[1]
        return (ROOT / ("yoke/" + path[7:] if path.startswith("skills/") else path)).read_bytes() + (b"\n" if path.endswith("SKILL.md") else b"")

    monkeypatch.setattr(audit, "git", prior)
    monkeypatch.setitem(context["prepare"].__globals__, "freeze", lambda x: x)
    plan = context["prepare"]("base", audit=True)
    assert len(plan["jobs"]) == 102
    assert set(plan["methods"]["selection"]) == {"original", "current", "names"}
    assert "Use a FLAT payload" in plan["methods"]["channel"]["current"]
    assert "fully included" in plan["methods"]["channel"]["original"]
    assert plan["methods"]["judge"]["original"] == plan["methods"]["judge"]["current"] + "\n"
    assert plan["methods"]["verify"]["current"].startswith(plan["methods"]["verify"]["none"])
    for topic, arms in plan["methods"].items():
        for rep in range(plan["repeats"]):
            jobs = [j for j in plan["jobs"].values() if j["topic"] == topic and j["repeat"] == rep]
            assert {j["arm"] for j in jobs} == set(arms)
            assert all(j["task"] == jobs[0]["task"] and j["key"] == jobs[0]["key"] for j in jobs)
            assert '"target"' not in jobs[0]["task"]


def test_equal_totals_expose_losses_and_transport_gaps(context):
    compare = context["differences"]
    rows = [
        dict(repeat=0, arm="original", passed_ids=["a", "b"]),
        dict(repeat=0, arm="current", passed_ids=["a", "c"]),
        dict(repeat=1, arm="original", passed_ids=["b"]),
        dict(repeat=1, arm="current", unknown="timeout"),
        dict(repeat=2, arm="original", passed_ids=["c"]),
        dict(repeat=2, arm="current", invalid="answer_keys"),
    ]
    assert compare(rows, {1}) == [
        dict(repeat=0, gains=["c"], losses=["b"]),
        dict(repeat=2, gains=[], losses=["c"]),
    ]
    with pytest.raises(ValueError, match="Missing"):
        compare(rows[:-1], {1})
    with pytest.raises(ValueError, match="Duplicate"):
        compare([*rows, rows[0]], {1})


def test_judge_audit_scores_production_coverage_and_pinned_evidence(context):
    from skill_audit_cases import GAP_PIN, PIN, grade_closure

    row = dict(goal_claim_id="CSV-1", status="closed",
               supporting_result_refs=["candidate-check.json", "task-verify-9.json"])
    waiver = dict(goal_claim_id="CSV-2", status="waived", waiver_ref="waiver-2.json")
    result = dict(PIN, schema_version="goal-closure-result.v1", summary="Evidence checked",
                  verdict="passed", recommended_action="complete", goal_coverage=[row, waiver],
                  input_result_refs=["candidate-check.json"], open_gap_refs=[])
    assert grade_closure({"goal_closure_result": result})
    gap = dict(result, **GAP_PIN, verdict="rejected", recommended_action="gap_plan",
               open_gap_refs=["gaps/encoding.json"], goal_coverage=[row, dict(goal_claim_id="CSV-2", status="open")])
    assert grade_closure({"goal_closure_result": gap}, gap=True)
    assert not grade_closure({"goal_closure_result": dict(gap, open_gap_refs=["old"])}, gap=True)
    assert not grade_closure({"goal_closure_result": result}, gap=True)
    for update in (
        dict(goal_coverage=[dict(row, supporting_result_refs=["task-verify-9.json"]), waiver]),
        dict(goal_coverage=[dict(row, supporting_result_refs=["stale.json", "task-verify-9.json"]), waiver]),
        dict(goal_coverage=[row, dict(waiver, waiver_ref="unbound")]),
        dict(target_commit="stale"), dict(task_map_generation="g6"), dict(provider_qualification_status="passed"),
        dict(input_result_refs=["candidate-check.json", "task-verify-9.json"]),
    ):
        assert not grade_closure({"goal_closure_result": {**result, **update}})
    invalid = context["grade"]({"topic": "closure", "key": {}}, dict(completed=True, exit=0, answer="{}"))
    assert "invalid" in invalid
