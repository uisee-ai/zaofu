"""Bounded attempts driven by authenticated ticks, each requiring its own patch approval."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import time

from fastapi import HTTPException

from zf.core.security.redaction import redact_text
from zf.core.state.locks import FileLock
from zf.web.agent_artifact_store import AgentArtifactStore
from zf.web.agent_runtime_db import connect, digest_json, dumps, loads, transaction, utc_now
from zf.web.agent_turn_store import AgentTurnStore
from zf.web.browser_report import render_report
from zf.web.browser_runner import FILES, JOURNEY, PERSIST, SCENARIOS, valid_proof
from zf.web.chat_checkout import resolve_checkout
from zf.web.main_bot_browser import operate, snapshot
from zf.web.main_bot_helpers import stop_bound_turn, stop_helpers
from zf.web.main_bot_memory import MainBotMemoryStore

ACTIVE = ("repair", "regression")


def goals(state, project, parent, subject, ident=""):
    scope = digest_json([project, parent, subject])
    with closing(connect(state)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='main_bot_delivery'").fetchone():
            return []
        return [loads(row[0], {}) for row in conn.execute(
            "SELECT detail FROM main_bot_delivery WHERE scope=? AND (?='' OR id=?) ORDER BY rowid DESC",
            (scope, ident, ident),
        )]


def _save(state, goal):
    with transaction(state) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS main_bot_delivery (
            id TEXT PRIMARY KEY, scope TEXT NOT NULL, detail TEXT NOT NULL)""")
        conn.execute("""INSERT INTO main_bot_delivery VALUES(?,?,?)
            ON CONFLICT(id) DO UPDATE SET detail=excluded.detail WHERE scope=excluded.scope""",
            (goal["id"], goal["scope"], dumps(goal)))


def _failure(run):
    if run.get("binding", {}).get("scenario") == JOURNEY:
        raise ValueError("Custom journeys are verification-only.")
    if run.get("status") == "failed" and run.get("digest"):
        for attempt in run.get("attempts", []):
            for step in attempt.get("steps", []):
                if step.get("ok") is False and step.get("op") in SCENARIOS[run["binding"]["scenario"]] and step.get("png"):
                    return step["op"]
    raise ValueError("A verified failed board assertion is required.")


def _passed(run, binding):
    attempts = run.get("attempts", [])
    last = attempts[-1] if attempts else {}
    return (run.get("digest") and not run.get("stale") and run["binding"] == binding
            and run["status"] in ("passed", "fallback") and len(attempts) >= 2
            and attempts[-2]["status"] == "passed" and last.get("status") == "passed"
            and last.get("mode") == "independent" and last.get("engine") == "playwright"
            and all(valid_proof(binding["scenario"], a.get("steps", [])) for a in attempts[-2:]))


def _report(ctx, project, goal):
    item, data = AgentArtifactStore(ctx.state_dir).read(
        goal["report"], principal="delivery", project_id=project,
    )
    if item["digest"] != goal["report_digest"]:
        raise ValueError("Invalid delivery artifact.")
    return data.decode()


def _validate(ctx, project, parent, subject, goal, view):
    before, after = (operate(ctx, project, parent, subject, {"action": "read", "id": goal[k]})
                     for k in ("source", "replay"))
    _failure(before)
    if (before["digest"] != goal["source_digest"] or before["binding"]["tree"] != view["base_tree"]
            or view["target_tree"] != goal["target"]["tree"] or view["target_head"] != goal["target"]["head"]
            or view["version"] != goal["version"] or view["stale"] or not view["latest"]
            or not _passed(after, goal["target"])):
        raise ValueError("Regression evidence is missing, changed or incomplete.")
    return before, after


