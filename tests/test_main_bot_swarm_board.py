"""Drive board operators through the authenticated Team route and real checkpoint store."""

from __future__ import annotations

import json
import re
import threading
import time

import pytest

from tests.test_main_bot_team import API, TEAM, complete, lab as lab
from zf.web.chat_checkout import checkout_catalog
from zf.web.headless_agent import HeadlessTurnResult


@pytest.fixture
def board(lab, monkeypatch, request):
    from zf.web import observability
    from zf.web.main_bot_agenda import AgendaRunner

    client, initial, _, cwd = lab
    writing = getattr(request, "param", "") == "write"
    negotiate = getattr(request, "param", "") == "negotiate"
    coordinator_awake = threading.Event()
    other = next(t for t in checkout_catalog(cwd)["worktrees"] if not t["linked"])
    if writing:
        (cwd / "test_contact.py").write_text(
            "from pathlib import Path\n\ndef test_sparse():\n    assert Path('next_id').read_text() == '3'\n")
    members = [complete(client, dict(initial, role="develop" if writing and name == "Dev" else "review",
                                      checkout_id=initial["checkout_id"] if name == "Dev" else other["id"],
                                      name=name, request_id="seed-"+name,
                                      message="diagnose private-only-source"))[0]
               for name in ["PM", "Arch", "Dev", "QA"]]
    pm, arch, dev, qa = [m["id"] for m in members]
    created = client.post(TEAM, json=dict(action="swarm_bind", request_id="bind", label="Quality",
                                        create=True, topic="main", roster=[pm, arch, dev, qa]))
    assert created.is_success, created.text
    scope = dict(channel=created.json()["channel"], swarm=created.json()["swarm"], topic="main")
    previous = {m["id"]: m["turns"][-1]["turn_id"] for m in members}
    start = dict(**scope, previous=previous, action="swarm_board_start", request_id="test", confirmed=True,
                 coordinator=pm, verifier=qa, mode="ask", goal="Design a contact import.")
    if writing:
        start.update(mode="execute", scopes={dev: dict(files=["next_id"], test="test_contact.py")})
    calls = []
    ticks = []
    monkeypatch.setattr(AgendaRunner, "bind", lambda self, scope, result, tick: ticks.append(tick))
    original = observability.create_observed_headless_agent

    def reply(*, prompt, thread_id, provider_session_id="", **kw):
        stage, who = re.findall(r"Swarm board / (\w+)\. You are (\w+)\.", prompt)[-1]
        calls.append((stage, who, prompt, provider_session_id))
        answer = "Result from " + who
        if stage == "plan":
            answer = json.dumps({"assignments": {"Arch": "Define the API", "Dev": "Review sparse IDs"}})
        if stage == "work" and who == "Arch":
            answer = "API draft\n@Dev Can IDs collide?\n@Dev duplicate\n`@PM`\n> @QA example"
        if negotiate:
            if stage == "work" and who == "Arch":
                answer = "@coordinator Could Dev check the ID limit?"
            if stage == "work" and who == "Dev":
                # A board-wide barrier deadlocks here. The unrelated author must wake PM first.
                if not coordinator_awake.wait(10):
                    raise RuntimeError("The coordinator waited for an unrelated author.")
            if stage == "coordinate":
                coordinator_awake.set()
                answer = '{"action":"offer","to":"Dev","brief":"Check ID range"}'
            if stage == "claim":
                answer = '{"decision":"accept","note":"Review range"}'
            if stage == "assist":
                answer = "Reject overflow"
        if writing and who == "Dev" and stage in {"work", "revise"}:
            assert kw["permission_profile"] == "isolated_writer"
            (cwd / "next_id").write_text("3" if stage == "revise" else "2")
        if stage == "verify":
            version = re.findall(r"Version: (sha256:[a-f0-9]+)", prompt)[-1]
            first = not writing and not negotiate and sum(c[0] == "verify" for c in calls) == 1
            answer = json.dumps(dict(version=version, verdict="revise" if first else "pass",
                                     evidence="Exercise a sparse ID." if first else "ID 2 then 3."))
        return HeadlessTurnResult(ok=True, status="completed", backend="codex-headless", thread_id=thread_id,
                                  provider_session_id="session-" + who, reply=answer, messages=[], usage={})

    def agent(**kwargs):
        instance = original(**kwargs)
        instance.backends["codex-headless"].run_turn = reply
        return instance

    monkeypatch.setattr(observability, "create_observed_headless_agent", agent)
    return client, start, scope, calls, ticks, cwd


