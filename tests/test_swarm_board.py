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


def _answer(run, post, text):
    post["state"] = "running"
    answer_post(run, post, text)
    advance(run)


def _live():
    run = _run()
    run.update(expires=9999999999, goal="Deliver API", mode="ask")
    first = enqueue(run, "work", "c", "a", "API")
    slow = enqueue(run, "work", "c", "b", "IDs")
    slow["state"] = "running"
    return run, first, slow


def test_escalation_replans_while_peer_is_running_and_replay_does_not_dispatch_twice():
    from zf.runtime.swarm_board import progress, prompt

    run, first, slow = _live()
    _answer(run, first, "Blocked\n@Coordinator Should IDs wrap?\n@pm duplicate")
    post = run["posts"][-1]
    assert post["stage"] == "coordinate" and post["target"] == "c"
    assert post["progress"]["authors"]["Dev"]["pending"] == ["work"]
    assert "seconds_left" in prompt(run, post) and "wrap" in prompt(run, post)
    _answer(run, post, '{"action":"guide","brief":"Reject overflow."}')
    answer_post(run, post, "duplicate")
    advance(run)
    resume = run["posts"][-1]
    assert resume["target"] == "a" and "Reject overflow." in resume["body"]
    _answer(run, resume, "Reject with 409.")
    assert run["posts"][-1]["stage"] == "verify" and slow["state"] == "running"
    assert progress(run)["turns_left"] == MAX_POSTS - 5
    assert all(p["stage"] != "summary" for p in run["posts"])


def test_counteroffer_requires_new_decision_and_explicit_claim():
    run, first, slow = _live()
    _answer(run, first, "> @coordinator quoted\n`@PM example`\n@PM Ask Dev to check overflow")
    offer = '{"action":"offer","to":"Dev","brief":"Check overflow"}'
    _answer(run, run["posts"][-1], offer)
    claim = run["posts"][-1]
    assert claim["stage"] == "claim" and claim["target"] == "b"
    _answer(run, claim, '{"decision":"counter","note":"Only API parity"}')
    assert all(p["stage"] != "assist" for p in run["posts"])
    assert "Only API parity" in run["posts"][-1]["body"]
    _answer(run, run["posts"][-1], offer.replace("Check overflow", "Check parity"))
    _answer(run, run["posts"][-1], '{"decision":"accept","note":"API only"}')
    assist = run["posts"][-1]
    assert assist["stage"] == "assist" and assist["target"] == "b" and assist["owner"] == "a"
    _answer(run, assist, "Parity confirmed")
    assert run["posts"][-1]["stage"] == "integrate"
    assert "Parity confirmed" in run["posts"][-1]["body"] and run["posts"][-1]["target"] == "a"
    assert not run["verified"]


def test_escalation_cannot_expand_roster_or_create_a_loop():
    run, first, slow = _live()
    _answer(run, first, "@coordinator request")
    escalation = run["posts"][-1]
    for target in ("Arch", "QA", "PM", "external"):
        with pytest.raises(ValueError, match="another selected"):
            _answer(run, escalation, json.dumps(dict(action="offer", to=target, brief="go")))
    for _ in range(3):
        _answer(run, run["posts"][-1], '{"action":"offer","to":"Dev","brief":"Investigate"}')
        if _ < 2:
            _answer(run, run["posts"][-1], '{"decision":"counter","note":"Cannot"}')
    with pytest.raises(ValueError, match="intervention budget"):
        _answer(run, run["posts"][-1], '{"decision":"counter","note":"No"}')
    assert not any(p["stage"] == "verify" for p in run["posts"])


def test_block_keeps_reason_and_cannot_dispatch_followups():
    run, first, slow = _live()
    _answer(run, first, "@coordinator missing approval")
    _answer(run, run["posts"][-1], '{"action":"block","brief":"Human scope decision needed"}')
    assert run["phase"] == "blocked" and run["reason"] == "Human scope decision needed"
    assert len(run["posts"]) == 3


def test_main_agent_proposal_guidance_is_scoped():
    from zf.web.headless_methods import turn_action_guidance
    assert "@swarm " in turn_action_guidance("", {"main_agent": True})
    for other in ({"team_member": True}, {"main_agent": True, "plan_discussion": True},
                  {"main_agent": True, "operation_kind": "channel_turn"}, {}):
        assert "@swarm " not in turn_action_guidance("", other)