def gate(ctx, project, parent, subject, member, turn, view):
    """Recheck both receipts and the frozen artifact even on a direct accept request."""
    ident = member["turns"][0]["area"][5:]
    found = goals(ctx.state_dir, project, parent, subject, ident)
    goal = found[0] if found else {}
    view["delivery"] = {"phase": goal.get("phase", "unavailable"), "verified": False}
    valid = False
    if (goal.get("phase") == "ready" and goal.get("member") == member["id"]
            and goal.get("turn") == turn["turn_id"] and goal.get("attempt") == turn["current_attempt_id"]):
        try:
            _, after = _validate(ctx, project, parent, subject, goal, view)
            _report(ctx, project, goal)
            valid = after["digest"] == goal["replay_digest"]
            view["delivery"].update(verified=valid, digest=goal["replay_digest"], replay=goal["replay"])
        except (ValueError, RuntimeError, KeyError, OSError, PermissionError):
            pass
    view["can_accept"] &= valid


def _start(ctx, project, parent, subject, body, dispatch, ident, scope, previous=None):
    from zf.web.main_bot_team import _field, team_action

    source = operate(ctx, project, parent, subject, {"action": "read", "id": _field(body, "source")})
    rounds = body.get("rounds", 1)
    if type(rounds) is not int or not 1 <= rounds <= 3 or type(body.get("background", False)) is not bool:
        raise ValueError("Choose one to three repair attempts.")
    failure = _failure(source)
    if (body.get("confirmed") is not True or source["stale"] or source["digest"] != body.get("digest")
            or source["checkout_id"] != body.get("checkout_id")):
        raise ValueError("Review the current checkout, failure and repair scope first.")
    note = _field(body, "brief", 1500)
    if note != redact_text(note):
        raise ValueError("Remove sensitive information before dispatch.")
    binding = source["binding"]
    criteria = ("Preserve the same ticket across refresh. Mark it done and persist the edit after reload."
                if binding["scenario"] == PERSIST else "Expected counts 2, 1, 2, 2. Clear must reset both filters.")
    history = []
    if previous:
        history = previous.get("history", []) + [{k: previous[k] for k in (
            "turn", "member", "source", "source_digest", "replay", "attempt", "version")}]
    suffix = f"-{len(history) + 1}" if history else ""
    work = dict(action="dispatch", role="develop", name="Fix · " + ident[:8] + suffix, head=binding["head"],
                checkout_id=binding["checkout_id"], backend=binding["backend"], request_id="repair-" + ident + suffix,
                message=f"{note}\nIssue board check failed at {failure}. {criteria} "
                        "Only patch the board source files. "
                        "Use the native editor with human approval. Do not run tests, network or Git. "
                        "A separate runner will verify this delivery. Stop if declined.")
    result = team_action(ctx, project, parent, work, dispatch, base_tree=binding["tree"], goal_id=ident)
    if not result.get("ok"):
        raise ValueError("Repair dispatch was not confirmed. Inspect Team.")
    turn = AgentTurnStore(ctx.state_dir).get(result["turn_id"])
    return dict(id=ident, scope=scope, attempt=turn["current_attempt_id"], source=source["id"], source_digest=source["digest"], brief=note,
                checkout_id=binding["checkout_id"], backend=binding["backend"], created=utc_now(),
                expires=previous["expires"] if previous else time.time() + 1800, rounds=rounds, history=history,
                background=body.get("background", False), phase="repair", paused=False, member=result["member"],
                turn=result["turn_id"], binding=binding)


def _approvals(turn, cwd, files):
    """Only count this attempt's approved native edits, never a shell or a title alone."""
    required = {f["path"] for f in files}
    approvals = []
    for item in turn["interactions"]:
        request = item["request"]
        if (item["status"] != "answered" or item["attempt_id"] != turn["current_attempt_id"]
                or (item.get("response") or {}).get("decision") not in {"allow_once", "allow_session", "allow"}):
            continue
        data = request.get("input")
        if not isinstance(data, dict):
            continue
        if request.get("tool") == "apply_patch":
            targets = data.get("changes")
        elif data.get("kind") == "edit":
            targets = data.get("locations")
        else:
            continue
        if not isinstance(targets, list):
            continue
        for entry in targets:
            name = entry.get("path") if isinstance(entry, dict) else None
            if isinstance(name, str) and (cwd / name).parent == cwd and Path(name).name in required:
                required.remove(Path(name).name)
                if item not in approvals:
                    approvals.append(item)
    return [] if required else approvals


