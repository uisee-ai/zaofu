"""Exercise confirmed launch and in-flight controls via the real durable Team entry point."""

import json
import re
import time

import pytest

from tests.test_main_bot_team import API, TEAM, lab as lab
from zf.web.headless_agent import HeadlessTurnResult
from zf.web.main_bot_swarm_control import interruption, watch
from zf.web.main_bot_swarm_evidence import python_findings


@pytest.fixture
def swarm(lab, monkeypatch):
    from zf.web import observability
    from zf.web.main_bot_agenda import AgendaRunner

    client, initial, _, cwd = lab
    ticks, calls = [], []
    monkeypatch.setattr(AgendaRunner, "bind", lambda self, scope, result, tick: ticks.append(tick))
    original = observability.create_observed_headless_agent

    def reply(*, prompt, thread_id, **kw):
        stage, who = re.findall(r"Swarm board / (\w+)\. You are (\w+)\.", prompt)[-1]
        calls.append((stage, who, kw.get("model"), prompt))
        msg = "updated" if "new period" in prompt else "original"
        if stage == "work" and who == "Writer":
            (cwd / "a.txt").write_text("ok")
        if stage == "plan":
            names = json.loads(re.findall(r"Authors: (\[.*?\])", prompt)[-1])
            msg = json.dumps(dict(assignments={k: "Investigate " + k for k in names}))
        if stage in ("verify", "design_review", "team_verify"):
            review = dict(version=re.findall(r"Version: (sha256:[a-f0-9]+)", prompt)[-1],
                          verdict="pass", evidence="Aligned")
            if '"clarify"' in prompt:
                review.update(clarify="", probes=[dict(input="t=0", expected="open", observed="open", status="match")])
            if stage == "verify" and "clarify import" in prompt and "Author: Views" in prompt:
                review.update(verdict="revise", needs_coordinator=True)
            if stage == "design_review":
                review.update(blocking=[], clarify="Which start event?" if "new period" not in prompt else "")
            msg = json.dumps(review)
        if stage == "work" and who == "Isolated":
            return HeadlessTurnResult(ok=False, status="sandbox_unsupported", backend="codex-headless",
                thread_id=thread_id, provider_session_id="", reply="", messages=[], usage={},
                sandbox_preflight_failed=True, error=(
                    "Codex sandbox unsupported for sandbox=read-only. The command probe failed before model inference. "
                    "bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted\n"
                    "Run zf doctor provider --backend codex."))
        if stage == "work" and who == "Paused" and sum(c[1] == who for c in calls) == 1:
            return HeadlessTurnResult(ok=False, status="failed", backend="codex-headless",
                                      thread_id=thread_id, provider_session_id="failed", reply="",
                                      error="429 insufficient_quota", messages=[], usage={})
        if stage == "work" and who == "Waiting":
            msg = "@standby Need an example."
        if stage == "coordinate":
            msg = '{"action":"guide","brief":"Use order 45."}'
            if "clarify import" in prompt:
                msg = '{"action":"block","brief":"Are empty identifiers invalid?"}'
        return HeadlessTurnResult(ok=True, status="completed", backend="codex-headless", thread_id=thread_id,
                                  provider_session_id="session-" + who, reply=msg, messages=[], usage={})

    def create(**kwargs):
        instance = original(**kwargs)
        instance.backends["codex-headless"].run_turn = reply
        return instance

    monkeypatch.setattr(observability, "create_observed_headless_agent", create)
    launch = dict(action="swarm_launch", request_id="launch", confirmed=True, backend="codex-headless",
                  mode="ask", checkout_id=initial["checkout_id"], head=initial["head"],
                  workers=[dict(name="Data"), dict(name="Views")], label="Retention", goal="original period")

    def post(body):
        r = client.post(TEAM, json=body)
        assert r.is_success, r.text
        return r.json()

    def advance(link, until=lambda d: d["phase"] != "pending"):
        end = time.monotonic() + 45
        while time.monotonic() < end:
            ticks[-1]()
            d = client.get(API + "/channel-teams", params=dict(channel=link["channel"],
                                                              topic=link["topic"])).json()["swarms"][0]["boards"][0]
            if until(d):
                return d
            assert d["phase"] == "pending", d["reason"]
            time.sleep(.04)
        pytest.fail("Board failed to make progress")

    return client, launch, post, advance, calls, cwd


