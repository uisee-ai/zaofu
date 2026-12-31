"""Authorized Swarm board runs over durable Team turns and frozen checkpoints."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing, nullcontext
from pathlib import Path
import re
import subprocess
import time
from typing import Any

from fastapi import HTTPException

from zf.core.security.redaction import redact_text
from zf.core.state.locks import FileLock
from zf.runtime.swarm_board import (
    DELIVERIES, MAX_AUTHORS, advance, answer_post, enqueue, progress, prompt, rework_author, transition,
)
from zf.web.agent_runtime_db import connect, digest_json, dumps, loads, transaction, utc_now
from zf.web.chat_checkout import resolve_checkout
from zf.web.main_bot_checkpoint_git import capture_workspace_tree
from zf.web.main_bot_review import _turns, review_diff
from zf.web.main_bot_swarm_candidate import combined_evidence, compose, integration_test, run_combined_check
from zf.web.main_bot_swarm_evidence import check_scope, checked_result, python_findings, request_check, writer_scope
from zf.web.main_bot_swarm import links, validate_link


def boards(state: Path, swarm: str, ident: str = "") -> list[dict]:
    """The caller must resolve an operator-scoped link before reading its boards."""
    with closing(connect(state)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='main_bot_swarm_board'").fetchone():
            return []
        return [loads(row[0], {}) for row in conn.execute(
            "SELECT detail FROM main_bot_swarm_board WHERE swarm=? AND (?='' OR id=?) ORDER BY rowid DESC LIMIT 10",
            (swarm, ident, ident),
        )]


def active_board(state: Path, member: str) -> str:
    """Called under the Team dispatch lock. A member belongs to one live board across operators."""
    with closing(connect(state)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='main_bot_swarm_board'").fetchone():
            return ""
        row = conn.execute("""
            SELECT b.id FROM main_bot_swarm_board b, json_each(b.detail,'$.binding') m
            WHERE json_extract(b.detail,'$.phase')='pending' AND m.key=? LIMIT 1
        """, (member,)).fetchone()
        return row[0] if row else ""


def _save(state: Path, run: dict, *, roster: list[str] | None = None) -> None:
    with transaction(state) as conn:
        if roster is not None:
            if not conn.execute("UPDATE main_bot_swarm SET roster=? WHERE id=? AND archived=''",
                                (dumps(roster), run["swarm"])).rowcount:
                raise ValueError("The Swarm link has changed.")
        conn.execute("""CREATE TABLE IF NOT EXISTS main_bot_swarm_board (
            id TEXT PRIMARY KEY, swarm TEXT NOT NULL, detail TEXT NOT NULL)""")
        conn.execute("""INSERT INTO main_bot_swarm_board VALUES (?,?,?)
            ON CONFLICT(id) DO UPDATE SET detail=excluded.detail WHERE swarm=excluded.swarm""",
                     (run["id"], run["swarm"], dumps(run)))


def _version(run: dict) -> str:
    """Bind human sign-off to the frozen result, including the final review."""
    return digest_json([run["id"], run["goal"], run.get("revision", 0), run["summary"],
                        run["verified"], run["binding"], run["posts"]])


def public_board(run: dict) -> dict:
    view = {k: v for k, v in run.items() if k not in {"binding", "digest", "briefs", "candidate_results", "commands"}}
    from zf.runtime.swarm_quality import final_review, review_history

    if owner := rework_author(run):
        view["rework_author"] = owner
    if decision := final_review(run):
        view["final_review"] = decision

    if run["phase"] in ("reviewed", "summarized") and run["summary"] and run.get("binding"):
        view["version"] = _version(run)
    view["progress"] = progress(run)
    view["review_history"] = review_history(run)
    return view


def _members(ctx: Any, project: str, parent: str, link: dict, run: dict | None = None) -> dict[str, dict]:
    from zf.web.main_bot_team import team_view

    members = {m["id"]: m for m in team_view(ctx.state_dir, project, parent)["members"]
               if m["id"] in link["roster"]}
    fresh = {mid for mid, b in (run or {}).get("binding", {}).items() if not b["last"]}
    if set(members) | fresh != set(link["roster"]) or (run and set(run["binding"]) != set(link["roster"])):
        raise ValueError("The Swarm roster has changed.")
    return members


def _start(ctx: Any, project: str, parent: str, link: dict, body: dict, ident: str, *,
           fresh: dict[str, dict] | None = None) -> dict:
    from zf.web.main_bot_team import _field

    members = fresh or _members(ctx, project, parent, link)
    lite = fresh is not None and body.get("lite") is True
    coordinator = _field(body, "coordinator")
    verifier = "" if lite else _field(body, "verifier")
    leaders = (coordinator,) if lite else (coordinator, verifier)
    if (coordinator == verifier or not 1 <= len(members) - len(leaders) <= MAX_AUTHORS or
            any(members.get(key, {}).get("role") != "review" for key in leaders)):
        raise ValueError("Select distinct read-only coordinator and verifier, and one to six authors.")
    mode = _field(body, "mode")
    if mode not in {"ask", "execute"}:
        raise ValueError("Choose read-only or isolated execution.")
    design = body.get("design", "")
    if design not in ("", "review", "risk") or (design and mode != "ask"):
        raise ValueError("Design review is available only on read-only boards.")
    binding = {}
    writers = {mid for mid, member in members.items() if member["role"] != "review" and mode == "execute"}
    scopes = body.get("scopes", {})
    if not isinstance(scopes, dict) or set(scopes) != writers or (mode == "execute" and not writers):
        raise ValueError("Confirm each writer's file scope and regression.")
    limits = {}
    for mid, member in members.items():
        last = member["turns"][-1] if not fresh else None
        if active_board(ctx.state_dir, mid):
            raise ValueError("A selected member is busy on another board.")
        if last and (last["state"] != "completed" or not last["head"]
                     or body.get("previous", {}).get(mid) != last["turn_id"]):
            raise ValueError("Complete the current turns and refresh before starting.")
        checkout = member["checkout_id"]
        head = last["head"] if last else member["head"]
        cwd = resolve_checkout(ctx.project_root, checkout, expected_head=head)
        write = mid in writers
        if write and (not (cwd / ".git").is_file() or any(
                m["checkout_id"] == checkout and m["id"] != mid for m in members.values())):
            raise ValueError("A writer must have an exclusive linked worktree.")
        tree = capture_workspace_tree(ctx.state_dir, cwd)
        binding[mid] = dict(checkout=checkout, head=head, original=tree, tree=tree,
                            last=last["turn_id"] if last else "", attempt=last["current_attempt_id"] if last else "",
                            role=member["role"], backend=member["backend"], write=write)
        if write:
            limit = binding[mid]["scope"] = writer_scope(ctx.state_dir, cwd, tree, scopes[mid])
            limits[mid] = {"files": limit["files"], "test": limit["test"]["path"]}
    run = dict(id=ident, scopes=limits, swarm=link["id"], digest=digest_json(body), mode=mode,
               goal=redact_text(_field(body, "goal", 600)), created=utc_now(), expires=int(time.time()) + 3600,
               coordinator=coordinator, verifier=verifier, names={k: m["name"] for k, m in members.items()},
               authors=[mid for mid in members if mid not in (coordinator, verifier)], verified={},
               binding=binding, phase="pending", posts=[], reason="", summary="")
    if not isinstance(body.get("retry_read", False), bool):
        raise ValueError("Choose whether to retry an interrupted read.")
    if body.get("retry_read"):
        run["retry_read"] = True
    if not isinstance(body.get("quality", False), bool):
        raise ValueError("Choose whether to require boundary and policy checks.")
    if body.get("quality"):
        run["quality"] = True
    if design:
        run["design"] = design
    if test := integration_test(ctx, binding, body.get("integration_test", "")):
        run["integration"] = test
    with closing(connect(ctx.state_dir)) as db:
        count = 0
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='main_bot_swarm_board'").fetchone():
            # A writer must not invalidate another board's still-live snapshot.
            for saved, in db.execute("SELECT detail FROM main_bot_swarm_board "
                                     "WHERE json_extract(detail,'$.phase')='pending'"):
                other = loads(saved, {})
                if any(prev["checkout"] == cur["checkout"] and (prev["write"] or cur["write"])
                       for prev in other.get("binding", {}).values() for cur in binding.values()):
                    raise ValueError("The checkout is already in use by another board.")
                if {n.casefold() for n in other.get("names", {}).values()} & {n.casefold() for n in run["names"].values()}:
                    match = db.execute("SELECT 1 FROM main_bot_swarm WHERE id=? AND project=? AND parent=?",
                                       (other["swarm"], project, parent)).fetchone()
                    if match:
                        raise ValueError("Choose distinct member names for concurrent boards.")
            count = db.execute("SELECT count(*) FROM main_bot_swarm_board WHERE swarm=?", (link["id"],)).fetchone()[0]
        run["round"] = count + 1
    if lite:
        from zf.runtime.swarm_board import lite_assign
        run["lite"] = True
        lite_assign(run)
    else:
        enqueue(run, "plan", "", coordinator, run["goal"])
    return run


def _freeze(ctx: Any, project: str, run: dict, row: dict, turn: dict) -> None:
    member = row["target"]
    binding = run["binding"][member]
    cwd = resolve_checkout(ctx.project_root, binding["checkout"], expected_head=binding["head"])
    turns = _turns(ctx.state_dir, cwd, project_id=project, thread_id=member, checkout_id=binding["checkout"])
    result = next((r for r in turns if r["turn_id"] == turn["turn_id"]), None)
    if (not result or result["target_head"] != binding["head"] or result["base_tree"] != binding["tree"]
            or not result["target_tree"]):
        raise ValueError("No matching frozen turn or the worktree changed outside this assignment.")
    if row["mode"] == "ask" and result["target_tree"] != binding["tree"]:
        raise ValueError("Read-only turn changed its workspace.")
    if row["mode"] == "execute":
        check_scope(ctx.state_dir, cwd, binding, result["target_tree"])
    binding.update(tree=result["target_tree"], last=turn["turn_id"], attempt=turn["current_attempt_id"])
    row.update(tree=result["target_tree"], head=binding["head"], checkpoint=result["checkpoint_id"])
    row["delivery"] = digest_json([run["id"], member, turn["turn_id"], turn["current_attempt_id"],
                                   row["checkpoint"], row["tree"], row["head"], turn["answer"]])


def _review(ctx: Any, project: str, run: dict, row: dict) -> bool:
    author = row["sender"]
    binding = run["binding"][author]
    work = run["posts"][row["ref"]-1]
    if work["tree"] != binding["tree"]:
        raise ValueError("Author delivery has changed.")
    cwd = resolve_checkout(ctx.project_root, binding["checkout"], expected_head=binding["head"])
    row["version"] = work["delivery"]
    report = "No independent test was run for this read-only review."
    if binding["write"]:
        if not row.get("check"):
            request_check(run, row, binding)
            transition(run, row, "awaiting_check")
            return False
        evidence = checked_result(ctx.state_dir, cwd, project, row)
        if not evidence:
            return False
        row["evidence"] = evidence
        report = f"{evidence['status']} {evidence['path']} {evidence['artifact_ref']}\n{evidence['excerpt']}"
        if evidence["status"] != "passed":
            row["failure"] = report
    diff = review_diff(ctx.state_dir, cwd, base_tree=binding["original"], target_tree=work["tree"])
    if binding["write"]:
        issues = python_findings(cwd, binding["original"], work["tree"], [f["path"] for f in diff["files"]])
        if issues:
            row["quality"] = issues
            report = "Quality gate failed: " + "; ".join(issues)[:480] + "\n" + report
            row["failure"] = report
    row["body"] = (
        f"Version: {work['delivery']}\nAuthor: {run['names'][author]}\nBrief: {run['briefs'][author]}\n"
        f"Result: {work['answer']}\nChanged files: {diff['file_count']}\n"
        f"Diff excerpt: {redact_text(diff['diff'])[:600]}\n"
        f"Independent check: {report}"
    )
    return True


def _validate_proofs(ctx: Any, project: str, run: dict) -> None:
    for post in run["posts"]:
        if post["stage"] == "team_verify":
            if post.get("versions") == run["verified"] and post.get("evidence"):
                if combined_evidence(ctx, project, run, post) != post["evidence"]:
                    raise ValueError("Combined evidence changed before the summary.")
            continue
        if (post.get("verdict") != "pass" or not post.get("check")
                or run["verified"].get(post["sender"]) != post["version"]):
            continue
        b = run["binding"][post["sender"]]
        cwd = resolve_checkout(ctx.project_root, b["checkout"], expected_head=b["head"])
        if checked_result(ctx.state_dir, cwd, project, post) != post["evidence"]:
            raise ValueError("Review evidence changed before the summary.")


def _check_trees(ctx: Any, run: dict, busy: set[str]) -> None:
    checked = {}
    for mid, b in run["binding"].items():
        if mid in busy:
            continue
        key = b["checkout"]
        if key not in checked:
            cwd = resolve_checkout(ctx.project_root, key, expected_head=b["head"])
            checked[key] = capture_workspace_tree(ctx.state_dir, cwd)
        if checked[key] != b["tree"]:
            raise ValueError("The selected worktree no longer matches its frozen result.")


def _accept(ctx: Any, project: str, parent: str, link: dict, run: dict, body: dict) -> dict:
    """Record a receipt under both locks. Never advance a board or apply changes."""
    if (run["phase"] != ("summarized" if run.get("lite") else "reviewed") or not run["summary"] or not run.get("binding") or body.get("confirmed") is not True
            or body.get("version") != _version(run)
            or boards(ctx.state_dir, link["id"])[0]["id"] != run["id"]):
        raise ValueError("Confirm the latest reviewed delivery first.")
    if run.get("acceptance"):
        return {"ok": True, "replayed": True, "board": public_board(run)}
    members = _members(ctx, project, parent, link, run)
    for mid, binding in run["binding"].items():
        last = members[mid]["turns"][-1] if mid in members else {}
        if (last.get("state") != "completed" or last.get("turn_id") != binding["last"]
                or last.get("current_attempt_id") != binding["attempt"] or last.get("active")):
            raise ValueError("Member turn changed. Review a new round before accepting.")
    _check_trees(ctx, run, set())
    _validate_proofs(ctx, project, run)
    run["acceptance"] = {"version": body["version"], "at": utc_now()}
    _save(ctx.state_dir, run)
    return {"ok": True, "board": public_board(run)}


def _step(ctx: Any, project: str, parent: str, subject: str, link: dict, run: dict, dispatch: Callable) -> bool:
    from zf.web.main_bot_team import team_action

    if time.time() >= run["expires"]:
        raise ValueError("Board time budget exhausted.")
    if run["posts"][-1]["state"] == "testing":
        if time.time() > run["posts"][-1]["testing_until"]:
            raise ValueError("Integration result unavailable. Inspect the interrupted test before starting a new board.")
        return False
    from zf.web.main_bot_swarm_control import pause_turn, watch
    if run.get("pause") or run.get("clarification"):
        return False
    members = _members(ctx, project, parent, link, run)
    changed = False
    for mid, m in members.items():
        binding = run["binding"][mid]
        last = m["turns"][-1]
        pending = next((p for p in run["posts"] if p["target"] == mid
                        and p["state"] in ("reserved", "running")), None)
        if pending and last["action_id"] == pending["action_id"]:
            if pending["state"] == "reserved":
                pending["turn_id"] = last["turn_id"]
                transition(run, pending, "running")
                changed = True
            if last["turn_id"] != pending["turn_id"]:
                raise ValueError("The member turn changed outside the board.")
            if last["active"]:
                # A quick Web restart can precede lease expiry. Reconcile only this exact turn.
                if pending.get("check_lease") or run.get("retry_read"):
                    from zf.web.agent_turn_store import AgentTurnStore

                    AgentTurnStore(ctx.state_dir).reconcile_expired(board_turn_id=last["turn_id"])
                continue
            if last["state"] != "completed":
                pause_turn(ctx, run, pending, last)
                if run.get("pause"):
                    return True
                changed = True
                continue
            _freeze(ctx, project, run, pending, last)
            pending["window"] = [last["created"], last["updated_at"]]
            if pending.get("superseded"):
                transition(run, pending, "superseded")
            else:
                answer_post(run, pending, last["answer"])
            if run["phase"] == "blocked" or run.get("clarification"):
                return True
            changed = True
        elif (pending and pending["state"] == "running" or last["turn_id"] != binding["last"]
              or last["current_attempt_id"] != binding["attempt"] or last["active"]):
            raise ValueError("Member turn changed outside this board.")
    # Active authors keep their isolated checkout until _freeze. Other members
    # may proceed on their own snapshots, including while a test needs approval.
    busy = {p["target"] for p in run["posts"] if p["state"] == "running"}
    if not changed and busy and not any(
            p["state"] in ("reserved", "queued", "awaiting_check") and p["target"] not in busy
            for p in run["posts"]):
        return watch(run, members)
    _check_trees(ctx, run, busy)
    if run["phase"] == "reviewed" or len(run["verified"]) == len(run["authors"]):
        _validate_proofs(ctx, project, run)
    if run["phase"] in ("reviewed", "summarized"):
        from zf.web.main_bot_swarm_usage import record_usage

        record_usage(ctx, project, run)
        return True
    advance(run)
    for post in run["posts"]:
        mid = post["target"]
        if post["state"] not in {"queued", "reserved", "awaiting_check"} or mid in busy:
            continue
        b = run["binding"][mid]
        rid = f"{run['id']}-{post['number']}"
        if post.get("attempts"):
            rid += f"-retry-{len(post['attempts'])}"
        if post["state"] != "reserved":
            if post["stage"] == "verify":
                fresh = post["state"] == "queued"
                if not _review(ctx, project, run, post):
                    changed |= fresh
                    continue
            if post["stage"] == "team_verify":
                if not post.get("check"):
                    post["check"] = compose(ctx, run, post)
                    post["version"] = post["check"]["version"]
                    transition(run, post, "awaiting_check")
                    return True
                if post["state"] == "awaiting_check":
                    return changed
                evidence = post["evidence"] = combined_evidence(ctx, project, run, post)
                contributions = []
                for author in run["scopes"]:
                    work = next(p for p in run["posts"] if p.get("delivery") == post["versions"][author])
                    files = ", ".join(run["scopes"][author]["files"])
                    contributions.append(f"{run['names'][author]} #{work['number']} {files[:110]}: {work['answer'][:115]}")
                post["body"] = (
                    f"Version: {post['version']}\nCombined tree: {post['check']['tree']}\n"
                    f"Independent check: {evidence['status']} {evidence['path']} {evidence['artifact_ref']}\n"
                    + evidence["excerpt"] + "\nWriters:\n" + "\n".join(contributions)
                )
            if post["stage"] == "coordinate":
                # An offer may wait behind a different intervention. Freeze fresh
                # counters at reservation so a replay uses the same projection.
                post["progress"] = dict(progress(run), seconds_left=max(0, run["expires"] - int(time.time())))
            if model := run.get("models", {}).get(mid):
                post["model"] = model
            write = b["write"] and post["stage"] in DELIVERIES
            transition(run, post, "reserved")
            post.update(mode="execute" if write else "ask",
                        action_id=digest_json([project, parent, subject, rid, "swarm"]))
            _save(ctx.state_dir, run)
        body = dict(action="swarm_message", swarm=link["id"], channel=link["channel"], topic=link["topic"],
                    member=mid, previous=b["last"], checkout_id=b["checkout"], request_id=rid,
                    mode=post["mode"], message=prompt(run, post))
        if post.get("model"):
            body["model"] = post["model"]
        seat = None if b["last"] else dict(name=run["names"][mid], role=b["role"], head=b["head"],
                                          checkout_id=b["checkout"], backend=b["backend"])
        outcome = team_action(ctx, project, parent, body, dispatch, subject=subject, internal=True,
                              board_run=run["id"], seat=seat, retry=b.get("retry") == b["last"])
        if not outcome.get("ok") or outcome.get("action_id") != post["action_id"]:
            raise ValueError("Board dispatch was not confirmed.")
        post["turn_id"] = outcome["turn_id"]
        transition(run, post, "running")
        busy.add(mid)
        changed = True
    return changed


def board_action(ctx: Any, project: str, parent: str, subject: str, body: dict,
                 dispatch: Callable, *, internal: bool) -> dict:
    from zf.web.main_bot_team import _field

    state = ctx.state_dir
    action = body["action"]
    from zf.web.main_bot_swarm_control import CONTROLS, change
    accept = action == "swarm_board_accept"
    if not accept and action not in CONTROLS and action not in {"swarm_board_start", "swarm_board_stop", "swarm_board_resume", "swarm_board_tick", "swarm_board_check"}:
        raise HTTPException(400, "Invalid board action.")
    if action == "swarm_board_tick" and not internal:
        raise HTTPException(403, "Only the authorized background runner can advance the board.")
    start = action == "swarm_board_start"
    # Serialize roster reservation against archive and manual Team commands. A tick
    # acquires the dispatch lock in team_action, after taking the board lock.
    reservation = FileLock(state / "locks" / "team-dispatch.lock", timeout_seconds=8) if start or accept or action in CONTROLS else nullcontext()
    with FileLock(state / "locks" / "swarm-board.lock", timeout_seconds=12), reservation:
        link = next((s for s in links(state, project, subject, parent=parent)
                     if s["id"] == body.get("swarm") and s["channel"] == body.get("channel")
                     and s["topic"] == body.get("topic") and not s["archived"]), None)
        if not link:
            raise HTTPException(409, "Swarm link changed. Refresh the topic.")
        if action != "swarm_board_stop":
            validate_link(state, link)
        ident = _field(body, "request_id" if start else "id")
        if start:
            if not re.fullmatch(r"[\w-]{1,128}", ident):
                raise ValueError("Invalid board request ID.")
            ident = "board-" + digest_json([link["id"], ident])[7:39]
        current = boards(state, link["id"], ident)
        if action in ("swarm_board_start", "swarm_board_resume") and body.get("confirmed") is not True:
            raise ValueError("Confirm the roster, shared goal, execution mode and background dispatch.")
        if start and current:
            if current[0]["digest"] != digest_json(body):
                raise ValueError("Request ID already used with other inputs.")
            return {"ok": True, "replayed": True, "board": public_board(current[0])}
        if start:
            if (not isinstance(body.get("previous"), dict)
                    or any(b["phase"] == "pending" for b in boards(state, link["id"]))):
                raise ValueError("Refresh the roster or finish the active board first.")
            run = _start(ctx, project, parent, link, body, ident)
        else:
            if not current:
                raise HTTPException(404, "Board not found.")
            run = current[0]
            if accept:
                return _accept(ctx, project, parent, link, run, body)
            if action in CONTROLS:
                roster, replay = change(ctx, project, parent, link, run, body)
                if not replay:
                    _save(state, run, roster=roster)
                return {"ok": True, "board": public_board(run), "replayed": replay}
            if action == "swarm_board_tick" and run.get("test_grant"):
                from zf.web.main_bot_swarm_consent import reserve

                already_closed = run["test_grant"].get("closed")
                if authorized := reserve(run):
                    _check_trees(ctx, run, {p["target"] for p in run["posts"] if p["state"] == "running"})
                    post = authorized
                    if post["stage"] == "team_verify":
                        action = "swarm_board_check"
                        body = dict(check=post["check"], confirmed=True)
                    else:
                        action = "authorized_regression"
                elif not already_closed and run["test_grant"].get("closed"):
                    _save(state, run)
            if action == "swarm_board_check":
                check = body.get("check")
                if not isinstance(check, dict) or body.get("confirmed") is not True:
                    raise ValueError("Confirm the exact combined tree and command.")
                post = next((p for p in run["posts"] if p["stage"] == "team_verify"
                             and p.get("check") == check), None)
                if not post:
                    raise ValueError("Unknown or changed candidate.")
                if post["state"] == "testing" or check["request_id"] in run.get("candidate_results", {}):
                    return {"ok": True, "replayed": True, "board": public_board(run)}
                if (run["phase"] != "pending" or run.get("pause") or run.get("clarification")
                        or post["state"] != "awaiting_check"
                        or time.time() >= run["expires"] or compose(ctx, run, post) != check):
                    raise ValueError("Candidate approval is no longer current.")
                _validate_proofs(ctx, project, run)
                post["testing_until"] = int(time.time()) + 180
                transition(run, post, "testing")
            elif run["phase"] != "pending":
                return {"ok": True, "board": public_board(run)}
            elif action == "swarm_board_stop":
                run.update(phase="stopped", reason="Further dispatch stopped. Active turns remain in Subagents.")
            elif action == "swarm_board_resume":
                if run.get("test_grant"):
                    run["test_grant"]["closed"] = True
                for post in run["posts"]:
                    if post["state"] in ("reserved", "running"):
                        post["check_lease"] = True
            elif action == "swarm_board_tick":
                try:
                    if not _step(ctx, project, parent, subject, link, run, dispatch):
                        return {"ok": True, "board": public_board(run)}
                except (HTTPException, ValueError, RuntimeError, TimeoutError) as exc:
                    reason = str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
                    run.update(phase="blocked", summary="", reason=redact_text(reason)[:400])
        if run["phase"] in ("blocked", "stopped"):
            for post in run["posts"]:
                if post["state"] != "answered":
                    transition(run, post, "detached" if post.get("turn_id") else "cancelled")
        _save(state, run)
        if action not in ("swarm_board_check", "authorized_regression"):
            return {"ok": True, "board": public_board(run)}

    # Never hold the global dispatch or board lock while running user code.
    if action == "authorized_regression":
        from zf.web.main_bot_review_checks import run_review_check

        run_review_check(state, ctx.project_root, project_id=project, thread_id=post["sender"],
                         body=dict(post["check"], confirmed=True))
        return {"ok": True, "board": public_board(run)}

    try:
        result = run_combined_check(ctx, project, run, post)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        result = None
    with FileLock(state / "locks" / "swarm-board.lock", timeout_seconds=12):
        current = boards(state, link["id"], ident)[0]
        check_post = current["posts"][post["number"] - 1]
        if current["phase"] == "pending" and check_post["state"] == "testing" and check_post["check"] == check:
            if result is None:
                current.update(phase="blocked", reason="The isolated candidate could not be tested safely.")
                transition(current, check_post, "cancelled")
            else:
                current.setdefault("candidate_results", {})[check["request_id"]] = result
                transition(current, check_post, "queued")
            _save(state, current)
        return {"ok": True, "board": public_board(current)}