def _advance(ctx, project, parent, subject, goal, dispatch):
    from zf.web.main_bot_team import team_view, walkthrough

    member = next((m for m in team_view(ctx.state_dir, project, parent)["members"] if m["id"] == goal["member"]), None)
    if not member or (turn := member["turns"][-1])["turn_id"] != goal["turn"]:
        raise ValueError("Repair member or version changed.")
    if turn["current_attempt_id"] != goal["attempt"]:
        raise ValueError("Repair attempt changed.")
    if turn["active"]:
        return
    if turn["state"] != "completed":
        goal.update(phase="blocked", reason="No completed repair with an approved edit.")
        return
    if goal["phase"] == "regression":
        replay = operate(ctx, project, parent, subject, {"action": "read", "id": goal["replay"]})
        if replay["status"] in ("running", "stopping"):
            return
    view = walkthrough(ctx, project, parent, goal["turn"], subject=subject)
    if (not view["can_review"] or view["base_tree"] != goal["binding"]["tree"] or not view["file_count"]
            or view["truncated"] or any(f["path"] not in FILES or f["binary"] for f in view["files"])):
        raise ValueError("Changed worktree, no patch or changes outside board files.")
    cwd = resolve_checkout(ctx.project_root, goal["checkout_id"])
    approvals = _approvals(turn, cwd, view["files"])
    if not approvals:
        raise ValueError("Missing approved edits for one or more changed files.")
    if goal["phase"] == "repair":
        binding = snapshot(ctx, goal["checkout_id"], goal["backend"], goal["binding"]["scenario"])[0]
        if (binding != {**goal["binding"], "tree": view["target_tree"], "source": binding["source"]}
                or binding["source"] == goal["binding"]["source"] or binding["head"] != view["target_head"]):
            raise ValueError("Repair must keep the reviewed checkout, HEAD and policy.")
        replay = operate(ctx, project, parent, subject, dict(
            action="start", confirmed=True, binding=binding, scenario=binding["scenario"], checkout_id=goal["checkout_id"],
            backend=goal["backend"], request_id="replay-" + goal["id"],
        ))
        goal.update(phase="regression", replay=replay["id"], target=binding, version=view["version"],
                    attempt=turn["current_attempt_id"])
        return
    if replay["status"] == "failed" and len(goal.get("history", [])) + 1 < goal.get("rounds", 1):
        _failure(replay)
        if (replay["binding"] != goal["target"] or view["version"] != goal["version"]
                or time.time() >= goal["expires"] or any(
                    (i.get("response") or {}).get("decision") in ("deny", "reject", "decline")
                    for i in turn["interactions"])):
            raise ValueError("Repair scope changed, declined or expired.")
        next_goal = _start(ctx, project, parent, subject, dict(
            confirmed=True, source=replay["id"], digest=replay["digest"], brief=goal["brief"],
            checkout_id=goal["checkout_id"], rounds=goal["rounds"], background=goal["background"],
        ), dispatch, goal["id"], goal["scope"], previous=goal)
        goal.clear()
        goal.update(next_goal)
        return
    before, after = _validate(ctx, project, parent, subject, goal, view)
    html = render_report(after, before=before, summary={
        "验收范围": goal["brief"], "此前未通过的回合": "\n".join(
            f"{h['turn']} · {h['replay']}" for h in goal.get("history", [])) or "无", "工作树": member["branch"], "开发回合": goal["turn"], "版本": view["version"],
        "编辑审批": "\n".join(f"{i['interaction_id']} · {i['response']['decision']} · {i['request_digest']}"
                           for i in approvals),
        "开发回执": turn["answer"], "改动": redact_text("\n".join(row["text"] for row in view["rows"])),
        "验证边界": "仅验证所选工单场景的合成数据。未合并或发布。回退前需核对工作树占用和变更。",
    })
    item, _ = AgentArtifactStore(ctx.state_dir).capture_bytes(
        project_id=project, logical_name=f"delivery/{goal['id']}.html", producer={"agent_id": "delivery"},
        lineage={"turn_id": goal["turn"], "version": view["version"], "replay": after["digest"]},
        media_type="text/html", data=html.encode(),
    )
    goal.update(phase="ready", report=item["version_id"], report_digest=item["digest"], replay_digest=after["digest"])