def test_chat_board_is_private_and_has_an_independent_receipt(swarm):
    client, launch, post, advance, calls, _ = swarm
    launch["destination"] = "chat"
    link = post(launch)["link"]
    assert not link["channel"] and link["topic"] == link["swarm"]
    assert post(launch)["replayed"] and not calls
    for channel, topic in [("", "main"), ("ch-" + link["swarm"], "main"), ("", "other")]:
        assert not client.get(API + "/channel-teams", params=dict(channel=channel, topic=topic)).json()["swarms"]
    board = advance(link)
    assert board["phase"] == "reviewed"
    accept = dict(link, action="swarm_board_accept", request_id="sign", id=board["id"],
                  version=board["version"], confirmed=True)
    assert client.post(TEAM, json=dict(accept, topic="main")).status_code == 409
    assert client.get(TEAM, params={"accepted": board["version"]}).status_code == 409
    assert post(accept)["ok"]
    receipt = client.get(TEAM).json()["accepted"]
    assert receipt["checkout_id"] == launch["checkout_id"] and "summary" not in receipt
    assert client.get(TEAM, params={"accepted": "old"}).status_code == 409
    quote = client.get(TEAM, params={"accepted": receipt["version"]}).json()["accepted"]
    assert quote["summary"] == board["summary"] and "posts" not in quote
    assert client.get(TEAM).json()["swarms"][0]["phase"] == "accepted"


def test_launch_into_existing_topic_requires_a_live_channel(swarm):
    client, launch, post, advance, calls, _ = swarm
    link = post(launch)["link"]
    advance(link)
    linked = dict(launch, destination="existing", request_id="second", channel=link["channel"], topic="main",
                  workers=[dict(name="Accessibility")], lead="Design", qa="Check")
    assert client.post(TEAM, json=dict(linked, topic="wrong")).status_code == 409
    assert client.post(TEAM, json=dict(linked, destination="chat")).status_code == 409
    second = post(linked)["link"]
    assert second["swarm"] != link["swarm"] and second["channel"] == link["channel"]
    assert post(linked)["replayed"]
    assert advance(second)["phase"] == "reviewed"


def test_launch_and_redirect_while_summary_is_in_flight(swarm):
    client, launch, post, advance, calls, cwd = swarm
    for override in (dict(confirmed=False), dict(workers=[]), dict(head="moved"), dict(mode="execute"),
                     dict(workers=[{"name": "Data"}, {"name": "DATA"}])):
        assert client.post(TEAM, json={**launch, **override}).status_code == 409
    assert not client.get(TEAM).json()["swarms"]
    receipt = post(launch)
    link = receipt["link"]
    assert post(launch)["replayed"] and not calls
    assert client.post(TEAM, json=dict(launch, goal="changed")).status_code == 409
    old = advance(link, lambda d: d["posts"][-1]["stage"] == "summary")
    assert len(old["verified"]) == 2
    data = next(k for k, v in old["names"].items() if v == "Data")
    change = dict(link, action="swarm_board_change", id=old["id"], request_id="update", revision=0,
                  goal="new period", affected=[data], confirmed=True)
    assert client.post(TEAM, json=dict(change, affected=[old["verifier"]])).status_code == 409
    updated = post(change)["board"]
    assert not updated["summary"] and len(updated["verified"]) == 1 and data not in updated["verified"]
    assert post(change)["replayed"]
    assert client.post(TEAM, json=dict(change, request_id="stale")).status_code == 409
    final = advance(link)
    assert final["phase"] == "reviewed" and final["summary"] == "updated"
    assert final["verified"][data] != old["verified"][data]
    assert [c[1] for c in calls if c[0] == "work"] == ["Data", "Views", "Data"]
    assert final["posts"][len(old["posts"]) - 1]["superseded"]


@pytest.mark.parametrize("legacy", [False, True])
def test_sandbox_preflight_pause_retains_private_diagnostic_without_retry(swarm, monkeypatch, legacy):
    if legacy:
        # A pre-upgrade board stored the generic reason. Reads must recover it from the exact failed turn.
        monkeypatch.setattr("zf.web.main_bot_swarm_control.interruption", lambda _: {"kind": "interrupted"})
    client, launch, post, advance, calls, _ = swarm
    launch.update(workers=[dict(name="Isolated")], retry_read=True)
    link = post(launch)["link"]
    blocked = advance(link, lambda d: d.get("pause"))
    pause = blocked["pause"]
    assert pause["kind"] == "sandbox_unsupported"
    assert "RTM_NEWADDR" not in json.dumps(blocked)
    assert blocked["phase"] == "pending" and not blocked.get("acceptance") and not blocked["summary"]
    assert advance(link, lambda _: True)["pause"] == pause
    assert len([c for c in calls if c[0] == "work"]) == 1
    team = client.get(TEAM).json()
    member = next(m for m in team["members"] if m["id"] == pause["member"])
    turn = member["turns"][-1]
    assert turn["state"] == "failed" and turn["turn_id"] == pause["turn"]
    assert turn["failure_class"] == "sandbox_unsupported"
    assert "RTM_NEWADDR" in turn["answer"] and "zf doctor provider --backend codex" in turn["answer"]


