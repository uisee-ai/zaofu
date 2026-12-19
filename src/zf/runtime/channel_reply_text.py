"""Select human-authored reply fields without treating provider metadata as speech."""

from __future__ import annotations

import json
import re

BODY_FIELDS = ("reply", "content", "body", "message", "text", "answer", "markdown")
METADATA_FIELDS = ("consumed_message_digests", "consumed_contribution_refs", "consumed_contribution_digests")
INVALID_REPLY = "无法识别回复正文，请检查原始记录。"

_FENCED = re.compile(r"```(?:json)?[ \t]*\r?\n([\s\S]*?)\n[ \t]*```", re.I)
_NON_ADDRESS = re.compile(
    r'(?m)^[ \t]*(?:`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^[ \t]*(?:`{3,}|~{3,})[ \t]*$|\Z)'
    r'|^[ \t]*>.*$|`+[^`\n]*`+|“[^”]*”|"(?:[^"\\\n]|\\.)*"'
    r'|<quoted_room_history>[\s\S]*?(?:</quoted_room_history>|\Z)'
    r'|(?:https?://|www\.)[^\s]+|<!--[\s\S]*?(?:-->|\Z)'
)


def reply_body(raw: str) -> str:
    """Decode only a complete envelope with one unambiguous string body."""
    value = raw.strip()
    fenced = value.startswith("```")
    if fenced:
        fence = _FENCED.fullmatch(value)
        if not fence:
            return raw
        value = fence[1].strip()
    if not value.startswith("{"):
        return raw
    metadata = any(f'"{name}"' in value for name in METADATA_FIELDS)
    try:
        obj = json.loads(value)
    except (ValueError, RecursionError):
        recognized = metadata or any(f'"{name}"' in value for name in BODY_FIELDS)
        return INVALID_REPLY if recognized else raw
    metadata = any(name in obj for name in METADATA_FIELDS)
    fields = [name for name in BODY_FIELDS if name in obj]
    if len(fields) == 1 and isinstance(obj[fields[0]], str) and (
        metadata or (not fenced and set(obj) == {fields[0]})
    ):
        return obj[fields[0]] if obj[fields[0]].strip() else INVALID_REPLY
    return INVALID_REPLY if metadata else raw


def addressable_text(text: str) -> str:
    """Keep address boundaries when excluding quoted material, examples and URLs."""
    return _NON_ADDRESS.sub(" ", text) if "@" in text else text