def operate_goal(ctx, project, parent, subject, body, dispatch):
    from zf.web.main_bot_team import _field

    state = ctx.state_dir
    action = body["action"]
    scope = digest_json([project, parent, subject])
    start = action == "delivery_start"
    ident = digest_json([scope, _field(body, "source")]).split(":")[1] if start else _field(body, "id")
    with FileLock(state / "locks" / f"delivery-{scope.split(':')[1]}.lock", timeout_seconds=15):
        found = goals(state, project, parent, subject, ident)
        if not found:
            if not start:
                raise ValueError("Unknown delivery.")
            for prior in goals(state, project, parent, subject):
                if prior["source"] == body["source"] or any(h["source"] == body["source"] for h in prior.get("history", [])):
                    raise ValueError("Already included in a repair.")
                if prior.get("replay") == body["source"] and prior["phase"] in ACTIVE:
                    raise ValueError("Finish the current goal first.")
            goal = _start(ctx, project, parent, subject, body, dispatch, ident, scope)
            _save(state, goal)
        else:
            goal = found[0]
            if body.get("checkout_id") != goal["checkout_id"]:
                raise ValueError("Delivery checkout mismatch.")
            if start:
                original = (goal.get("history") or [goal])[0]
                if (_field(body, "brief", 1500) != goal["brief"] or body.get("digest") != original["source_digest"]
                        or body.get("rounds", 1) != goal.get("rounds", 1)
                        or body.get("background", False) != goal.get("background", False)
                        or body.get("confirmed") is not True):
                    raise ValueError("This failure already has a repair.")
            elif action == "delivery_report" and goal["phase"] == "ready":
                return {"html": _report(ctx, project, goal)}
            elif action not in {"delivery_pause", "delivery_resume", "delivery_stop", "delivery_tick"}:
                raise ValueError("Unknown delivery action or report unavailable.")
            elif goal["phase"] in ACTIVE:
                if time.time() >= goal["expires"] or action == "delivery_stop":
                    if goal["phase"] == "repair":
                        stopped = stop_bound_turn(state, project, goal["turn"], goal["attempt"])
                        if stopped["state"] == "cancelled":
                            stopped["helpers"] = stop_helpers(state, project, goal["turn"], goal["attempt"])
                        goal["stop_receipt"] = stopped
                    if goal.get("replay"):
                        operate(ctx, project, parent, subject, {"action": "stop", "id": goal["replay"]})
                    goal.update(phase="stopped" if action == "delivery_stop" else "expired", paused=False)
                elif action in {"delivery_pause", "delivery_resume"}:
                    goal["paused"] = action == "delivery_pause"
                elif not goal["paused"]:
                    prior = dict(goal)
                    try:
                        _advance(ctx, project, parent, subject, goal, dispatch)
                    except (ValueError, HTTPException, RuntimeError, OSError) as exc:
                        goal.update(phase="blocked", reason=redact_text(str(exc))[:240])
                    if goal == prior:
                        return {"ok": True, "goal": goal}
                elif action == "delivery_tick":
                    return {"ok": True, "goal": goal}
                _save(state, goal)
    return {"ok": True, "goal": goal}


def learn(ctx, project, parent, body):
    from zf.web.main_bot_team import _field, team_view

    note = _field(body, "note", 400)
    if body.get("confirmed") is not True or note != redact_text(note) or len(note.splitlines()) != 1:
        raise ValueError("Confirm a single, non-sensitive memory line.")
    member = next((m for m in team_view(ctx.state_dir, project, parent)["members"]
                   if m["id"] == body.get("member")), None)
    receipt = member["turns"][-1].get("acceptance") if member else None
    if not receipt or receipt["id"] != body.get("acceptance") or receipt["version"] != body.get("version"):
        raise ValueError("Select the latest accepted delivery.")
    return MainBotMemoryStore(ctx.state_dir).append_lesson(note, receipt["id"])