@pytest.mark.parametrize("replace", [False, True])
def test_failed_worker_can_resume_with_fresh_authorization(swarm, replace):
    client, launch, post, advance, calls, cwd = swarm
    launch["workers"] = [dict(name="Paused")]
    link = post(launch)["link"]
    held = advance(link, lambda d: d.get("pause"))
    pause = held["pause"]
    assert held["phase"] == "pending"
    assert advance(link, lambda _: True)["pause"] == pause
    assert len([c for c in calls if c[0] == "work"]) == 1
    body = dict(link, action="swarm_board_recover", request_id="resume", confirmed=True, id=held["id"],
                member=pause["member"], turn=pause["turn"], revision=0, replace=replace, name="Other", model="gpt-5")
    for diff in [dict(turn="wrong"), dict(model="invalid model"), dict(confirmed=False)]:
        assert client.post(TEAM, json={**body, **diff}).status_code == 409
    drift = cwd / "interrupted.txt"
    drift.write_text("change outside the board")
    assert client.post(TEAM, json=body).status_code == 409
    drift.unlink()
    assert not post(body)["board"].get("pause")
    assert post(body)["replayed"]
    final = advance(link)
    assert final["phase"] == "reviewed" and final["id"] == held["id"]
    work = [c for c in calls if c[0] == "work"]
    assert len(work) == 2 and work[-1][1:3] == ("Other" if replace else "Paused", "gpt-5")
    assert (pause["member"] in final.get("retired", [])) == replace
    if replace:
        assert "Other takes over Paused" in [c[3] for c in calls if c[0] == "plan"][-1]


def test_member_model_only_changes_future_dispatches(swarm):
    client, launch, post, advance, calls, _ = swarm
    receipt = post(launch)
    link, board = receipt["link"], receipt["board"]
    assert client.get(TEAM).json()["swarms"][0]["phase"] == "pending"
    mid = next(k for k, v in board["names"].items() if v == "Data")
    cmd = dict(link, action="swarm_board_model", request_id="model", id=board["id"],
               member=mid, model="gpt-5", confirmed=True, revision=0)
    assert client.post(TEAM, json=dict(cmd, member="unknown")).status_code == 409
    assert post(cmd)["board"]["models"] == {mid: "gpt-5"}
    assert post(cmd)["replayed"]
    assert client.post(TEAM, json=dict(cmd, model="other")).status_code == 409
    assert advance(link)["phase"] == "reviewed"
    assert client.get(TEAM).json()["swarms"][0]["phase"] == "reviewed"
    assert [(stage, name) for stage, name, model, _ in calls if model == "gpt-5"] == [("work", "Data")]


def test_monitor_wakes_coordinator_only_once(swarm):
    _, launch, post, advance, calls, _ = swarm
    launch["workers"] = [dict(name="Waiting")]
    link = post(launch)["link"]
    final = advance(link)
    assert final["phase"] == "reviewed"
    assert [p["stage"] for p in final["posts"] if p.get("monitor")] == ["coordinate"]
    assert [c[0] for c in calls] == ["plan", "work", "coordinate", "integrate", "verify", "summary"]


def test_watch_excludes_approvals_and_does_not_redispatch():
    run = dict(posts=[dict(number=1, target="x", state="running")], timeline=[dict(number=1,state="running",at=10)])
    turn = dict(state="waiting_input", interactions=[])
    members = {"x": dict(turns=[turn])}
    assert not watch(run, members)
    turn.update(state="running")
    assert watch(run, members) and not watch(run, members)
    assert len(run["posts"]) == 1


