"""Stage-first and OS ``errno`` structured failure attribution (CD-08).

Prefers deterministic execution-stage, OS ``errno``, and exception-type
provenance over fragile substring regex matching, and strictly preserves
``unknown`` when root cause cannot be proven rather than promoting an
unexplained infra/browser failure into ``product_issue``.
"""

from __future__ import annotations

import errno as errno_mod
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

_ENV_ERRNO_NAMES: frozenset[str] = frozenset({
    "ENOSPC",
    "ENOMEM",
    "EACCES",
    "EPERM",
    "EADDRINUSE",
    "EMFILE",
    "ENFILE",
    "EROFS",
    "EDQUOT",
})

_TRANSPORT_ERRNO_NAMES: frozenset[str] = frozenset({
    "ECONNREFUSED",
    "ECONNRESET",
    "EPIPE",
    "ENETUNREACH",
    "EHOSTUNREACH",
})

_TIMEOUT_ERRNO_NAMES: frozenset[str] = frozenset({
    "ETIMEDOUT",
})

_INFRA_STAGES: frozenset[str] = frozenset({
    "preflight",
    "sandbox_setup",
    "host_environment",
    "worktree_setup",
    "provider_transport",
    "transport",
    "browser_probe",
})

_TIMEOUT_EXCEPTIONS: frozenset[str] = frozenset({
    "TimeoutError",
    "PlaywrightTimeoutError",
    "subprocess.TimeoutExpired",
    "TimeoutExpired",
})

_BROWSER_UNKNOWN_EXCEPTIONS: frozenset[str] = frozenset({
    "TimeoutError",
    "PlaywrightTimeoutError",
    "TargetClosedError",
    "BrowserCrashedError",
})


@dataclass(frozen=True)
class StructuredFailureAttribution:
    classification: str
    gate_rule: str
    suspected_owner: str
    recommended_action: str
    notes: str
    stage: str = ""
    errno_name: str = ""
    exception_type: str = ""


def _resolve_errno_name(raw_errno: object) -> str:
    if isinstance(raw_errno, int) and raw_errno > 0:
        return str(errno_mod.errorcode.get(raw_errno, "") or "")
    if isinstance(raw_errno, str):
        cleaned = raw_errno.strip().upper()
        if cleaned.isdigit():
            return str(errno_mod.errorcode.get(int(cleaned), "") or "")
        if cleaned.startswith("E") and cleaned in errno_mod.__dict__:
            return cleaned
    return ""


def attribute_failure_payload(
    payload: Mapping[str, Any],
    *,
    event_type: str = "",
) -> StructuredFailureAttribution | None:
    """Attribute failure from structured stage / ``errno`` / exception facts.

    Returns ``None`` when no structured provenance fields exist, allowing
    callers to fall back to existing deterministic rules without altering
    legacy text-based fixtures.
    """
    if not isinstance(payload, Mapping):
        return None

    stage = str(
        payload.get("failure_stage")
        or payload.get("execution_stage")
        or payload.get("stage")
        or ""
    ).strip().lower()
    exception_type = str(
        payload.get("exception_type")
        or payload.get("error_type")
        or ""
    ).strip()
    errno_name = _resolve_errno_name(
        payload.get("os_errno")
        if payload.get("os_errno") is not None
        else payload.get("errno")
    )

    if errno_name in _ENV_ERRNO_NAMES:
        return StructuredFailureAttribution(
            classification="environment_issue",
            gate_rule=f"errno:{errno_name}",
            suspected_owner="operator",
            recommended_action="recover_environment",
            notes=f"structured OS errno {errno_name} indicates host/environment exhaustion or permission block",
            stage=stage,
            errno_name=errno_name,
            exception_type=exception_type,
        )
    if errno_name in _TIMEOUT_ERRNO_NAMES:
        return StructuredFailureAttribution(
            classification="provider_timeout",
            gate_rule=f"errno:{errno_name}",
            suspected_owner="run_manager",
            recommended_action="request_diagnosis",
            notes=f"structured OS errno {errno_name} indicates transport/provider timeout",
            stage=stage,
            errno_name=errno_name,
            exception_type=exception_type,
        )
    if errno_name in _TRANSPORT_ERRNO_NAMES:
        return StructuredFailureAttribution(
            classification="transport_failed",
            gate_rule=f"errno:{errno_name}",
            suspected_owner="run_manager",
            recommended_action="request_diagnosis",
            notes=f"structured OS errno {errno_name} indicates transport disconnect",
            stage=stage,
            errno_name=errno_name,
            exception_type=exception_type,
        )

    if stage == "browser_probe" and exception_type in _BROWSER_UNKNOWN_EXCEPTIONS:
        return StructuredFailureAttribution(
            classification="unknown",
            gate_rule=f"browser_probe:{exception_type}",
            suspected_owner="run_manager",
            recommended_action="request_diagnosis",
            notes=(
                f"browser probe failed with {exception_type}; preserve unknown "
                "instead of blaming product behavior"
            ),
            stage=stage,
            errno_name=errno_name,
            exception_type=exception_type,
        )

    if stage in {"provider_transport", "transport"}:
        if exception_type in _TIMEOUT_EXCEPTIONS:
            return StructuredFailureAttribution(
                classification="provider_timeout",
                gate_rule=f"{stage}:{exception_type}",
                suspected_owner="run_manager",
                recommended_action="request_diagnosis",
                notes=f"stage {stage} timed out with {exception_type}",
                stage=stage,
                exception_type=exception_type,
            )
        if exception_type:
            return StructuredFailureAttribution(
                classification="transport_failed",
                gate_rule=f"{stage}:{exception_type}",
                suspected_owner="run_manager",
                recommended_action="request_diagnosis",
                notes=f"stage {stage} raised {exception_type}",
                stage=stage,
                exception_type=exception_type,
            )

    if stage in {"preflight", "sandbox_setup", "host_environment", "worktree_setup"} and exception_type:
        return StructuredFailureAttribution(
            classification="environment_issue",
            gate_rule=f"{stage}:{exception_type}",
            suspected_owner="operator",
            recommended_action="recover_environment",
            notes=f"environment setup stage {stage} failed with {exception_type}",
            stage=stage,
            exception_type=exception_type,
        )

    if bool(payload.get("unknown_cause")) or (
        stage == "unknown" and not payload.get("failure_class")
    ):
        return StructuredFailureAttribution(
            classification="unknown",
            gate_rule=f"{event_type or 'failure'}:unknown",
            suspected_owner="run_manager",
            recommended_action="request_diagnosis",
            notes="explicit unknown failure provenance preserved for diagnosis",
            stage=stage or "unknown",
            errno_name=errno_name,
            exception_type=exception_type,
        )

    return None


__all__ = [
    "StructuredFailureAttribution",
    "attribute_failure_payload",
]
