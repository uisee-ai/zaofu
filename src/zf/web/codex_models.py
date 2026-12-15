"""Use the same live Codex model list for the picker and override restoration."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

Request = Callable[[str, dict[str, Any]], dict[str, Any]]


def read_codex_models(request: Request) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cursor: str | None = None
    seen: set[str] = set()
    for _ in range(10):
        page = request("model/list", {"limit": 100, "cursor": cursor})
        for item in page.get("data", []):
            if not isinstance(item, dict) or item.get("hidden"):
                continue
            model = str(item.get("model") or "").strip()
            if not model or len(model) > 128:
                continue
            efforts = [
                str(option.get("reasoningEffort") or "")
                for option in item.get("supportedReasoningEfforts", [])
                if isinstance(option, dict) and option.get("reasoningEffort")
            ]
            rows.append({
                "model": model,
                "label": str(item.get("displayName") or model),
                "default": bool(item.get("isDefault")),
                "default_effort": str(item.get("defaultReasoningEffort") or ""),
                "efforts": efforts,
            })
        next_cursor = str(page.get("nextCursor") or "")
        if not next_cursor:
            break
        if next_cursor in seen:
            raise RuntimeError("provider repeated model cursor")
        seen.add(next_cursor)
        cursor = next_cursor
    else:
        raise RuntimeError("provider model catalog exceeds page limit")
    return rows


def codex_default_effort(request: Request, model: str) -> str:
    """Only the original model's own advertised default can stand in for a null effort."""
    matches = [row for row in read_codex_models(request) if row["model"] == model]
    if len(matches) != 1:
        return ""
    row = matches[0]
    effort = row["default_effort"]
    return effort if effort and effort in row["efforts"] else ""
