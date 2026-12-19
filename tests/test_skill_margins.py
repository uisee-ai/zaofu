"""Individual method trials must separate catalog, supplied guidance, and outcomes."""
import json
from pathlib import Path
import runpy
import shutil

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import developer_skill_trials as trials
    import skill_margin_context as context

    # Unit tests use the checked-out inputs as one snapshot, including local edits.
    # A developer working on src/zf must not need to commit before running pytest.
    def snapshot(command, *args):
        if command == "diff":
            return b""
        assert command == "show"
        path = args[0].split(":", 1)[1]
        return (ROOT / ("yoke/" + path[7:] if path.startswith("skills/") else path)).read_bytes()

    def extract(ref, project, paths):
        for path in paths:
            if path == "skills":
                continue  # This checkout has only the consolidated catalog.
            src = ROOT / path
            if src.is_dir():
                shutil.copytree(src, project / path)
            else:
                shutil.copyfile(src, project / path)

    monkeypatch.setattr(trials, "freeze", lambda ref: ref)
    monkeypatch.setattr(trials, "git", snapshot)
    monkeypatch.setattr(trials, "extract", extract)
    monkeypatch.setattr(context, "git", snapshot)
    return runpy.run_path(str(ROOT / "scripts/eval-skill-margins.py"))


def test_developer_trials_cover_every_method_without_sending_keys(study):
    plan = study["prepare"]("developer", "HEAD", "fake", 3, 7, 90)
    manifest = json.loads((ROOT / "yoke/publication.json").read_text())
    assert set(plan["methods"]) == set(manifest["developer_mirrors"] + manifest["explicit_only"])
    assert len(plan["jobs"]) == 96
    for topic, method in plan["methods"].items():
        assert method["bare"] and method["full"].startswith(method["bare"])
        assert method["full"].endswith((ROOT / "yoke" / topic / "SKILL.md").read_text())
    for job in plan["jobs"].values():
        assert set(q["split"] for q in job["key"].values()) >= {"apply", "boundary", "unrelated"}
        assert '"target"' not in job["task"]


def test_supporting_trials_change_only_the_reference_and_keep_short_answers_blind(study):
    import yaml

    plain, index = [study["prepare"](s, "HEAD", "fake", 1, 7, 60, best=True)
                    for s in ("supporting", "supporting-description")]
    published = json.loads((ROOT / "yoke/publication.json").read_text())["role_or_on_demand"]
    assert set(plain["methods"]) <= set(published)
    assert plain["order"] == index["order"] and len(plain["jobs"]) == 24
    for topic, method in plain["methods"].items():
        source = (ROOT / "yoke" / topic / "SKILL.md").read_text()
        meta = yaml.safe_load(source.split("---", 2)[1])
        assert method == {"bare": "", "full": source}
        assert index["methods"][topic]["full"] == source
        assert yaml.safe_load(index["methods"][topic]["bare"]) == {
            "name": topic, "description": meta["description"],
        }
    for code, job in plain["jobs"].items():
        other = index["jobs"][code]
        assert job["key"] == other["key"] and job["task"] == other["task"]
        assert (job["prompt_sha"] == other["prompt_sha"]) == (job["arm"] == "full")
        assert {(r["split"], r["lang"]) for r in job["key"].values()} == {
            (split, lang) for split in ("apply", "boundary", "unrelated", "contract") for lang in ("zh", "en")
        }
        for row in job["key"].values():
            if row["split"] == "contract":
                assert not row["options"] and row["target"].casefold() not in job["task"].casefold()
                assert row["target"] in plain["methods"][job["topic"]]["full"]


def test_supporting_rerun_reuses_original_pairs_and_rejects_cues(study, monkeypatch):
    name = "zf-harness-design-handoff"
    args = ("supporting", "HEAD", "fake", 2, 7, 60)
    original = study["prepare"](*args)
    focused = study["prepare"](*args, topics=[name])
    keys = [k for k in original["order"] if original["jobs"][k]["topic"] == name]
    assert len(keys) == 4 and keys == focused["order"]
    assert focused["jobs"] == {k: original["jobs"][k] for k in keys}
    with pytest.raises(ValueError, match="enrolled"):
        study["prepare"](*args, topics=["zf-cr"])
    cases = study["read"](study["FIXTURES"] / "margins-supporting.json")
    cases[name][0][-1] = cases[name][-1][-1].upper()
    monkeypatch.setitem(study["components"].__globals__, "read", lambda path: cases)
    with pytest.raises(ValueError, match="Short answer visible"):
        study["prepare"](*args)


