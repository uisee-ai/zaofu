"""Proof-of-Work Delivery Receipt, TESTED_SHA stale guard, Fork PR guard & RFC 7807 error taxonomy (Design 219 §5.1A, §6.2)."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from zf.core.events import EventWriter, ZfEvent
from zf.core.state.atomic_io import atomic_write_text

RECEIPT_SCHEMA_VERSION = "delivery-receipt.v1"
REQUIRED_MERGE_RISK_DIMS = (
    "alignment",
    "impact",
    "verification",
    "rollback_cost",
    "error_detection",
)
_BARE_RISK_LABELS = frozenset({"low", "medium", "high", "none", "ok", "n/a", "na"})
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_VALID_CRITERION_STATES = frozenset({"passed", "failed", "unverified"})

# RFC 7807-inspired dual terminal error classification (Design 219 §6.2)
_USER_FAILED_CODES = frozenset({
    "environment_setup_failed",
    "external_authentication_required",
    "permission_denied",
    "quota_exceeded",
    "invalid_payload",
    "conflict_409",
})
_PLATFORM_NO_RETRY_CODES = frozenset({
    "agent_process_failed",
    "infrastructure_timeout",
})
_PLATFORM_RETRYABLE_CODES = frozenset({
    "resource_unavailable",
    "internal_error",
})


def classify_terminal_error(error_code: str) -> dict[str, Any]:
    """Classify an error code into FAILED (user/config) vs ERROR (platform/process) + retryability."""
    code = str(error_code or "").strip().lower()
    if code == "conflict_409" or code == "409":
        return {"terminal_state": "FAILED", "retryable": True, "category": "concurrency_conflict"}
    if code in _USER_FAILED_CODES:
        return {"terminal_state": "FAILED", "retryable": False, "category": "user_or_config"}
    if code in _PLATFORM_NO_RETRY_CODES:
        return {"terminal_state": "ERROR", "retryable": False, "category": "process_or_timeout"}
    if code in _PLATFORM_RETRYABLE_CODES:
        return {"terminal_state": "ERROR", "retryable": True, "category": "transient_infrastructure"}
    return {"terminal_state": "FAILED", "retryable": False, "category": "unknown"}


def guard_fork_pr_credentialed_verify(
    *,
    is_fork: bool,
    is_draft: bool = False,
    is_closed: bool = False,
    block_fork: bool = True,
) -> tuple[bool, str]:
    """Fail-closed mechanical guard against executing untrusted Fork/Draft/Closed PRs in credentialed verify sandboxes."""
    if is_closed:
        return False, "closed PR is blocked from verification sandbox"
    if is_draft:
        return False, "draft PR is blocked from credentialed verification"
    if is_fork and block_fork:
        return False, "untrusted fork PR is blocked from credentialed UI/Playwright verification sandbox"
    return True, ""


def guard_hook_fix_only_command(cmd_args: list[str]) -> tuple[bool, str]:
    """Enforce Design 219 §3.3B Fix-Only discipline during pre-commit/gate self-repair."""
    joined = " ".join(str(a) for a in cmd_args).lower()
    if "--no-verify" in joined or " -n " in f" {joined} ":
        return False, "hook self-repair must never bypass hooks with --no-verify"
    if re.search(r"\bgit\s+(push|merge|commit)\b", joined):
        return False, "hook self-repair must not run git commit/push/merge autonomously"
    return True, ""


def receipt_path(state_dir: Path, task_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in str(task_id))
    return Path(state_dir) / "artifacts" / "receipts" / safe / "receipt.json"


def write_delivery_receipt(
    state_dir: Path,
    *,
    task_id: str,
    tested_sha: str,
    reviewed_sha: str = "",
    merge_risk: dict[str, str],
    criteria: list[dict[str, Any]],
    verification_commands: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Persist an immutable Proof-of-Work Delivery Receipt sidecar."""
    record = {
        "schema_version": RECEIPT_SCHEMA_VERSION,
        "task_id": task_id,
        "tested_sha": str(tested_sha or "").strip().lower(),
        "reviewed_sha": str(reviewed_sha or tested_sha or "").strip().lower(),
        "merge_risk": {k: str(v or "").strip() for k, v in (merge_risk or {}).items()},
        "criteria": list(criteria or []),
        "verification_commands": list(verification_commands or []),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    raw = json.dumps(record, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    uid = f"rcpt-{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:12]}"
    record["artifact_uid"] = uid
    path = receipt_path(state_dir, task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    return record


def load_delivery_receipt(state_dir: Path, task_id: str) -> dict[str, Any] | None:
    path = receipt_path(state_dir, task_id)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def validate_receipt_for_landing(
    receipt: dict[str, Any],
    *,
    current_head_sha: str,
    require_tested_sha_match: bool = True,
    require_five_dim_merge_risk: bool = True,
    event_writer: EventWriter | None = None,
) -> tuple[bool, list[str]]:
    """Mechanically validate a Delivery Receipt before Landing Queue admission."""
    reasons: list[str] = []
    tested_sha = str(receipt.get("tested_sha") or "").strip().lower()
    head_sha = str(current_head_sha or "").strip().lower()
    task_id = str(receipt.get("task_id") or "").strip()

    if not _SHA40_RE.match(tested_sha):
        reasons.append("tested_sha must be a full 40-char commit SHA")
    elif require_tested_sha_match and not _SHA40_RE.fullmatch(head_sha):
        reasons.append("current_head must be a full 40-char commit SHA")
    elif require_tested_sha_match and tested_sha != head_sha:
        reasons.append(f"receipt stale: tested_sha {tested_sha[:12]} != current_head {head_sha[:12]}")
        if event_writer is not None:
            event_writer.append(
                ZfEvent(
                    type="receipt.stale_marked",
                    origin="kernel",
                    actor="discriminator",
                    task_id=task_id or None,
                    payload={
                        "task_id": task_id,
                        "tested_sha": tested_sha,
                        "current_head": head_sha,
                        "receipt_artifact_uid": str(receipt.get("artifact_uid") or ""),
                    },
                )
            )

    reviewed = str(receipt.get("reviewed_sha", tested_sha)).strip().lower()
    if require_tested_sha_match and reviewed != head_sha:
        reasons.append("reviewed_sha does not match the current candidate")

    if require_five_dim_merge_risk:
        risk = receipt.get("merge_risk") if isinstance(receipt.get("merge_risk"), dict) else {}
        for dim in REQUIRED_MERGE_RISK_DIMS:
            val = str(risk.get(dim) or "").strip()
            if not val or val.lower() in _BARE_RISK_LABELS:
                reasons.append(f"merge_risk.{dim} requires substantive evidence (bare labels rejected)")

    criteria = receipt.get("criteria")
    if not isinstance(criteria, list) or not criteria:
        reasons.append("criteria must be a non-empty list")
    else:
        for idx, item in enumerate(criteria):
            if not isinstance(item, dict):
                reasons.append(f"criteria[{idx}] must be an object")
                continue
            st = str(item.get("status") or "").strip().lower()
            if st not in _VALID_CRITERION_STATES:
                reasons.append(f"criteria[{idx}].status must be passed|failed|unverified, got {st!r}")
            elif st != "passed":
                reasons.append(f"criteria[{idx}] {st}: {item.get('id') or item.get('description') or idx}")

    return len(reasons) == 0, reasons


__all__ = [
    "RECEIPT_SCHEMA_VERSION",
    "REQUIRED_MERGE_RISK_DIMS",
    "classify_terminal_error",
    "guard_fork_pr_credentialed_verify",
    "guard_hook_fix_only_command",
    "load_delivery_receipt",
    "validate_receipt_for_landing",
    "write_delivery_receipt",
]
