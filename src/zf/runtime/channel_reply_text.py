"""Select human-authored reply fields without treating provider metadata as speech."""

from __future__ import annotations

import json
import re

BODY_FIELDS = ("reply", "content", "body", "message", "text", "answer", "markdown")
METADATA_FIELDS = ("consumed_message_digests", "consumed_contribution_refs", "consumed_contribution_digests")
INVALID_REPLY = "无法识别回复正文，请检查原始记录。"
DIGEST_LABEL = "consumed_message_digests"
DIGEST_PREFIXES = tuple(
    key + separator for key in (DIGEST_LABEL, f"`{DIGEST_LABEL}`") for separator in (":", "：")
)
MARKDOWN_DIGEST = re.compile(
    r"(?:`consumed_message_digests`|consumed_message_digests)[:：][ \t]*(?:\r?\n[ \t]*)?"
    r'`(?:[0-9a-f]{64}|\["[0-9a-f]{64}"(?:,[ \t]*"[0-9a-f]{64}")*\])`'
)

_FENCED = re.compile(r"```(?:json)?[ \t]*\r?\n([\s\S]*?)\n[ \t]*```", re.I)
_RECEIPT = re.compile(
    r"\n[ \t]*(?P<fence>```(?:json)?[ \t]*\r?\n[ \t]*)?"
    r"(?P<obj>\{[^{}]*\})(?(fence)\s*```)\s*\Z", re.I,
)
_NON_ADDRESS = re.compile(
    r'(?m)^[ \t]*(?:`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^[ \t]*(?:`{3,}|~{3,})[ \t]*$|\Z)'
    r'|^[ \t]*>.*$|`+[^`\n]*`+|“[^”]*”|"(?:[^"\\\n]|\\.)*"'
    r'|<quoted_room_history>[\s\S]*?(?:</quoted_room_history>|\Z)'
    r'|(?:https?://|www\.)[^\s]+|<!--[\s\S]*?(?:-->|\Z)'
)


def reply_body(raw: str) -> str:
    """Separate complete envelopes and standalone source receipts from human prose."""
    # Some Codex replies end in a Markdown receipt instead of a JSON object.
    # Only an isolated terminal receipt with complete digests qualifies.
    if DIGEST_LABEL in raw:
        start = raw.rfind("\n", 0, raw.rfind(DIGEST_LABEL))
        if start >= 0 and MARKDOWN_DIGEST.fullmatch(raw[start:].strip()):
            return raw[:start].rstrip() or INVALID_REPLY
    # Some providers append a JSON receipt without the explicit contract marker.
    # Only remove a terminal object made entirely of recognized string lists.
    if any(f'"{key}"' in raw for key in METADATA_FIELDS) and (match := _RECEIPT.search(raw)):
        try:
            receipt = json.loads(match["obj"])
        except (ValueError, RecursionError):
            return raw
        if receipt and receipt.keys() <= set(METADATA_FIELDS) and all(
            isinstance(items, list) and all(isinstance(item, str) for item in items)
            for items in receipt.values()
        ):
            return raw[:match.start()].rstrip() or INVALID_REPLY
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
    if not fields and metadata and "summary" in obj and set(obj) <= {"summary", *METADATA_FIELDS}:
        fields = ["summary"]
    if len(fields) == 1 and isinstance(obj[fields[0]], str) and (
        metadata or (not fenced and set(obj) == {fields[0]})
    ):
        return obj[fields[0]] if obj[fields[0]].strip() else INVALID_REPLY
    return INVALID_REPLY if metadata else raw


def addressable_text(text: str) -> str:
    """Keep address boundaries when excluding quoted material, examples and URLs."""
    return _NON_ADDRESS.sub(" ", text) if "@" in text else text
