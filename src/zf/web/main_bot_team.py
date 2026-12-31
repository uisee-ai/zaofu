"""Parent-owned WebChat members and operator review of frozen turn outputs."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from contextvars import Context
from html import escape
from html.parser import HTMLParser
from pathlib import Path
import re
import sqlite3
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from zf.core.security.redaction import redact_text
from zf.core.state.locks import FileLock
from zf.web.agent_conversation_store import AgentConversationStore
from zf.web.main_bot_agenda import AgendaRunner, agenda, assist, schedule
from zf.web.main_bot_providers import require_provider
from zf.web.main_bot_delivery_binding import verified_delivery
from zf.web.main_bot_delivery import gate, goals, learn, operate_goal
from zf.web.local_login import current_grant
from zf.web.main_bot_handoff import browser_scope
from zf.web.main_bot_helpers import attach_helpers, relation
from zf.web.agent_runtime_db import connect, digest_json, dumps, loads, transaction, utc_now
from zf.web.agent_turn_contract import TURN_TERMINAL_STATES, decode_runtime_row
from zf.web.chat_checkout import checkout_catalog, resolve_checkout
from zf.web.main_bot_checkpoint_git import git_output
from zf.web.main_bot_review import _turn_change_counts, _turns, review_view
from zf.web.main_bot_swarm import bind, channel_teams, continuation, links
from zf.web.main_bot_swarm_board import active_board, board_action
from zf.web.main_bot_threads import MainBotThreadMetaStore
from zf.web.projections.request_util import _request_json
from zf.web.webchat_runtime import durable_webchat_enabled


def _installed(conn: sqlite3.Connection) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name='main_bot_team'").fetchone())


def _install(conn: sqlite3.Connection) -> None:
    # Store references and small decision receipts only. WebChat owns prompts,
    # output, process lifecycle and tool approvals.
    conn.execute("""CREATE TABLE IF NOT EXISTS main_bot_team (
        action_id TEXT PRIMARY KEY, digest TEXT NOT NULL, project_id TEXT NOT NULL,
        parent TEXT NOT NULL, member TEXT NOT NULL, name TEXT NOT NULL, role TEXT NOT NULL,
        checkout_id TEXT NOT NULL, branch TEXT NOT NULL, turn_id TEXT NOT NULL UNIQUE,
        previous TEXT NOT NULL, action TEXT NOT NULL, area TEXT NOT NULL, created TEXT NOT NULL
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS team_parent ON main_bot_team(project_id, parent)")


def team_parents(state: Path, project: str) -> dict[str, str]:
    with closing(connect(state)) as conn:
        if not _installed(conn):
            return {}
        return dict(conn.execute("""
            SELECT a.turn_id, a.parent FROM main_bot_team a JOIN webchat_turn t
            ON t.turn_id=a.turn_id AND t.project_id=a.project_id AND t.thread_id=a.member
            WHERE a.project_id=?
        """, (project,)))


def _file_counts(conn, state: Path, root: Path, project: str, parent: str, turns: dict) -> None:
    """Count net changes across frozen attempts, never infer edits from approval or prose."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='main_bot_turn_result'").fetchone():
        return
    pairs = {}
    for row in conn.execute("""
        SELECT c.turn_id, c.tree_sha, r.target_tree FROM main_bot_team a
        JOIN main_bot_checkpoint c ON c.turn_id=a.turn_id AND c.project_id=a.project_id AND c.thread_id=a.member
        JOIN main_bot_checkpoint_checkout b ON b.checkpoint_id=c.checkpoint_id AND b.checkout_id=a.checkout_id
        LEFT JOIN main_bot_turn_result r ON r.checkpoint_id=c.checkpoint_id
        WHERE a.parent=? AND a.project_id=? ORDER BY c.created_at, c.rowid
    """, (parent, project)):
        tid = row["turn_id"]
        if tid in turns and not turns[tid]["active"]:
            pair = pairs.setdefault(tid, {"base_tree": row["tree_sha"]})
            pair["target_tree"] = row["target_tree"]
    frozen = [p for p in pairs.values() if p["base_tree"] and p["target_tree"]]
    counts = _turn_change_counts(state, root, frozen)
    for tid, pair in pairs.items():
        start, end = pair["base_tree"], pair["target_tree"]
        if start and end:
            turns[tid]["changed_files"] = 0 if start == end else counts.get(f"{start} {end}", {}).get("files")


def team_view(state: Path, project: str, parent: str, root: Path | None = None) -> dict[str, Any]:
    members: dict[str, Any] = {}
    with closing(connect(state)) as conn:
        if not _installed(conn):
            return {"members": []}
        rows = conn.execute("""
            SELECT a.*, t.state, t.current_attempt_id, t.backend, t.updated_at, t.terminal_reason,
                t.request_json, (SELECT preview FROM webchat_part p WHERE p.turn_id=t.turn_id
                    AND p.kind='final_text' ORDER BY seq DESC LIMIT 1) AS answer
            FROM main_bot_team a LEFT JOIN webchat_turn t ON t.turn_id=a.turn_id
                AND t.thread_id=a.member AND t.project_id=a.project_id
            WHERE a.parent=? AND a.project_id=? ORDER BY a.rowid
        """, (parent, project))
        by_turn: dict[str, Any] = {}
        for row in rows:
            if row["action"] == "accept":
                if row["previous"] in by_turn:
                    by_turn[row["previous"]]["acceptance"] = {
                        "id": row["action_id"], "at": row["created"], "version": row["area"],
                    }
                continue
            if not row["state"]:
                continue
            key = row["member"]
            member = members.setdefault(key, {
                "id": key, "name": row["name"], "role": row["role"], "backend": row["backend"],
                "checkout_id": row["checkout_id"], "branch": row["branch"], "turns": [],
            })
            payload = loads(row["request_json"], {}).get("payload", {})
            turn = {k: row[k] for k in ("turn_id", "state", "action", "previous", "area", "created",
                                        "current_attempt_id", "updated_at", "action_id")}
            turn.update(lost_lease=row["terminal_reason"] == "lost_owner_lease_expired",
                        head=payload.get("checkout_head", ""), purpose=payload.get("team_purpose", ""),
                        message=redact_text(str(payload.get("team_message", "")))[:4000],
                        answer=redact_text(row["answer"] or row["terminal_reason"] or "")[:2500],
                        active=row["state"] not in TURN_TERMINAL_STATES, interactions=[])
            # Classify the durable terminal reason, never text quoted in a member reply.
            if (row["state"] == "failed" and row["backend"] == "codex-headless"
                    and (row["terminal_reason"] or "").startswith((
                        "Codex sandbox unsupported for sandbox=", "Unsupported Codex sandbox configuration:",
                    ))):
                turn["failure_class"] = "sandbox_unsupported"
            by_turn[row["turn_id"]] = turn
            member["turns"].append(turn)
        for item in conn.execute("""
            SELECT i.* FROM main_bot_team a JOIN webchat_interaction i ON i.turn_id=a.turn_id
            WHERE a.parent=? AND a.project_id=? ORDER BY i.created_at
        """, (parent, project)):
            if item["turn_id"] in by_turn:
                by_turn[item["turn_id"]]["interactions"].append(decode_runtime_row(item))
        if root is not None:
            _file_counts(conn, state, root, project, parent, by_turn)
        attach_helpers(conn, project, parent, by_turn)
    return {"members": list(members.values())}


class _StaticPage(HTMLParser):
    """Render text, layout and inline styles without loading URLs or running application code."""

    elements = frozenset(("style main article header footer form section aside div span h1 h2 h3 h4 p "
                          "ul ol li strong b em input label select option textarea button br table th tr td").split())

    def __init__(self) -> None:
        super().__init__()
        self.parts = ["""<!doctype html><meta http-equiv="Content-Security-Policy"
            content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">"""]
        self.skip = False
        self.css = False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in ("script", "title"):
            self.skip = True
        if tag in self.elements and not self.skip:
            self.css = tag == "style"
            kept = "".join(f' {k}="{escape(v or "")}"' for k, v in attrs
                           if k in {"class", "id", "style", "type", "placeholder"})
            self.parts.append(f"<{tag}{kept}>")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "title"):
            self.skip = False
        if tag in self.elements and not self.skip:
            self.parts.append(f"</{tag}>")
            self.css = False

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.parts.append(data.replace("<", " ") if self.css else escape(data))