def test_catalog_arm_is_one_native_question_without_forced_method(study):
    plan = study["prepare"]("discovery", "HEAD", "fake", 3, 7, 90)
    assert len(plan["methods"]) == 12 and len(plan["jobs"]) == 72
    for job in plan["jobs"].values():
        assert len(job["key"]) == 1
        assert job["topic"] not in job["task"]
        assert "SKILL.md" not in job["task"]
        assert job["prompt_sha"] == study["digest"](job["task"])


def test_best_choice_rerun_changes_only_the_answer_instructions(study):
    free = study["prepare"]("developer", "HEAD", "fake", 1, 77, 60)
    forced = study["prepare"]("developer", "HEAD", "fake", 1, 77, 60, best=True)
    assert free["methods"] == forced["methods"] and free["order"] == forced["order"]
    for code, job in free["jobs"].items():
        other = forced["jobs"][code]
        assert job["key"] == other["key"]
        assert job["task"].splitlines()[1:] == other["task"].splitlines()[1:]
        assert job["prompt_sha"] != other["prompt_sha"]
    with pytest.raises(ValueError, match="complete triplets"):
        study["prepare"]("discovery", "HEAD", "fake", 1, 7, 60)
    forced["jobs"][forced["order"][0]]["task"] += "drift"
    with pytest.raises(ValueError, match="drift"):
        study["validate"](forced)


def test_native_projection_preserves_every_other_method(study, tmp_path):
    import yaml
    root = tmp_path / "project"
    root.mkdir()
    names = study["catalog"](root, study["freeze"]("HEAD"), "zf-cr", "bare")
    manifest = json.loads((root / "yoke/publication.json").read_text())
    assert set(names) == set(manifest["developer_mirrors"]) - {"zf-cr"}
    for name in manifest["developer_mirrors"] + manifest["explicit_only"]:
        path = Path(".codex/skills") / name
        assert (root / path / "SKILL.md").read_bytes() == (ROOT / path / "SKILL.md").read_bytes()
        policy = path / "agents/openai.yaml"
        if name == "zf-cr":
            assert yaml.safe_load((root / policy).read_text())["policy"]["allow_implicit_invocation"] is False
        elif (ROOT / policy).exists():
            assert (root / policy).read_bytes() == (ROOT / policy).read_bytes()


def test_main_agent_keeps_authority_and_siblings_intact(study):
    plan = study["prepare"]("main", "HEAD", "fake", 1, 7, 60)
    assert set(plan["notes"]) == {"Task", "Workflow", "PRD", "Handoff", "Channel", "document", "prd-draft"}
    for key, methods in plan["methods"].items():
        assert all("Never mutate" in t and "active_permission_profile" in t for t in methods.values())
        assert len(methods["full"]) > len(methods["bare"])
        if key == "document":
            assert all("\nPRD: " in text for text in methods.values())
            assert '"logical_ref"' in methods["full"] and '"logical_ref"' not in methods["bare"]
        elif key == "Workflow":
            assert all("\nTask: " in text for text in methods.values())
            assert "\nWorkflow: " not in methods["bare"]


def test_enrollment_rejects_source_drift(study, monkeypatch):
    import skill_margin_context as context

    monkeypatch.setattr(context, "git", lambda *args: b"src/zf/web/headless_agent.py")
    with pytest.raises(ValueError, match="frozen controller"):
        study["prepare"]("main", "HEAD", "fake", 1, 7, 60)


