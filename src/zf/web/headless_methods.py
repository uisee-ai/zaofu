"""Supply document guidance without depending on the selected project's skills."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from zf.core.skills.provenance import resolve_builtin_skill_source

_METHOD = "zf-document-reading"
_MAX_BYTES = 64 * 1024


def turn_document_guidance(message: str, context: dict[str, Any]) -> str:
    """Inline explicit bindings only. The agent decides applicability for free text."""
    profile = context.get("agent_profile")
    skills = profile.get("skills") if isinstance(profile, dict) else None
    if (
        any(context.get(key) for key in ("source_documents", "plan_context", "plan_discussion", "plan_artifact_review"))
        or context.get("intent_type") == "plan_repair"
        or (isinstance(skills, list) and _METHOD in skills)
        or re.search(rf"(?<![a-zA-Z0-9_$])\${_METHOD}(?![a-zA-Z0-9_-])", message)
    ):
        return document_method_context()

    source = resolve_builtin_skill_source(_METHOD)
    if source is None or source.stat().st_size > _MAX_BYTES:
        return "The built-in PRD/Plan method is unavailable. Do not claim to have applied it."
    return (
        "Only for PRD/Plan authoring or review, read the built-in method at "
        f"{json.dumps(str(source), ensure_ascii=False)}. "
        f"If inaccessible, request ${_METHOD} inline. It grants no extra permissions."
    )


def document_method_context() -> str:
    name = _METHOD
    source = resolve_builtin_skill_source(name)
    if source is None:
        raise ValueError(f"built-in document method unavailable: {name}")
    with source.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError(f"built-in document method exceeds 64 KiB: {name}")
    return (
        "When authoring or reviewing a PRD/Plan, apply this supplied method. "
        "It grants no additional permissions or actions. Otherwise it is not applicable.\n"
        + json.dumps({"logical_ref": f"skills/{name}/SKILL.md",
                      "sha256": hashlib.sha256(raw).hexdigest(),
                      "content": raw.decode("utf-8")}, ensure_ascii=False)
    )
