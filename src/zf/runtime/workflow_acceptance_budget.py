"""Bind an independent product gate to an explicit Requirement latency limit."""

from __future__ import annotations

import math
import re
from typing import Any, Mapping

from zf.runtime.workflow_requirement_specs import normalize_clarification_answers

_BUDGET_EN = (
    "What p95 latency limit do you approve for the mandatory independent product journey "
    "(at least 3 samples)? Enter a positive number in milliseconds (p95_budget_ms)."
)
_BUDGET_ZH = (
    "独立产品验收需要对必测用户流程至少采样 3 次。请确认 p95 延时上限（p95_budget_ms），"
    "仅填写正数，单位为毫秒。"
)
_BUDGET_QUESTIONS = {_BUDGET_EN, _BUDGET_ZH}
_VALUE = r"([0-9]+(?:\.[0-9]+)?)"
_ANSWER = re.compile(rf"(?:p95_budget_ms\s*[:=]\s*)?{_VALUE}\s*(?:ms|毫秒)?", re.I)
_LIMIT = re.compile(
    rf"(?:p95_budget_ms\s*[:=]\s*{_VALUE}|p95\s*(?:<=|≤|不超过|at most)\s*{_VALUE}\s*(?:ms|毫秒))",
    re.I,
)


def budget_question(requirement: Mapping[str, Any]) -> str:
    return _BUDGET_ZH if re.search(r"[一-龥]", requirement.get("objective", "")) else _BUDGET_EN


def _explicit_limit(text: str, *, answer: bool = False) -> float | None:
    # Accept only a complete limit clause. Observations, examples and other units
    # do not justify creating or converting a budget on the owner's behalf.
    match = (_ANSWER.fullmatch(text) if answer else None) or _LIMIT.fullmatch(text)
    if match:
        value = float(match[1] or match[2])
        if 0 < value < math.inf:
            return value
    return None


def valid_clarification(row: Mapping[str, str]) -> bool:
    return row["question"] not in _BUDGET_QUESTIONS or _explicit_limit(row["answer"], answer=True) is not None


def approved_budget_ms(requirement: Mapping[str, Any]) -> float | None:
    answers = normalize_clarification_answers(requirement.get("clarification_answers"))
    replies = {_explicit_limit(row["answer"], answer=True) for row in answers
               if row["question"] in _BUDGET_QUESTIONS}
    if replies:
        return replies.pop() if len(replies) == 1 else None
    sources = [requirement.get("objective", ""), *requirement.get("acceptance", []),
               *requirement.get("constraints", []), *(row["answer"] for row in answers)]
    limits = {_explicit_limit(part.strip()) for source in sources
              for part in re.split(r"[，,。;；\n]|\.(?=\s|$)", source)
              if re.search(r"(?<![a-z0-9_])p95(?![a-z0-9])", part, re.I)}
    return limits.pop() if len(limits) == 1 else None
