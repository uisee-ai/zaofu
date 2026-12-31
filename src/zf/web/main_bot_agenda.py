"""Bounded Team work. Persist intent and receipts, never reusable authorization."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing
from contextvars import Context
from pathlib import Path
import re
from threading import Event, Lock, Thread
import time

from starlette.concurrency import run_in_threadpool

from zf.core.security.redaction import redact_text
from zf.core.state.locks import FileLock
from zf.web.agent_runtime_db import connect, digest_json, dumps, loads, transaction
from zf.web.chat_checkout import checkout_catalog, resolve_checkout
from zf.web.main_bot_delivery import ACTIVE
from zf.web.main_bot_providers import require_provider


class AgendaRunner:
    """One lifespan per app. Re-authorize from the original local session on every tick."""

    def __init__(self):
        self._lock = Lock()
        self._jobs: dict[str, tuple[Callable, bool]] = {}
        self._stop = Event()
        self._thread = None

    @asynccontextmanager
    async def lifespan(self, app):
        self._stop.clear()
        try:
            yield
        finally:
            self._stop.set()
            if self._thread:
                await run_in_threadpool(self._thread.join)
            self._jobs.clear()
            self._thread = None

    def _tick(self, key: str, tick: Callable) -> None:
        with self._lock:
            if self._stop.is_set() or self._jobs.get(key, (None,))[0] is not tick:
                return
        try:
            if tick():
                return
        except Exception:
            # Drop this grant on any unexpected failure. GET exposes the need to resume.
            pass
        with self._lock:
            if self._jobs.get(key, (None,))[0] is tick:
                del self._jobs[key]

    def _run(self):
        # A long host test on one board must not stop other boards or timers.
        # Never queue two ticks for the same key, including after a rebind.
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="swarm") as pool:
            active = {}
            while not self._stop.wait(2):
                active = {k: f for k, f in active.items() if not f.done()}
                with self._lock:
                    jobs = list(self._jobs.items())
                for key, (tick, board) in jobs:
                    if self._stop.is_set():
                        return
                    if board:
                        if key not in active:
                            active[key] = pool.submit(self._tick, key, tick)
                    else:
                        self._tick(key, tick)

    def observe(self, scope, result):
        with self._lock:
            for row in result["agenda"] + result["goals"]:
                row["armed"] = digest_json([scope, row["id"]]) in self._jobs

    def armed(self, scope, ident):
        with self._lock:
            return digest_json([scope, ident]) in self._jobs

    def release(self, scope, result):
        row = result.get("board") or result.get("job") or result["goal"]
        with self._lock:
            self._jobs.pop(digest_json([scope, row["id"]]), None)

    def bind(self, scope, result, tick):
        row = result.get("board") or result.get("job") or result["goal"]
        key = digest_json([scope, row["id"]])
        with self._lock:
            if row["phase"] not in (*ACTIVE, "pending"):
                self._jobs.pop(key, None)
            elif not self._stop.is_set():
                self._jobs[key] = (tick, "board" in result)
                if self._thread is None:
                    self._thread = Thread(target=Context().run, args=(self._run,), daemon=True, name="team-agenda")
                    self._thread.start()


def agenda(state: Path, project: str, parent: str, subject: str, ident=""):
    scope = digest_json([project, parent, subject])
    with closing(connect(state)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='main_bot_agenda'").fetchone():
            return []
        return [loads(row[0], {}) for row in conn.execute(
            "SELECT detail FROM main_bot_agenda WHERE scope=? AND (?='' OR id=?) ORDER BY rowid DESC",
            (scope, ident, ident),
        )]


def _save(state, job):
    with transaction(state) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS main_bot_agenda (
            id TEXT PRIMARY KEY, scope TEXT NOT NULL, detail TEXT NOT NULL)""")
        conn.execute("""INSERT INTO main_bot_agenda VALUES(?,?,?)
            ON CONFLICT(id) DO UPDATE SET detail=excluded.detail WHERE scope=excluded.scope""",
            (job["id"], job["scope"], dumps(job)))


