"""Read-only links between open fact questions and explicit directed replies."""

import re


def fact_reply_refs(questions, messages: list[dict], replies: list[dict]) -> list[dict]:
    """Correlate an exact question mention with a completed target turn, never a verdict."""
    facts = {(q["thread_id"], q["question_id"]): q for q in questions
             if q.get("kind") == "fact" and q.get("status") == "open"
             and q.get("thread_id") and q.get("question_id") and q.get("target_member_id")}
    if not facts:
        return []
    by_id = {m.get("message_id"): m for m in messages}
    answers = {(m.get("refs") or {}).get("request_id"): m for m in messages if m.get("role") == "assistant"}
    links = {}
    for reply in replies:
        request = reply.get("request_id")
        target = reply.get("target_member_id")
        thread = reply.get("thread_id")
        prompt = by_id.get(reply.get("message_id")) or {}
        answer = answers.get(request) or {}
        if (not request or reply.get("status") != "completed" or prompt.get("role") != "user"
                or target not in (prompt.get("mentions") or []) or answer.get("member_id") != target
                or thread != prompt.get("thread_id") or thread != answer.get("thread_id")
                or not answer.get("message_id") or not reply.get("run_id")
                or (answer.get("refs") or {}).get("run_id") != reply["run_id"]):
            continue
        for key in re.findall(r"(?<![\w-])q-[A-Za-z0-9_-]+(?![\w-])", str(prompt.get("text") or "")):
            question = facts.get((thread, key))
            if (question and question["target_member_id"] == target
                    and str(prompt.get("ts") or "") >= str(question.get("ts") or "")):
                links[thread, key] = dict(thread_id=thread, question_id=key, member_id=target,
                                          request_id=request, run_id=reply["run_id"], message_id=answer["message_id"])
    return list(links.values())
