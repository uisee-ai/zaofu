"""Protocol checks independent of provider quality and the Web runtime."""

import json

import pytest

from zf.runtime.swarm_board import MAX_POSTS, MAX_REVISIONS, advance, answer_post, enqueue


def _run():
    return dict(names={"a":"Arch", "b":"Dev", "v":"QA", "c":"PM"}, authors=["a", "b"], posts=[],
                phase="pending", coordinator="c", verifier="v", verified={}, briefs={"a":"API", "b":"IDs"})


def test_replay_cannot_loop_or_wake_an_ineligible_peer():
    run = _run()
    row = enqueue(run, "work", "c", "a", "API")
    row["state"] = "running"
    reply = "@Dev How do IDs work?\n@dev same\n@Arch self\n@QA supervisor\n@all all\n> @dev quoted"
    answer_post(run, row, reply)
    answer_post(run, row, reply)
    assert len(run["posts"]) == 2
    peer = run["posts"][-1]
    assert peer["target"] == "b" and peer["sender"] == "a"
    peer["state"] = "running"
    answer_post(run, peer, "@Arch Use max(ID)+1")
    advance(run)
    advance(run)
    assert [p["stage"] for p in run["posts"]] == ["work", "peer", "integrate"]


def test_board_rejects_unknown_plan_stale_versions_and_budget_exhaustion():
    run = _run()
    plan = enqueue(run, "plan", "", "c", "Split")
    plan["state"] = "running"
    with pytest.raises(ValueError, match="every selected author"):
        answer_post(run, plan, '{"assignments":{"Arch":"API","QA":"Review"}}')
    assert len(run["posts"]) == 1
    review = enqueue(run, "verify", "a", "v", "review")
    review.update(state="running", version="new")
    with pytest.raises(ValueError, match="exact delivery"):
        answer_post(run, review, '{"version":"old","verdict":"pass","evidence":"old tree"}')
    assert not run["verified"]
    for _ in range(MAX_REVISIONS):
        enqueue(run, "revise", "v", "a", "retry")
    with pytest.raises(ValueError, match="Revision budget"):
        answer_post(run, review, json.dumps(dict(version="new", verdict="revise", evidence="stale")))
    assert not run["verified"] and not any(p["stage"] == "summary" for p in run["posts"])
    run["posts"] = [plan] * MAX_POSTS
    with pytest.raises(ValueError, match="turn budget"):
        enqueue(run, "work", "c", "b", "overflow")
