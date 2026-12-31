"""Validate custom directions against the original question before consuming a turn."""

from zf.web.agent_turn_contract import AgentTurnConflict


def _answers(response: dict) -> list:
    rows = response.get("answers")
    return rows if isinstance(rows, list) and rows else [response]


def _is_other(row: object) -> bool:
    return isinstance(row, dict) and (
        row.get("option_id") == "other" or isinstance(row.get("option_ids"), list) and "other" in row["option_ids"]
    )


def has_custom_direction(response: dict) -> bool:
    return _is_other(response) or any(_is_other(row) for row in _answers(response))


def custom_response(response: dict) -> bool:
    plan = response.get("plan_response")
    return has_custom_direction(response) or isinstance(plan, dict) and has_custom_direction(plan)


def draft_message(answer: str) -> str:
    return "Draft a revised plan for review using the owner's direction:\n" + answer


def validate_custom_direction(request: dict, response: dict, *, resume: bool) -> None:
    plan = response.get("plan_response")
    bound = isinstance(plan, dict)
    if not custom_response(response):
        return
    if not resume or response.get("applied_action") or response.get("approved") or response.get("skipped"):
        raise AgentTurnConflict("a custom direction can only continue discussion")
    if bound and (
        not request.get("request_event_id") or plan.get("request_event_id") != request["request_event_id"]
        or plan.get("request_id") != request.get("request_id")
        or plan.get("revision") != request.get("revision")
    ):
        raise AgentTurnConflict("custom direction belongs to a different plan")

    questions = request.get("questions") or [request]
    by_id = {q.get("id") or q.get("question_id") or f"question-{i}": q for i, q in enumerate(questions, 1)}
    envelopes = [plan] if bound else []
    if not bound or response.get("option_id") or response.get("answers"):
        envelopes.append(response)
    accepted: list[tuple[str, str]] | None = None
    for envelope in envelopes:
        directions = []
        for row in _answers(envelope):
            if not _is_other(row):
                continue
            qid = row.get("question_id") or (next(iter(by_id)) if len(by_id) == 1 else "")
            question = by_id.get(qid)
            if question is None or row.get("option_id") != "other" or row.get("option_ids", ["other"]) != ["other"]:
                raise AgentTurnConflict("a custom direction must be the only choice for its question")
            # Existing action Plans accept a revision request through the Plan gate.
            revisable = bound and (request.get("submit_action") or any(
                isinstance(o, dict) and o.get("submit_action") for o in question.get("options", [])
            ))
            allowed = next((q[key] for q in (question, request) for key in
                            ("allow_other", "allowOther", "isOther", "is_other") if key in q), False)
            value = row.get("answer")
            if not (allowed is True or revisable) or not isinstance(value, str) or not value.strip():
                raise AgentTurnConflict("custom direction is unavailable or empty")
            directions.append((qid, value.strip()))
        if not directions or (accepted is not None and accepted != directions):
            raise AgentTurnConflict("custom direction does not match the submitted plan answer")
        submitted_text = "\n".join(str(row.get("answer") or "").strip()
                                   for row in _answers(envelope) if isinstance(row, dict))
        if str(response.get("answer") or "").strip() != submitted_text:
            raise AgentTurnConflict("reviewed text does not match the custom answer")
        accepted = directions
