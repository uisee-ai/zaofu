"""GitLab webhook credentials and origin checks for project issue bindings."""

from __future__ import annotations

import base64
import binascii
import hmac
import time

from zf.integrations.trackers import IntegrationError, require


def signing_key(secret: str) -> bytes:
    """Decode a GitLab Standard Webhooks signing token when saving or using it."""
    try:
        key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
    except (binascii.Error, ValueError):
        raise IntegrationError("Invalid GitLab signing token") from None
    require(len(key) >= 16, "Invalid GitLab signing token")
    return key


def valid_signature(secret: str, body: bytes, message_id: str, timestamp: str, signatures: str) -> bool:
    """Verify the exact body, message ID and timestamp within five minutes of delivery."""
    if not message_id or not message_id.isascii() or not timestamp.isascii():
        return False
    if not timestamp.isdecimal() or len(timestamp) > 12 or abs(int(time.time()) - int(timestamp)) > 300:
        return False
    message = f"{message_id}.{timestamp}.".encode() + body
    digest = hmac.digest(signing_key(secret), message, "sha256")
    expected = b"v1," + base64.b64encode(digest)
    return any(hmac.compare_digest(value, expected) for value in signatures.encode().split())


def verify_origin(instances: list[str], site: str, name: str, project: dict) -> None:
    """Only an absent instance header permits the legacy, exact project URL check."""
    if instances:
        valid = len(instances) == 1 and instances[0] in (site, site + "/")
    else:
        expected = f"{site}/{name}"
        valid = project.get("web_url") in (expected, expected + "/")
    require(valid, "Wrong server", 403)