def test_dead_statement_gate_on_frozen_delivery(swarm):
    from zf.web.main_bot_checkpoint_git import capture_workspace_tree
    *_, cwd = swarm
    def snapshot(text):
        (cwd / "pricing.py").write_text(text)
        return capture_workspace_tree(cwd.parent / "state", cwd)
    original = snapshot("def subtotal(a,b):\n    raise NotImplementedError\n")
    version = snapshot("def subtotal(a,b):\n    return a*b\n    raise NotImplementedError\n")
    clean = snapshot("def subtotal(a,b):\n    return a*b\n")
    assert "pricing.py:3 unreachable" in python_findings(cwd, original, version, ["pricing.py"])[0]
    assert not python_findings(cwd, original, clean, ["pricing.py"])
    assert not python_findings(cwd, version, version, ["pricing.py"])


def test_quality_review_waits_for_bound_decision_and_rechecks_all_authors(swarm):
    client, launch, post, advance, calls, _ = swarm
    assert client.post(TEAM, json=dict(launch, quality="true")).status_code == 409
    link = post(dict(launch, quality=True))["link"]
    before = advance(link, lambda d: d.get("clarification"))
    question = before["clarification"]
    assert not before["summary"] and len(before["verified"]) == 2
    assert question["version"] == before["posts"][-1]["version"]
    assert before["posts"][-1]["verdict"] == "clarify"
    assert advance(link, lambda _: True)["posts"] == before["posts"]
    cmd = dict(link, action="swarm_board_change", confirmed=True, id=before["id"], request_id="clarify",
               resolution=question["version"], goal="new period from allocation", revision=0, affected=[])
    for diff in (dict(resolution="old"), dict(resolution=None), dict(goal=before["goal"]), dict(confirmed=False)):
        assert client.post(TEAM, json={**cmd, **diff}).status_code == 409
    revised = post(cmd)["board"]
    assert not revised.get("clarification") and not revised["verified"]
    assert revised["changes"][-1]["resolution"] == question
    assert revised["changes"][-1]["invalidated"] == before["verified"]
    assert post(cmd)["replayed"]
    assert client.post(TEAM, json=dict(cmd, revision=1, request_id="late")).status_code == 409
    final = advance(link)
    assert final["phase"] == "reviewed" and final["summary"] == "updated"
    assert final["posts"][-2]["answer"] == final["summary"]
    assert sum(stage == "work" for stage, *_ in calls) == 4
    assert all(p["probes"] for p in final["posts"] if p["stage"] == "verify")


@pytest.mark.parametrize(("message", "info"), [
    ("You've hit your usage limit", {"kind": "quota"}),
    ("RESOURCE_EXHAUSTED", {"kind": "quota"}),
    ("429 Retry-After: 60", {"kind": "quota", "retry_after": 60}),
    ("quota retry_after=2 minutes", {"kind": "quota"}),
    ("429 Retry-After: 5 seconds", {"kind": "quota", "retry_after": 5}),
    ("rate_limit_exceeded retry_after=0", {"kind": "quota"}),
    ("quota Retry-After: 2300000", {"kind": "quota"}),
    ("lost_owner_lease_expired", {"kind": "interrupted"}),
    ("test case 4290 failed", {"kind": "interrupted"}),
])
def test_interruption_exposes_only_valid_provider_hints(message, info):
    assert interruption(dict(state="failed", answer=message)) == info
    assert interruption(dict(state="cancelled", answer=message)) == {"kind": "cancelled"}

def test_scoped_operator_resolution_retains_only_the_other_verified_writer(swarm):
    client, launch, post, advance, calls, _ = swarm
    link = post(dict(launch, quality=True, goal="clarify import"))["link"]
    before = advance(link, lambda d: d.get("clarification"))
    ids = {name: mid for mid, name in before["names"].items()}
    question = before["clarification"]
    assert before["posts"][-1]["stage"] == "coordinate"
    assert set(before["verified"]) == {ids["Data"]}
    cmd = dict(link, action="swarm_board_change", confirmed=True, id=before["id"], request_id="target",
               resolution=question["version"], goal="new period, empty IDs invalid", revision=0,
               affected=[ids["Views"]])
    for override in (dict(affected=[ids["Data"]]), dict(affected=[before["coordinator"]]),
                     dict(resolution="old"), dict(confirmed=False)):
        assert client.post(TEAM, json={**cmd, **override}).status_code == 409
    updated = post(cmd)["board"]
    assert updated["verified"] == before["verified"]
    assert updated["changes"][-1]["affected"] == [ids["Views"]]
    assert post(cmd)["replayed"]
    final = advance(link)
    assert final["phase"] == "reviewed"
    assert final["verified"][ids["Data"]] == before["verified"][ids["Data"]]
    assert [who for stage, who, *_ in calls if stage == "work"] == ["Data", "Views", "Views"]
    assert [p["sender"] for p in final["posts"] if p["stage"] == "verify"].count(ids["Views"]) == 2
    assert final["final_review"]["versions"] == final["verified"]


