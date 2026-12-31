"""Bounded readiness checks for real Channel provider dispatch."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable

from zf.core.config.backend_identity import canonical_backend_id
from zf.runtime.channel_profiles import channel_profile_selection_manifest
from zf.runtime.preflight import probe_provider_auth


CHANNEL_DISPATCH_POLICIES = frozenset({"auto", "trigger_only"})
_FAKE_BACKENDS = frozenset({"fake", "mock", "deterministic", "python"})
_PROVIDER_COMMANDS = {
    "codex": ("codex",),
    "codex-headless": ("codex",),
    "claude-code": ("claude",),
    "claude-headless": ("claude",),
    "dsh": ("dsh",),
    "dsh-headless": ("dsh",),
    "qoder": ("qoder", "qodercli"),
    "qoder-headless": ("qoder", "qodercli"),
    "antigravity": ("agy",),
    "antigravity-headless": ("agy",),
}


def normalize_channel_dispatch_policy(value: object) -> str:
    policy = str(value or "auto").strip().lower().replace("-", "_")
    if policy not in CHANNEL_DISPATCH_POLICIES:
        allowed = ", ".join(sorted(CHANNEL_DISPATCH_POLICIES))
        raise ValueError(f"dispatch_policy must be one of: {allowed}")
    return policy


def _model_check(
    root: Path, provider: str, members: list[dict[str, Any]], config: Any,
) -> tuple[list[str], str]:
    """Check the effective dispatch models without sending a prompt or using UI fallbacks."""
    from zf.integrations.controller.model_catalog import web_catalog

    unavailable = "Cannot verify the model catalog. Check provider access and retry."
    try:
        catalog = web_catalog(root, provider)
        default = ""
        if catalog is None and provider == "codex":
            from zf.web.kanban_model_catalog import codex_model_catalog

            catalog = codex_model_catalog(root)
            default = getattr(getattr(config, "channel", None), "codex_model", "")
        elif catalog is None:
            from zf.web.claude_sdk_headless import claude_channel_model_catalog

            catalog = claude_channel_model_catalog(root)
        rows = catalog["models"]
        visible = {
            row["model"] for row in rows
            if isinstance(row.get("model"), str) and row["model"].strip() and not row.get("hidden")
        }
        if not visible:
            return [], unavailable
        default = default or (catalog.get("session_defaults") or {}).get("model") or next(
            (row["model"] for row in rows if row.get("default")), "",
        )
        selected = sorted({str(member.get("model") or default or "").strip() for member in members})
    except Exception:
        # RPC and controller exceptions may include private provider diagnostics.
        return [], unavailable
    missing = sorted(set(selected) - visible)
    if missing:
        names = ", ".join(name or "(default)" for name in missing)
        return selected, (
            f"Model unavailable: {names}. Select an available Main Agent model or "
            "update the pinned member model, then request a new Channel plan."
        )
    return selected, ""


def channel_provider_preflight(
    members: list[dict[str, Any]],
    *,
    dispatch_policy: str = "auto",
    project_root: Path | None = None,
    template_id: str = "",
    config: Any = None,
    auth_probe: Callable[[str], tuple[bool, str]] = probe_provider_auth,
    command_lookup: Callable[[str], str | None] = shutil.which,
) -> dict[str, Any]:
    """Check every real backend before a Channel can auto-dispatch.

    Command, auth and catalog probes never start a model turn.
    ``trigger_only`` defers the provider check because it creates durable
    requests without launching them.
    """

    policy = normalize_channel_dispatch_policy(dispatch_policy)
    if template_id and policy == "auto":
        profiles, _, error = channel_profile_selection_manifest(
            config, template_id=template_id, members=members,
        )
        if error:
            return {
                "schema_version": "channel.provider-preflight.v1", "status": "blocked",
                "dispatch_policy": policy, "backends": [], "checks": [],
                "blockers": [error], "reason": error,
            }
        members = profiles
    backends = sorted({
        canonical_backend_id(member.get("backend") or member.get("provider"))
        for member in members
        if isinstance(member, dict)
    } - {""})
    if policy == "trigger_only":
        return {
            "schema_version": "channel.provider-preflight.v1",
            "status": "deferred",
            "dispatch_policy": policy,
            "backends": backends,
            "checks": [],
            "reason": "provider dispatch is explicitly paused",
        }

    checks: list[dict[str, Any]] = []
    blockers: list[str] = []
    for backend in backends:
        if backend in _FAKE_BACKENDS:
            checks.append({
                "backend": backend,
                "status": "passed",
                "detail": "deterministic backend does not require external auth",
            })
            continue
        commands = _PROVIDER_COMMANDS.get(backend)
        if commands is None:
            detail = f"no bounded readiness probe is registered for {backend!r}"
            checks.append({"backend": backend, "status": "blocked", "detail": detail})
            blockers.append(f"{backend}: {detail}")
            continue
        if not any(command_lookup(cmd) is not None for cmd in commands):
            detail = f"command missing: {commands[0]!r}"
            checks.append({"backend": backend, "status": "blocked", "detail": detail})
            blockers.append(f"{backend}: {detail}")
            continue
        from zf.core.config.provider_registry import get_provider_descriptor

        desc = get_provider_descriptor(backend)
        probe_backend = desc.workflow_id if (desc is not None and desc.workflow_id) else backend
        ok, detail = auth_probe(probe_backend)
        models = []
        if ok and project_root is not None and probe_backend in {"codex", "claude-code"}:
            matched = [
                member for member in members
                if canonical_backend_id(member.get("backend") or member.get("provider")) == backend
            ]
            models, error = _model_check(project_root, probe_backend, matched, config)
            if error:
                ok, detail = False, error
        checks.append({
            "backend": backend,
            "status": "passed" if ok else "blocked",
            "detail": detail,
            **({"models": models} if models else {}),
        })
        if not ok:
            blockers.append(f"{backend}: {detail}")

    return {
        "schema_version": "channel.provider-preflight.v1",
        "status": "blocked" if blockers else "passed",
        "dispatch_policy": policy,
        "backends": backends,
        "checks": checks,
        "blockers": blockers,
        "reason": "; ".join(blockers),
    }


__all__ = [
    "CHANNEL_DISPATCH_POLICIES",
    "channel_provider_preflight",
    "normalize_channel_dispatch_policy",
]