def _preview(cwd: Path, tree: str) -> str:
    # Never read a live file, symlink or arbitrary client-supplied path.
    row = git_output(cwd, "ls-tree", "-l", tree, "--", "index.html")
    if not row.startswith("100") or int(row.split()[3]) > 128_000:
        return ""
    parser = _StaticPage()
    parser.feed(redact_text(git_output(cwd, "cat-file", "blob", row.split()[2])))
    parser.close()
    return "".join(parser.parts)


def walkthrough(ctx: Any, project: str, parent: str, turn_id: str, *, subject: str = "") -> dict[str, Any]:
    for member in team_view(ctx.state_dir, project, parent)["members"]:
        history = member["turns"]
        turn = next((t for t in history if t["turn_id"] == turn_id), None)
        if not turn or turn["state"] != "completed":
            continue
        cwd = resolve_checkout(ctx.project_root, member["checkout_id"])
        scope = dict(project_id=project, thread_id=member["id"], checkout_id=member["checkout_id"])
        frozen = next((t for t in _turns(ctx.state_dir, cwd, **scope) if t["turn_id"] == turn_id), None)
        if not frozen:
            raise HTTPException(409, "No frozen result for this turn. Review unavailable.")
        diff = review_view(ctx.state_dir, cwd, checkpoint_id=frozen["checkpoint_id"], include_drift=True, **scope)
        diff["checks"] = [c for c in diff["checks"] if c["tree"] == frozen["target_tree"]
                          and c["head"] == frozen["target_head"]]
        if any(f["path"] == "index.html" and not f["binary"] for f in diff["files"]):
            try:
                diff["preview"] = {"before": _preview(cwd, diff["base_tree"]),
                                   "after": _preview(cwd, diff["target_tree"])}
            except (RuntimeError, ValueError, AssertionError):
                # A malformed or unavailable page still has a reviewable text diff.
                pass
        diff["latest"] = history[-1]["turn_id"] == turn_id
        diff["target_head"] = frozen["target_head"]
        diff["version"] = digest_json([project, parent, member["id"], member["checkout_id"], turn_id,
                                       frozen["checkpoint_id"], diff["base_tree"], diff["target_tree"],
                                       frozen["target_head"]])
        diff["can_review"] = diff["latest"] and not diff["stale"] and not turn.get("acceptance")
        diff["can_accept"] = diff["can_review"] and (
            not diff["file_count"] if member["role"] == "review" else bool(diff["file_count"])
        )
        if history[0]["area"].startswith("goal:"):
            gate(ctx, project, parent, subject, member, turn, diff)
        return diff
    raise HTTPException(404, "Completed team turn not found.")


