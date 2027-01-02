"""Acceptance contracts for operator-bound Swarm decisions and falsification evidence."""

import json

import pytest

from zf.runtime.swarm_board import advance, answer_post, enqueue, prompt


def board():
    return dict(id="board", quality=True, names={"a": "Author", "v": "QA", "c": "PM"}, authors=["a"],
                posts=[], phase="pending", coordinator="c", verifier="v", verified={}, mode="ask",
                briefs={"a": "State boundaries"}, summary="", goal="Define an inclusive range.")


def review(run):
    work = enqueue(run, "work", "c", "a", "State boundaries")
    work.update(state="answered", delivery="id", answer="Use i+1.")
    advance(run)
    post = run["posts"][-1]
    post.update(state="running", version="id")
    return post


def reply(**overrides):
    probe = dict(input="hi=-1", expected="undefined", observed="empty", status="unspecified")
    return json.dumps(dict(version="id", evidence="traced", verdict="pass", probes=[probe], clarify="") | overrides)


@pytest.mark.parametrize("bad", [dict(probes=[]), dict(probes=["ok"]), dict(probes=[{"status": "match"}]),
                                 dict(clarify=None), dict(clarify="x" * 501), dict(version="stale")])
def test_incomplete_or_stale_reviews_cannot_grant_approval(bad):
    run = board()
    post = review(run)
    with pytest.raises(ValueError):
        answer_post(run, post, reply(**bad))
    assert not run["verified"] and not run["summary"]


@pytest.mark.parametrize("stage", ["verify", "team_verify"])
@pytest.mark.parametrize("goal_size", [397, 600])
def test_quality_prompt_keeps_long_goal_and_exact_evidence_within_team_budget(stage, goal_size):
    run = board()
    run.update(names={"a": "Validate", "b": "Notice", "v": "QA", "c": "PM"}, authors=["a", "b"],
               goal="核对交班清单".ljust(goal_size, "甲"), mode="execute")
    post = enqueue(run, stage, "a", "v", "Version: sha256:abc\n".ljust(2273, "乙"))
    message = prompt(run, post)
    assert len(message) <= 4000
    assert "No tools" in message and "supplied evidence" in message
    assert message.endswith("Goal: " + run["goal"] + "\n" + post["body"])
    assert all(value in message for value in ('"version"', '"verdict"', '"evidence"', '"clarify"', '"probes"',
        '"input"', '"expected"', '"observed"', '"status"', "match", "mismatch", "unspecified",
        '"needs_coordinator"' if stage == "verify" else '"author"'))
    assert "approval" in message and "private context" in message
    post["body"] += "x" * 2000
    with pytest.raises(ValueError, match="prompt budget"):
        prompt(run, post)


def test_qa_describes_empty_input_without_an_empty_probe_field():
    run = board()
    post = review(run)
    probe = dict(input="", expected="invalid", observed="rejected", status="match")
    with pytest.raises(ValueError, match="Each probe"):
        answer_post(run, post, reply(probes=[probe]))
    assert not run["verified"]
    probe["input"] = "empty string (length 0)"
    assert '"input":"empty string (length 0)"' in prompt(run, post)
    answer_post(run, post, reply(probes=[probe]))
    assert post["probes"] == [probe]


def test_contradiction_forces_rework_but_unknown_contract_is_not_a_failure():
    run = board()
    post = review(run)
    assert "negative indices" in prompt(run, post)
    clash = dict(input="hi=0", expected="[1]", observed="[]", status="mismatch")
    answer_post(run, post, reply(probes=[clash]))
    assert run["posts"][-1]["stage"] == "revise" and "hi=0" in run["posts"][-1]["body"]
    assert post["verdict"] == "revise" and not run["verified"]
    run = board()
    post = review(run)
    answer_post(run, post, reply())
    advance(run)
    draft = run["posts"][-1]
    assert draft["stage"] == "draft" and run["verified"] == {"a": "id"}
    assert not run["summary"] and post["probes"][0]["status"] == "unspecified"
    draft.update(state="running", delivery="draft")
    answer_post(run, draft, "Retry once a day.")
    review_post = run["posts"][-1]
    review_post["state"] = "running"
    assert "invented rules" in prompt(run, review_post)
    with pytest.raises(ValueError, match="current candidate"):
        answer_post(run, review_post, reply(version="foreign", blocking=[]))
    issue = dict(trigger="deadline", steps="wait", failure="extra send", fix="remove retry", expected="no policy")
    answer_post(run, review_post, reply(version=review_post["version"], verdict="revise", blocking=[issue]))
    assert not run["summary"] and run["posts"][-1]["stage"] == "draft"
    assert "remove retry" in run["posts"][-1]["body"]