def _source(ctx, project, parent, job):
    from zf.web.main_bot_team import team_view

    members = team_view(ctx.state_dir, project, parent)["members"]
    m = next((m for m in members if m["id"] == job["related"]), None)
    if (not m or m["checkout_id"] != job["checkout_id"] or m["turns"][0]["area"].startswith("helper:")
            or m["turns"][-1]["turn_id"] != job["related_turn"]
            or m["turns"][-1]["current_attempt_id"] != job["related_attempt"]):
        raise ValueError("The selected turn, attempt or checkout changed.")
    turn = m["turns"][-1]
    if not turn["active"] and turn["state"] != "completed":
        raise ValueError("The selected turn did not complete.")
    return turn


def _new(ctx, project, parent, body, ident, scope):
    from zf.web.main_bot_team import _field

    kind = _field(body, "kind")
    if body.get("confirmed") is not True or kind not in ("timer", "after"):
        raise ValueError("Confirm a read-only timer or handoff.")
    backend = _field(body, "backend")
    require_provider(backend, "team")
    tree = next((t for t in checkout_catalog(ctx.project_root)["worktrees"]
                 if t["id"] == body.get("checkout_id")), None)
    if not tree or tree["head"] != body.get("head"):
        raise ValueError("Checkout changed. Refresh before scheduling.")
    message = _field(body, "message", 1500)
    if message != redact_text(message):
        raise ValueError("Remove sensitive data from the assignment.")
    count, delay = body.get("count", 1), body.get("delay", 0)
    if (type(count) is not int or type(delay) is not int or not 1 <= count <= 8
            or (kind == "timer" and not 5 <= delay <= 86400)
            or (kind == "after" and (count != 1 or delay))):
        raise ValueError("Invalid read-only schedule or run limit.")
    now = time.time()
    job = dict(id=ident, scope=scope, digest=digest_json(body), kind=kind, backend=backend, message=message,
               checkout_id=tree["id"], branch=tree["branch"] or tree["name"], head=tree["head"],
               count=count, delay=delay, due=now + delay, expires=now + 86400 + count * delay,
               phase="pending", runs=[])
    if kind == "after":
        job.update({k: _field(body, k) for k in ("related", "related_turn", "related_attempt")})
        _source(ctx, project, parent, job)
    return job


def _advance(ctx, project, parent, subject, job, dispatch):
    from zf.web.main_bot_team import team_action, team_view

    now = time.time()
    if now >= job["expires"]:
        job["phase"] = "expired"
        return
    if job["due"] > now:
        return
    n = len(job["runs"])
    args = {}
    if job["kind"] == "after":
        source = _source(ctx, project, parent, job)
        if not source.get("acceptance"):
            return
        args = dict(relation="after", related=job["related"], related_turn=job["related_turn"],
                    acceptance=source["acceptance"]["id"])
    elif n:
        members = team_view(ctx.state_dir, project, parent)["members"]
        last = next((t for m in members for t in m["turns"] if t["turn_id"] == job["runs"][-1]["turn"]), None)
        if last and last["active"]:
            return
        if not last or last["state"] != "completed":
            raise ValueError("Previous scheduled review did not complete.")
    resolve_checkout(ctx.project_root, job["checkout_id"], expected_head=job["head"])
    name = ("Review" if args else "Schedule") + f" · {job['id'][:8]} · {n + 1}"
    result = team_action(ctx, project, parent, dict(
        action="dispatch", request_id=f"agenda-{job['id']}-{n}", role="review", name=name,
        message=job["message"], backend=job["backend"], checkout_id=job["checkout_id"], head=job["head"], **args,
    ), dispatch, subject=subject)
    if not result.get("ok"):
        raise ValueError("Review dispatch was not confirmed.")
    job["runs"].append(dict(member=result["member"], turn=result["turn_id"], at=now, **args))
    job["due"] = now + job["delay"]
    if n + 1 == job["count"]:
        job["phase"] = "dispatched"