def _read(client, scope):
    result = client.get(API + "/channel-teams", params={"channel": scope["channel"], "topic": "main"})
    assert result.is_success, result.text
    return result.json()["swarms"][0]["boards"][0]


def test_board_handoff_rework_and_recovery(board):
    client, start, scope, calls, ticks, _ = board
    result = client.post(TEAM, json=start)
    assert result.is_success, result.text
    ident = result.json()["board"]["id"]
    assert client.post(TEAM, json=start).json()["replayed"] and len(ticks) == 1
    assert client.post(TEAM, json=dict(start, goal="Other")).status_code == 409
    assert ticks[0]()
    assert client.post(TEAM, json=dict(**scope, action="swarm_board_resume", id=ident, confirmed=True)).is_success
    assert len(ticks) == 2
    for _ in range(180):
        if not ticks[-1]():
            break
        time.sleep(0.05)
    run = _read(client, scope)
    assert run["phase"] == "reviewed", (run["reason"], calls and calls[-1][:2], run["posts"][-1])
    assert len(run["verified"]) == 2
    assert run["summary"] == "Result from PM"
    assert [c[:2] for c in calls if c[0] in ("peer", "integrate")] == [("peer", "Dev"), ("integrate", "Arch")]
    rejected = next(p for p in run["posts"] if p.get("verdict") == "revise")
    retry = next(p for p in run["posts"] if p["stage"] == "revise")
    assert retry["target"] == rejected["sender"] and retry["ref"] == rejected["number"]
    assert [c[1] for c in calls if c[0] == "revise"] == [run["names"][rejected["sender"]]]
    assert all("private-only-source" not in c[2] and c[3] != "test-session" for c in calls)
    assert len(calls) == len(run["posts"]) == 10
    assert not ticks[0]() and not ticks[1]()
    assert len({p["turn_id"] for p in run["posts"]}) == len(calls)
    checks = [p for p in run["posts"] if p["stage"] == "verify"]
    repaired = next(p for p in checks if p["ref"] == retry["number"])
    assert repaired["version"] != rejected["version"] and repaired["verdict"] == "pass"
    assert all(p["mode"] == "ask" for p in run["posts"])


def test_board_requires_authority_and_stops(board):
    client, start, scope, calls, ticks, _ = board
    for change in (dict(confirmed=False), dict(mode="write"), dict(verifier=start["coordinator"]),
                   dict(previous={}), dict(topic="elsewhere")):
        assert client.post(TEAM, json={**start, **change}).status_code == 409
    result = client.post(TEAM, json=start).json()["board"]
    body = {**scope, "id": result["id"]}
    member = start["coordinator"]
    other = dict(action="message", request_id="private", member=member,
                 previous=start["previous"][member], message="Try to interrupt")
    assert client.post(TEAM, json=other).status_code == 409
    assert client.post(TEAM, json=dict(body, action="swarm_board_tick")).status_code == 403
    assert client.post(TEAM, json=dict(body, action="swarm_archive", request_id="archive")).status_code == 409
    assert client.post(TEAM, json=dict(body, action="swarm_board_stop")).json()["board"]["phase"] == "stopped"
    assert not ticks[0]() and not calls


def test_board_refuses_checkout_drift(board):
    client, start, scope, calls, ticks, cwd = board
    assert client.post(TEAM, json=start).is_success
    (cwd / "outside").write_text("unexpected")
    assert not ticks[0]()
    assert _read(client, scope)["phase"] == "blocked"
    assert not calls