def test_open_choice_waits_without_scheduling_or_bypassing_failure():
    run = board()
    post = review(run)
    answer_post(run, post, reply(clarify="Include negative indices?"))
    advance(run)
    assert run["clarification"]["version"] == "id" and not run["verified"]
    assert run["posts"][-1] is post
    run = board()
    post = review(run)
    post["failure"] = "tests failed"
    answer_post(run, post, reply(clarify="Optional rule?"))
    assert not run.get("clarification") and run["posts"][-1]["stage"] == "revise"


def test_plan_syntax_retry_is_bounded_and_preserves_the_selected_scope():
    run = board()
    first = enqueue(run, "plan", "", "c", "goal")
    first.update(state="running", assign=["a"])
    answer_post(run, first, '{"assignments":{"Author":"invalid instructions"}}}')
    retry = run["posts"][-1]
    assert retry["format_retry"] and retry["assign"] == ["a"]
    run["changes"] = [{}]
    assert "invalid instructions" not in prompt(run, retry)
    retry["state"] = "running"
    with pytest.raises(ValueError, match="JSON"):
        answer_post(run, retry, "{")
    assert len(run["posts"]) == 2


def test_final_reviewer_and_coordinator_share_only_current_test_artifact_references():
    run = board()
    run.update(mode="execute", integration={"path": "test_team.py"})
    post = review(run)
    post["evidence"] = dict(path="test_single.py", id="private-run", artifact_ref="artifact://single", status="passed")
    answer_post(run, post, reply())
    advance(run)
    team = run["posts"][-1]
    assert team["stage"] == "team_verify"
    team.update(state="running", version="team", check=dict(tree="tree", path="test_team.py"),
                evidence=dict(id="team-run", status="passed", artifact_ref="artifact://team"))
    answer_post(run, team, reply(version="team"))
    advance(run)
    draft = run["posts"][-1]
    draft.update(state="running", delivery="draft")
    answer_post(run, draft, "Both tests passed.")
    final = run["posts"][-1]
    for row in (draft, final):
        assert "artifact://single" in row["body"] and "artifact://team" in row["body"]
        assert "private-run" not in row["body"] and "team-run" not in row["body"]
    team["evidence"]["artifact_ref"] = "artifact://changed"
    final["state"] = "running"
    with pytest.raises(ValueError, match="current candidate"):
        answer_post(run, final, reply(version=final["version"], blocking=[]))
    assert not run["summary"]


def test_final_acknowledgement_binds_only_reviewed_draft_and_original_evidence():
    from zf.web.main_bot_swarm_board import public_board

    run = board()
    post = review(run)
    answer_post(run, post, reply())
    advance(run)
    draft = run["posts"][-1]
    draft.update(state="running", delivery="draft")
    text = "The API returns inclusive results. Final decision pending."
    answer_post(run, draft, text)
    final = run["posts"][-1]
    assert not public_board(run).get("final_review")
    final["state"] = "running"
    answer_post(run, final, reply(version=final["version"], blocking=[]))
    view = public_board(run)
    receipt = view["final_review"]
    assert receipt == {"draft": draft["number"], "review": final["number"], "verdict": "pass",
                       "reviewer": "v", "version": final["version"], "versions": {"a": "id"}}
    assert draft["answer"] == text == view["summary"]
    assert not any(r["stage"] == "team_verify" for r in view["review_history"])
    assert "final review status" in prompt(run, draft)
    run["verified"] = {"a": "new"}
    assert not public_board(run).get("final_review")


def test_early_qa_rejection_cannot_be_presented_as_failed_integration():
    from zf.runtime.swarm_quality import review_history

    run = board()
    post = review(run)
    post["evidence"] = dict(id="single", artifact_ref="artifact://single", digest="digest", status="passed")
    answer_post(run, post, reply(verdict="revise", evidence="incorrect inclusive boundary"))
    rejection, revision = review_history(run)
    assert rejection["stage"] == "verify" and rejection["check_status"] == "passed"
    assert rejection["verdict"] == "revise" and revision["review"] == rejection["number"]
    assert revision["found_at"] == "verify"
    assert "retest_of" not in revision
