"""Explicit, per-definition permission for read-only Agent schedules without a project profile."""

from __future__ import annotations

from zf.runtime.call_result_envelope import canonical_json_sha256 as digest
from zf.runtime.schedule_calendar import bounded, choice, text
from zf.runtime.workflow_schedule import instant


def enabled(policy: dict) -> bool:
    # An explicit allowlist (including an empty one) is always authoritative.
    return policy.get("enabled", True) is True and "profiles" not in policy


def prepare(policy: dict, job: dict, raw: dict) -> None:
    if not enabled(policy) or job.get("profile") != "@task" or job["kind"] != "prompt":
        raise ValueError("task authorization is not allowed by project policy")
    if not isinstance(raw, dict) or job.get("assets"):
        raise ValueError("task authorization cannot include project assets")
    agent = {
        "provider": choice(raw, "provider", ("codex", "claude"), ""),
        "model": text(raw, "model"),
        "effort": text(raw, "effort"),
        "max_runs": bounded(raw, "max_runs", 0, 1, 10000),
        "expires_at": instant(text(raw, "expires_at")).isoformat(),
    }
    if not agent["model"]:
        raise ValueError("select a model")
    job["agent"] = agent


def approval_digest(service, job: dict, key: str, revision: int) -> str:
    return digest(["schedule-agent-v1", service.grant, key, revision, job])


def check_identity(service, job: dict) -> None:
    """Use the same provider/effort catalog and CLI login checks as Chat."""
    from zf.web.main_bot_providers import require_provider
    from zf.web.main_bot_runtime import provider_model_catalog

    agent = job["agent"]
    backend = agent["provider"] + "-headless"
    require_provider(backend, "chat")
    catalog = provider_model_catalog(
        service.root, backend=backend, state_dir=service.state
    )
    if not any(
        model["model"] == agent["model"]
        and agent["effort"] in (model.get("efforts") or [""])
        for model in catalog["models"]
    ):
        raise ValueError("provider model or reasoning effort unavailable")


def remaining_runs(job: dict, history) -> int:
    # Pause and resume change the definition revision but do not renew approval.
    attempts = sum(
        row["id"] == job["id"]
        and row.get("agent_digest") == job["agent_digest"]
        and bool(row.get("started_at"))
        and row["status"] not in {"waiting", "retry"}
        for row in history.runs.values()
    )
    return max(0, job["agent"]["max_runs"] - attempts)


def check_budget(job: dict, history) -> None:
    if not remaining_runs(job, history):
        raise ValueError("task run budget exhausted")


def permitted_slots(job: dict, slots, remaining: int | None = None):
    if not job.get("agent"):
        return slots
    expiry = instant(job["agent"]["expires_at"])
    limit = remaining if remaining is not None else job["agent"]["max_runs"]
    return [slot for slot in slots[:limit] if slot < expiry]