def schedule(ctx, project, parent, subject, body, dispatch, *, internal=False):
    from fastapi import HTTPException
    from zf.web.main_bot_team import _field

    action = body["action"]
    scope = digest_json([project, parent, subject])
    state = ctx.state_dir
    creating = action == "agenda_create"
    ident = digest_json(["agenda", scope, _field(body, "request_id")]).split(":")[1] if creating else _field(body, "id")
    with FileLock(state / "locks" / f"agenda-{scope.split(':')[1]}.lock", timeout_seconds=15):
        jobs = agenda(state, project, parent, subject)
        job = next((row for row in jobs if row["id"] == ident), None)
        if creating:
            if job:
                if job["digest"] != digest_json(body):
                    raise ValueError("Schedule request already used.")
                return {"ok": True, "job": job, "replayed": True}
            if sum(row["phase"] == "pending" for row in jobs) >= 8:
                raise ValueError("At most eight pending schedules per chat.")
            job = _new(ctx, project, parent, body, ident, scope)
        elif not job or body.get("checkout_id") != job["checkout_id"]:
            raise ValueError("Unknown schedule or checkout.")
        elif action == "agenda_cancel":
            if job["phase"] == "pending":
                job["phase"] = "cancelled"
        elif action == "agenda_resume" and body.get("confirmed") is True:
            if job["phase"] != "pending":
                raise ValueError("Only pending schedules can be resumed.")
        elif internal and action == "agenda_tick":
            if job["phase"] == "pending":
                if time.time() < job["due"]:
                    return {"job": job}
                before = len(job["runs"])
                try:
                    _advance(ctx, project, parent, subject, job, dispatch)
                except (HTTPException, ValueError, RuntimeError, OSError) as exc:
                    job.update(phase="blocked", reason=redact_text(str(exc))[:240])
                if len(job["runs"]) == before and job["phase"] == "pending":
                    return {"job": job}
        else:
            raise ValueError("Unknown schedule action.")
        _save(state, job)
        return {"ok": True, "job": job}


def assist(ctx, project, parent, subject, body, dispatch):
    """Ask a read-only reviewer about code or a specific accepted delivery."""
    from zf.web.main_bot_team import _field, team_action, team_view

    rid = _field(body, "request_id", 100)
    if not re.fullmatch(r"[\w-]+", rid):
        raise ValueError("Invalid request id.")
    lesson = body["action"] == "lesson"
    args = {}
    if lesson:
        member = next((m for m in team_view(ctx.state_dir, project, parent)["members"]
                       if m["id"] == body.get("member")), None)
        if not member or not body.get("acceptance"):
            raise ValueError("Choose an accepted member.")
        backend, checkout = member["backend"], member["checkout_id"]
        args = dict(relation="after", related=member["id"], related_turn=_field(body, "previous"),
                    acceptance=_field(body, "acceptance"))
        message = ("Based on this accepted result and repository, propose one reusable project lesson. "
                   "Return only a single plain line under 300 characters in the operator's language. "
                   "Include a file or verification step. Omit secrets, identifiers and personal data.")
    else:
        backend, checkout = _field(body, "backend"), _field(body, "checkout_id")
        message = ("Inspect relevant files in the selected working directory first. Cite only relative paths. "
                   "In the operator's language ask one "
                   "question at a time with a recommended answer and a file reference. After each answer, "
                   "clarify the next unresolved decision. When asked to finish, return a concise brief with "
                   "goal, exclusions and testable acceptance criteria. No implementation.\n"
                   + _field(body, "message", 1500))
    return team_action(ctx, project, parent, dict(
        action="dispatch", request_id="assist-" + rid, role="review",
        name=("Learn" if lesson else "Interview") + " · " + digest_json(rid).split(":")[1][:8],
        backend=backend, checkout_id=checkout, head=_field(body, "head"), message=message, **args,
    ), dispatch, subject=subject, purpose=body["action"])