def test_main_contract_is_free_recall_on_the_same_six_contexts(study):
    main = study["prepare"]("main", "HEAD", "fake", 1, 7, 60)
    extra = study["prepare"]("main-contract", "HEAD", "fake", 1, 7, 60)
    assert set(extra["methods"]) == set(main["methods"]) - {"PRD"}
    for job in extra["jobs"].values():
        name = job["topic"]
        assert main["methods"][name] == extra["methods"][name]
        assert len(job["key"]) == 4
        for row in job["key"].values():
            assert not row["options"] and row["split"] == "contract"
            assert row["target"] not in job["task"]
    with pytest.raises(ValueError, match="no options"):
        study["prepare"]("main-contract", "HEAD", "fake", 1, 7, 60, best=True)


def test_main_delivery_separates_available_methods_from_injected_text(study):
    from skill_margin_context import main_delivery

    data = main_delivery()
    for catalog in data["catalogs"].values():
        assert catalog["suggested"] == sum(catalog["publication"].values()) > 0
    turns = data["prompts"]
    for key in ("ordinary", "quoted"):
        assert not turns[key]["document_inline"] and not turns[key]["actions"]
    assert all(turns[s]["document_inline"] for s in ("profile", "selector", "plan"))
    assert turns["plan"]["actions"] == ["Channel", "Handoff", "PRD", "Task", "Workflow"]
    assert turns["plan"]["bytes"] > turns["operator"]["bytes"]
    assert turns["operator"]["registration"] and not turns["plan"]["registration"]


def test_every_bound_workflow_role_is_represented_and_briefing_is_fixed(study):
    from zf.core.config.loader import load_config
    from skill_margin_context import CONTROLLERS

    plan = study["prepare"]("workflow", "HEAD", "fake", 1, 7, 60)
    assert len({note["skill"] for note in plan["notes"].values()}) == 8
    for ctrl, file in CONTROLLERS.items():
        roles = load_config(ROOT / file).roles
        subset = [note for note in plan["notes"].values() if note["controller"] == ctrl]
        assert {r for note in subset for r in note["role_ids"]} == {r.instance_id for r in roles}
        oa, = [n for n in subset if n["role"] == "orchestrator"]
        assert not oa["required"] and (oa["stage"] == "prd-plan") == (ctrl == "prd")
    assert any(n["role"] == "fix-lane-0" and n["required"] for n in plan["notes"].values())
    for key, item in plan["methods"].items():
        assert plan["notes"][key]["skill"] in item["bare"]
        assert item["full"].startswith(item["bare"] + "\n")


def test_workflow_contract_uses_one_prd_role_per_method_with_literal_rules(study):
    plan = study["prepare"]("workflow-contract", "HEAD", "fake", 1, 7, 60)
    assert len({note["skill"] for note in plan["notes"].values()}) == len(plan["notes"]) == 7
    for note in plan["notes"].values():
        assert note["controller"] == "prd" and note["skill"] != "zf-project-suggest"
    for job in plan["jobs"].values():
        assert {e["lang"] for e in job["key"].values()} == {"zh", "en"}
        assert all(e["target"] not in job["task"] for e in job["key"].values())


@pytest.fixture
def receipts(study, monkeypatch, tmp_path):
    import skill_margin_score as scorer

    def example(scope, ref):
        yield "demo", {"bare": "fixed", "full": "fixed body"}, [
            ["选择", "choose", "a", "b", "c"], ["边界", "boundary", "b", "a", "c"],
            ["无关", "other", "c", "b", "a"]], [], {"skill": "demo"}

    monkeypatch.setitem(study["prepare"].__globals__, "components", example)
    plan = study["prepare"]("developer", "HEAD", "fake", 2, 7, 60)
    signature = study["digest"](study["encode"](plan))
    (tmp_path / "calls").mkdir()
    study["save"](tmp_path / "client.json", dict(plan=signature, cli="test"))
    for code, job in plan["jobs"].items():
        answers = {k: e["target"] for k, e in job["key"].items()}
        for k, entry in job["key"].items():
            if entry["case"] == "apply-zh" and job["arm"] == "bare":
                answers[k] = "unknown"
            if entry["case"] == "boundary-en" and job["arm"] == "full":
                answers[k] = "a"
        result = dict(answer=json.dumps(answers), completed=True, exit=0, trace_sha=code, visible=[],
                      seconds=4, usage={"input_tokens": 5, "cached_input_tokens": 2})
        if job["repeat"] and job["arm"] == "bare":
            result = dict(completed=False, timed_out=True)
        row = dict(plan=signature, code=code, cli="test", prompt_sha=job["prompt_sha"], result=result)
        study["save"](tmp_path / "calls" / f"{code}.json",
                      dict(record=row, sha256=study["digest"](study["encode"](row))))
    return scorer, tmp_path, plan, signature


