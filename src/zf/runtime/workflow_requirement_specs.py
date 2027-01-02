"""Pure normalization helpers for versioned Workflow requirement specs."""

from __future__ import annotations

from typing import Any, Mapping

from zf.runtime.workflow_request_concurrency import WorkflowRequestError
from zf.runtime.workflow_request_io import now_iso, strings


ISSUE_DELIVERY_QUESTION = "How should this follow-up Issue be delivered? Choose report_only or ship_candidate."


def _follow_up(spec: Mapping[str, Any]) -> bool:
    binding = spec.get("task_input_binding") or {}
    parent = binding.get("issue_delivery_parent")
    return bool(parent and binding.get("task_id") and parent != binding["task_id"])


def issue_delivery_choice(spec: Mapping[str, Any]) -> str:
    """Only a version-bound answer to the kernel's question can affect the controller."""
    if not _follow_up(spec):
        return ""
    for item in spec.get("clarification_answers") or []:
        if item["question"] == ISSUE_DELIVERY_QUESTION:
            if item["answer"] not in ("report_only", "ship_candidate"):
                raise WorkflowRequestError("Invalid follow-up Issue delivery policy.")
            return item["answer"]
    return ""


def validate_delivery_answer(
    current: dict[str, Any], answers: list[dict[str, str]] | None, questions: list[str] | None,
    *, revision_bound: bool,
) -> None:
    if not _follow_up(current):
        return
    question = ISSUE_DELIVERY_QUESTION
    pending = question in current["open_questions"]
    choices = [a.get("answer") for a in answers or [] if str(a.get("question")).strip() == question]
    if choices:
        if (not revision_bound or not pending or len(choices) != 1
                or choices[0] not in ("report_only", "ship_candidate")):
            raise WorkflowRequestError("Choose one delivery policy for the current follow-up Issue revision.")
    elif pending and questions is not None and question not in questions:
        raise WorkflowRequestError("The follow-up Issue delivery policy is required.")


def build_requirement_spec(
    manifest: dict[str, Any],
    intake: dict[str, Any],
    *,
    revision: int,
    confirmed: bool,
) -> dict[str, Any]:
    return normalize_requirement_spec(
        {
            "schema_version": "requirement-spec.v1",
            "request_id": str(manifest.get("request_id") or ""),
            "project_id": str(manifest.get("project_id") or ""),
            "kind": str(
                manifest.get("kind") or intake.get("effective_kind") or "issue"
            ),
            "revision": revision,
            "objective": str(
                manifest.get("objective") or intake.get("objective") or ""
            ),
            "source_ref": str(manifest.get("source_ref") or ""),
            "source_refs": dict(manifest.get("source_refs") or {}),
            "artifact_refs": list(manifest.get("artifact_refs") or []),
            "task_input_binding": dict(
                manifest.get("task_input_binding") or {}
            ),
            "task_input_contract_ref": str(
                manifest.get("task_input_contract_ref") or ""
            ),
            "task_input_contract_digest": str(
                manifest.get("task_input_contract_digest") or ""
            ),
            "source_root": str(
                manifest.get("source_root") or intake.get("source_root") or ""
            ),
            "target_root": str(
                manifest.get("target_root") or intake.get("target_root") or ""
            ),
            "scope": strings(intake.get("scope") or manifest.get("scope")),
            "acceptance": strings(
                intake.get("acceptance") or manifest.get("acceptance")
            ),
            "constraints": strings(
                intake.get("constraints") or manifest.get("constraints")
            ),
            "open_questions": strings(
                intake.get("open_questions") or manifest.get("open_questions")
            ),
            "clarification_answers": normalize_clarification_answers(
                intake.get("clarification_answers")
                or manifest.get("clarification_answers")
            ),
            "confirmed": confirmed,
            "created_at": str(manifest.get("created_at") or now_iso()),
            "updated_at": now_iso(),
        }
    )


def normalize_requirement_spec(spec: dict[str, Any]) -> dict[str, Any]:
    out = dict(spec)
    for key in ("acceptance", "constraints", "open_questions", "scope"):
        out[key] = strings(out.get(key))
    out["clarification_answers"] = normalize_clarification_answers(
        out.get("clarification_answers")
    )
    if _follow_up(out) and not issue_delivery_choice(out) and ISSUE_DELIVERY_QUESTION not in out["open_questions"]:
        out["open_questions"].insert(0, ISSUE_DELIVERY_QUESTION)
    return out


def normalize_clarification_answers(value: object) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    answers: list[dict[str, str]] = []
    positions: dict[str, int] = {}
    for raw in value:
        if not isinstance(raw, dict):
            continue
        question = str(raw.get("question") or "").strip()
        answer = str(raw.get("answer") or "").strip()
        if not question or not answer:
            continue
        item = {"question": question, "answer": answer}
        if question in positions:
            answers[positions[question]] = item
        elif len(answers) < 32:
            positions[question] = len(answers)
            answers.append(item)
    return answers


def merge_clarification_answers(
    current: object,
    updates: object,
) -> list[dict[str, str]]:
    return normalize_clarification_answers(
        [
            *normalize_clarification_answers(current),
            *normalize_clarification_answers(updates),
        ]
    )


__all__ = [
    "build_requirement_spec",
    "merge_clarification_answers",
    "normalize_clarification_answers",
    "normalize_requirement_spec",
]
