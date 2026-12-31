"""Explicit handoff between authorized browser sessions. This grants no project or approval permissions."""
from __future__ import annotations

import fcntl
import hashlib
import secrets
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.requests import HTTPConnection

from zf.core.state.locks import FileLock
from zf.runtime.checkout_service import service_output
from zf.runtime.control_actions_workbench import get_l1_thread_lock, has_l1_handoffs, l1_checkout_owner
from zf.runtime.environment_usage import environment_lock_path
from zf.web.agent_runtime_db import connect, digest_json, dumps, loads, transaction, utc_now
from zf.web.agent_turn_contract import TURN_ACTIVE_STATES, TURN_CLAIMABLE_STATES
from zf.web.chat_checkout import checkout_catalog, resolve_checkout
from zf.web.main_bot_checkpoint_git import _scope as workspace_paths
from zf.web.main_bot_checkpoint_git import git_output
from zf.web.main_bot_review import review_view
from zf.web.main_bot_review_checks import latest_verified_checks
from zf.web.main_bot_threads import MainBotThreadMetaStore
from zf.web.operator_contract import canonical_action
from zf.web.terminal_registry import TerminalRegistry

COOKIE = "zf_operator_browser"
_ENVIRONMENT_BUSY = "The checkout environment is in use by a provider, service or test. Wait for it to exit and retry."
_BUSY = "Finish the active turn, queued work, terminal, service or test before handing off."
_DENIED = "Another browser holds this worktree. Open Operations → Handoff to review ownership."


def browser_scope(ctx, request: Request) -> str:
    """Separate verified Gateway subjects sharing a browser, keeping local bindings stable."""
    project = str(ctx.state_dir)
    access = request.scope.get("zf.access")
    if access is None:
        return project
    subject = access.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise HTTPException(403, "A verified Gateway identity is required.")
    return digest_json([project, access["iss"], access["workspace_id"], subject])


def cookie_name(scope: str) -> str:
    return COOKIE + "_" + hashlib.sha256(scope.encode()).hexdigest()[:16]


def browser_id(scope: str, secret: str) -> str:
    if not secret:
        return ""
    return hashlib.sha256((scope + "\0" + secret).encode()).hexdigest()[:24]


def _lock(state: Path) -> Path:
    return state / "operator" / "main-agent-handoff.lock"


def register(ctx, scope: str, old: str) -> tuple[str, str]:
    with transaction(ctx.state_dir) as db:
        db.execute("CREATE TABLE IF NOT EXISTS main_agent_browser (id TEXT PRIMARY KEY)")
        db.execute("""CREATE TABLE IF NOT EXISTS main_agent_handoff (
            cwd TEXT PRIMARY KEY, thread TEXT UNIQUE NOT NULL, checkout TEXT NOT NULL,
            owner TEXT NOT NULL, recipient TEXT NOT NULL, revision TEXT NOT NULL,
            next_step TEXT NOT NULL, version TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS main_agent_transfer (
            id TEXT PRIMARY KEY, cwd TEXT NOT NULL, thread TEXT NOT NULL, entry TEXT NOT NULL)""")
        current = browser_id(scope, old)
        if current and db.execute("SELECT 1 FROM main_agent_browser WHERE id=?", (current,)).fetchone():
            return old, current
        secret = secrets.token_hex(32)
        identity = browser_id(scope, secret)
        db.execute("INSERT OR IGNORE INTO main_agent_browser VALUES (?)", (identity,))
    _lock(ctx.state_dir).touch(exist_ok=True)
    return secret, identity


def _scope(db, cwd, thread):
    row = db.execute("SELECT * FROM main_agent_handoff WHERE cwd=? OR thread=?", (str(cwd), thread)).fetchone()
    if row and (row["cwd"] != str(cwd) or row["thread"] != thread):
        raise ValueError("Select the original thread and checkout for this handoff.")
    return dict(row) if row else {}


def _idle(db, ctx, project, cwd, thread, checkout):
    states = sorted(TURN_ACTIVE_STATES | TURN_CLAIMABLE_STATES)
    active = db.execute(
        f"SELECT thread_id,request_json FROM webchat_turn WHERE state IN ({','.join('?' for _ in states)}) "
        "UNION ALL SELECT thread_id,request_json FROM webchat_queue WHERE state IN ('queued','claimed','steering')", states,
    )
    for row in active:
        data = loads(row["request_json"], {})
        target = data.get("payload", data).get("checkout_id") if isinstance(data, dict) else None
        if row["thread_id"] == thread or not target or checkout == target:
            raise ValueError(_BUSY)
    registry = TerminalRegistry(ctx.state_dir, project_id=project, project_root=ctx.project_root)
    if registry.path.is_file() and any(
        session.get("state") == "active" and session.get("project_root") in ("", None, str(cwd))
        for session in registry.read()["sessions"]
    ):
        raise ValueError(_BUSY)