def test_lite_board_fans_out_once_and_has_no_qa_claim(swarm):
    client, launch, post, advance, calls, _ = swarm
    lite = dict(launch, lite=True, destination="chat", retry_read=True)
    for extra in (dict(quality=True), dict(mode="execute"), dict(design="risk"),
                  dict(workers=[dict(name="Write", files=["x"])])):
        assert client.post(TEAM, json=dict(lite, **extra)).status_code == 409
    link = post(lite)["link"]
    assert post(lite)["replayed"]
    board = advance(link)
    assert board["phase"] == "summarized" and board["verified"] == {} and board["summary"]
    assert sorted(c[0] for c in calls) == ["summary", "work", "work"]
    assert board["verifier"] == "" and len(board["names"]) == 3
    assert post(dict(link, action="swarm_board_accept", request_id="lite-sign", id=board["id"],
                     version=board["version"], confirmed=True))["ok"]


def test_pending_board_reserves_names_before_first_tick(swarm):
    client, launch, post, advance, calls, _ = swarm
    first = post(dict(launch, destination="chat"))["link"]
    assert client.post(TEAM, json=dict(launch, request_id="overlap")).status_code == 409
    second = post(dict(launch, destination="chat", lite=True, request_id="second", lead="Other",
                       workers=[dict(name="Second")]))["link"]
    assert first["swarm"] != second["swarm"]
    result = advance(second)
    assert result["phase"] == "summarized" and set(result["names"].values()) == {"Other", "Second"}
    prior, = client.get(API + "/channel-teams", params=dict(channel="", topic=first["topic"])).json()["swarms"]
    assert prior["boards"][0]["phase"] == "pending" and not any(c[1] == "PM" for c in calls)


@pytest.mark.parametrize("combined", [False, True])
def test_only_the_confirmed_first_regression_runs_once(swarm, combined):
    from zf.web.chat_checkout import checkout_catalog

    client, launch, post, advance, calls, cwd = swarm
    (cwd / "test_a.py").write_text('def test_a():\n    assert open("a.txt").read() == "ok"\n')
    primary = next(t for t in checkout_catalog(cwd.parent / "repo")["worktrees"] if not t["linked"])
    writer = dict(name="Writer", checkout_id=launch["checkout_id"], head=launch["head"],
                  files=["a.txt"], test="test_a.py")
    launch.update(mode="execute", checkout_id=primary["id"], destination="chat", workers=[writer])
    if combined:
        (cwd / "test_join.py").write_text((cwd / "test_a.py").read_text())
        launch.update(integration_test="test_join.py")
    scope = post(dict(launch, action="swarm_scope"))["scope"]
    assert not client.get(TEAM).json()["swarms"] and not calls
    assert "test_a.py" in scope["writers"][0]["test"]["command"]
    launch["test_scope"] = dict(confirmed=True, version=scope["version"], until=scope["until"])
    for drift in (dict(goal="different"), dict(request_id="other"), dict(test_scope={"confirmed": True})):
        assert client.post(TEAM, json=dict(launch, **drift)).status_code == 409
    link = post(launch)["link"]
    assert post(launch)["replayed"]
    board = advance(link)
    assert board["phase"] == "reviewed", board["reason"]
    assert board["test_grant"]["used"] == board["authors"] + (["combined"] if combined else [])
    assert sum(bool(p.get("authorized_scope")) for p in board["posts"]) == 1 + combined
    assert board["usage"]["turns"] == len(calls)


@pytest.mark.parametrize("change", [
    {"revision": 1}, {"pause": {"turn": "lost"}}, {"models": {"me": "other"}},
    {"posts": [{"attempts": [{"turn": "t"}]}]}, {"expires": 0},
])
def test_test_scope_lapses_on_changes(change):
    from zf.web.main_bot_swarm_consent import reserve

    run = dict(phase="pending", expires=time.time() + 80, posts=[], test_grant={"until": time.time() + 20})
    run.update(change)
    assert reserve(run) is None and run["test_grant"]["closed"]