def test_replay_separates_abstention_regression_and_missing_pair(receipts):
    scorer, folder, plan, signature = receipts
    result = scorer.score(folder, plan, signature)
    assert result == scorer.score(folder, plan, signature)
    metrics = result["decisions"]
    assert metrics["total"] == 8 and metrics["unknown"] == 4
    assert metrics["bare"] == metrics["full"] == 3
    assert metrics["gains"] == metrics["losses"] == metrics["abstention_resolved"] == 1
    assert not metrics["wrong_corrected"]
    assert result["usage"]["bare"]["uncached_input_tokens"] is None
    assert result["matched_usage"]["bare"]["uncached_input_tokens"] == 3
    assert result["matched_usage"]["full"]["calls"] == 1
    assert result["usage"]["full"]["cost_usd"] is None


@pytest.mark.parametrize("change", ["replace", "extra", "remove", "plan", "duplicate_trace"])
def test_replay_rejects_receipt_or_plan_changes(receipts, change):
    scorer, folder, plan, signature = receipts
    path = next((folder / "calls").glob("*.json"))
    if change == "extra":
        (path.parent / "extra.json").write_bytes(path.read_bytes())
    elif change == "remove":
        path.unlink()
    elif change == "replace":
        data = json.loads(path.read_text())
        data["record"]["result"]["answer"] = "forged"
        path.write_text(json.dumps(data))
    elif change == "duplicate_trace":
        for receipt in path.parent.glob("*.json"):
            data = json.loads(receipt.read_text())
            data["record"]["result"]["trace_sha"] = "same-trace"
            data["sha256"] = scorer.digest(scorer.encode(data["record"]))
            receipt.write_text(json.dumps(data))
    else:
        plan["base"] = "different"
    with pytest.raises(ValueError):
        scorer.score(folder, plan, signature)


def test_no_call_without_budget_and_forbidden_tools_are_not_scored(study, tmp_path):
    from skill_margin_score import decode
    plan = study["prepare"]("developer", "HEAD", "fake", 1, 17, 60)
    with pytest.raises(ValueError, match="budget"):
        study["run"](tmp_path, plan, "sha", 0, 1)
    sample = {"completed": True, "exit": 0, "steps": [{"cmd": "cat"}], "answer": '{"1":"a"}'}
    job = {"key": {"1": {}}}
    assert decode(job, sample, native=False)[0] == {}
    assert decode(job, sample, native=True)[0] == {"1": "a"}
    assert decode(job, dict(sample, answer='{"1":"a","1":"b"}'), native=True)[0] == {}
    assert decode(job, dict(sample, other_tools=["external"]), native=True)[0] == {}


def test_native_trace_needs_both_exec_identity_and_command(study):
    from developer_skill_trials import parse_trace
    from skill_margin_score import decode

    job = {"key": {"1": {}}}
    events = [
        {"type": "item.started", "item": {"type": "tool_call", "tool": "exec"}},
        {"type": "item.completed", "item": {"type": "command_execution", "exit_code": 0,
         "command": "cat .codex/skills/zf-cr/SKILL.md", "aggregated_output": "name: zf-cr\n"}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": '{"1":"yes"}'}},
        {"type": "turn.completed"},
    ]
    result = dict(parse_trace("\n".join(map(json.dumps, events))), exit=0)
    assert result["witnessed_headers"] == ["zf-cr"] and result["other_tools"] == ["tool_call:exec"]
    assert decode(job, result, native=True) == ({"1": "yes"}, None)
    assert not decode(job, result, native=False)[0]
    assert not decode(job, dict(result, steps=[]), native=True)[0]
    assert not decode(job, dict(result, other_tools=["tool_call"]), native=True)[0]