def snapshot(ctx, project, thread, checkout):
    cwd = resolve_checkout(ctx.project_root, checkout)
    view = review_view(ctx.state_dir, cwd, project_id=project, thread_id=thread, checkout_id=checkout)
    with closing(connect(ctx.state_dir)) as db:
        chat = db.execute("SELECT conversation_id FROM webchat_thread WHERE thread_id=? AND project_id=?",
                          (thread, project)).fetchone()
        goal = MainBotThreadMetaStore(ctx.state_dir).goal_snapshot(
            project_id=project, conversation_id=chat[0], thread_id=thread,
        ) if chat else {}
    checks = latest_verified_checks(ctx.state_dir, cwd, view, project_id=project, thread_id=thread)
    tested = {c["path"] for c in checks if not c["stale"] and c["status"] in ("passed", "failed")}
    drafts = set(git_output(
        cwd, "ls-files", "--others", "--exclude-standard", "-z", *workspace_paths(ctx.state_dir, cwd),
    ).split("\0"))
    files = [dict(row, untracked=row["path"] in drafts) for row in view["files"][:100]]
    summary = {
        "branch": view["branch"], "head": view["head"], "tree": view["workspace_tree"],
        "goal": service_output(goal.get("text", ""))[:1500], "goal_revision": goal.get("revision", 0),
        "files": files, "total_files": view["file_count"],
        "checks": checks,
        "untested": [t["path"] for t in view["tests"] if t["path"] not in tested][:100],
    }
    return {**summary, "cwd": str(cwd), "version": digest_json([project, thread, checkout, summary])}


def handoff(ctx, project, thread, body, who):
    checkout = body.get("checkout_id")
    op = body.get("action")
    if not isinstance(checkout, str) or not checkout or op not in ("view", "claim", "offer", "accept", "cancel", "release"):
        raise ValueError("Select a checkout and handoff operation.")
    if not who or not _lock(ctx.state_dir).is_file():
        raise ValueError("Register this browser first.")
    with FileLock(_lock(ctx.state_dir), timeout_seconds=1):
        view = snapshot(ctx, project, thread, checkout)
        cwd = Path(view["cwd"])
        with transaction(ctx.state_dir) as db:
            if not db.execute("SELECT 1 FROM main_agent_browser WHERE id=?", (who,)).fetchone():
                raise ValueError("Register this browser first.")
            row = _scope(db, cwd, thread)
            if op != "view":
                if body.get("revision") != row.get("revision", "") or body.get("version") != view["version"]:
                    raise ValueError("The handoff or workspace changed. Refresh before confirming.")
                if row and row["checkout"] != checkout and op != "release":
                    raise ValueError("Restore the original branch before continuing.")
                recipient, owner = row.get("recipient", ""), row.get("owner", "")
                if op == "claim":
                    if row:
                        raise ValueError(_DENIED)
                    owner = who
                elif op == "accept":
                    if who != recipient or view["version"] != row["version"]:
                        raise ValueError("Wrong recipient or stale evidence. Ask the writer for a new offer.")
                    owner, recipient = who, ""
                elif who != owner:
                    raise ValueError(_DENIED)
                note = row.get("next_step", "")
                if op == "offer":
                    recipient, note = body.get("recipient", ""), body.get("next_step", "")
                    if not isinstance(recipient, str) or recipient == owner or not db.execute(
                        "SELECT 1 FROM main_agent_browser WHERE id=?", (recipient,),
                    ).fetchone():
                        raise ValueError("Enter the recipient's registered browser ID.")
                    if not isinstance(note, str) or not note.strip() or len(note) > 800 or service_output(note) != note:
                        raise ValueError("Provide a short next step without credentials.")
                elif op == "cancel":
                    if not recipient:
                        raise ValueError("No pending handoff.")
                    recipient = ""
                _idle(db, ctx, project, cwd, thread, checkout)
                revision = secrets.token_hex(16)
                entry = {"action": op, "actor": who, "previous": row.get("owner", ""), "recipient": recipient,
                         "at": utc_now(), "version": view["version"], "head": view["head"], "tree": view["tree"],
                         "checkout": checkout, "revision": revision, "next_step": note}
                db.execute("INSERT INTO main_agent_transfer VALUES (?,?,?,?)", (revision, str(cwd), thread, dumps(entry)))
                if op == "release":
                    db.execute("DELETE FROM main_agent_handoff WHERE cwd=?", (str(cwd),))
                else:
                    db.execute("INSERT OR REPLACE INTO main_agent_handoff VALUES (?,?,?,?,?,?,?,?)",
                               (str(cwd), thread, checkout, owner, recipient, revision, note, view["version"]))
                row = _scope(db, cwd, thread)
            history = [loads(r[0], {}) for r in db.execute(
                "SELECT entry FROM main_agent_transfer WHERE cwd=? AND thread=? ORDER BY rowid DESC LIMIT 20",
                (str(cwd), thread),
            )]
    locked = get_l1_thread_lock(ctx.state_dir, thread)
    workflow_task = locked["task_id"] if locked else l1_checkout_owner(ctx.state_dir, cwd)
    return {**view, "browser": who, "handoff": row, "history": history, "workflow_task": workflow_task}