def _field(body: dict, field: str, size: int = 160) -> str:
    value = body.get(field)
    if not isinstance(value, str) or not value.strip() or len(value) > size:
        raise HTTPException(400, f"Invalid {field}.")
    return value.strip()


def team_action(ctx: Any, project: str, parent: str, body: dict, dispatch: Callable,
                *, fork_message: str = "", base_tree: str = "", goal_id: str = "", subject: str = "",
                purpose: str = "", internal: bool = False, board_run: str = "",
                seat: dict | None = None, retry: bool = False) -> dict:
    if not durable_webchat_enabled():
        raise HTTPException(409, "Team requires durable WebChat.")
    state = ctx.state_dir
    conversation = f"kanban-agent:{project}"
    meta = MainBotThreadMetaStore(state)
    if not any(m["thread_id"] == parent and m["scope_kind"] in {"project", "issue", "task"}
               for m in meta.list_threads(project_id=project, conversation_id=conversation, include_archived=False)):
        raise HTTPException(409, "Open the parent conversation before dispatching.")
    action = _field(body, "action")
    if action in ("swarm_launch", "swarm_scope"):
        from zf.web.main_bot_swarm_control import launch
        return launch(ctx, project, parent, subject, body, dispatch)
    if action.startswith("swarm_board_"):
        return board_action(ctx, project, parent, subject, body, dispatch, internal=internal)
    if action.startswith("agenda_"):
        return schedule(ctx, project, parent, subject, body, dispatch, internal=internal)
    if action in ("interview", "lesson"):
        return assist(ctx, project, parent, subject, body, dispatch)
    if action.startswith("delivery_"):
        return operate_goal(ctx, project, parent, subject, body, dispatch)
    if action == "learn":
        return learn(ctx, project, parent, body)
    if action.startswith("compare_"):
        from zf.web.main_bot_compare import compare_action

        return compare_action(ctx, project, parent, body, dispatch)
    rid = _field(body, "request_id")
    if action not in {"dispatch", "message", "revise", "accept", "swarm_bind", "swarm_archive", "swarm_message"} or (
        not re.fullmatch(r"[\w-]{1,128}", rid)
    ):
        raise HTTPException(400, "Invalid team action or request ID.")
    if board_run and (not internal or action != "swarm_message"):
        raise HTTPException(403, "Reserved board dispatch.")
    if action == "swarm_message" and rid.startswith("board-") and not board_run:
        raise HTTPException(400, "Reserved board request ID.")
    if action == "swarm_message":
        purpose = str(body.get("mode", ""))
        key = digest_json([project, parent, subject, rid, "swarm"])
    else:
        key = digest_json([project, parent, rid, "candidate"] if fork_message else [project, parent, rid])
    digest = digest_json([goal_id or purpose, body] if goal_id or purpose else body)
    # Serialize only handoff to the asynchronous runner, never the worker lifetime.
    with FileLock(state / "locks" / "team-dispatch.lock", timeout_seconds=8):
        with transaction(state) as conn:
            _install(conn)
            old = conn.execute("SELECT * FROM main_bot_team WHERE action_id=?", (key,)).fetchone()
            if old:
                if old["digest"] != digest:
                    raise HTTPException(409, "Request already used with different inputs.")
                if action != "accept" and not conn.execute(
                    "SELECT 1 FROM webchat_turn WHERE turn_id=?", (old["turn_id"],),
                ).fetchone():
                    raise HTTPException(409, "Dispatch could not be confirmed. Refresh before retrying.")
                return {"ok": True, "replayed": True, "member": old["member"], "action_id": key,
                        "turn_id": old["previous"] if action == "accept" else old["turn_id"]}
        context = area = previous = ""
        members = team_view(state, project, parent)["members"]
        if action in ("swarm_bind", "swarm_archive"):
            return bind(ctx, project, parent, subject, body, dispatch, members)
        if seat:
            # A fresh thread is provisioned on its first real assignment only.
            member = _field(body, "member")
            if (not board_run or active_board(state, member) != board_run
                    or any(m["id"] == member for m in members)):
                raise HTTPException(409, "Board reservation changed.")
            name, role = seat["name"], seat["role"]
            checkout, backend = seat["checkout_id"], seat["backend"]
            area = "board:" + board_run
        elif action == "dispatch":
            name, role = _field(body, "name", 48), _field(body, "role")
            checkout, backend = _field(body, "checkout_id"), _field(body, "backend")
            if role not in {"develop", "test", "review"}:
                raise HTTPException(400, "Invalid member role or provider.")
            if any(m["name"].casefold() == name.casefold() for m in members):
                raise HTTPException(409, "Choose a unique member name.")
            previous, area, context = relation(members, body)
            if goal_id:
                area = "goal:" + goal_id
            if area.startswith("after:"):
                delivered = walkthrough(ctx, project, parent, previous, subject=subject)
                accepted = next(m for m in members if m["id"] == body["related"])["turns"][-1]["acceptance"]
                if delivered["stale"] or delivered["version"] != accepted["version"]:
                    raise ValueError("The accepted worktree has changed.")
            member = "team-" + uuid4().hex
        else:
            selected = next((m for m in members if m["id"] == body.get("member")), None)
            if not selected:
                raise HTTPException(404, "Member not found in this chat.")
            if active_board(state, selected["id"]) != board_run:
                raise HTTPException(409, "Finish or stop the active board before changing this member.")
            last = selected["turns"][-1]
            if selected["turns"][0]["area"].startswith("goal:") and action != "accept":
                raise ValueError("Review this bounded repair or start a new goal from a failed check.")
            if selected["turns"][0]["area"].startswith("helper:") and action != "accept":
                raise ValueError("A helper belongs to one parent attempt. Dispatch a new helper.")
            previous = _field(body, "previous")
            if previous != last["turn_id"] or last["active"]:
                raise HTTPException(409, "Member turn changed or still active. Refresh first.")
            member, name, role = selected["id"], selected["name"], selected["role"]
            checkout, backend = selected["checkout_id"], selected["backend"]
            if action in {"accept", "revise"}:
                view = walkthrough(ctx, project, parent, previous, subject=subject)
                if not view["can_review"] or view["version"] != body.get("version"):
                    raise HTTPException(409, "Delivery changed or already accepted. Refresh first.")
                if action == "accept":
                    if not view["can_accept"]:
                        raise HTTPException(409, "No changes to accept.")
                    area = view["version"]
                else:
                    area = _field(body, "area")
                    if area not in {"comparison", "diff", "evidence"}:
                        raise HTTPException(400, "Unknown review section.")
        tree = next((r for r in checkout_catalog(ctx.project_root)["worktrees"] if r["id"] == checkout), None)
        if not tree or (action == "dispatch" and tree["head"] != body.get("head")):
            raise HTTPException(409, "Checkout changed. Refresh before dispatching.")
        if seat and tree["head"] != seat["head"]:
            raise HTTPException(409, "Reserved checkout changed.")
        if action == "swarm_message" and not seat:
            area, context = continuation(state, project, parent, subject, body, selected, tree["head"], retry=retry)
            if board_run:
                area, context = "board:" + board_run, ""
        cwd = resolve_checkout(ctx.project_root, checkout, expected_head=tree["head"])
        if "delivery" in body:
            mode = _field(body, "mode")
            if (action not in ("dispatch", "message") or role != "review" or goal_id or fork_message
                    or mode not in {"question", "handoff", "review"} or body.get("relation") or purpose
                    or body.get("confirmed") is not True):
                raise ValueError("Choose a read-only member and confirm the assignment.")
            bound = verified_delivery(ctx, project, parent, body["delivery"], cwd)
            area = f"delivery/{mode}/{bound['id']}"
            context = (f"Delivery {mode}. Run {bound['run_id']} at verified commit {bound['commit']}. "
                       "Check HEAD and stop if the worktree has changed. Reply with findings, "
                       "supporting evidence and remaining limits. This does not approve a release.\n")
        if role != "review" and not (cwd / ".git").is_file():
            raise HTTPException(409, "Choose an isolated linked worktree for a writing member.")
        with closing(connect(state)) as conn:
            terminal = ",".join("?" for _ in TURN_TERMINAL_STATES)
            live = conn.execute(f"""SELECT a.role FROM main_bot_team a
                JOIN webchat_turn t USING(turn_id) WHERE a.checkout_id=?
                AND t.state NOT IN ({terminal})""", (checkout, *TURN_TERMINAL_STATES))
            if any(r["role"] != "review" or (role != "review" and action != "accept") for r in live):
                raise HTTPException(409, "Worktree occupied. Choose another worktree or wait.")
        if action != "accept":
            require_provider(backend, "team")
            message = _field(body, "message", 4000)
            if fork_message or goal_id:
                from zf.web.main_bot_checkpoint_git import capture_workspace_tree

                if capture_workspace_tree(state, cwd) != base_tree:
                    raise HTTPException(409, "Candidate changed before dispatch.")
            if fork_message:
                store = AgentConversationStore(state)
                store.fork(fork_message, new_thread_id=member, title=name, project_id=project)
                inherited = store.list_messages(project_id=project, conversation_id=conversation,
                                                thread_id=member, limit=8)["items"]
                if not inherited or inherited[-1]["message_id"] != fork_message:
                    raise HTTPException(409, "Fork boundary changed.")
                history = [{"role": m["role"], "text": redact_text(m["content"])[:1200]} for m in inherited
                           if m["role"] in {"user", "assistant"} and m.get("inherited")]
                context = f"Prior conversation for reference only. No prior permissions carry over. {dumps(history)}\n"
            if action == "dispatch" or seat:
                meta.ensure_thread(project_id=project, conversation_id=conversation, thread_id=member,
                                   title=name, scope_kind="subagent")
        turn_id = "team-turn-" + uuid4().hex
        with transaction(state) as conn:
            conn.execute("INSERT INTO main_bot_team VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                key, digest, project, parent, member, name, role, checkout, tree["branch"] or tree["name"],
                turn_id, previous, action, area, utc_now(),
            ))
        if action == "accept":
            return {"ok": True, "turn_id": previous, "member": member, "action_id": key, "version": area}
        prefix = f"Revision requested on {previous} ({area}). " if action == "revise" else ""
        read_only = role == "review" or (action == "swarm_message" and purpose == "ask")
        instruction = ("Read only. Do not modify files." if read_only else
                       "Use the native patch or file editor. Each edit needs operator approval. "
                       "Do not commit, push, merge or edit other checkouts.")
        result = dispatch(state, "chat-orchestrator", config=ctx.config, project_id=project,
                          project_root=ctx.project_root, x_idempotency_key="team:" + key, payload={
            "source": "main-bot-team", "project_id": project, "thread_key": member, "turn_id": turn_id,
            "conversation_id": conversation, "checkout_id": checkout, "checkout_head": tree["head"],
            "backend": backend, "permission_profile": "read_only" if read_only else "isolated_writer",
            "allow_profile_override": True,
            "team_message": message.partition("\n")[2] if purpose == "interview" else message,
            "team_purpose": purpose,
            **({"team_board": board_run} if board_run else {}),
            **({"model": body["model"]} if board_run and body.get("model") else {}),
            "message": f"Team assignment ({role}). {instruction}\n{context}{prefix}{message}",
        })
        if result.get("ok") and result.get("turn_id") != turn_id:
            raise HTTPException(409, "Dispatch did not confirm the requested turn.")
        return {**result, "action_id": key, "member": member}


