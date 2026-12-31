"""Eligibility shared by writer briefings and the worker-local check command."""
from __future__ import annotations

import re

from zf.core.security.redaction import redact_text
from zf.runtime.verification_commands import command_digest


def local_argv(command: str) -> list[str]:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+(?: [a-zA-Z0-9_./:=+,@%-]+)*", command):
        raise ValueError("only literal argv checks are supported; use the scratch path")
    argv = command.split(" ")
    if (argv[0] not in {"grep", "test", "node", "pytest", "python", "python3", "npm", "go", "cargo"}
            or redact_text(command) != command):
        raise ValueError("unsupported local check; use the scratch path")
    return argv


def delivery_plan(contract, check):
    """Return ordinary local checks only. Never silently drop a criterion."""
    commands = {s["command_id"]: s for s in contract.get("verification_commands") or []}
    ids = [r["command_id"] for r in check.get("command_receipts") or []]
    criteria = check.get("acceptance_results") or []
    if (not ids or len(ids) > 8 or not criteria or len(ids) != len(set(ids))
            or not set(ids).issubset(commands) or contract.get("rework_items")
            or contract.get("rework_feedback") or contract.get("rework_attempt")
            or any(row.get("status") != "passed" or not row.get("command_receipt_ids")
                   or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.:-]*", row.get("acceptance_id", ""))
                   for row in criteria)):
        raise ValueError("requires a fresh implementation with command-backed local criteria; use scratch")
    specs = [commands[key] for key in ids]
    for spec in specs:
        local_argv(spec["command"])
        if (spec["command_digest"] != command_digest(spec["command"]) or not spec.get("deterministic")
                or spec.get("tier") != "task_non_smoke" or not 0 < spec.get("timeout_seconds", 0) <= 900):
            raise ValueError("requires ordinary deterministic local checks; use scratch")
    return specs, [row["acceptance_id"] for row in criteria]