@contextmanager
def _exclusive_environment(cwd):
    try:
        with FileLock(environment_lock_path(cwd), timeout_seconds=0):
            yield
    except TimeoutError as exc:
        raise ValueError(_ENVIRONMENT_BUSY) from exc


def change_handoff(ctx, project, thread, body, who):
    if body.get("action") == "view":
        return handoff(ctx, project, thread, body, who)
    checkout = body.get("checkout_id")
    if not isinstance(checkout, str) or not checkout:
        raise ValueError("Select a worktree.")
    with _exclusive_environment(resolve_checkout(ctx.project_root, checkout)):
        return handoff(ctx, project, thread, body, who)


def _allows_observation(route: str, payload: dict) -> bool:
    """Keep inspection and cancellation available after ownership changes."""
    if route.endswith(("/rewind/preview", "/webchat/queue/{queue_id}")):
        return True
    if route.endswith("/turns/{turn_id}/control"):
        return str(payload.get("operation") or payload.get("action")).strip().lower() in {"cancel", "force_stop"}
    return route.endswith("/browser") and payload.get("action") in ("list", "read", "report", "stop")


def _check(ctx, params: dict, payload: dict, browser: str | None, route: str):
    with closing(connect(ctx.state_dir)) as db:
        locks = db.execute("SELECT * FROM main_agent_handoff").fetchall() if browser is not None else []
        thread = params.get("thread_id") or payload.get("thread_key") or payload.get("thread_id")
        if route.endswith("/webchat/queue"):
            thread = payload.get("thread_id") or payload.get("thread_key")
        if not thread and params.get("action_name") in ("chat", "chat-orchestrator"):
            thread = "main"
        checkout = params.get("checkout_id") or payload.get("checkout_id")
        for field, table in (("turn_id", "webchat_turn"), ("queue_id", "webchat_queue"),
                             ("message_id", "webchat_message")):
            if params.get(field):
                row = db.execute(f"SELECT thread_id FROM {table} WHERE {field}=?", (params[field],)).fetchone()
                if row:
                    thread = row[0]
        if params.get("interaction_id"):
            row = db.execute("SELECT thread_id FROM webchat_turn JOIN webchat_interaction USING(turn_id) "
                             "WHERE interaction_id=? ORDER BY webchat_interaction.revision DESC LIMIT 1",
                             (params["interaction_id"],)).fetchone()
            if row:
                thread = row[0]
        if route.endswith("/checkouts"):
            checkout = payload.get("source")
        thread = str(thread or "").strip()
        if thread and params.get("action_name") != "task-escalate-from-l1" and not _allows_observation(route, payload):
            lock = get_l1_thread_lock(ctx.state_dir, thread)
            if lock:
                raise HTTPException(409, f"This chat is read-only. Continue in task {lock['task_id']}.")
        escalating = params.get("action_name") == "task-escalate-from-l1"
        inspect_checkout = not _allows_observation(route, payload) and has_l1_handoffs(ctx.state_dir)
        if not (locks or escalating or inspect_checkout):
            return
        catalog = checkout_catalog(ctx.project_root)
        if escalating:
            target = Path(str(payload.get("worktree_path") or ctx.project_root)).resolve()
            checkout = next((w["id"] for w in catalog["worktrees"] if w["path"] == str(target)), None)
            if not checkout or payload.get("checkout_id") not in (None, "", checkout):
                raise HTTPException(400, "Select the project checkout to hand off.")
        if not checkout and ("/actions/" in route or route.endswith(("/queue", "/terminal-sessions"))):
            checkout = catalog["default_id"]
        cwd = next((w["path"] for w in catalog["worktrees"] if w["id"] == checkout), None)
        if inspect_checkout and not escalating and cwd:
            owner = l1_checkout_owner(ctx.state_dir, Path(cwd))
            receiver = (params.get("action_name") == "workflow-request"
                        and payload.get("prepare_issue_flow") is True and not thread
                        and payload.get("task_id") == owner)
            if owner and not thread and params.get("action_name") == "workflow-submit":
                from zf.runtime.issue_handoff import matches_issue_receiver

                receiver = matches_issue_receiver(ctx.state_dir, owner, payload)
            if owner and not receiver:
                raise HTTPException(409, f"This worktree is read-only. Continue in task {owner}.")
        for row in locks:
            if row["thread"] == thread or row["checkout"] == checkout or row["cwd"] == cwd:
                if row["owner"] != browser:
                    raise HTTPException(403, _DENIED)
        if escalating:
            try:
                _idle(db, ctx, params.get("project_id", "default"), target, thread, checkout)
            except ValueError as exc:
                raise HTTPException(409, _BUSY) from exc
            if "handoff_version" in payload:
                view = snapshot(ctx, params.get("project_id", "default"), thread, checkout)
                if view["version"] != payload["handoff_version"]:
                    raise HTTPException(409, "The checkout changed. Refresh the handoff preview.")
            return target


