"""Historical developer evals must be bounded, blinded, paired, and replayable offline."""
from collections import Counter
import json
from pathlib import Path
import runpy
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


@pytest.fixture
def tools(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import developer_skill_trials as trial

    driver = runpy.run_path(str(SCRIPTS / "eval-developer-history.py"))
    report = runpy.run_path(str(SCRIPTS / "report-developer-history.py"))
    return trial, driver, report


def test_offline_preparation_keeps_answers_private_and_caps_live_calls(tools, monkeypatch, tmp_path):
    trial, driver, _ = tools
    fixtures = json.loads(trial.CASES.read_text())
    assert Counter(c["id"].split("-")[0] for c in fixtures) == dict.fromkeys(
        ["bug", "feature", "review", "arch", "diagnosis", "verify"], 5)
    assert len({c["revision"] for c in fixtures}) == 30
    for case in fixtures:
        question = trial.prompt(case)
        assert case["task"] in question and case["revision"] not in question
        assert (case.get("oracle") or case["rubric"]) not in question
    env = driver["build_plan"].__globals__
    monkeypatch.setitem(env, "freeze", lambda revision: revision)
    monkeypatch.setitem(env, "git", lambda *args: b"src/zf/code.py")
    monkeypatch.setitem(env, "trial", lambda *args: pytest.fail("unexpected call"))
    out = tmp_path / "enrolled"
    argv = ["trial", "--output", str(out)]
    monkeypatch.setattr(sys, "argv", [*argv, "--run", "--max-calls", "89"])
    with pytest.raises(SystemExit):
        driver["main"]()
    assert not out.exists()
    monkeypatch.setattr(sys, "argv", argv)
    assert driver["main"]() == 0
    plan = json.loads((out / "plan.json").read_text())
    assert len(plan["jobs"]) == 90 and "cli" not in plan
    for i in range(3):
        batch = plan["jobs"][30 * i:30 * (i + 1)]
        assert len({key for key, _ in batch}) == 30
        assert Counter(arm for _, arm in batch) == dict.fromkeys(trial.ARMS, 10)
    assert len(set(map(tuple, plan["jobs"]))) == 90
    with pytest.raises(SystemExit):
        driver["main"]()


def test_witness_needs_successful_output_and_command(tools):
    trial, _, _ = tools
    events = [dict(type="item.completed", item=dict(
        type="command_execution", command=f"cat .codex/skills/{name}/SKILL.md",
        aggregated_output=body, exit_code=code))
        for name, body, code in [("zf-cr", "---\nname: zf-cr\n---", 0), ("zf-empty", "", 0),
                                  ("zf-err", "name: zf-err", 1)]]
    row = trial.parse_trace("\n".join(map(json.dumps, events)))
    assert row["witnessed_headers"] == ["zf-cr"] and not row["completed"]
    assert "aggregated_output" not in row["steps"][0]


@pytest.mark.parametrize("code,summary,expected", [
    (0, "1 passed in 2.2s", True), (0, "1 skipped", None), (0, "2 passed, 1 xfailed", None),
    (1, "1 failed, 1 error", None), (1, "1 failed", False), (124, "1 passed", None),
])
def test_ambiguous_check_is_not_a_verdict(tools, code, summary, expected):
    trial, _, _ = tools
    assert trial.regression_outcome({"exit": code, "output": summary}) is expected


def test_independent_oracle_requires_the_frozen_test_and_a_real_pass(tools, monkeypatch):
    trial, _, report = tools
    assess = report["adjudicate"]
    case = {"revision": "rev", "oracle": "tests/test_x.py::test_x"}
    monkeypatch.setitem(assess.__globals__, "git", lambda *args: b"original")
    check = dict(exit=0, output="1 passed", oracle_sha256=trial.sha(b"original"))
    row = dict(valid=True, acceptance=dict(check=check, passed=True))
    assert assess(case, row, None) == (True, case["oracle"])
    check["exit"] = 125
    assert assess(case, row, None)[0] is None
    check.update(exit=1, output="1 failed")
    with pytest.raises(ValueError, match="Inconsistent"):
        assess(case, row, None)
    check["oracle_sha256"] = trial.sha(b"replaced")
    with pytest.raises(ValueError, match="changed"):
        assess(case, row, None)


@pytest.fixture
def evidence(tools, tmp_path, monkeypatch):
    trial, _, report = tools
    monkeypatch.setitem(report["gather"].__globals__, "git", lambda *args: b'{"developer_mirrors":["zf-cr"]}')
    root = tmp_path / "trial"
    root.mkdir()
    cases = [dict(id=f"review-{n}", task="Review", rubric="Mention X") for n in (1, 2)]
    for case in cases:
        case["prompt_sha256"] = trial.sha(trial.prompt(case).encode())
    jobs = [(c["id"], arm) for c in cases for arm in trial.ARMS]
    trial.save(root / "plan.json", dict(version=1, cli="fake", model="fake", base="base", seed=7,
                                       timeout=20, effort="low", runner="digest", cases=cases, jobs=jobs))
    digest = trial.sha((root / "plan.json").read_bytes())
    visible = {"current": ["zf-cr"], "core": sorted(trial.CORE), "explicit": []}
    for key, arm in jobs:
        timeout = arm == "explicit" and key == "review-2"
        provider = dict(completed=not timeout, exit=-9 if timeout else 0, timed_out=timeout, answer="X",
                        seconds=20 if timeout else 5, usage={} if timeout else dict(input_tokens=8, cached_input_tokens=3))
        trial.save(root / f"{key}.{arm}.json", dict(case=key, arm=arm, valid=not timeout,
                   visible=visible[arm], plan=digest, provider=provider))
    out = tmp_path / "review"
    report["export"]([root], out)
    packets = report["read"](out / "review.json")
    assert len(packets) == 5 and all(set(p) == {"id", "task", "rubric", "answer"} for p in packets.values())
    grades = {token: {"passed": True, "evidence": "Found X"} for token in packets}
    return root, out, grades


def test_blind_replay_preserves_unknowns_and_comparable_usage(tools, evidence):
    _, _, report = tools
    root, out, grades = evidence
    token = next(t for t, key in report["read"](out / "mapping.json")["mapping"].items() if key == "review-1.core")
    grades[token] = dict(passed=False, evidence="Wrong claim")
    result = report["score"]([root], out, grades)
    assert report["score"]([root], out, grades) == result
    assert result["comparisons"]["core_vs_current"]["regressed_pairs"] == ["review-1::1"]
    assert result["comparisons"]["core_vs_explicit"]["net_pass_rate_delta"] is None
    assert result["counts"]["explicit"]["unknown"] == 1
    assert result["counts"]["explicit"]["usage"]["input_tokens"] is None
    assert result["complete_triplets"]["counts"]["explicit"]["usage"]["uncached_input_tokens"] == 5
    assert result["excluded_from_triplets"] == ["review-2"]
    assert result["counts"]["core"]["cost_usd"] is None
    with pytest.raises(ValueError, match="incomplete grades"):
        report["score"]([root], out, {})
    grades[token]["evidence"] = None
    with pytest.raises(ValueError, match="evidence"):
        report["score"]([root], out, grades)


@pytest.mark.parametrize("edit", ["missing", "extra", "rewrite", "question", "catalog"])
def test_changed_or_unpaired_evidence_is_rejected(tools, evidence, edit):
    _, _, report = tools
    root, out, grades = evidence
    path = root / "review-1.current.json"
    if edit == "missing":
        path.unlink()
    elif edit == "extra":
        (root / "other.json").write_text("{}")
    elif edit == "question":
        (out / "review.json").write_text("{}")
    else:
        row = report["read"](path)
        if edit == "rewrite":
            row["provider"]["seconds"] = 1
        else:
            row["visible"] = []
        path.write_text(json.dumps(row))
    with pytest.raises(ValueError):
        report["score"]([root], out, grades)
