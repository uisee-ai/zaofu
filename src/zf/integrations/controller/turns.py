"""Project only closed turn evidence into a capability-negotiated, body-free receipt."""

import re
from datetime import datetime, timezone
from pathlib import Path

from zf.integrations.controller.collector import identifier


def stream_turn(collector, event, attribution, binding):
    data = event.payload
    phase = event.type.rsplit(".", 1)[-1]
    if phase not in {"completed", "failed", "cancelled"}:
        return
    turn, session = identifier(data.get("run_id")), attribution["session_id"]
    attempt = data.get("run_generation", 1)
    sample = data["turn_observation"]
    if not isinstance(sample, dict) or not turn or not session or type(attempt) is not int or not 1 <= attempt <= 10**9:
        return
    elapsed = sample.get("duration_ms")
    first = sample.get("first_output_ms")
    if type(elapsed) is not int or not 0 <= elapsed <= 10**15 or (
            first is not None and (type(first) is not int or not 0 <= first <= elapsed)):
        return
    start = datetime.fromisoformat(event.ts).timestamp() - elapsed / 1000
    if start < binding["started"]:
        return
    tools = sample.get("tools")
    if not isinstance(tools, dict) or any(k not in {"shell", "read", "edit", "search", "other"}
            or type(n) is not int or not 0 <= n <= 10**15 for k, n in tools.items()):
        return
    status = "cancelled" if data.get("status") == "cancelled" else phase
    failure = None
    if status == "failed":
        failure = {"timeout": "timeout", "permission_drift_blocked": "permission"}.get(
            data.get("status"), "admission" if data.get("provider_started") is False else "unknown")
    elif status == "cancelled":
        failure = "cancelled"
    usage = data.get("usage") or {}
    execution = identifier(usage.get("_controller_execution_id"))
    payload = {"kind": "turn", "project_id": collector.cloud.project_id, "session_id": session,
               "agent_id": attribution["agent_id"], "source": data["observation_source"],
               "turn_id": turn, "attempt": attempt, "status": status, "failure": failure,
               "first_output_ms": first, "duration_ms": elapsed, "tools": tools,
               "execution_id": execution if usage.get("_controller_accounted") else None}
    observed = usage.get("_observed_request_ids")
    if (binding["mode"] == "managed_cpa" and identifier(binding.get("request_namespace"))
            and data.get("backend") in {"claude", "claude-code", "claude-headless"}
            and isinstance(observed, list)):
        ids = sorted({v for v in observed[:32] if isinstance(v, str) and re.fullmatch(r"req_[A-Za-z0-9_-]{16,120}", v)})
        if ids:
            payload["request_refs"] = {"provider": "anthropic", "namespace": binding["request_namespace"], "ids": ids}
    collector.outbox.enqueue("turn:" + event.id, event.ts, payload, origin_id=binding["deployment"])


def terminal_turns(collector, reader, record, project_root):
    if Path(record.project_root).resolve() != Path(project_root).resolve():
        return
    created = datetime.fromisoformat(record.created_at).timestamp()
    stopped = datetime.fromisoformat(record.stopped_at).timestamp() if record.stopped_at else None
    for turn, start, finish, status in reader.closed_turns(record):
        if not identifier(turn) or start < created or (stopped is not None and finish > stopped):
            continue
        when = datetime.fromtimestamp(finish, timezone.utc).isoformat()
        binding = collector.outbox.binding_at(when, record.provider)
        if not binding or start < binding["started"]:
            continue
        payload = {"kind": "turn", "project_id": collector.cloud.project_id, "session_id": record.session_id,
                   "agent_id": "web-terminal", "turn_id": turn, "attempt": 1, "source": "terminal",
                   "status": status, "failure": "cancelled" if status == "cancelled" else None,
                   "duration_ms": round((finish - start) * 1000)}
        key = f"terminal-turn:{record.session_id}:{record.generation}:{turn}"
        collector.outbox.enqueue(key, when, payload, origin_id=binding["deployment"])