def install_handoff_guard(app, resolve_ctx, authorize, session_cookie):
    """Hold a shared fence through turn reservation. Transfers also reject still-active turns."""
    from fastapi import Depends

    async def guard(request: HTTPConnection):
        if not isinstance(request, Request) or request.method not in {"POST", "PATCH", "DELETE", "PUT"}:
            yield
            return
        route = request.scope["route"].path
        params = dict(request.path_params)
        if "action_name" in params:
            params["action_name"] = canonical_action(params["action_name"])
        escalating = params.get("action_name") == "task-escalate-from-l1"
        chat = "/actions/" in route and params.get("action_name") in {
            "task-escalate-from-l1", "chat-orchestrator", "chat", "workflow-request", "workflow-start", "workflow-submit", "create-task",
            "task-workflow-start", "workflow-config-apply",
        }
        protected = ("/main-bot/" in route and "/operations/" not in route and "/ci/" not in route
                     or "/webchat/" in route and "/artifacts" not in route)
        terminal = route.endswith("/terminal-sessions")
        if not (chat or protected or terminal):
            yield
            return
        action = "terminal-session-create" if terminal else params.get("action_name", "chat-orchestrator")
        if authorize(
            action, authorization=request.headers.get("authorization"),
            x_zf_web_token=request.headers.get("x-zf-web-token"), web_session_token=session_cookie(request),
        ) is not None:
            yield  # The owning route produces its established authorization error.
            return
        ctx = resolve_ctx(params.get("project_id") or "default", require_initialized=False)
        path = _lock(ctx.state_dir)
        # Even the first escalation must exclude an in-flight writer reservation.
        # Browser registration has its own lock and remains optional.
        path.parent.mkdir(parents=True, exist_ok=True)
        with ExitStack() as stack:
            admission = stack.enter_context(path.with_name("l1-admission.lock").open("ab"))
            try:
                mode = fcntl.LOCK_EX if escalating else fcntl.LOCK_SH
                fcntl.flock(admission, mode | fcntl.LOCK_NB)
                registered = path.exists()
                if registered:
                    fence = stack.enter_context(path.open("rb"))
                    fcntl.flock(fence, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise HTTPException(409, "A handoff is in progress. Retry shortly.") from exc
            if not (registered or escalating or has_l1_handoffs(ctx.state_dir)):
                yield
                return
            try:
                data = await request.json()
            except ValueError:
                data = {}
            if not isinstance(data, dict):
                data = {}
            if chat and "project_id" in params and isinstance(data.get("payload"), dict):
                data = data["payload"]
            scope = browser_scope(ctx, request)
            browser = browser_id(scope, request.cookies.get(cookie_name(scope), "")) if registered else None
            target = await run_in_threadpool(_check, ctx, params, data, browser, route)
            if target is not None:
                try:
                    stack.enter_context(_exclusive_environment(target))
                except ValueError as exc:
                    raise HTTPException(409, _ENVIRONMENT_BUSY) from exc
            yield

    app.router.dependencies.append(Depends(guard))
