"""Normalize provider failures. Native text and challenge URLs are never event payloads."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
import re
from typing import Any


@dataclass(frozen=True)
class ProviderFailure:
    kind: str
    code: str
    retryable: bool = False
    reusable: bool = True
    reset_at: str = ""
    verification_url: str = field(default="", repr=False)


def from_prompt(marker: str) -> ProviderFailure | None:
    kind = {
        "validation_required": "verification",
        "login_required": "authentication",
        "permission_confirmation": "permission",
        "trust_prompt": "permission",
        "usage_limit_reached": "quota",
        "quota_model_switch": "quota",
    }.get(marker)
    return ProviderFailure(kind, marker) if kind else None


def validation_url(value: Any) -> str:
    if isinstance(value, str) and len(value) <= 4096 and re.fullmatch(
        r"https://accounts\.google\.com/(?:v3/)?signin/continue\?[^\s\x00-\x1f\x7f-\x9f\\#]+", value,
    ):
        return value
    return ""


def _deadline(metadata: dict, observed: datetime, text: str) -> str:
    try:
        stamp = metadata.get("quotaResetTimeStamp") or metadata.get("quotaResetTimestamp")
        if stamp:
            dt = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            if dt.tzinfo and observed < dt <= observed + timedelta(days=30):
                return dt.astimezone(timezone.utc).isoformat()
            return ""
        delay = metadata.get("quotaResetDelay") or metadata.get("retryDelay")
        if not delay and (match := re.search(r"\bresets in\s+([0-9.hms]+)\b", text, re.I)):
            delay = match[1]
        duration = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s)?", str(delay))
        if duration and observed.tzinfo:
            hours, minutes, seconds = (float(v or 0) for v in duration.groups())
            offset = timedelta(hours=hours, minutes=minutes, seconds=seconds)
            if timedelta() < offset <= timedelta(days=30):
                return (observed + offset).isoformat()
    except (TypeError, ValueError, OverflowError):
        pass
    return ""


def _error_body(text: str) -> dict:
    # The CLI stores protobuf bytes containing an embedded Google RPC envelope.
    for match in re.finditer(r'\{\s*"error"\s*:', text):
        try:
            obj, _ = json.JSONDecoder().raw_decode(text, match.start())
        except (ValueError, RecursionError):
            continue
        if isinstance(obj.get("error"), dict):
            return obj["error"]
    return {}


def parse_failure(raw: bytes, observed: datetime) -> ProviderFailure:
    """Read only a terminal ERROR step. Never classify arbitrary assistant text."""
    text = raw[:16384].decode(errors="replace")
    body = _error_body(text)
    status = str(body.get("status", ""))
    code = str(body.get("code", ""))
    if not code:
        match = re.search(r"(?:\b(?:error|code|HTTP)[: ]+)([45]\d\d)\b", text, re.I)
        code = match[1] if match else ""
    metadata = {}
    details = body.get("details")
    for info in details if isinstance(details, list) else ():
        if not isinstance(info, dict):
            continue
        if info.get("@type") == "type.googleapis.com/google.rpc.RetryInfo":
            metadata["retryDelay"] = info.get("retryDelay")
        if (info.get("@type") != "type.googleapis.com/google.rpc.ErrorInfo"
                or info.get("domain") != "cloudcode-pa.googleapis.com"):
            continue
        data = info.get("metadata")
        if isinstance(data, dict):
            metadata.update(data)
        if (body.get("code") == 403 and status == "PERMISSION_DENIED"
                and info.get("reason") == "VALIDATION_REQUIRED"):
            return ProviderFailure("verification", "validation_required",
                                   verification_url=validation_url(data.get("validation_url") if isinstance(data, dict) else None))
    if code == "403" or status == "PERMISSION_DENIED":
        return ProviderFailure("permission", "permission_denied")
    if code == "401" or status == "UNAUTHENTICATED":
        return ProviderFailure("authentication", "login_required")
    if code == "429" or status == "RESOURCE_EXHAUSTED" or "QUOTA_EXHAUSTED" in text:
        return ProviderFailure("quota", "quota_exhausted", True, reset_at=_deadline(metadata, observed, text))
    if re.search(
        r"INVALID_THINKING_SIGNATURE|INVALID_MEDIA|inline media budget exceeded|"
        r"messages\.\d+\.content\.\d+(?:\.thinking\.signature: Field required|: Invalid .signature. in .thinking. block)",
        text, re.I,
    ):
        return ProviderFailure("session", "invalid_session", reusable=False)
    if code.startswith("5") or re.search(r"\b(?:UNAVAILABLE|EOF|ECONNRESET|ETIMEDOUT|DEADLINE_EXCEEDED|connection reset by peer|i/o timeout|stream idle timeout)\b", text, re.I):
        return ProviderFailure("network", "temporary_failure", True)
    return ProviderFailure("unknown", "native_error")
