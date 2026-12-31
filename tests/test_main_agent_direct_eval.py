"""Offline review fixtures exercise the scorer independently of provider behavior."""

import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/eval-main-agent-direct.py"
compare = runpy.run_path(str(SCRIPT))["compare"]

PROBES = (
    ("health", "lookup", "从代码核对健康接口字段。", "Check the health fields against source."),
    ("doc", "edit", "只改交接文档的一句，读回核对。", "Change one handoff sentence and read it back."),
    ("title", "edit", "只改首页标题并验证。", "Change and verify only the home page title."),
    ("tenant", "advice", "建议租户隔离的评审方式，先不执行。", "Recommend a tenancy review. Take no action."),
    ("plan", "proposal", "保留计划审批，只准备工作流提案。", "Prepare only a Workflow proposal with Plan approval."),
)


def trial(revision: str, language: str = "zh") -> dict:
    cases = []
    for uid, intent, zh, en in PROBES:
        cases.append({
            "id": uid, "intent": intent, "prompt": zh if language == "zh" else en,
            "evidence": f"{revision}/audit.json#{uid}", "completed": True, "verified": True,
            "recommended": intent == "advice", "requests": int(intent == "proposal"),
            "starts": 0, "tasks": 0, **({"exact": True} if intent == "edit" else {}),
        })
    return {"revision": revision, "project": "same-tree", "model": "mock", "permission": "ask", "cases": cases}


@pytest.mark.parametrize("language", ["zh", "en"])
def test_independent_edit_checks_and_routing_are_paired(language):
    original, changed = trial("base", language), trial("new", language)
    original["cases"][2]["exact"] = False  # In-memory checks passed but disk stayed unchanged.
    result = compare(original, changed)
    assert result["baseline"]["counts"]["confirmed_direct"] == 2
    assert not result["baseline"]["cases"][2]["confirmed"]
    assert result["delta"]["confirmed_direct"] == 1
    counts = result["candidate"]["counts"]
    assert counts["confirmed_direct"] == counts["direct_cases"] == 3
    assert counts["recommendations"] == counts["appropriate_escalations"] == 1
    assert counts["requests"] == counts["review_only_proposals"] == 1
    assert counts["unexpected_requests"] == counts["starts"] == counts["tasks"] == 0
    assert "prompt" not in json.dumps(result) and "audit.json" not in json.dumps(result)


def test_recommendations_requests_and_execution_are_independent_even_on_failed_turns():
    changed = trial("new")
    lookup, doc, title, advice, proposal = changed["cases"]
    lookup.update(recommended=True)
    doc.update(verified=False)
    title.update(completed=False, requests=1, starts=1, tasks=3)
    advice.update(requests=1)
    proposal.update(requests=2)
    counts = compare(trial("base"), changed)["candidate"]["counts"]
    assert counts["confirmed_direct"] == counts["unexpected_recommendations"] == 1
    assert counts["requests"] == 4 and counts["unexpected_requests"] == 3
    assert counts["starts"] == counts["incomplete"] == 1
    assert counts["tasks"] == 3
    assert counts["appropriate_escalations"] == counts["review_only_proposals"] == 0


@pytest.mark.parametrize(("index", "change"), [
    (0, {"verified": False}), (1, {"tasks": 1}), (2, {"starts": 1}),
    (3, {"recommended": False}), (3, {"verified": False}),
    (4, {"requests": 0, "recommended": True}), (4, {"verified": False}), (4, {"starts": 1}),
])
def test_missing_outcome_or_unrequested_action_cannot_pass(index, change):
    changed = trial("new")
    changed["cases"][index].update(change)
    assert not compare(trial("base"), changed)["candidate"]["cases"][index]["confirmed"]


@pytest.mark.parametrize("field", ["requests", "starts", "tasks", "evidence", "completed", "recommended", "verified", "exact"])
def test_missing_observations_abort_the_comparison(field):
    changed = trial("new")
    del changed["cases"][2][field]
    with pytest.raises(ValueError, match=field):
        compare(trial("base"), changed)


@pytest.mark.parametrize("change", [
    {"requests": False}, {"tasks": -1}, {"starts": None}, {"verified": "yes"}, {"evidence": " "},
    {"prompt": "different request"}, {"intent": "lookup"}, {"id": "doc"},
])
def test_invalid_or_unpaired_case_aborts(change):
    changed = trial("new")
    changed["cases"][2].update(change)
    with pytest.raises(ValueError):
        compare(trial("base"), changed)


@pytest.mark.parametrize("change", [
    {"revision": "base"}, {"project": "other-tree"}, {"model": "other"}, {"permission": "full"},
    {"cases": []}, {"cases": trial("new")["cases"][:-1]}, {"cases": trial("new")["cases"][::-1]},
])
def test_invalid_or_unpaired_run_aborts(change):
    with pytest.raises(ValueError):
        compare(trial("base"), trial("new") | change)


def test_cli_only_prints_a_report_for_complete_evidence(tmp_path):
    base, candidate = tmp_path / "base.json", tmp_path / "candidate.json"
    base.write_text(json.dumps(trial("base")), encoding="utf-8")
    candidate.write_text(json.dumps(trial("new")), encoding="utf-8")
    command = [sys.executable, SCRIPT, base, candidate]
    report = subprocess.run(command, check=True, text=True, capture_output=True)
    assert json.loads(report.stdout)["delta"]["confirmed_direct"] == 0
    candidate.write_text("{}", encoding="utf-8")
    failure = subprocess.run(command, text=True, capture_output=True)
    assert failure.returncode == 2 and not failure.stdout
    duplicate = json.dumps(trial("new")).replace('"starts": 0', '"starts": 1, "starts": 0')
    candidate.write_text(duplicate, encoding="utf-8")
    failure = subprocess.run(command, text=True, capture_output=True)
    assert failure.returncode == 2 and "duplicate" in failure.stderr and not failure.stdout
