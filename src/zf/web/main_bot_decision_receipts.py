"""Read Main Agent answer receipts from the original interaction or bound Plan event."""

from zf.core.security.redaction import redact_obj, redact_text
from zf.runtime.kanban_plan_requests import PLAN_ANSWERED_EVENT, PLAN_REQUESTED_EVENT, option_guidance
from zf.web.agent_turn_store import AgentTurnStore
from zf.web.decision_answer import custom_response


def _receipt(item_id, thread, revision, digest, request, response, timestamp, *, details):
    row = {
        "id": item_id, "thread_id": thread, "revision": revision, "digest": digest,
        "subject_type": request.get("subject_type", ""), "created_at": timestamp,
        "custom": custom_response(response),
    }
    if details:
        questions = request.get("questions") or [request]
        row["question"] = redact_text(str(request.get("header") or questions[0].get("question") or ""))
        row["answer"] = redact_text(str(response.get("answer") or ""))
        row["skipped"] = response.get("skipped") is True
        row["questions"] = redact_obj([{
            "id": q.get("id") or q.get("question_id"), "question": q.get("question") or q.get("text"),
            "options": [
                {**{key: o[key] for key in ("label", "id", "description", "recommended") if key in o},
                 **option_guidance(o)} if isinstance(o, dict) else o
                for o in (q.get("options") or [])
            ],
        } for q in questions if isinstance(q, dict)])
    return row


def decision_receipts(ctx, events, project, *, thread="", decision="", revision=0, digest=""):
    store = AgentTurnStore(ctx.state_dir)
    conversation = f"kanban-agent:{project}"
    receipts = []
    seen = set()
    if decision:
        from zf.web.agent_turn_contract import AgentTurnNotFound
        try:
            items = [store.get_interaction(decision, revision=revision)]
        except AgentTurnNotFound:
            items = []
    else:
        items = store.list_interactions(project_id=project, conversation_id=conversation, thread_id=thread,
                                        status="answered", limit=50)
    for item in items:
        if item["kind"] != "ask_user" or item["status"] != "answered":
            continue
        turn = store.get(item["turn_id"])
        if turn["project_id"] != project or turn["conversation_id"] != conversation or thread and turn["thread_id"] != thread:
            continue
        req = item["request"]
        seen.add(req.get("request_event_id"))
        receipts.append(_receipt(item["interaction_id"], turn["thread_id"], item["revision"], item["request_digest"],
                                 req, item["response"], item["updated_at"], details=bool(thread)))
    requests = {e.id: e.payload.get("request") or e.payload.get("plan_request") or {}
                for e in events if e.type == PLAN_REQUESTED_EVENT}
    for event in reversed(events):
        if event.type != PLAN_ANSWERED_EVENT:
            continue
        answer = event.payload
        event_id = answer.get("request_event_id")
        req = requests.get(event_id)
        if not req or event_id in seen or decision and event_id != decision:
            continue
        if (req.get("project_id") not in ("", None, project)
                or req.get("conversation_id") not in ("", None, conversation)
                or answer.get("project_id") not in ("", None, project)):
            continue
        source = req.get("thread_key") or req.get("thread_id") or f"kanban:{project}"
        if thread and source != thread:
            continue
        if (not answer.get("request_digest") or not answer.get("revision")
                or answer["request_digest"] != req.get("request_digest") or answer["revision"] != req.get("revision")):
            continue
        seen.add(event_id)
        receipts.append(_receipt(event_id, source, answer["revision"], answer["request_digest"], req, answer,
                                 str(event.ts or ""), details=bool(thread)))
        if len(seen) >= 100 and not decision:
            break
    if decision:
        return [r for r in receipts if (r["id"], r["revision"], r["digest"]) == (decision, revision, digest)]
    return sorted(receipts, key=lambda r: r["created_at"], reverse=True)[:12]
