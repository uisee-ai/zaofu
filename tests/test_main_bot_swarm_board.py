"""Drive board operators through the authenticated Team route and real checkpoint store."""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from pathlib import Path

import pytest

from tests.test_main_bot_team import API, TEAM, complete, lab as lab
from zf.web.chat_checkout import checkout_catalog
from zf.web.headless_agent import HeadlessTurnResult


@pytest.fixture
def board(lab, monkeypatch, request):
    from zf.web import observability
    from zf.web.main_bot_agenda import AgendaRunner

    client, initial, _, cwd = lab
    combined = getattr(request, "param", "") == "combined"
    quality = getattr(request, "param", "") == "quality"
    writing = getattr(request, "param", "") == "write" or quality or combined
    design = getattr(request, "param", "") == "design"
    negotiate = getattr(request, "param", "") == "negotiate"
    coordinator_awake = threading.Event()
    other = next(t for t in checkout_catalog(cwd)["worktrees"] if not t["linked"])
    writers = {"Dev": initial["checkout_id"]} if writing else {}
    if combined:
        second = cwd.parent / "arch"
        subprocess.run(["git", "worktree", "add", "-q", "-b", "arch", str(second)], cwd=cwd, check=True)
        writers["Arch"] = next(t["id"] for t in checkout_catalog(cwd)["worktrees"] if t["branch"] == "arch")
        for root in (cwd, second):
            for name in ("arch", "dev"):
                (root / f"test_{name}.py").write_text(
                    f"from pathlib import Path\ndef test_exists(): assert Path('{name}.txt').read_text()\n")
            (root / "test_combined.py").write_text(
                "from pathlib import Path\ndef test_contract():\n"
                "    assert Path('arch.txt').read_text() == Path('dev.txt').read_text()\n")
    elif writing:
        (cwd / "test_contact.py").write_text(
            "from pathlib import Path\n\ndef test_sparse():\n    assert Path('next_id').read_text() == '3'\n")
    members = [complete(client, dict(initial, role="develop" if name in writers else "review",
                                      checkout_id=writers.get(name, initial["checkout_id"] if name == "Dev" else other["id"]),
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
    if quality:
        start["scopes"][dev]["files"].append("generate.py")
    if combined:
        start.update(integration_test="test_combined.py",
                     scopes={arch: dict(files=["arch.txt"], test="test_arch.py"),
                             dev: dict(files=["dev.txt"], test="test_dev.py")})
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
        if combined and stage in {"work", "revise"}:
            assert kw["permission_profile"] == "isolated_writer"
            target = cwd if who == "Dev" else second
            assert Path(kw["cwd"]) == target
            value = "wrong" if who == "Dev" and stage == "work" else "aligned"
            (target / f"{who.lower()}.txt").write_text(value)
            answer = "Published " + value
        elif combined and stage == "coordinate":
            answer = '{"action":"guide","brief":"Use the contract from Arch."}'
        elif combined and stage == "team_verify":
            version = re.findall(r"Version: (sha256:[a-f0-9]+)", prompt)[-1]
            # Attempting to pass a failed regression must still result in targeted rework.
            answer = json.dumps(dict(version=version, verdict="pass", author="Dev", evidence="Claimed success."))
        elif writing and who == "Dev" and stage in {"work", "revise"}:
            assert kw["permission_profile"] == "isolated_writer"
            (cwd / "next_id").write_text("3" if quality or stage == "revise" else "2")
            if quality:
                dead = "    raise NotImplementedError\n" if stage == "work" else ""
                (cwd / "generate.py").write_text("def generate():\n    return 3\n" + dead)
        if stage == "verify":
            version = re.findall(r"Version: (sha256:[a-f0-9]+)", prompt)[-1]
            first = not writing and not negotiate and sum(c[0] == "verify" for c in calls) == 1
            answer = json.dumps(dict(version=version, verdict="revise" if first else "pass",
                                     evidence="Exercise a sparse ID." if first else "ID 2 then 3."))
        if design:
            if stage == "plan":
                answer = json.dumps(dict(assignments={"Arch": "retry", "Dev": "visibility"}, profiles=["access"]))
            if stage in ("work", "revise", "integrate"):
                answer = json.dumps(dict(rule="private", invariant="one", counterexample="retry",
                                         decision="dedup", acceptance="one row", assumption="known user"))
            if stage == "draft":
                answer = "fixed only" if "Blockers:" in prompt else "first draft"
            if stage == "design_review":
                version = re.findall(r"Version: (sha256:[a-f0-9]+)", prompt)[-1]
                reject = "first draft" in prompt
                finding = dict(trigger="retry", steps="create twice", failure="duplicate", fix="key", expected="one")
                answer = json.dumps(dict(version=version, verdict="revise" if reject else "pass",
                                         evidence="replayed request", blocking=[finding] if reject else []))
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


def test_board_acceptance_binds_the_latest_unchanged_result(board):
    client, start, scope, calls, ticks, cwd = board
    first = client.post(TEAM, json=start).json()["board"]
    accept = dict(**scope, action="swarm_board_accept", id=first["id"], confirmed=True)
    assert client.post(TEAM, json=accept).status_code == 409
    for _ in range(180):
        if not ticks[-1]():
            break
        time.sleep(0.05)
    reviewed = _read(client, scope)
    accept["version"] = reviewed["version"]
    assert client.post(TEAM, json=dict(accept, confirmed=False)).status_code == 409
    assert client.post(TEAM, json=dict(accept, version="old")).status_code == 409
    drift = cwd / "outside"
    drift.write_text("unexpected")
    assert client.post(TEAM, json=accept).status_code == 409
    assert "acceptance" not in _read(client, scope)
    drift.unlink()
    before = len(calls)
    result = client.post(TEAM, json=accept).json()["board"]
    assert result["round"] == 1 and result["acceptance"]["version"] == reviewed["version"]
    assert client.post(TEAM, json=accept).json()["replayed"]
    assert _read(client, scope)["acceptance"] == result["acceptance"]
    assert len(calls) == before
    previous = {p["target"]: p["turn_id"] for p in reviewed["posts"]}
    next_board = client.post(TEAM, json=dict(start, previous=previous, request_id="second-round"))
    assert next_board.json()["board"]["round"] == 2
    assert client.post(TEAM, json=accept).status_code == 409


@pytest.mark.parametrize("board", ["design"], indirect=True)
def test_design_board_publishes_reviewed_text_without_extra_summary(board):
    client, start, scope, calls, ticks, _ = board
    start["design"] = "risk"
    result = client.post(TEAM, json=start)
    assert result.is_success, result.text
    assert client.post(TEAM, json=dict(start, design="review")).status_code == 409
    for _ in range(200):
        if not ticks[-1]():
            break
        time.sleep(0.05)
    run = _read(client, scope)
    assert run["phase"] == "reviewed", run["reason"]
    assert run["profiles"] == ["access"] and run["summary"] == "fixed only"
    assert [c[:2] for c in calls[-4:]] == [("draft", "PM"), ("design_review", "QA")] * 2
    assert all(p["mode"] == "ask" for p in run["posts"])
    a, b, c, d = run["posts"][-4:]
    assert b["version"] != d["version"] and b["blocking"][0]["fix"] == "key"
    assert a["answer"] in b["body"] and "duplicate" in c["body"]
    assert run["summary"] == c["answer"] and c["answer"] in d["body"]
    assert not ticks[-1]() and client.post(TEAM, json=start).json()["replayed"]


def test_board_requires_authority_and_stops(board):
    client, start, scope, calls, ticks, _ = board
    for change in (dict(design="other"), dict(mode="execute", design="risk"), dict(confirmed=False), dict(mode="write"), dict(verifier=start["coordinator"]),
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


@pytest.mark.parametrize("board", ["write", "quality"], indirect=True)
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
    reviews = [p for p in run["posts"] if "evidence" in p]
    if "generate.py" in start["scopes"][author]["files"]:
        assert [r["status"] for r in confirmed] == ["passed", "passed"]
        assert "generate.py:3 unreachable" in reviews[0]["quality"][0]
        assert "quality" not in reviews[1]
    else:
        assert [r["status"] for r in confirmed] == ["failed", "passed"]
        assert confirmed[1]["previous_failure_id"] == confirmed[0]["id"]
    assert confirmed[0]["tree"] != confirmed[1]["tree"]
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


@pytest.mark.parametrize("lab", ["local", "token"], indirect=True)
@pytest.mark.parametrize("board", ["combined"], indirect=True)
def test_combined_check_fails_reworks_one_writer_then_verifies_new_tree(board):
    client, start, scope, calls, ticks, dev = board
    arch = dev.parent / "arch"
    for path in ("", "missing.py", "../test_combined.py"):
        assert client.post(TEAM, json=dict(start, integration_test=path)).status_code == 409
    for conflict in ("arch.txt", "test_arch.py", "test_combined.py"):
        invalid = json.loads(json.dumps(start))
        next(x for x in invalid["scopes"].values() if x["test"] == "test_dev.py")["files"] = [conflict]
        assert client.post(TEAM, json=invalid).status_code == 409
    (arch / "other").write_text("drift")
    assert client.post(TEAM, json=start).status_code == 409
    (arch / "other").unlink()
    result = client.post(TEAM, json=start)
    assert result.is_success, result.text
    ident = result.json()["board"]["id"]
    approvals = []
    independent = []
    for _ in range(260):
        if not ticks[0]():
            break
        run = _read(client, scope)
        for post in run["posts"]:
            if post["state"] != "awaiting_check":
                continue
            check = post["check"]
            if post["stage"] == "verify":
                response = client.post(API + f"/threads/{post['sender']}/review/checks", json=dict(check, confirmed=True))
                assert response.is_success, response.text
                independent.append(response.json()["check"]["status"])
                continue
            assert post["stage"] == "team_verify" and len(run["verified"]) == 2
            assert not any(p["stage"] == "summary" for p in run["posts"])
            action = dict(scope, id=ident, action="swarm_board_check", check=check, confirmed=True)
            assert client.post(TEAM, json=dict(action, confirmed=False)).status_code == 409
            assert client.post(TEAM, json=dict(action, check=dict(check, tree="stale"))).status_code == 409
            assert client.post(TEAM, json=dict(action, check=dict(check, command="other"))).status_code == 409
            if not approvals:
                (arch / "arch.txt").write_text("unexpected")
                assert client.post(TEAM, json=action).status_code == 409
                (arch / "arch.txt").write_text("aligned")
            response = client.post(TEAM, json=action)
            assert response.is_success, response.text
            assert client.post(TEAM, json=action).json()["replayed"]
            approvals.append(action)
        time.sleep(.03)
    run = _read(client, scope)
    assert run["phase"] == "reviewed", (run["reason"], [c[:2] for c in calls], run["posts"][-1])
    assert independent == ["passed"] * 3
    assert len(approvals) == 2
    first, second = (p for p in run["posts"] if p["stage"] == "team_verify")
    assert first["version"] != second["version"] and first["check"]["tree"] != second["check"]["tree"]
    assert [p["evidence"]["status"] for p in (first, second)] == ["failed", "passed"]
    assert first["verdict"] == "revise" and second["verdict"] == "pass"
    assert "candidate_results" not in run
    assert second["evidence"]["previous_failure_id"] == first["evidence"]["id"]
    history = run["review_history"]
    failed, retest = [r for r in history if r["stage"] == "team_verify"]
    repair, = [r for r in history if r["stage"] == "revise" and r["review"] == failed["number"]]
    assert repair["owner"] == failed["owner"] and repair["version"]
    assert failed["check_status"] == "failed" and failed["verdict"] == "revise"
    assert retest["retest_of"] == failed["number"] and retest["tree"] != failed["tree"]
    assert retest["check_status"] == "passed" and retest["verdict"] == "pass"
    assert retest["digest"] == second["evidence"]["digest"]
    assert [(c[0], c[1]) for c in calls if c[0] in ("coordinate", "revise")] == [
        ("coordinate", "PM"), ("revise", "Dev")]
    assert not (arch / "dev.txt").exists() and not (dev / "arch.txt").exists()
    assert second["check"]["tree"] in calls[-1][2] and second["evidence"]["id"] in calls[-1][2]
    assert calls[-1][0] == "summary" and not ticks[0]()
