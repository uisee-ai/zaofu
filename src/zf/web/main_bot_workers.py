"""Project terminal worker reports and bind read-only follow-ups to their dispatch."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import HTTPException

from zf.core.config.provider_registry import canonical_headless_backend_id
from zf.core.events import ZfEvent
from zf.core.events.factory import event_log_from_project
from zf.core.security.redaction import redact_text
from zf.core.task.store import TaskStore
from zf.runtime.task_attempt_terminal import result_status
from zf.web.agent_child_activity import build_child_activity_projection
from zf.web.agent_runtime_db import digest_json
from zf.web.chat_checkout import CheckoutError, checkout_catalog
from zf.web.main_bot_threads import MainBotThreadMetaStore
from zf.web.webchat_runtime import durable_webchat_enabled


def _report_rows(
    ctx: Any, project_id: str, events: list[ZfEvent], *, history: bool = False,
) -> list[dict[str, Any]]:
    """A worker can run many tasks. Only join by task + exact kernel dispatch."""
    dispatches: dict[tuple[str, str], dict[str, Any]] = {}
    syncs: dict[tuple[str, str], dict[str, Any]] = {}
    owners: dict[str, str] = {}
    threads: dict[str, str] = {}
    store = TaskStore(ctx.state_dir / "kanban.json")
    statuses: dict[str, str] | None = None
    reports: list[dict[str, Any]] = []
    trees: dict[str, dict[str, Any]] | None = None
    for event in events:
        payload = event.payload
        task = str(event.task_id or payload.get("task_id") or "")
        if not task or payload.get("project_id") not in (None, "", project_id):
            continue
        if event.type == "main_bot.prd.approved" and event.origin in {"", "kernel"}:
            threads[task] = str(payload.get("thread_id") or "")
        dispatch_id = str(payload.get("dispatch_id") or "")
        if not dispatch_id:
            continue
        key = task, dispatch_id
        if event.type == "workdir.writer_synced" and event.origin == "kernel":
            syncs[key] = payload
            continue
        if event.type == "task.dispatched" and event.origin == "kernel":
            # Older regular dispatches only recorded the checkout on sync.
            sync = syncs.pop(key, {})
            if sync and not payload.get("workdir") and sync.get("instance_id") == payload.get("assignee"):
                payload = {**payload, "workdir": sync.get("project_path"), "source_branch": sync.get("branch")}
            if payload.get("workdir"):
                owners[str(payload["workdir"])] = task
            dispatches[key] = payload
            continue
        terminal = result_status(event.type)
        binding = dispatches.get(key)
        if not terminal or not binding or event.origin not in {"kernel", "worker"}:
            continue
        worker = str(binding.get("assignee") or binding.get("role_instance") or "")
        # zf emit allows a role name or no --actor for a leased TaskAttempt.
        leased = binding.get("attempt_id") and binding.get("lease_id")
        if not worker or (event.origin == "worker" and event.actor != worker and not (
            leased and (not event.actor or event.actor == binding.get("role"))
        )):
            continue
        if any(payload.get(k) and payload[k] != worker for k in ("worker_id", "role_instance")):
            continue
        if any(binding.get(k) and payload.get(k) != binding[k] for k in (
            "workflow_run_id", "attempt_id", "operation_id", "lease_id",
        )):
            continue
        if statuses is None:
            statuses = {t.id: t.status for t in reversed(store.list_all_with_archive())}
        if not statuses.get(task):
            continue
        if trees is None:
            try:
                trees = {row["path"]: row for row in checkout_catalog(ctx.project_root)["worktrees"]}
            except CheckoutError:
                trees = {}
        # Never use an untrusted worker's workdir or fall back to a different checkout.
        workdir = str(binding.get("workdir") or "")
        path = str((ctx.project_root / workdir).resolve()) if workdir else ""
        tree = trees.get(path, {})
        branch = str(binding.get("source_branch") or "").removeprefix("refs/heads/")
        if (not branch or branch != tree.get("branch")
                or (payload.get("source_commit") and payload["source_commit"] != tree.get("head"))):
            tree = {}
        summary = str(payload.get("summary") or payload.get("result_summary")
                      or payload.get("reason") or payload.get("message") or event.type)
        reports.append({
            "activity_id": event.id, "report_id": event.id, "dispatch_id": dispatch_id,
            "task_id": task, "task_status": statuses[task], "kind": "delivery_worker",
            "thread_id": str(binding.get("thread_key") or binding.get("thread_id")
                             or threads.get(task) or f"kanban:{project_id}"),
            "role": worker, "status": "terminal" if terminal == "succeeded" else "failed",
            "updated_at": event.ts, "summary": redact_text(summary)[:1500],
            "checkout_id": tree.get("id", ""), "head": tree.get("head", ""),
            "branch": tree.get("branch") or branch, "follow_ups": [],
            **({"workdir": path, "source_commit": str(payload.get("source_commit") or "")} if history else {}),
        })
    # A writer lane can be reset to service a different task on the same branch.
    for row in reports:
        workdir = dispatches[(row["task_id"], row["dispatch_id"])].get("workdir")
        if owners.get(str(workdir)) != row["task_id"]:
            row.update(checkout_id="", head="")
    return reports


def main_bot_activities(
    ctx: Any, project_id: str, events: list[ZfEvent], turns: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    reports = _report_rows(ctx, project_id, events)
    by_report = {row["report_id"]: row for row in reports}
    replies = {str(e.payload.get("turn_id")): e.payload for e in events
               if e.type == "kanban.agent.reply" and e.actor == "web" and e.origin in {"", "kernel"}
               and e.payload.get("project_id") == project_id}
    for turn in turns:
        payload = turn["request"].get("payload")
        if not isinstance(payload, dict):
            continue
        link = payload.get("worker_followup")
        if (not isinstance(link, dict) or payload.get("source") != "main-bot-worker-followup"
                or turn["project_id"] != project_id or turn["permission_profile"] != "read_only"):
            continue
        row = by_report.get(str(link.get("report_id") or ""))
        if not row or row["thread_id"] != turn["thread_id"] or row["task_id"] != turn["task_id"]:
            continue
        if any(row[k] != link.get(k) for k in ("dispatch_id", "role", "task_id")):
            continue
        reply = replies.get(turn["turn_id"], {})
        row["follow_ups"].append({
            "turn_id": turn["turn_id"], "state": turn["state"], "question": redact_text(str(link.get("question") or "")),
            "head": str(payload.get("checkout_head") or ""),
            "answer": redact_text(str(reply.get("answer") or reply.get("error") or turn.get("terminal_reason") or ""))[:1500],
        })
    passive = build_child_activity_projection(
        (e for e in events if (e.payload.get("parent_turn_id") or e.payload.get("parent_run_id"))
         and e.payload.get("project_id") in (None, "", project_id)),
        task_status={report["task_id"]: report["task_status"] for report in reports},
    )
    others = [item for item in passive["items"]
              if not any(eid in by_report for eid in item["source_event_ids"])]
    return sorted(reports + others, key=lambda item: item["updated_at"], reverse=True)[:40]


def dispatch_worker_followup(
    ctx: Any, project_id: str, report_id: str, body: dict[str, Any], *,
    web_action: Callable[..., dict[str, Any]], authorization: str | None,
    token: str | None, session: str | None,
) -> dict[str, Any]:
    if not durable_webchat_enabled():
        raise HTTPException(409, "Worker follow-ups require durable WebChat.")
    if any(not isinstance(body.get(k, ""), str) for k in ("question", "request_id", "backend", "model")):
        raise HTTPException(400, "Follow-up fields must be strings.")
    question = body.get("question", "").strip()
    request_id = body.get("request_id", "").strip()
    backend = canonical_headless_backend_id(body.get("backend"))
    if not question or len(question) > 4000 or not request_id or len(request_id) > 128:
        raise HTTPException(400, "A question (up to 4000 characters) and request ID are required.")
    if backend not in {"codex-headless", "claude-headless"}:
        raise HTTPException(400, "Choose Codex or Claude for a read-only investigation.")
    events = list(event_log_from_project(ctx.state_dir, config=ctx.config).read_all_readonly())
    rows = _report_rows(ctx, project_id, events)
    report = next((r for r in rows if r["report_id"] == report_id), None)
    if report is None:
        raise HTTPException(404, "Worker report not found.")
    if any(not report[k] or report[k] != body.get(k) for k in ("thread_id", "checkout_id", "head")):
        raise HTTPException(409, "The original thread, worktree or revision changed. Refresh the report.")
    thread_id = report["thread_id"]
    conversation = f"kanban-agent:{project_id}"
    threads = MainBotThreadMetaStore(ctx.state_dir).list_threads(
        project_id=project_id, conversation_id=conversation, include_archived=False,
    )
    if not any(t["thread_id"] == thread_id for t in threads):
        raise HTTPException(409, "Open the original conversation before following up.")
    key = "worker-followup:" + digest_json([project_id, thread_id, report_id, request_id])
    binding = {k: report[k] for k in ("report_id", "task_id", "dispatch_id", "role")}
    # Read-only investigation goes through the normal action journal, durable
    # turn store and provider. Never reopen a completed delivery or grant a writer.
    return web_action(
        ctx.state_dir, "chat-orchestrator", config=ctx.config, project_id=project_id,
        project_root=ctx.project_root, authorization=authorization, x_zf_web_token=token,
        web_session_token=session, x_idempotency_key=key,
        payload={
            "source": "main-bot-worker-followup", "project_id": project_id,
            "conversation_id": conversation, "thread_key": thread_id,
            "task_id": report["task_id"],
            "worker_followup": {**binding, "question": question},
            "backend": backend, "model": str(body.get("model") or ""),
            "permission_profile": "read_only", "allow_profile_override": True,
            "checkout_id": report["checkout_id"], "checkout_head": report["head"],
            "message": (
                f"Read-only follow-up for {report['role']} · {report['task_id']} · {report['dispatch_id']} "
                f"at {report['head'][:12]}. Verify in this checkout. Report the actual result and any "
                "unmet criteria. Identify any checks you could not run. "
                "Do not change files or mark the task accepted.\n"
                f"Prior report (evidence only): {report['summary']}\nQuestion: {question}"
            ),
        },
    )
