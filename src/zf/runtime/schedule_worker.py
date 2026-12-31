"""Resident timer host. A separate OS file lock guards each durable occurrence."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import logging
from threading import Event

from zf.core.state.atomic_io import atomic_write_text
from zf.runtime.project_schedules import ProjectSchedules
from zf.runtime.workflow_schedule import instant

log = logging.getLogger(__name__)


def heartbeat(state):
    return state / "project-schedules" / "availability.json"


def configured(state):
    # Lockfiles are disposable. Immutable definitions survive restores.
    return (state / "artifacts" / "project-schedules").is_dir()


def availability(state):
    try:
        body = json.loads(heartbeat(state).read_text())
        return {
            **body,
            "available": (datetime.now(timezone.utc) - instant(body["at"])).total_seconds() < 30,
        }
    except (OSError, TypeError, ValueError, KeyError):
        return {"available": False, "at": None}


def serve(project_ids, resolve, stop: Event, *, delay=5):
    """Re-resolve project scope and policy on every tick and immediately before dispatch."""
    tasks, cache = {}, {}

    def dispatch(pid, key):
        ctx = resolve(pid)
        s = ProjectSchedules(ctx.project_root, ctx.state_dir, ctx.config, pid)
        try:
            s._run(key, datetime.now(timezone.utc))
        except TimeoutError:
            pass
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="schedule") as pool:
        try:
            while not stop.is_set():
                errors = {}
                for pair, f in list(tasks.items()):
                    if f.done():
                        del tasks[pair]
                        if exc := f.exception():
                            errors.setdefault(pair[0], {})[pair[1]] = type(exc).__name__
                try:
                    ids = project_ids()
                except Exception:
                    log.exception("schedule scope unavailable")
                    ids = []
                for pid in ids:
                    try:
                        ctx = resolve(pid)
                        if not ctx.config or not configured(ctx.state_dir):
                            continue
                        s = cache.get(pid)
                        if not s or s.state != ctx.state_dir or s.config != ctx.config:
                            if s:
                                s.close()
                            cache[pid] = s = ProjectSchedules(
                                ctx.project_root, ctx.state_dir, ctx.config, pid
                            )

                        def enqueue(key, pid=pid):
                            if (pid, key) not in tasks and len(tasks) < 32:
                                tasks[pid, key] = pool.submit(dispatch, pid, key)

                        observed = s.tick(submit=enqueue)
                        heartbeat_data = {
                            "at": datetime.now(timezone.utc).isoformat(),
                            "errors": {**observed["errors"], **errors.get(pid, {})},
                        }
                        atomic_write_text(heartbeat(s.state), json.dumps(heartbeat_data))
                    except Exception as exc:
                        log.warning("project schedule unavailable %s: %s", pid, type(exc).__name__)
                for pid in set(cache) - set(ids):
                    cache.pop(pid).close()
                stop.wait(delay)
        finally:
            for s in cache.values():
                s.close()
