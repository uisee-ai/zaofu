"""Project-shell client. Only an authenticated, current Controller grant can select a relay."""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import secrets
import socket
import ssl
import time

from zf.integrations.controller.binding import project_binding
from zf.integrations.controller.execution import current_policy
from zf.integrations.controller.workspace_transport import WorkspaceTransport
from zf.web.project_sandbox import directory_id, pinned
from zf.web.sandbox_files import snapshot, writeback
from zf.web.sandbox_worker import PORT, PROTOCOL, receive, send

ENDPOINT = "/internal/v1/me/project-sandbox"


def _exchange(grant, payload):
    address = ipaddress.ip_address(grant["address"])
    if not address.is_private or address.is_loopback or address.is_link_local or address.is_unspecified:
        raise ValueError
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_verify_locations(cadata=base64.b64decode(grant["cert"], validate=True).decode("ascii"))
    with socket.create_connection((str(address), PORT), timeout=5) as peer:
        with context.wrap_socket(peer, server_hostname="sandbox.invalid") as stream:
            stream.settimeout(140)
            send(stream, json.dumps(grant["ticket"]).encode())
            send(stream, payload)
            if receive(stream, 64) != grant["request_id"].encode():
                raise ValueError
            return json.loads(receive(stream))


def _request(transport, wid, body):
    result = transport.request("POST", ENDPOINT, body)
    if (result.get("workspace_id") != wid or any(result.get(key) != body[key] for key in
            ("protocol", "request_id", "generation", "deployment_id", "policy_version"))):
        raise ValueError
    return result


def invoke(binding, session, mode, command, files, *, timeout=120):
    config, credentials, ctx = binding
    project_id = ctx.config.observability.controller.project_id
    payload = json.dumps(dict(protocol=PROTOCOL, command=command, files=files, timeout=timeout)).encode()
    with WorkspaceTransport(config, credentials) as transport:
        version = current_policy(config, credentials, transport, project_id)["version"]
        body = dict(protocol=PROTOCOL, action="prepare", deployment_id=credentials["deployment_id"],
                    generation=credentials["generation"], project_id=project_id, policy_version=version,
                    mode=mode, session=session, request_id=secrets.token_hex(32),
                    digest=hashlib.sha256(payload).hexdigest())
        until = time.monotonic() + 60
        while True:
            grant = _request(transport, config.workspace_id, body)
            if grant["status"] == "ready":
                break
            if grant["status"] != "pending" or time.monotonic() >= until:
                raise TimeoutError
            time.sleep(1)
        result = _exchange(grant, payload)
        if result["status"] not in {"ok", "failed", "rejected", "timeout"}:
            raise ValueError
        if current_policy(config, credentials, transport, project_id)["version"] != version:
            raise ValueError
        receipt = _request(transport, config.workspace_id, dict(body, action="finish", result=result["status"]))
        if receipt["status"] != "closed":
            raise ValueError
        return result


def execute(tools, fd, command):
    phase = "authorization"
    try:
        a = tools.approve
        if (os.environ.get("ZF_PROJECT_SANDBOX") != PROTOCOL or not a.turn_id or not a.attempt_id
                or not a.boundary or a.profile not in {"workspace_writer", "read_only"}
                or a.backend not in {"codex-headless", "claude-headless"}):
            raise ValueError
        binding = project_binding(tools.root)
        if (not binding or binding[0].hosting != "cloud" or tools.root != binding[2].project_root
                or tools.state != binding[2].state_dir.resolve() or tools.root.is_relative_to(tools.state)):
            raise ValueError
        session = hashlib.sha256(json.dumps([*a.boundary, a.session_id or a.turn_id,
                                             tools.identity, tools.thread]).encode()).hexdigest()
        excluded = tools.state.relative_to(tools.root).parts[0] if tools.state.is_relative_to(tools.root) else ""
        phase = "snapshot (check links, nested repositories and size limits)"
        before = snapshot(fd, excluded)
        phase = "sandbox admission or execution"
        result = invoke(binding, session, a.profile, command, before)
        if result["status"] in {"rejected", "timeout"}:
            return False, "Cloud sandbox " + result["status"] + ". No changes applied."
        text = f'Exit {int(result["code"])}\n' + str(result["output"])[:65536]
        if result["status"] != "ok" or result["code"] != 0:
            return False, text + "\nNo changes applied."
        phase = "writeback (check concurrent edits and protected paths)"
        with pinned(tools.root) as current:
            if (tools.identity != directory_id(os.fstat(current))
                    or os.environ.get("ZF_PROJECT_SANDBOX") != PROTOCOL or a.profile != a.boundary[-1]):
                raise ValueError
            if tools.writable and a.profile == "workspace_writer":
                writeback(current, excluded, before, result["files"])
            elif result["files"] != before:
                return False, "Read-only project. Changes discarded."
        return True, text
    except Exception:
        # HTTP errors can include authorization material. Surface only a fixed stage.
        return False, f"Cloud project shell unavailable at {phase}. No host fallback. Try Ask for reviewed edits."
