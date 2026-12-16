"""Renew short-lived provider grants. Keys and refresh tokens live only in the workspace vault."""

from __future__ import annotations

import json
import time
from base64 import urlsafe_b64encode
from datetime import datetime

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from zf.integrations.trackers import IntegrationError, require


def encode(raw):
    return urlsafe_b64encode(raw).rstrip(b"=")


def app_jwt(grant):
    try:
        key = serialization.load_pem_private_key(grant["private_key"].encode(), password=None)
    except (TypeError, ValueError):
        raise IntegrationError("Use a valid GitHub App RSA private key") from None
    require(isinstance(key, rsa.RSAPrivateKey), "Use a GitHub App RSA private key")
    now = int(time.time())
    payload = json.dumps({"iat": now - 60, "exp": now + 540, "iss": grant["client_id"]}).encode()
    data = encode(b'{"alg":"RS256","typ":"JWT"}') + b"." + encode(payload)
    signature = key.sign(data, padding.PKCS1v15(), hashes.SHA256())
    return (data + b"." + encode(signature)).decode()


def configure_grant(account, body):
    if body.get("renew") is not True:
        return
    provider = account["provider"]
    fields = ["client_id"]
    if provider == "github":
        require(account["auth"] == "installation", "Choose a GitHub App installation")
        fields.append("private_key")
    else:
        require(account["auth"] == "oauth", "Choose OAuth for automatic renewal")
        fields.extend(("client_secret", "refresh_token"))
        if provider == "gitlab":
            fields.append("redirect_uri")
    grant = {k: str(body.get(k) or "").strip() for k in fields}
    require(all(grant.values()), "Complete the renewal credentials")
    account["grant"] = grant
    renew(account)


def renew(account, *, transport=None):
    grant = account["grant"]
    provider = account["provider"]
    if provider == "github":
        endpoint = "https://api.github.com/app/installations/" + account["installation"] + "/access_tokens"
        options = {"headers": {"Authorization": "Bearer " + app_jwt(grant)}, "json": {}}
    else:
        endpoint = {
            "gitlab": account["site"] + "/oauth/token",
            "jira": "https://auth.atlassian.com/oauth/token",
            "linear": "https://api.linear.app/oauth/token",
        }[provider]
        options = {"json" if provider == "jira" else "data": {**grant, "grant_type": "refresh_token"}}
    try:
        with httpx.Client(timeout=15, transport=transport, follow_redirects=False, trust_env=False) as session:
            response = session.post(endpoint, **options)
        if response.status_code in (400, 401, 403, 404):
            raise IntegrationError("Authorization expired. Reconnect in Settings.", 401)
        require(response.is_success, "Grant renewal unavailable", 503)
        result = response.json()
        if provider == "github":
            token = result["token"]
            expires = int(datetime.fromisoformat(result["expires_at"].replace("Z", "+00:00")).timestamp())
            account["permissions"] = result.get("permissions", {})
        else:
            token = result["access_token"]
            expires = int(time.time()) + int(result["expires_in"])
            if result.get("refresh_token"):
                grant["refresh_token"] = result["refresh_token"]
        require(token and token.isascii() and not any(c.isspace() for c in token), "Invalid access grant", 503)
        account.update(token=token, expires=expires, credential_epoch=account.get("credential_epoch", 0) + 1)
    except IntegrationError:
        raise
    except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError, OverflowError):
        raise IntegrationError("Grant renewal unavailable", 503) from None
