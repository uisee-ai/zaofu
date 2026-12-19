"""Whole-design publication and the optional risk-based contribution protocol."""

from copy import deepcopy
import json

import pytest

from zf.runtime import swarm_design
from zf.runtime.swarm_board import MAX_REVISIONS, advance, answer_post, enqueue, prompt

ISSUE = dict(trigger="busy", steps="retry", failure="double effect", fix="deduplicate", expected="one effect")


def _run(design="review"):
    return dict(id="board", names={"a": "Dev", "v": "QA", "c": "PM"}, authors=["a"], posts=[],
                phase="pending", coordinator="c", verifier="v", verified={}, design=design, mode="ask",
                summary="", goal="Design processing. No tools.")


def _answer(run, post, reply):
    post["state"] = "running"
    post["delivery"] = "turn-" + str(post["number"])
    answer_post(run, post, reply if isinstance(reply, str) else json.dumps(reply))
    advance(run)
    return run["posts"][-1]


def _candidate():
    run = _run()
    plan = enqueue(run, "plan", "", "c", run["goal"])
    work = _answer(run, plan, {"assignments": {"Dev": "risk assessment"}})
    check = _answer(run, work, "preserve effects")
    check["version"] = work["delivery"]
    draft = _answer(run, check, dict(version=work["delivery"], verdict="pass", evidence="good"))
    assert draft["stage"] == "draft" and run["summary"] == ""
    qa = _answer(run, draft, "complete draft")
    assert qa["stage"] == "design_review" and qa["target"] == "v"
    assert "complete draft" in prompt(run, qa) and "recent" not in prompt(run, qa)
    return run, qa


def _verdict(post, **updates):
    return dict(dict(verdict="pass", version=post["version"], evidence="checked effects", blocking=[]), **updates)


def test_only_approved_exact_draft_is_published_once():
    run, qa = _candidate()
    first = deepcopy(run)
    repair = _answer(run, qa, _verdict(qa, verdict="revise", blocking=[ISSUE], advice=["add charts"]))
    assert repair["target"] == "c" and repair["ref"] == qa["number"] and run["summary"] == ""
    assert all(v in prompt(run, repair) for v in ISSUE.values())
    assert "add charts" not in prompt(run, repair) and "complete draft" in prompt(run, repair)
    new = _answer(run, repair, "revised exactly\n## Included evidence")
    assert new["version"] != qa["version"] and run["verified"] == first["verified"]
    with pytest.raises(ValueError, match="version"):
        _answer(run, new, _verdict(qa))
    _answer(run, new, _verdict(new, advice=["add charts"], questions=["which region?"]))
    assert run["phase"] == "reviewed" and run["summary"] == repair["answer"]
    assert new["questions"] == ["which region?"] and new["advice"] == ["add charts"]
    saved = deepcopy(run)
    answer_post(run, new, "stale replay")
    advance(run)
    assert run == saved


@pytest.mark.parametrize("bad", [
    dict(blocking=[ISSUE]), dict(verdict="revise"), dict(verdict="revise", blocking=[{"fix": "do better"}]),
    dict(verdict="revise", blocking=[dict(ISSUE, trigger=" ")]), dict(questions="none"),
    dict(blocking=None), dict(evidence=""), dict(version="wrong"), dict(verdict="approve"),
])
def test_invalid_approvals_never_publish(bad):
    run, qa = _candidate()
    with pytest.raises(ValueError):
        _answer(run, qa, _verdict(qa, **bad))
    assert not run["summary"]


@pytest.mark.parametrize("drift", ["goal", "answer", "verified", "target", "stopped", "newer", "body", "sender"])
def test_stale_board_or_wrong_reviewer_cannot_publish(drift):
    run, qa = _candidate()
    if drift == "body":
        qa["body"] = "incomplete draft"
    if drift == "sender":
        qa["sender"] = "a"
    if drift == "goal":
        run["goal"] = "a different task"
    if drift == "answer":
        run["posts"][-2]["answer"] += "altered"
    if drift == "verified":
        run["verified"]["a"] = "another"
    if drift == "target":
        qa["target"] = "c"
    if drift == "stopped":
        run["phase"] = "stopped"
    if drift == "newer":
        enqueue(run, "draft", "v", "c", "later")
    with pytest.raises(ValueError, match="version"):
        _answer(run, qa, _verdict(qa))
    assert not run["summary"]


def test_revision_budget_is_independent_of_author_budget():
    run, qa = _candidate()
    for attempt in range(MAX_REVISIONS + 1):
        repair = _answer(run, qa, _verdict(qa, verdict="revise", blocking=[ISSUE]))
        if attempt < MAX_REVISIONS:
            qa = _answer(run, repair, "new attempt")
    assert run["phase"] == "blocked" and run["summary"] == ""
    assert repair["blocking"] == [ISSUE] and repair["state"] == "answered"
    assert sum(p["stage"] == "draft" for p in run["posts"]) == 3


def test_selective_profiles_and_full_notes_survive_synthesis():
    run = _run("risk")
    plan = enqueue(run, "plan", "", "c", run["goal"])
    assert "potential harm" in prompt(run, plan)
    work = _answer(run, plan, dict(profiles=["time", "access"], assignments={"Dev": "risk"}))
    message = prompt(run, work)
    assert swarm_design.PROFILES["access"] in message and swarm_design.PROFILES["time"] in message
    assert swarm_design.PROFILES["transactions"] not in message
    notes = {key: key + "!" for key in swarm_design.NOTES}
    notes.update(rule="a" * 950, assumption="x" * 1050)
    check = _answer(run, work, notes)
    check["version"] = work["delivery"]
    draft = _answer(run, check, _verdict(check))
    assert all(text in prompt(run, draft) for text in notes.values())
    draft["body"] += "x" * 2500
    with pytest.raises(ValueError, match="prompt budget"):
        prompt(run, draft)


@pytest.mark.parametrize("profiles", [[], "access", ["x"], ["time", "time"], ["access", "product", "time"], [{}]])
def test_unknown_or_duplicate_risk_profile_is_rejected(profiles):
    with pytest.raises(ValueError, match="profiles"):
        swarm_design.select_profiles(dict(profiles=profiles))