def build_team_router(*, resolve_ctx: Callable, mutation_auth_error: Callable,
                      session_cookie: Callable, web_action: Callable | None) -> APIRouter:
    runner = AgendaRunner()
    router = APIRouter(lifespan=runner.lifespan)
    path = "/api/projects/{project_id}/main-bot/threads/{thread_id}/team"

    @router.get("/api/projects/{project_id}/main-bot/channel-teams")
    def swarm(project_id: str, request: Request, channel: str, topic: str):
        denied = mutation_auth_error("chat-orchestrator", authorization=request.headers.get("authorization"),
                                     x_zf_web_token=request.headers.get("x-zf-web-token"),
                                     web_session_token=session_cookie(request))
        if denied is not None:
            error = dict(denied)
            return JSONResponse(error, status_code=error.pop("_status_code", 403))
        ctx = resolve_ctx(project_id)
        subject = browser_scope(ctx, request)
        data = channel_teams(ctx.state_dir, project_id, subject, channel, topic)
        options = None
        for link in data["swarms"]:
            scope = [str(ctx.state_dir), project_id, link["parent"], subject]
            for board in link["boards"]:
                board["armed"] = runner.armed(scope, board["id"])
            if link["boards"] and link["boards"][0]["phase"] == "reviewed" and not link["archived"]:
                from zf.web.main_bot_workflow_preview import swarm_workflow_options
                if options is None:
                    options = swarm_workflow_options(ctx.config)
                link["workflow_options"] = options
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    @router.get(path)
    @router.post(path)
    async def team(project_id: str, thread_id: str, request: Request, turn_id: str = "", group_id: str = "",
                   accepted: str = ""):
        from zf.web.main_bot_compare import compare_view, groups
        credentials = dict(authorization=request.headers.get("authorization"),
                           x_zf_web_token=request.headers.get("x-zf-web-token"),
                           web_session_token=session_cookie(request))
        denied = mutation_auth_error("chat-orchestrator", **credentials)
        if denied is not None:
            error = dict(denied)
            return JSONResponse(error, status_code=error.pop("_status_code", 403))
        ctx = resolve_ctx(project_id)
        subject = browser_scope(ctx, request)

        scope = [str(ctx.state_dir), project_id, thread_id, subject]

        local = current_grant.get()

        def authorized():
            if local is not None:
                if not (local.writable and local.revalidate and local.revalidate()):
                    return False
                current_grant.set(local)  # Scoped to a fresh Context for this check or tick.
            return mutation_auth_error("chat-orchestrator", **credentials) is None

        def dispatch(*args, **kwargs):
            if web_action is None:
                raise HTTPException(503, "Web actions unavailable.")
            return web_action(*args, **credentials, **kwargs)

        try:
            if request.method == "POST":
                body = await _request_json(request)
                action = body.get("action")
                background = action in ("agenda_create", "agenda_resume", "swarm_launch", "swarm_board_start",
                                        "swarm_board_resume", "swarm_board_recover") or (
                    action in ("delivery_start", "delivery_resume") and body.get("background") is True)
                if background and (request.scope.get("zf.access") is not None or not Context().run(authorized)):
                    raise HTTPException(403, "Background work requires a renewable local session.")
                result = await run_in_threadpool(team_action, ctx, project_id, thread_id, body, dispatch, subject=subject)
                if background and not result.get("replayed") and result.get("ok"):
                    if "board" in result:
                        tick_body = dict(action="swarm_board_tick", id=result["board"]["id"],
                                         **{k: result.get("link", body)[k] for k in ("swarm", "channel", "topic")})
                    else:
                        kind = "agenda" if "job" in result else "delivery"
                        row = result.get("job") or result["goal"]
                        tick_body = dict(action=kind + "_tick", id=row["id"], checkout_id=row["checkout_id"])

                    def advance():
                        if not authorized():
                            return False
                        current = resolve_ctx(project_id)
                        if current.state_dir != ctx.state_dir or current.project_root != ctx.project_root:
                            return False
                        data = team_action(current, project_id, thread_id, tick_body, dispatch,
                                           subject=subject, internal=True)
                        return (data.get("board") or data.get("job") or data["goal"])["phase"] in ("pending", "repair", "regression")

                    runner.bind(scope, result, lambda: Context().run(advance))
                elif action in ("agenda_cancel", "delivery_stop", "swarm_board_stop") and result.get("ok"):
                    runner.release(scope, result)
            elif group_id:
                result = await run_in_threadpool(compare_view, ctx, project_id, thread_id, group_id)
            elif turn_id:
                result = await run_in_threadpool(walkthrough, ctx, project_id, thread_id, turn_id, subject=subject)
            else:
                result = await run_in_threadpool(team_view, ctx.state_dir, project_id, thread_id, ctx.project_root)
                result["swarms"] = await run_in_threadpool(
                    links, ctx.state_dir, project_id, subject, parent=thread_id, include_phase=True)
                from zf.web.main_bot_accepted_delivery import accepted_delivery

                receipt = await run_in_threadpool(accepted_delivery, ctx, project_id, thread_id, subject, result, accepted)
                if accepted:
                    return JSONResponse({"accepted": receipt}, headers={"Cache-Control": "no-store"})
                if receipt:
                    result["accepted"] = receipt
                for item in result["swarms"]:
                    if item.get("phase") == "pending":
                        item["armed"] = runner.armed(scope, item["board_id"])
                result["goals"] = await run_in_threadpool(goals, ctx.state_dir, project_id, thread_id, subject)
                result["agenda"] = await run_in_threadpool(agenda, ctx.state_dir, project_id, thread_id, subject)
                runner.observe(scope, result)
                result["groups"] = await run_in_threadpool(groups, ctx.state_dir, project_id, thread_id)
        except (ValueError, RuntimeError, TimeoutError) as exc:
            raise HTTPException(409, str(exc)) from exc
        status = result.pop("_status_code", 200)
        return JSONResponse(result, status_code=status, headers={"Cache-Control": "no-store"})

    return router