def test_lost_read_retries_once_without_replaying_approvals(monkeypatch):
    from zf.web.main_bot_swarm_control import pause_turn

    monkeypatch.setattr("zf.web.main_bot_swarm_control._unchanged", lambda *_: None)
    failed = dict(lost_lease=True, head="h", turn_id="t", current_attempt_id="a", interactions=[], state="failed")
    for extra in ({}, {"interactions": [1]}, {"state": "cancelled"}, {"answer": "quota"},
                  {"failure_class": "sandbox_unsupported"}, {"lost_lease": False}):
        run = dict(retry_read=True, posts=[], authors=[], binding={"m": {"head": "h"}})
        post = dict(target="m", number=2, mode="ask", turn_id="t", action_id="id")
        pause_turn(None, run, post, dict(failed, **extra))
        if not extra:
            assert post["state"] == "queued" and "turn_id" not in post and "action_id" not in post
            pause_turn(None, run, post, dict(failed, turn_id="again"))
        assert post["state"] == "paused" and run["pause"]["member"] == "m"


def test_blocked_host_check_does_not_block_a_sibling_board():
    from threading import Event

    from zf.web.main_bot_agenda import AgendaRunner

    runner = AgendaRunner()
    started, unblock, second = Event(), Event(), Event()

    def slow():
        started.set()
        unblock.wait(12)
        return False

    def quick():
        started.wait(6)
        second.set()
        return False

    try:
        runner.bind("parent", {"board": {"phase": "pending", "id": "one"}}, slow)
        runner.bind("parent", {"board": {"phase": "pending", "id": "two"}}, quick)
        assert started.wait(6) and second.wait(4)
    finally:
        runner._stop.set()
        unblock.set()
        runner._thread.join(8)
    assert not runner.armed("parent", "one") and not runner.armed("parent", "two")


def test_lite_retry_dispatches_the_lost_reader_only(swarm, monkeypatch):
    from zf.web import main_bot_team

    _, launch, post, advance, calls, _ = swarm
    actual = main_bot_team.team_view

    def interrupted(*args, **kwargs):
        result = actual(*args, **kwargs)
        for member in result["members"]:
            last = member["turns"][-1]
            if member["name"] == "Paused" and last["state"] == "failed":
                last.update(lost_lease=True, answer="lost_owner_lease_expired")
        return result

    monkeypatch.setattr(main_bot_team, "team_view", interrupted)
    link = post(dict(launch, lite=True, destination="chat", retry_read=True,
                     workers=[dict(name="Paused"), dict(name="Reader")]))["link"]
    final = advance(link, lambda b: b["phase"] != "pending" or b.get("pause"))
    assert final["phase"] == "summarized", final["reason"]
    assert sorted(who for _, who, *_ in calls) == ["PM", "Paused", "Paused", "Reader"]
    assert final["usage"]["turns"] == 4
    assert final["posts"][0]["attempts"][0]["kind"] == "lost_lease"


def test_revoke_consumes_no_test_and_rejects_a_different_grant():
    from zf.web.main_bot_swarm_control import change
    from zf.web.main_bot_swarm_consent import reserve

    run = dict(binding={"author": {}}, phase="pending", posts=[], expires=time.time() + 700,
               test_grant=dict(version="granted", until=time.time() + 500, used=[]))
    link = dict(roster=["author"])
    body = dict(action="swarm_board_revoke", revision=0, request_id="revoke", confirmed=True, version="granted")
    with pytest.raises(ValueError):
        change(None, "p", "parent", link, run, dict(body, version="other"))
    assert change(None, "p", "parent", link, run, body) == (None, False)
    assert change(None, "p", "parent", link, run, body) == (None, True)
    assert run["test_grant"]["closed"] and reserve(run) is None and not run["test_grant"]["used"]


def test_partial_billing_does_not_invent_costs_or_count_summary_as_parallel(monkeypatch):
    from zf.web.main_bot_swarm_usage import record_usage

    monkeypatch.setattr("zf.web.main_bot_compare._costs", lambda *args: {"first": 0.021})
    times = [f"2026-12-30T01:00:0{i}Z" for i in range(6)]
    run = dict(created=times[0], posts=[
        dict(turn_id="first", target="A", stage="work", window=[times[0], times[3]]),
        dict(turn_id="second", target="B", stage="work", window=[times[2], times[4]]),
        dict(turn_id="third", target="lead", stage="summary", window=[times[4], times[5]]),
    ])
    record_usage(None, "project", run)
    assert run["usage"] == dict(turns=3, elapsed=5, overlap=1, peak=2, billed=1, cost_usd=0.021)
