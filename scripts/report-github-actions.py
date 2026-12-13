#!/usr/bin/env python3
"""Report one trusted GitHub Actions job to an existing ZaoFu CI wait."""

import http.client
import ipaddress
import json
import os
import re
import sys
from urllib.parse import urlsplit


class ReportError(Exception):
    """Only fixed diagnostics may be shown in the job log."""


def field(name: str, pattern: str, default: str = "") -> str:
    value = os.environ.get(name, default)
    if not re.fullmatch(pattern, value):
        raise ReportError(f"Missing or invalid {name}")
    return value


def payload() -> dict[str, str]:
    repo = field("GITHUB_REPOSITORY", r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}")
    if repo.split("/")[1] in (".", ".."):
        raise ReportError("Invalid GITHUB_REPOSITORY")
    head = field("GITHUB_SHA", r"[0-9a-f]{40}")
    run = field("GITHUB_RUN_ID", r"[1-9][0-9]{0,19}")
    attempt = field("GITHUB_RUN_ATTEMPT", r"[1-9][0-9]{0,19}")
    server = field("GITHUB_SERVER_URL", r"https://[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?", "https://github.com")
    if urlsplit(server).port == 0:
        raise ReportError("Invalid GITHUB_SERVER_URL")
    label = r"[A-Za-z0-9][A-Za-z0-9_. /-]{0,159}(?<! )"
    step = field("ZF_CI_STEP", label)
    check = field("ZF_CI_CHECK", label)
    outcome = field("ZF_CI_RESULT", "success|failure")
    return {
        "repository": repo, "head": head, "run_id": run, "step": step, "check": check,
        "result": "passed" if outcome == "success" else "failed",
        "source_ref": f"{server}/{repo}/actions/runs/{run}/attempts/{attempt}",
        "summary": f"GitHub Actions {step} / {check}: {outcome} at {head} (run {run}, attempt {attempt}).",
    }


def report(data: dict[str, str]) -> dict[str, str | bool]:
    origin = field("ZF_CI_TRUSTED_ORIGIN", r"https?://([A-Za-z0-9.-]+|\[[a-fA-F0-9:]+\])(:[0-9]{1,5})?")
    url = urlsplit(origin)
    if not url.hostname or url.port == 0:
        raise ReportError("Invalid ZF_CI_TRUSTED_ORIGIN")
    if url.scheme == "http" and not ipaddress.ip_address(url.hostname).is_loopback:
        raise ReportError("HTTP requires a loopback address")
    path = r"/api/projects/[A-Za-z0-9_-][A-Za-z0-9_.-]*/main-bot/ci/[a-f0-9]{32}/result"
    callback = field("ZF_CI_CALLBACK_URL", re.escape(origin) + path)
    key = callback.split("/")[-2]
    token = field("ZF_CI_TOKEN", r"[A-Za-z0-9_-]{48}")
    body = json.dumps(data).encode("ascii")
    if token.encode("ascii") in body:
        raise ReportError("Credential found in CI metadata")
    # Connect directly to the independently pinned origin. No proxies, redirects or retries.
    transport = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = transport(url.hostname, url.port or transport.default_port, timeout=10)
    try:
        conn.request("POST", callback[len(origin):], body=body,
                     headers={"X-ZF-CI-Token": token, "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ReportError(f"CI callback rejected (HTTP {response.status})")
        raw = response.read(4097)
    finally:
        conn.close()
    if len(raw) > 4096:
        raise ReportError("Oversized CI receipt")
    receipt = json.loads(raw)
    if (not isinstance(receipt, dict) or receipt.get("id") != key or receipt.get("status") != data["result"]
            or not isinstance(receipt.get("duplicate"), bool)):
        raise ReportError("Invalid CI receipt")
    return {"id": key, "status": data["result"], "duplicate": receipt["duplicate"]}


def main() -> int:
    try:
        if len(sys.argv) != 1:
            raise ReportError("Use environment variables only")
        print(json.dumps(report(payload())))
        return 0
    except ReportError as exc:
        print(exc, file=sys.stderr)
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        # Never echo server text, request data, URLs or exception details to Actions logs.
        print("Invalid CI endpoint, connection or receipt", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