def test_repeated_rejection_wakes_coordinator_before_last_attempt_without_waiving_qa():
    from zf.runtime.swarm_board import prompt
    run, first, slow = _live()
    _answer(run, first, "Initial design")

    def reject(version):
        review = run["posts"][-1]
        assert review["stage"] == "verify" and review["target"] == "v"
        review["version"] = version
        _answer(run, review, json.dumps(dict(version=version, verdict="revise", evidence="Stale preview")))
        return review

    reject("first")
    _answer(run, run["posts"][-1], "Check version")
    failed = reject("second")
    escalation = run["posts"][-1]
    assert escalation["repair"] and escalation["target"] == "c"
    assert "Stale preview" in prompt(run, escalation)
    assert escalation["progress"]["authors"]["Arch"]["revisions_left"] == 1
    with pytest.raises(ValueError, match="Final revision"):
        _answer(run, escalation, '{"action":"offer","to":"Dev","brief":"Bypass the deadline"}')
    _answer(run, escalation, '{"action":"guide","brief":"Compare the actual target set."}')
    final = run["posts"][-1]
    assert final["ref"] == failed["number"] and final["target"] == "a" and final["stage"] == "revise"
    assert "actual target set" in final["body"] and "Stale preview" in final["body"]
    _answer(run, final, "Partial solution")
    with pytest.raises(ValueError, match="Revision budget"):
        reject("third")
    assert not run["verified"] and slow["state"] == "running"
    assert sum(p["stage"] == "revise" for p in run["posts"]) == MAX_REVISIONS


@pytest.mark.parametrize("count", [2, 6])
def test_summary_preserves_current_deliveries_and_excludes_superseded_findings(count):
    from zf.runtime.swarm_board import prompt
    run = _run()
    run.update(goal="G" * 600, authors=[str(n) for n in range(count)])
    for author in run["authors"]:
        run["names"][author] = "Agent" + author
        previous = enqueue(run, "verify", author, "v", "old")
        previous.update(state="answered", answer="Obsolete finding", verdict="revise", version="old")
        work = enqueue(run, "revise", "v", author, "revise")
        work.update(state="answered", answer="Scope " + "a" * 320 + " Audit " + "b" * 300 + " Boundary " + author)
        check = enqueue(run, "verify", author, "v", "verify", ref=work["number"])
        check.update(state="answered", answer="passed", verdict="pass", version="current"+author)
        run["verified"][author] = check["version"]
    advance(run)
    message = prompt(run, run["posts"][-1])
    assert len(message) <= 4000 and "Obsolete finding" not in message
    assert all("Boundary " + author in message for author in run["authors"])
    if count == 2:
        assert message.count(" Audit ") == 2


def test_first_cross_author_rejection_invites_coordinator_once_without_transferring_qa():
    run, first, slow = _live()
    _answer(run, first, "The API expects cents.")
    review = run["posts"][-1]
    review["version"] = "api-1"
    failure = json.dumps(dict(version="api-1", verdict="revise", needs_coordinator=True,
                              evidence="Cart uses dollars but the API expects cents."))
    _answer(run, review, failure)
    escalation = run["posts"][-1]
    assert escalation["repair"] == "conflict" and escalation["owner"] == "a"
    assert escalation["target"] == "c" and slow["state"] == "running"
    answer_post(run, review, failure)
    advance(run)
    assert run["posts"][-1] is escalation
    _answer(run, escalation, '{"action":"guide","brief":"Specify integer cents."}')
    revision = run["posts"][-1]
    assert revision["target"] == "a" and revision["ref"] == review["number"]
    assert "integer cents" in revision["body"] and not run["verified"]


def test_distinct_open_rejections_escalate_even_without_an_explicit_request():
    run, first, second = _live()
    for i, work in enumerate((first, second)):
        _answer(run, work, "A draft")
        review = run["posts"][-1]
        review["version"] = str(i)
        _answer(run, review, json.dumps(dict(version=str(i), verdict="revise", evidence="Inconsistent units")))
    assert run["posts"][-1]["stage"] == "coordinate"
    assert run["posts"][-1]["owner"] == "b"
    assert sum(p["stage"] == "revise" for p in run["posts"]) == 1


def test_combined_rejection_requires_an_exact_writer_and_matching_version():
    run = _run()
    run.update(verified={"a": "a1", "b": "b1"}, scopes={"a": {}, "b": {}}, integration={"path": "test_api.py"})
    advance(run)
    review = run["posts"][-1]
    assert review["stage"] == "team_verify" and review["versions"] == run["verified"]
    review.update(state="running", version="combined", evidence=dict(status="failed", excerpt="Mismatch"))
    result = dict(version="stale", verdict="pass", author="QA", evidence="Overrule the failure")
    with pytest.raises(ValueError, match="exact delivery"):
        answer_post(run, review, json.dumps(result))
    _answer(run, review, json.dumps(dict(result, version="combined")))
    assert run["phase"] == "blocked" and review["verdict"] == "revise"
    assert run["posts"] == [review] and not run.get("summary")


def test_exhausted_quality_coordination_asks_operator_without_another_turn():
    from zf.runtime.swarm_board import MAX_INTERVENTIONS

    run = _run()
    run.update(quality=True, verified={"b": "unchanged"})
    for _ in range(MAX_INTERVENTIONS):
        post = enqueue(run, "coordinate", "a", "c", "question")
        post.update(owner="a", state="answered")
    row = enqueue(run, "revise", "v", "a", "Check empty IDs")
    row.update(state="running", delivery="frozen-response")
    answer_post(run, row, "@coordinator Are empty IDs allowed?")
    advance(run)
    assert run["posts"][-1] is row and row["state"] == "answered"
    assert run["clarification"]["version"] == row["delivery"]
    assert run["verified"] == {"b": "unchanged"}
