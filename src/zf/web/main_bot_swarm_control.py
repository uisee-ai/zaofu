"""Authenticated Swarm lifecycle operations. The caller supplies the parent and operator scope."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from zf.core.security.redaction import redact_text
from zf.core.state.locks import FileLock
from zf.runtime.swarm_board import MAX_AUTHORS, progress, rework_author, transition
from zf.web.agent_runtime_db import digest_json, utc_now
from zf.web.chat_checkout import checkout_catalog, resolve_checkout
from zf.web.main_bot_checkpoint_git import capture_workspace_tree
from zf.web.main_bot_providers import require_provider
from zf.web.main_bot_swarm import bind
from zf.web.main_bot_swarm_board import _save, _start, boards, public_board

CONTROLS = {"swarm_board_change", "swarm_board_recover", "swarm_board_model", "swarm_board_revoke"}


def _request(body: dict) -> str:
    rid = body.get("request_id")
    if not isinstance(rid, str) or not re.fullmatch(r"[\w-]{1,128}", rid) or body.get("confirmed") is not True:
        raise ValueError("Confirm the shared action with a unique request ID.")
    return rid


def _name(value: object, taken: set[str]) -> str:
    if (not isinstance(value, str) or not re.fullmatch(r"[\w-]{1,40}", value)
            or value.casefold() in taken | {"all", "coordinator", "standby", "monitor"}):
        raise ValueError("Use unique, unreserved member names (letters, numbers, dash, underscore).")
    taken.add(value.casefold())
    return value


def launch(ctx: Any, project: str, parent: str, subject: str, body: dict, dispatch: Callable) -> dict:
    """Reserve named slots and validate the complete checkout plan before publishing the board."""
    from zf.web.main_bot_team import _field, team_view

    from zf.web.main_bot_swarm_consent import authorize, offer

    rid = _request(body)
    state = ctx.state_dir
    token = digest_json([project, subject, parent, "launch", rid])[7:39]
    sid = "swarm-" + digest_json([project, subject, parent, token])[7:39]
    ident = "board-" + digest_json([sid, rid])[7:39]
    # Clients predating chat-only boards always requested a new Channel.
    destination = body.get("destination", "new")
    if destination == "existing":
        link = dict(swarm=sid, channel=_field(body, "channel"), topic=_field(body, "topic"))
    elif destination in ("chat", "new") and not body.get("channel") and not body.get("topic"):
        link = dict(swarm=sid, channel="", topic=sid) if destination == "chat" else dict(
            swarm=sid, channel="ch-" + sid, topic="main")
    else:
        raise ValueError("Choose a single Swarm destination.")
    with (FileLock(state / "locks" / "swarm-board.lock", timeout_seconds=12),
          FileLock(state / "locks" / "team-dispatch.lock", timeout_seconds=8)):
        previous = boards(state, sid, ident)
        if previous:
            if previous[0]["digest"] != digest_json(body):
                raise ValueError("Launch ID already used with other inputs.")
            return dict(ok=True, replayed=True, link=link, board=public_board(previous[0]))
        workers = body.get("workers")
        if not isinstance(workers, list) or not 1 <= len(workers) <= MAX_AUTHORS:
            raise ValueError("Choose one to six workers.")
        backend = _field(body, "backend")
        require_provider(backend, "team")
        existing = team_view(state, project, parent)["members"]
        taken = {m["name"].casefold() for m in existing}
        trees = {r["id"]: r for r in checkout_catalog(ctx.project_root)["worktrees"]}
        members, scopes = {}, {}
        lite = body.get("lite", False)
        if not isinstance(lite, bool) or lite and (
            body.get("mode") != "ask" or any(body.get(k) for k in ("quality", "design", "integration_test"))
            or any(isinstance(w, dict) and "files" in w for w in workers)
        ):
            raise ValueError("Lite is read-only and cannot skip requested verification.")
        roles = [{"name": body.get("lead", "PM")}]
        if not lite:
            roles.append({"name": body.get("qa", "QA")})
        for i, spec in enumerate([*roles, *workers]):
            if not isinstance(spec, dict):
                raise ValueError("Choose a name for each worker.")
            name = _name(spec.get("name"), taken)
            mid = "team-" + digest_json([ident, i])[7:39]
            writer = "files" in spec
            source = spec if writer else body
            tree = trees.get(_field(source, "checkout_id"))
            if not tree or not tree["head"] or tree["head"] != source.get("head"):
                raise ValueError("Refresh the selected checkout before launching.")
            if writer:
                scopes[mid] = {"files": spec["files"], "test": spec.get("test")}
            members[mid] = dict(id=mid, name=name, role="develop" if writer else "review",
                                backend=backend, checkout_id=tree["id"], head=tree["head"])
        roster = list(members)
        plan = dict(body, coordinator=roster[0], verifier="" if lite else roster[1], scopes=scopes)
        run = _start(ctx, project, parent, {"id": sid}, plan, ident, fresh=members)
        if body["action"] == "swarm_scope":
            return {"ok": True, "scope": offer(project, parent, subject, body, run, int(time.time()) + 900)}
        if "test_scope" in body:
            authorize(project, parent, subject, body, run)
        run["digest"] = digest_json(body)
        label = _field(body, "label", 64)
        receipt = bind(ctx, project, parent, subject, dict(
            action="swarm_bind", request_id=token, label=label, create=destination == "new",
            channel=link["channel"] if destination == "existing" else "", topic=link["topic"],
            roster=roster, launch_digest=run["digest"],
        ), dispatch, existing, allocated=tuple(roster), chat_only=destination == "chat")
        if not receipt.get("ok"):
            return receipt
        if receipt["swarm"] != sid or receipt["channel"] != link["channel"]:
            raise ValueError("Unexpected channel binding.")
        _save(state, run)
        return dict(ok=True, link=link, board=public_board(run))


def _replan(run: dict, goal: str, selected: list[str]) -> None:
    """Drain currently running turns, retaining evidence only for explicitly unaffected authors."""
    if (not isinstance(selected, list) or not selected or any(a not in run["authors"] for a in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError("Select the affected authors.")
    redo = [a for a in run["authors"] if a in selected or a not in run["verified"]]
    reserve = 2 + int(bool(run.get("design") or run.get("quality"))) + int(bool(run.get("integration")))
    if 2 * len(redo) + reserve > progress(run)["turns_left"]:
        raise ValueError("Not enough turns left for a fresh plan and verification.")
    run.setdefault("changes", []).append(dict(
        goal=run["goal"], at=utc_now(), affected=redo, invalidated={a: run["verified"][a] for a in redo
                                                                 if a in run["verified"]}))
    for a in redo:
        run["verified"].pop(a, None)
    run.update(goal=goal, revision=run.get("revision", 0) + 1, replan=redo, summary="", reason="")
    for p in run["posts"]:
        if p.get("superseded"):
            continue
        if p.get("delivery") in run["verified"].values() or p.get("version") in run["verified"].values():
            continue
        p["superseded"] = True
        p["superseded_at"] = len(run["timeline"])
        if p["state"] not in ("running", "answered"):
            transition(run, p, "superseded")


def _model(run: dict, member: str, model: str) -> None:
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", model):
        raise ValueError("Choose a model ID supported by the member's provider.")
    run.setdefault("models", {})[member] = model


def _unchanged(ctx: Any, binding: dict) -> None:
    cwd = resolve_checkout(ctx.project_root, binding["checkout"], expected_head=binding["head"])
    if capture_workspace_tree(ctx.state_dir, cwd) != binding["tree"]:
        raise ValueError("Interrupted work changed the checkout. Inspect it before starting a new board.")


def interruption(last: dict) -> dict:
    """Classify provider diagnostics without exposing the original error or guessing a reset time."""
    if last["state"] == "cancelled":
        return {"kind": "cancelled"}
    if last.get("failure_class") == "sandbox_unsupported":
        return {"kind": "sandbox_unsupported"}
    error = last.get("answer", "")
    if not re.search(r"\b429\b|quota|(?:rate|usage)[ _-]?limit|resource[_ ]exhausted|too many requests|额度|限流",
                     error, re.I):
        return {"kind": "interrupted"}
    info: dict[str, str | int] = {"kind": "quota"}
    delay = re.search(r"\bretry[-_ ]after[\"']?\s*[:=]\s*[\"']?(\d{1,6})(?:[ \t]*s(?:ec(?:onds?)?)?)?"
                      r"(?=[ \t]*(?:[\"',;}\r\n]|$))", error, re.I)
    if delay and 0 < int(delay[1]) <= 86400:
        info["retry_after"] = int(delay[1])
    return info


def pause_turn(ctx: Any, run: dict, post: dict, last: dict) -> None:
    """Retry only an explicitly budgeted expired read. Never replay tool approvals."""
    member = post["target"]
    b = run["binding"][member]
    _unchanged(ctx, b)
    if last["head"] != b["head"]:
        raise ValueError("Interrupted checkout changed.")
    b.update(last=last["turn_id"], attempt=last["current_attempt_id"], retry=last["turn_id"])
    if post.get("superseded"):
        transition(run, post, "superseded")
        return
    # One explicitly budgeted retry for a lost read-only turn. Failures,
    # cancellations, quota errors, approvals and writes always require a decision.
    if (run.get("retry_read") and not post.get("attempts") and progress(run)["turns_left"] > 0 and post.get("mode") == "ask"
            and not last["interactions"] and last["state"] in ("failed", "interrupted")
            and last.get("lost_lease")
            and interruption(last)["kind"] == "interrupted"):
        post["attempts"] = [dict(turn=last["turn_id"], at=int(time.time()), kind="lost_lease")]
        for key in ("action_id", "turn_id", "quiet_since", "check_lease"):
            post.pop(key, None)
        transition(run, post, "queued")
        return
    run["pause"] = dict(member=member, number=post["number"], turn=last["turn_id"],
                        at=int(time.time()), **interruption(last))
    transition(run, post, "paused")


def watch(run: dict, members: dict) -> bool:
    """Flag long-running turns once. Never preempt an active provider or approval."""
    now = int(time.time())
    updated = False
    for p in run["posts"]:
        if p["state"] != "running" or p.get("quiet_since"):
            continue
        turn = members[p["target"]]["turns"][-1]
        if turn["state"] == "waiting_input" or any(i["status"] == "pending" for i in turn["interactions"]):
            continue
        start = next(e["at"] for e in reversed(run["timeline"])
                     if e["number"] == p["number"] and e["state"] == "running")
        if now - start >= 120:
            p["quiet_since"] = start
            updated = True
    return updated


def change(ctx: Any, project: str, parent: str, link: dict, run: dict, body: dict) -> tuple[list[str] | None, bool]:
    """Compare-and-swap operator commands under the board and team locks."""
    from zf.web.main_bot_team import _field, team_view

    rid = _request(body)
    receipts = run.setdefault("commands", {})
    if rid in receipts:
        if receipts[rid] != digest_json(body):
            raise ValueError("Command ID already used with other inputs.")
        return None, True
    if (run["phase"] != "pending" or time.time() >= run["expires"] or len(receipts) >= 32
            or body.get("revision") != run.get("revision", 0) or set(link["roster"]) != set(run["binding"])
            or any(p["state"] in ("testing", "reserved") for p in run["posts"])):
        raise ValueError("Refresh the current board before changing it.")
    action = body["action"]
    roster = None
    if action == "swarm_board_revoke":
        if not run.get("test_grant") or body.get("version") != run["test_grant"]["version"]:
            raise ValueError("Refresh the current test scope before revoking.")
    elif action == "swarm_board_change":
        if run.get("pause"):
            raise ValueError("Resolve the paused turn first.")
        goal = redact_text(_field(body, "goal", 600))
        pending = run.get("clarification")
        if pending:
            if body.get("resolution") != pending["version"] or goal == run["goal"]:
                raise ValueError("Answer the current operator question in the revised goal.")
            selected = body.get("affected", [])
            if selected != []:
                owner = rework_author(run)
                if not owner or selected != [owner]:
                    raise ValueError("Only the blocked author can be selected for this decision.")
            _replan(run, goal, selected or run["authors"])
            run["changes"][-1]["resolution"] = run.pop("clarification")
        elif "resolution" in body:
            raise ValueError("The operator question has changed.")
        else:
            _replan(run, goal, body.get("affected", run["authors"]))
    else:
        member = _field(body, "member")
        if member not in run["binding"]:
            raise ValueError("Unknown board member.")
        b = run["binding"][member]
        if action == "swarm_board_model":
            _model(run, member, body.get("model"))
        else:
            paused = run.get("pause") or {}
            if paused.get("member") != member or not paused or paused["turn"] != body.get("turn"):
                raise ValueError("The paused turn changed.")
            _unchanged(ctx, b)
            post = run["posts"][paused["number"] - 1]
            if body.get("replace") is True:
                if member not in run["authors"]:
                    raise ValueError("Only authors can transfer their assignment.")
                taken = {m["name"].casefold() for m in team_view(ctx.state_dir, project, parent)["members"]}
                name = _name(body.get("name"), taken | {s.casefold() for s in run["names"].values()})
                new = "team-" + digest_json([run["id"], rid, member])[7:39]
                roster = [new if m == member else m for m in link["roster"]]
                run["authors"][run["authors"].index(member)] = new
                run["names"][new] = name
                run.setdefault("retired", []).append(member)
                run["binding"][new] = run["binding"].pop(member)
                b.update(last="", attempt="")
                b.pop("retry", None)
                if member in run["scopes"]:
                    run["scopes"][new] = run["scopes"].pop(member)
                run["verified"].pop(member, None)
                _replan(run, run["goal"], [new])
                run["changes"][-1]["replacement"] = {"previous": member, "current": new}
                member = new
            else:
                attempts = post.setdefault("attempts", [])
                if len(attempts) >= 2 or progress(run)["turns_left"] <= 0:
                    raise ValueError("Retry budget exhausted. Replace the author or inspect the board.")
                attempts.append(dict(paused))
                for key in ("model", "action_id", "turn_id", "quiet_since", "check_lease"):
                    post.pop(key, None)
                transition(run, post, "queued")
            if body.get("model"):
                _model(run, member, body["model"])
            run.pop("pause")
    if run.get("test_grant"):
        run["test_grant"]["closed"] = True
    receipts[rid] = digest_json(body)
    return roster, False
