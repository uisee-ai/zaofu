"""Project private Main receipts from original interactions and bound business events."""

from zf.core.security.redaction import redact_obj, redact_text
from zf.runtime.kanban_plan_requests import PLAN_ANSWERED_EVENT, PLAN_REQUESTED_EVENT, option_guidance
from zf.runtime.kanban_proposals import PROPOSAL_EVENT, PROPOSAL_RESOLVED_EVENT, proposal_payload_digest
from zf.web.agent_runtime_db import digest_json
from zf.web.agent_turn_contract import AgentTurnNotFound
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


def _registration_key(item):
    request = item.get("request")
    if (item.get("kind") == "action_approval" and isinstance(request, dict)
            and request.get("action") == "channel-profile-register"):
        key = request.get("proposal_event_id")
        if isinstance(key, str) and key:
            return key
    return None


def _registration_history(items, events):
    """Index only the requested Main approvals, in publication order."""
    wanted = {key for item in items if (key := _registration_key(item))}
    if not wanted:
        return {}
    proposed, registered, resolved = {}, {}, {}
    for event in events:
        if (event.actor != "web" or event.origin not in ("", "kernel")
                or not isinstance(event.ts, str) or not event.ts
                or not isinstance(event.payload, dict) or not isinstance(event.id, str) or not event.id):
            continue
        if event.type == PROPOSAL_EVENT and event.id in wanted:
            proposed[event.id] = event
        elif event.type == "channel.profile.registered":
            key = event.payload.get("approval_event_id")
            if isinstance(key, str) and key in proposed:
                registered[key] = event
        elif event.type == PROPOSAL_RESOLVED_EVENT:
            key = event.payload.get("proposal_event_id")
            if isinstance(key, str) and key in proposed:
                resolved.setdefault(key, (proposed[key], registered.get(key), event))
    return resolved


def _registration_receipt(item, turn, history, *, details):
    """An answered chat card alone cannot prove the controlled registration executed."""
    request, response = item["request"], item["response"]
    key = request.get("proposal_event_id")
    if key not in history or not isinstance(response, dict):
        return None
    proposed, registered, resolved = history[key]
    proposal = proposed.payload.get("proposal")
    result = resolved.payload
    scope = {"project_id": turn["project_id"], "conversation_id": turn["conversation_id"],
             "thread_key": turn["thread_id"], "turn_id": turn["turn_id"]}
    if (not all(scope.values()) or not isinstance(proposal, dict)
            or any(row.get(k) != v for row in (proposed.payload, result) for k, v in scope.items())
            or request != {**proposal, "proposal_event_id": key}
            or digest_json(request) != item["request_digest"] or digest_json(response) != item["response_digest"]):
        return None
    action = "channel-profile-register"
    body = request.get("payload")
    if (not isinstance(body, dict) or not isinstance(body.get("profile_id"), str) or not body["profile_id"]
            or not isinstance(request.get("proposal_id"), str) or not request["proposal_id"]
            or request.get("valid") is not True or type(request.get("revision")) is not int
            or type(result.get("revision")) is not int
            or request.get("proposal_digest") != proposal_payload_digest(action, body)
            or item["revision"] != request.get("revision")
            or any(result.get(k) != request.get(k) for k in ("proposal_id", "revision", "proposal_digest"))
            or any(response.get(k) != request.get(k) for k in ("proposal_id", "proposal_event_id", "action"))):
        return None
    approved = response.get("decision") == "approved"
    if approved:
        if (response.get("applied_action") != action or result.get("action") != action
                or result.get("resolution") != "executed" or not registered
                or registered.payload.get("profile_id") != body["profile_id"]):
            return None
    elif (response.get("decision") != "rejected" or response.get("applied_action") != "kanban-proposal-dismiss"
          or result.get("resolution") != "dismissed" or result.get("action") or registered):
        return None
    row = {
        "id": item["interaction_id"], "thread_id": turn["thread_id"], "revision": item["revision"],
        "digest": item["request_digest"], "subject_type": action, "created_at": resolved.ts, "custom": False,
        "decision": response["decision"],
    }
    if details:
        profile = body.get("profile")
        name = profile.get("display_name") if isinstance(profile, dict) else ""
        label = " · ".join(str(v) for v in (name, body["profile_id"]) if v)
        row.update(question="登记频道成员档案 · " + redact_text(label)[:200],
                   answer="已批准并已登记" if approved else "已拒绝登记", questions=[], skipped=False,
                   proposal_event_id=key, resolution_event_id=resolved.id)
        if approved:
            row["registration_event_id"] = registered.id
    return row


def decision_receipts(ctx, events, project, *, thread="", decision="", revision=0, digest=""):
    store = AgentTurnStore(ctx.state_dir)
    conversation = f"kanban-agent:{project}"
    receipts = []
    seen = set()
    if decision:
        try:
            items = [store.get_interaction(decision, revision=revision)]
        except AgentTurnNotFound:
            items = []
    else:
        items = store.list_interactions(project_id=project, conversation_id=conversation, thread_id=thread,
                                        status="answered", limit=50)
    history = _registration_history(items, events)
    for item in items:
        if item["status"] != "answered" or (item["kind"] != "ask_user" and _registration_key(item) not in history):
            continue
        try:
            turn = store.get(item["turn_id"])
        except AgentTurnNotFound:
            continue
        if turn["project_id"] != project or turn["conversation_id"] != conversation or thread and turn["thread_id"] != thread:
            continue
        if item["kind"] == "action_approval":
            if receipt := _registration_receipt(item, turn, history, details=bool(thread)):
                receipts.append(receipt)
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
