"""Controlled requests and durable timing for independent project jobs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from zf.core.events import EventWriter
from zf.core.events.factory import event_log_from_project
from zf.core.state.locks import FileLock
from zf.runtime.call_result_envelope import canonical_json_sha256 as digest
from zf.runtime.schedule_calendar import future, scheduled, text, validate, window
from zf.runtime.schedule_ledger import ScheduleLog, read_body, record, write_body
from zf.runtime.workflow_schedule import instant

UTC = timezone.utc


class ScheduleConflict(ValueError):
    pass


class ProjectSchedules:
    def __init__(self, root: Path, state: Path, config, project_id: str):
        self.root, self.state = Path(root), Path(state)
        self.config, self.project_id = config, project_id
        if (self.root / config.project.state_dir).resolve() != self.state.resolve():
            raise ValueError("schedule project state mismatch")
        self.policy = config.workflow.flow_metadata.get("schedule_policy", {})
        self.grant = digest(
            [
                str(self.root.resolve()),
                str(self.state.resolve()),
                config.project.name,
                {k: v for k, v in self.policy.items() if k != "templates"},
            ]
        )
        self.log = event_log_from_project(self.state, config=config)
        self.writer = EventWriter(self.log)
        self.ledger = ScheduleLog(self.state, self.log)
        self.locks = self.state / "locks" / "project-schedules"

    def close(self):
        self.log.close()

    def authorized(self, job):
        if job["owner"] != self.config.project.name or job["policy"] != self.grant:
            raise ScheduleConflict("project or schedule policy changed; review again")
        if self.policy.get("enabled", True) is not True:
            raise ScheduleConflict("scheduling disabled by project")
        if job["notify"] == "feishu" and self.policy.get("feishu") is not True:
            raise ScheduleConflict("project bot not authorized")
        if job["kind"] == "prompt":
            from zf.runtime.schedule_executors import check_profile

            check_profile(self.policy, job)

    def preview(self, data, now):
        j = validate(data)
        dates = future(j, now)
        result = {"job": j, "next": [t.isoformat() for t in dates]}
        if j["kind"] == "workflow":
            from zf.runtime.schedule_executors import candidates
            from zf.runtime.workflow_route_catalog import workflow_route_catalog

            routes = workflow_route_catalog(self.config)["routes"]
            if not any(r["route_id"] == j["route"] and r.get("available") for r in routes):
                raise ValueError("workflow route unavailable")
            result["candidates"] = candidates(self, j)
        if j["kind"] == "prompt":
            from zf.runtime.schedule_executors import check_profile

            check_profile(self.policy, j)
        return result

    def change(self, operation: str, payload: dict, *, now=None):
        now = now or datetime.now(UTC)
        key = text(payload, "id")
        if operation == "preview":
            return self.preview(payload.get("job"), now)
        if operation == "draft":
            from zf.runtime.schedule_prompts import draft

            return draft(self, payload)
        if operation == "accept":
            row = self.ledger.read().runs.get(text(payload, "occurrence"))
            if not row or row["status"] != "completed" or row["kind"] != "prompt":
                raise ValueError("completed prompt required")
            self.authorized(read_body(self.state, row["definition_ref"]))
            read_body(self.state, row["result_ref"])
            record(
                self,
                "checkpoint.accepted",
                {"occurrence": row["occurrence"], "accepted": True, "result_ref": row["result_ref"]},
                row["trace_id"],
            )
            return {"accepted": True}
        if operation in {"follow", "unfollow"}:
            from zf.runtime.schedule_follow import change

            return change(self, operation, payload, now)
        if operation in {"approve", "reconcile", "abandon"}:
            from zf.runtime.schedule_recovery import review

            return review(self, operation, payload, now)
        if operation == "run":
            request = text(payload, "request_id")
            if not key or not request:
                raise ValueError("id and stable request_id are required")
            return {"run": self._run(key, now, request, payload.get("revision"))}
        if operation == "notify":
            from zf.runtime.schedule_executors import redeliver

            return redeliver(self, text(payload, "occurrence"))
        if operation not in {"save", "pause", "resume", "delete"}:
            raise ValueError("unknown schedule operation")
        with FileLock(self.locks / "definitions", timeout_seconds=5):
            history = self.ledger.read()
            old = history.definitions.get(key)
            if key and (not old or old.get("deleted") or payload.get("revision") != old["revision"]):
                raise ScheduleConflict("stale schedule revision; refresh before editing")
            if operation == "save":
                job = self.preview(payload.get("job"), now)["job"]
                if old and old["kind"] != job["kind"]:
                    raise ScheduleConflict("create a separate schedule for a different executor")
            elif not old:
                raise ScheduleConflict("schedule does not exist")
            else:
                job = dict(old, enabled=operation == "resume", deleted=operation == "delete")
                if operation == "resume":
                    self.authorized(old)
                    if old["mode"] == "manual":
                        raise ValueError("choose a period first")
            job.update(
                id=key or uuid4().hex,
                revision=(old["revision"] if old else 0) + 1,
                effective_at=now.isoformat(),
                owner=self.config.project.name,
                policy=self.grant if operation == "save" else old["policy"],
            )
            if operation == "save":
                self.authorized(job)
            job_ref = write_body(self.state, job, "schedule_definition")
            record(
                self,
                "definition.changed",
                {
                    "id": job["id"],
                    "revision": job["revision"],
                    "operation": operation,
                    "at": now.isoformat(),
                    "definition_ref": job_ref,
                },
            )
            return {"job": job}

    def enqueue(self, payload, now, *, approval=None):
        """Publish the claim only. The resident host reopens the project before execution."""
        key = text(payload, "id")
        request = text(payload, "request_id")
        revision = payload.get("revision")
        if not key or not request or type(revision) is not int:
            raise ValueError("id, revision and stable request_id are required")
        token = digest([key, revision, "approval" if approval else "manual", request])
        # A retry while the worker holds its long execution lock still gets its receipt.
        if prior := self.ledger.read().runs.get(token):
            return prior
        return self._run(key, now, request, revision, enqueue=True, approval=approval)

    def view(self, now=None, *, query="", status="", since="", until=""):
        from zf.runtime.schedule_executors import capabilities

        now = now or datetime.now(UTC)
        history = self.ledger.read()
        jobs = []
        hours = [0] * 24
        for j in history.definitions.values():
            if j.get("deleted"):
                continue
            error = ""
            try:
                self.authorized(j)
                dates = future(j, now) if j["enabled"] else []
                if dates:
                    for slot in window(j, now, now + timedelta(hours=24), 1440):
                        hours[min(23, int(((slot - now).total_seconds() - 0.000001) // 3600))] += 1
            except (ValueError, KeyError, TypeError) as exc:
                error = str(exc)
                dates = []
            jobs.append({**j, "next": [t.isoformat() for t in dates], "error": error})

        def matches(row):
            if status and status != row["status"]:
                return False
            if since and instant(row["scheduled_at"]) < instant(since):
                return False
            if until and instant(row["scheduled_at"]) >= instant(until):
                return False
            return not query or any(
                query.lower() in str(row.get(k, "")).lower()
                for k in ("name", "id", "trace_id", "occurrence", "receipt_id")
            )

        runs = sorted(
            (r for r in history.runs.values() if matches(r)), key=lambda r: r["claimed_at"], reverse=True
        )
        from zf.runtime.schedule_recovery import project_outcomes

        from zf.runtime.schedule_follow import projection

        project_outcomes(history, runs[:500])
        return {
            "jobs": jobs,
            "follows": projection(self) if history.has_follows else [],
            "runs": runs[:500],
            "run_count": len(runs),
            "hours": hours,
            "as_of": now.isoformat(),
            "errors": history.errors,
            **capabilities(self),
        }

    def tick(self, now=None, *, submit=None):
        now = now or datetime.now(UTC)
        history = self.ledger.read()
        errors = dict(history.errors)
        if history.follows:
            from zf.runtime.schedule_follow import sweep

            try:
                sweep(self, now)
            except (ValueError, OSError, TypeError, KeyError) as exc:
                errors["follow"] = type(exc).__name__
        results = []
        for key, j in history.definitions.items():
            try:
                rows = [r for r in history.runs.values() if r["id"] == key]
                timers = [r for r in rows if r["revision"] == j["revision"] and r["trigger"] == "timer"]
                if not any(not r.get("finished_at") for r in rows) and (
                    j.get("deleted")
                    or not j["enabled"]
                    or scheduled(j, timers[-1] if timers else None, now) is None
                ):
                    continue
                if submit:
                    submit(key)
                    continue
                result = self._run(key, now)
                if result:
                    results.append(result)
            except TimeoutError:
                continue
            except Exception as exc:  # Report a single invalid job without starving others.
                errors[key] = type(exc).__name__
        return {"runs": results, "errors": errors}

    def _finish(self, row, now, result):
        from zf.runtime.schedule_executors import notify

        event = record(
            self,
            "execution.finished",
            {"occurrence": row["occurrence"], "finished_at": now.isoformat(), **result},
            row["trace_id"],
        )
        answer = {**row, **event.payload}
        if row.get("approval_ref"):
            from zf.runtime.schedule_inbox import close_reviews

            close_reviews(self, answer)
        if answer["status"] != "cancelled":
            notify(self, answer)
        return answer

    def _recover(self, row, history, now):
        from zf.runtime.schedule_recovery import recover

        result = recover(self, history, row)
        return self._finish(row, now, result or {"status": "needs_owner", "reason": "external_outcome_unknown"})

    def _run(self, key, now, manual="", revision=None, *, enqueue=False, approval=None):
        from zf.runtime.schedule_executors import AdmissionBusy, execute

        with FileLock(self.locks / digest(key), timeout_seconds=0.3 if enqueue else 0):
            history = self.ledger.read()
            j = history.definitions.get(key)
            if not j or (manual and (j.get("deleted") or j["revision"] != revision)):
                raise ScheduleConflict("stale definition")
            rows = [r for r in history.runs.values() if r["id"] == key]
            same = [r for r in rows if r["revision"] == j["revision"]]
            manual_key = digest([key, j["revision"], "approval" if approval else "manual", manual])
            if manual and manual_key in history.runs:
                return history.runs[manual_key]
            pending = next((r for r in rows if not r.get("finished_at")), None)
            if manual and pending and pending["occurrence"] != manual_key:
                raise ScheduleConflict("another occurrence is awaiting reconciliation")
            if pending and pending.get("started_at") and pending["status"] != "retry":
                return self._recover(pending, history, now)
            if pending and (
                pending["revision"] != j["revision"] or not j["enabled"] and pending["trigger"] == "timer"
            ):
                return self._finish(pending, now, {"status": "cancelled", "reason": "definition_changed"})
            if not j["enabled"] and not ((manual or pending) and j["mode"] == "manual"):
                raise ScheduleConflict("schedule paused")
            if any(r["status"] == "needs_owner" for r in rows):
                raise ScheduleConflict("unverified external outcome; reconcile before proceeding")
            try:
                self.authorized(j)
            except ValueError:
                if pending:
                    return self._finish(pending, now, {"status": "cancelled", "reason": "authorization_changed"})
                raise
            if pending:
                if pending.get("retry_at") and instant(pending["retry_at"]) > now:
                    return None
                row = pending
            else:
                timers = [r for r in same if r["trigger"] == "timer"]
                due = (
                    {"scheduled_at": now.isoformat(), "skipped": 0}
                    if manual
                    else scheduled(j, timers[-1] if timers else None, now)
                )
                if not due:
                    return None
                occurrence = manual_key if manual else digest([key, j["revision"], due["scheduled_at"]])
                if occurrence in history.runs:
                    return history.runs[occurrence]
                claim = record(
                    self,
                    "execution.claimed",
                    {
                        "id": key,
                        "revision": j["revision"],
                        "kind": j["kind"],
                        "name": j["name"],
                        "claimed_at": now.isoformat(),
                        **due,
                        "occurrence": occurrence,
                        "trigger": "manual" if manual else "timer",
                        **({"approval_ref": write_body(self.state, approval, "schedule_approval")}
                           if approval else {}),
                        "status": "claimed",
                        "definition_ref": write_body(self.state, j, "schedule_definition"),
                    },
                )
                row = {**claim.payload, "trace_id": claim.id}
            if enqueue:
                return row
            if self.ledger.read().definitions.get(key) != j:
                return self._finish(row, now, {"status": "cancelled", "reason": "definition_changed"})
            start = record(
                self,
                "execution.started",
                {
                    "occurrence": row["occurrence"],
                    "started_at": now.isoformat(),
                    "attempt": row.get("attempt", 0) + 1,
                    "status": "running",
                },
                row["trace_id"],
            )
            row.update(start.payload)
            began = datetime.now(UTC)
            try:
                result = execute(self, j, row, history, start)
            except AdmissionBusy:
                if row["attempt"] <= j["retries"] and row["trigger"] == "timer":
                    retry = record(
                        self,
                        "execution.retry",
                        {
                            "occurrence": row["occurrence"],
                            "retry_at": (
                                now + timedelta(seconds=min(60, 2 ** row["attempt"]))
                            ).isoformat(),
                            "status": "retry",
                        },
                        row["trace_id"],
                    )
                    return {**row, **retry.payload}
                result = {"status": "failed", "reason": "resource_busy"}
            except Exception as exc:
                from zf.runtime.schedule_recovery import recover

                fresh = self.ledger.read()
                result = recover(self, fresh, fresh.runs[row["occurrence"]]) or {
                    "status": "needs_owner", "reason": type(exc).__name__
                }
            if result["status"] != "needs_owner" and j["kind"] != "report":
                record(self, "execution.receipted", {
                    "occurrence": row["occurrence"],
                    "receipt_ref": write_body(self.state, result, "schedule_receipt"),
                }, start.id)
            return self._finish(row, now + (datetime.now(UTC) - began), result)


def controlled_change(control, payload, requested):
    action = "schedule-control"
    args = dict(requested=requested, action=action, requested_action=action, task_id=None)
    if (
        control.actor != "web"
        or control.surface != "web"
        or requested.actor != "web"
        or requested.type != "web.action.requested"
        or requested.payload.get("action") != action
        or not control.config
        or not control.project_root
        or requested.payload.get("request_hash") != digest(payload)
    ):
        return control._failed(**args, status_code=403, reason="authorized project request required")
    s = ProjectSchedules(
        control.project_root, control.state_dir, control.config, requested.payload["project_id"]
    )
    try:
        data = read_body(s.state, payload["input_ref"])
        if data.get("policy") != s.grant:
            raise ScheduleConflict("project policy changed; refresh to review")
        operation = text(data, "operation")
        if operation == "run":
            result = {"run": s.enqueue(data, datetime.now(UTC))}
        else:
            result = s.change(operation, data)
        queued = operation in ("run", "approve") and not result["run"].get("finished_at")
        status = "accepted" if queued else "completed"
        control._completed(**args, event=requested, status=status)
        return {"ok": True, "status": status, "_status_code": 202 if queued else 200, **result}
    except TimeoutError:
        return control._failed(**args, status_code=409, reason="schedule in progress")
    except (ValueError, KeyError, TypeError) as exc:
        return control._failed(
            **args, status_code=409 if isinstance(exc, ScheduleConflict) else 422, reason=str(exc)
        )
    finally:
        s.close()
