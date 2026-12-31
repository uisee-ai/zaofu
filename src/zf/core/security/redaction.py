"""Redaction helpers for diagnostics and Web projections."""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import replace
from functools import lru_cache
from typing import Any

from zf.core.events.model import ZfEvent


_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)
_JWT_RE = re.compile(r"\b[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
_API_KEY_RE = re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}\b")
_BEARER_TOKEN_RE = re.compile(r"(?i)(\bBearer\s+)(?!\[REDACTED)([A-Za-z0-9._~+/=-]{8,})")
_QUOTED_SECRET_RE = re.compile(
    r"(?i)([\"']?\b[A-Z0-9_]*(?:API_KEY|TOKEN|SECRET|PASSWORD|PRIVATE_KEY|ACCESS_KEY)[A-Z0-9_]*\b[\"']?)"
    r"(\s*[:=]\s*)"
    r"([\"'])([^\"'\r\n]+)(\3)"
)
_ENV_SECRET_RE = re.compile(
    r"(?i)\b([A-Z0-9_]*(?:API_KEY|TOKEN|SECRET|PASSWORD|PRIVATE_KEY|ACCESS_KEY)[A-Z0-9_]*)"
    r"(\s*[:=]\s*)"
    r"([^\s,;\"']+)"
)
_SENSITIVE_KEYS = {
    "api_key",
    "app_secret",
    "auth",
    "authorization",
    "bearer",
    "client_secret",
    "cookie",
    "cookies",
    "headers",
    "password",
    "private_key",
    "refresh_token",
    "secret",
    "tenant_access_token",
    "token",
}
_ATTACHMENT_BODY_KEYS = {
    "base64",
    "body",
    "bytes_body",
    "content",
    "data",
    "secret",
    "token",
}


def _sensitive_key(key: object) -> bool:
    text = str(key).lower().replace("-", "_")
    return (
        text in _SENSITIVE_KEYS
        or text.endswith("_token")
        or text.endswith("_secret")
        or text.endswith("_password")
        or text.endswith("_api_key")
        or text.endswith("_private_key")
    )


_NUMERIC_TOKEN_FIELDS = frozenset({"token_budget", "context_window_tokens", "contextwindowtokens", "max_tokens"})


def _redact_secret_assignment(match: re.Match[str]) -> str:
    key, separator, value = match.groups()
    if key.lower() in _NUMERIC_TOKEN_FIELDS:
        numeric = re.match(r"[0-9]+(?=$|[`、，。；：）)\]}])", value)
        if numeric:
            # Inline prose/Markdown is not part of the numeric setting. Scan
            # the remaining text again so a following real secret stays hidden.
            return key + separator + numeric[0] + redact_text(value[numeric.end():])
    return f"{key}{separator}[REDACTED_SECRET]"


def _redact_jwt(match: re.Match[str]) -> str:
    # Dotted test/module names are not JWTs. A token has a JOSE header;
    # explicitly labelled credentials remain redacted even if malformed.
    prefix = match.string[max(0, match.start() - 24):match.start()]
    if re.search(r"(?i)(?:jwt|bearer)[\s:=]+$", prefix):
        return "[REDACTED_JWT]"
    try:
        header = match.group(0).split(".", 1)[0]
        decoded = json.loads(base64.urlsafe_b64decode(header + "=" * (-len(header) % 4)))
        if isinstance(decoded, dict) and ("alg" in decoded or decoded.get("typ") == "JWT"):
            return "[REDACTED_JWT]"
    except (ValueError, UnicodeDecodeError, binascii.Error):
        pass
    return match.group(0)


def _redact_quoted_secret(match: re.Match[str]) -> str:
    key, separator, quote, value, _ = match.groups()
    raw_key = key.strip("\"'").lower()
    if raw_key in _NUMERIC_TOKEN_FIELDS and value.isdigit():
        return match.group(0)
    return f"{key}{separator}{quote}[REDACTED_SECRET]{quote}"


def _redact_observation(match: re.Match[str]) -> str:
    """Only the product Reader publishes derived flags and zero counts as bare literals."""
    key, separator, value = match.groups()
    # A JSON report nested in a work record ends its last value with an escaped quote.
    if value.endswith("\\") and match.string.startswith('"', match.end()):
        value = value[:-1]
    if (separator == "=" and value in {"false", "true", "0"} and not _sensitive_key(key)
            and re.fullmatch(r"[a-z][a-z0-9_]*_(?:api_key|secrets?|tokens?|passwords?|private_key|access_key)_[a-z][a-z0-9_]*", key)):
        return match[0]
    return _redact_secret_assignment(match)


