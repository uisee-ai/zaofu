"""Keep informational deliveries separate from human review requests in Inbox."""

from __future__ import annotations

from urllib.parse import urlencode

from zf.core.events import ZfEvent

from zf.runtime.call_result_envelope import canonical_json_sha256 as digest
from zf.runtime.operator_inbox_read import put_inbox_item
from zf.runtime.schedule_ledger import ACTOR, read_body

PREFIX = "schedule-review-"


def notifications(history):
    """Ordinary in-app deliveries only. Review messages have their own action queue."""
    rows = [
        row for row in history.runs.values()
        if row.get("channel") == "inbox" and row.get("delivery") == "delivered"
        and row.get("delivery_event_id") and not row.get("delivery_event_ids")
    ]
    rows.sort(key=lambda r: r["finished_at"], reverse=True)
    fields = ("name", "occurrence", "finished_at", "status", "delivery_event_id")
    return {"notices": [{k: row[k] for k in fields} for row in rows[:50]], "total": len(rows)}


def _key(row, identity):
    return PREFIX + digest([row["id"], row["revision"], identity])


def publish(service, row):
    """Multiple candidates need distinct approval links. Repeated scans update the same item."""
    requests = []
    if row["status"] == "needs_owner":
        requests.append((_key(row, row["occurrence"]), "核对外部回执"))
    elif row.get("proposed") and row.get("result_ref"):
        items = read_body(service.state, row["result_ref"])["candidates"]
        for item in items:
            if item["reason"] == "approval_required":
                requests.append(
                    (
                        _key(row, item["proposal_digest"]),
                        "审阅工作流提案 · " + item["task_id"],
                    )
                )
    emitted = []
    for key, title in requests:
        event = service.writer.append(
            ZfEvent(
                type="owner.visible_message.requested",
                actor=ACTOR,
                origin="kernel",
                causation_id=row["trace_id"],
                correlation_id=row["occurrence"],
                payload={
                    "message_id": key,
                    "fingerprint": key,
                    "source": ACTOR,
                    "title": title,
                    "summary": row["name"],
                    "schedule_occurrence": row["occurrence"],
                    "schedule_id": row["id"],
                    "revision": row["revision"],
                    "delivery_targets": ["inbox"],
                    "notification_policy": "inbox",
                    "human_action_required": True,
                    "review_kind": "receipt"
                    if row["status"] == "needs_owner"
                    else "proposal",
                },
            )
        )
        emitted.append(event.id)
    return emitted


def close_reviews(service, row):
    updates = {}
    if row.get("review_ref"):
        updates[_key(row, row["occurrence"])] = "resolved"
    if (
        row.get("approval_ref")
        and row.get("finished_at")
        and row["status"] != "needs_owner"
    ):
        approval = read_body(service.state, row["approval_ref"])
        updates[_key(row, approval["proposal_digest"])] = (
            "approved" if row.get("dispatched") else "superseded"
        )
    if not updates:
        return
    pending = set()
    for e in service.log.read_all():
        if e.actor != ACTOR or e.origin != "kernel":
            continue
        message = e.payload.get("message_id")
        if e.type == "owner.visible_message.requested":
            pending.add(message)
        elif e.type == "owner.visible_message.superseded":
            pending.discard(message)
    for key, status in updates.items():
        if key in pending:
            service.writer.append(
                ZfEvent(
                    type="owner.visible_message.superseded",
                    actor=ACTOR,
                    origin="kernel",
                    causation_id=row["trace_id"],
                    correlation_id=row["occurrence"],
                    payload={
                        "message_id": key,
                        "source": ACTOR,
                        "status": status,
                        "reason": "schedule_reviewed",
                    },
                )
            )


def project_review(items, event):
    data = event if isinstance(event, dict) else vars(event)
    if data.get("origin") != "kernel":
        return False
    payload = data.get("payload") or {}
    message = str(payload.get("message_id") or "")
    if data["type"] == "workflow.operation.settled" and data.get("actor") == "zf-cli":
        result = payload.get("admitted_call_result_ref") or {}
        if isinstance(result, dict) and result.get("ref") and result.get("sha256"):
            for item in items.values():
                if (
                    item.get("owner_route") == "schedule_follow"
                    and item["status"] == "pending"
                    and item["run_id"] == payload.get("workflow_run_id")
                    and item["source_operation_id"] == payload.get("operation_id")
                    and item["source_hash"] == payload.get("request_hash")
                ):
                    item.update(
                        status="resolved",
                        resolved_event_id=data["id"],
                        resolved_ts=data["ts"],
                    )
        return True
    if (
        data.get("actor") == "workflow-scheduler"
        and data["type"] == "owner.visible_message.requested"
        and message.startswith("follow-")
        and payload.get("source") == ACTOR
        and data.get("task_id")
        and payload.get("source_operation_id")
        and payload.get("source_hash")
    ):
        key = "approval:" + message
        put_inbox_item(
            items,
            key,
            {
                "id": key,
                "kind": "approval",
                "reviewable": True,
                "status": "pending"
                if payload.get("human_action_required")
                else "resolved",
                "title": payload["title"],
                "summary": payload["summary"],
                "owner_route": "schedule_follow",
                "run_id": data["correlation_id"],
                "source_operation_id": payload["source_operation_id"],
                "source_hash": payload["source_hash"],
                "source_actor": data["actor"],
                "source_role": data["actor"],
                "created_event_id": data["id"],
                "created_ts": data["ts"],
                "actions": [],
                "deep_link": "?" + urlencode({"page": "task", "task": data["task_id"]}),
                "deep_link_label": "查看原任务",
            },
        )
        return True
    if data.get("actor") != ACTOR:
        return False
    if data["type"] == "schedule.definition.changed":
        for item in items.values():
            if (
                item.get("schedule_id") == payload.get("id")
                and item["status"] == "pending"
                and item.get("revision") != payload.get("revision")
                and item.get("owner_route") == "schedule_approval"
            ):
                item.update(
                    status="superseded",
                    resolved_event_id=data["id"],
                    resolved_ts=data["ts"],
                )
        return True
    if not message.startswith(PREFIX):
        return False
    key = "approval:" + message
    if data["type"] == "owner.visible_message.superseded":
        if key in items:
            items[key].update(
                status=payload["status"],
                resolved_event_id=data["id"],
                resolved_ts=data["ts"],
            )
        return True
    if data["type"] != "owner.visible_message.requested":
        return False
    if not all(
        payload.get(k)
        for k in (
            "schedule_id",
            "revision",
            "review_kind",
            "schedule_occurrence",
            "title",
            "summary",
        )
    ):
        return False
    owner_check = payload["review_kind"] == "receipt"
    put_inbox_item(
        items,
        key,
        {
            "id": key,
            "kind": "approval",
            "reviewable": True,
            "status": "pending",
            "title": payload["title"],
            "summary": payload["summary"],
            "approval_ref": message,
            "owner_route": "schedule_receipt" if owner_check else "schedule_approval",
            "schedule_id": payload["schedule_id"],
            "revision": payload["revision"],
            "source_actor": ACTOR,
            "source_role": ACTOR,
            "created_event_id": data["id"],
            "created_ts": data["ts"],
            "resolved_event_id": "",
            "resolved_ts": "",
            "actions": [],
            "deep_link": "?"
            + urlencode(
                {"page": "automations", "occurrence": payload["schedule_occurrence"]}
            ),
            "deep_link_label": "查看定时任务",
        },
    )
    return True