@pytest.mark.parametrize("board", ["write"], indirect=True)
def test_writer_reruns_a_confirmed_check_on_the_repaired_version(board):
    client, start, scope, calls, ticks, _ = board
    author = next(iter(start["scopes"]))
    for name in ("../next_id", "test_contact.py", "/tmp/outside"):
        assert client.post(TEAM, json=dict(start, scopes={
            author: dict(files=[name], test="test_contact.py")
        })).status_code == 409
    result = client.post(TEAM, json=start)
    assert result.is_success, result.text
    confirmed = []
    path = API + f"/threads/{author}/review/checks"
    for _ in range(150):
        if not ticks[0]():
            break
        run = _read(client, scope)
        waiting = next((post for post in run["posts"] if post["state"] == "awaiting_check"), None)
        if waiting:
            check = waiting["check"]
            assert waiting["sender"] == author
            assert client.post(path, json=check).status_code == 409
            assert client.post(path, json=dict(check, confirmed=True, tree="stale")).status_code == 409
            approved = dict(check, confirmed=True)
            response = client.post(path, json=approved)
            assert response.is_success, response.text
            assert client.post(path, json=approved).json()["replayed"]
            confirmed.append(response.json()["check"])
        time.sleep(.05)
    run = _read(client, scope)
    assert run["phase"] == "reviewed", (run["reason"], run["posts"][-1], [c[:2] for c in calls])
    assert [r["status"] for r in confirmed] == ["failed", "passed"]
    assert confirmed[0]["tree"] != confirmed[1]["tree"]
    assert confirmed[1]["previous_failure_id"] == confirmed[0]["id"]
    reviews = [p for p in run["posts"] if "evidence" in p]
    assert [p["verdict"] for p in reviews] == ["revise", "pass"]
    assert [p["evidence"]["id"] for p in reviews] == [r["id"] for r in confirmed]
    assert confirmed[0]["artifact_ref"] in next(c[2] for c in calls if c[0] == "revise")
    assert confirmed[1]["id"] in calls[-1][2]


@pytest.mark.parametrize("board", ["negotiate"], indirect=True)
def test_main_agent_board_delegates_and_exposes_only_replay_metadata(board):
    client, start, scope, calls, ticks, _ = board
    assert client.post(TEAM, json=start).is_success
    for _ in range(160):
        if not ticks[0]():
            break
        time.sleep(.05)
    run = _read(client, scope)
    assert run["phase"] == "reviewed", run["reason"]
    assert [(c[0], c[1]) for c in calls if c[0] in ("coordinate", "claim", "assist", "integrate")] == [
        ("coordinate", "PM"), ("claim", "Dev"), ("assist", "Dev"), ("integrate", "Arch")]
    assert "Reject overflow" in next(c[2] for c in calls if c[0] == "integrate")
    coordinate = next(p for p in run["posts"] if p["stage"] == "coordinate")
    slow = next(p for p in run["posts"] if p["stage"] == "work" and run["names"][p["target"]] == "Dev")
    events = [(e["number"], e["state"]) for e in run["timeline"]]
    assert events.index((coordinate["number"], "running")) < events.index((slow["number"], "answered"))
    assert all(p["mode"] == "ask" for p in run["posts"])
    assert "private-only-source" not in str(run)
    assert all(set(e) == {"number", "state", "at"} for e in run["timeline"])
    for p in run["posts"]:
        assert [e["state"] for e in run["timeline"] if e["number"] == p["number"]] == [
            "queued", "reserved", "running", "answered"]
    assert all(a["verified"] for a in run["progress"]["authors"].values())
    assert _read(client, scope) == run and not ticks[0]()
    assert len(calls) == len(run["posts"])


def test_workflow_options_use_only_configured_preparable_routes():
    from pathlib import Path

    from zf.core.config.loader import load_config
    from zf.web.main_bot_workflow_preview import swarm_workflow_options

    template = Path(__file__).resolve().parents[1] / "controllers" / "general-workflow-v3.yaml"
    choice, = swarm_workflow_options(load_config(template))
    assert choice["routeId"] == "general:scope"
    assert choice["configDigest"].startswith("sha256:")