def redact_text(text: str, *, product_observations: bool = False) -> str:
    redacted = _PRIVATE_KEY_RE.sub("[REDACTED_PRIVATE_KEY]", text)
    redacted = _JWT_RE.sub(_redact_jwt, redacted)
    redacted = _API_KEY_RE.sub("[REDACTED_API_KEY]", redacted)
    redacted = _BEARER_TOKEN_RE.sub(r"\1[REDACTED_SECRET]", redacted)
    redacted = _QUOTED_SECRET_RE.sub(_redact_quoted_secret, redacted)
    redacted = _ENV_SECRET_RE.sub(_redact_observation if product_observations else _redact_secret_assignment, redacted)
    return redacted


_EXACT_HOST_SECRET_ENV_KEYS = frozenset({
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "OPENAI_API_KEY",
    "CURSOR_API_KEY",
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "GITLAB_TOKEN",
    "ZF_WEB_ACTION_TOKEN",
    "ZF_WEB_PASSCODE",
    "LARKSUITE_CLI_TENANT_ACCESS_TOKEN",
})


def scrub_host_secrets_from_env(env: dict[str, str]) -> dict[str, str]:
    """Strip host/provider/signing/channel credentials from subprocess envs."""
    for key in list(env.keys()):
        upper = key.upper()
        if (
            upper in _EXACT_HOST_SECRET_ENV_KEYS
            or upper.startswith("ZF_EVENT_SIGNING_")
            or upper.endswith((
                "_API_KEY",
                "_SECRET",
                "_PASSWORD",
                "_PRIVATE_KEY",
                "_ACCESS_KEY",
                "_TOKEN",
            ))
            or "_SECRET_" in upper
        ):
            env.pop(key, None)
    return env


def redact_obj(value: Any, *, memoize: bool = False) -> Any:
    if memoize:
        return _memoized_redact(value)
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {
            k: _redact_dict_value(k, v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_obj(v) for v in value]
    if isinstance(value, tuple):
        return tuple(redact_obj(v) for v in value)
    return value


def _memoized_redact(value: Any) -> Any:
    """Per-call reuse for immutable projections with repeated bodies.

    No sensitive input survives the call in a global cache. Object aliases are
    retained only in this opt-in result; the default keeps independent copies.
    """
    objects: dict[int, Any] = {}
    text = lru_cache(maxsize=4096)(redact_text)

    def visit(item):
        if isinstance(item, str):
            return text(item)
        if not isinstance(item, (dict, list, tuple)):
            return item
        identity = id(item)
        if identity in objects:
            return objects[identity]
        if isinstance(item, dict):
            result = {k: _redact_dict_value(k, v, redact=visit) for k, v in item.items()}
        elif isinstance(item, list):
            result = [visit(v) for v in item]
        else:
            result = tuple(visit(v) for v in item)
        objects[identity] = result
        return result

    return visit(value)


def _redact_dict_value(key: object, value: Any, *, redact=redact_obj) -> Any:
    if (
        str(key).lower().replace("-", "_") == "attachments"
        and isinstance(value, list)
    ):
        return [
            {
                item_key: (
                    "[REDACTED_ATTACHMENT_BODY]"
                    if str(item_key).lower().replace("-", "_")
                    in _ATTACHMENT_BODY_KEYS
                    else redact(item_value)
                )
                for item_key, item_value in item.items()
            }
            if isinstance(item, dict)
            else redact(item)
            for item in value
        ]
    if not _sensitive_key(key):
        return redact(value)
    if value is None or isinstance(value, bool | int | float):
        return value
    return "[REDACTED_SECRET]"


# Worker telemetry can contain the full conversation even when it contains no secret.
# Public Web event surfaces expose routing and progress; disclosure is a separate read.
SESSION_CONTENT_EVENTS = frozenset({"agent.text", "agent.thinking", "agent.tool.use", "agent.tool.result"})


def restricted_event_payload(event_type: str) -> bool:
    return event_type in SESSION_CONTENT_EVENTS or event_type.startswith("workflow.mailbox.")


def public_event_metadata(event_type: str, payload: dict) -> dict:
    if event_type.startswith("workflow.mailbox."):
        # Only the roster projection may disclose per-recipient metadata.
        return {"content_visibility": "restricted"}
    if event_type not in SESSION_CONTENT_EVENTS:
        return payload
    public = {"content_visibility": "restricted"}
    for key in ("run_id", "workflow_run_id", "task_id", "operation_id", "attempt_id", "dispatch_id",
                "role_name", "instance_id", "backend", "task_pipeline_stage", "task_map_generation"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            public[key] = redact_text(value)
    if isinstance(payload.get("is_error"), bool):
        public["is_error"] = payload["is_error"]
    return public


def redact_event(event: ZfEvent) -> ZfEvent:
    return replace(event, payload=redact_obj(public_event_metadata(event.type, event.payload)))
