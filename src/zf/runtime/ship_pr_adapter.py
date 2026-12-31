"""Remote PR/MR landing adapter: BranchPatternPolicy, idempotent PR sync, --match-head-commit, Merge Queue & Multi-Repo coordination (Design 219 §5.2, §5.6, Phase 4)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from fnmatch import fnmatch
import json
from pathlib import Path
from typing import Any

from zf.core.events import EventWriter, ZfEvent
from zf.core.state.atomic_io import atomic_write_text
from zf.core.state.locks import locked_path

PROTECTED_TRUNK_PATTERNS: tuple[str, ...] = (
    "main",
    "master",
    "dev",
    "develop",
    "release/*",
    "refs/heads/main",
    "refs/heads/master",
    "refs/heads/release/*",
)

DEFAULT_ALLOWED_BRANCH_PATTERNS: tuple[str, ...] = (
    "worker/*",
    "task/*",
    "candidate/*",
    "feat/*",
    "fix/*",
)


class BranchPolicyViolation(ValueError):
    """Raised when an agent attempts to push to a protected or non-allowlisted branch."""


class HeadCommitDriftError(RuntimeError):
    """Raised when remote PR head SHA drifted away from expected reviewed/tested SHA."""


@dataclass(frozen=True)
class PrSyncResult:
    ok: bool
    operation_key: str
    branch: str
    pr_url: str
    pr_state: str
    head_commit: str
    created: bool
    idempotent_hit: bool
    targets: list[dict[str, Any]] = field(default_factory=list)


def validate_agent_branch_policy(
    branch: str,
    *,
    allowed_patterns: list[str] | tuple[str, ...] = DEFAULT_ALLOWED_BRANCH_PATTERNS,
) -> None:
    """Fail-closed BranchPatternPolicy: forbids pushing directly to protected trunks."""
    name = str(branch or "").strip()
    if not name:
        raise BranchPolicyViolation("branch name must not be empty")
    short = name.removeprefix("refs/heads/")
    for protected in PROTECTED_TRUNK_PATTERNS:
        if fnmatch(name, protected) or fnmatch(short, protected):
            raise BranchPolicyViolation(
                f"BranchPatternPolicy blocked direct push to protected branch {name!r}"
            )
    patterns = list(allowed_patterns) if allowed_patterns else list(DEFAULT_ALLOWED_BRANCH_PATTERNS)
    if not any(fnmatch(short, pat) for pat in patterns):
        raise BranchPolicyViolation(
            f"BranchPatternPolicy rejected branch {short!r}: must match one of {patterns}"
        )


def _ops_path(state_dir: Path) -> Path:
    return Path(state_dir) / "ship-prs" / "operations.json"


def _load_ops(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_ops(path: Path, data: dict[str, dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def sync_remote_pr(
    state_dir: Path,
    *,
    operation_key: str,
    branch: str,
    head_commit: str,
    title: str,
    body: str = "",
    task_id: str = "",
    allowed_patterns: list[str] | tuple[str, ...] = DEFAULT_ALLOWED_BRANCH_PATTERNS,
    targets: list[dict[str, Any]] | None = None,
    transport: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    event_writer: EventWriter | None = None,
) -> PrSyncResult:
    """Idempotently create or update a single PR/MR per ``operation_key``.

    Multi-repo safety (Design 219 §5.6): when ``len(targets) > 1``, strips
    single-PR auto-close keywords (``Closes #N`` / ``Fixes #N``) so the parent
    issue stays open until all required repositories have landed.
    """
    validate_agent_branch_policy(branch, allowed_patterns=allowed_patterns)
    op_key = str(operation_key or "").strip()
    if not op_key:
        raise ValueError("operation_key is required for idempotent PR sync")

    safe_body = body
    multi_repo = bool(targets and len(targets) > 1)
    if multi_repo and safe_body:
        for kw in ("Closes #", "Fixes #", "Resolves #"):
            safe_body = safe_body.replace(kw, "Related #")

    ops_file = _ops_path(state_dir)
    ops_file.parent.mkdir(parents=True, exist_ok=True)
    with locked_path(ops_file):
        ops = _load_ops(ops_file)
        existing = ops.get(op_key)
        if existing is not None:
            pr_url = str(existing["pr_url"])
            updated = {
                **existing,
                "branch": branch,
                "head_commit": head_commit,
                "pr_state": str(existing.get("pr_state") or "open"),
                "targets": list(targets or existing.get("targets") or []),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            if transport is not None and existing.get("head_commit") != head_commit:
                resp = transport({
                    "mode": "update",
                    "operation_key": op_key,
                    "pr_url": pr_url,
                    "branch": branch,
                    "head_commit": head_commit,
                    "title": title,
                    "body": safe_body,
                    "push_args": ["--force-with-lease"],
                })
                updated["pr_state"] = str(resp.get("pr_state") or updated["pr_state"])
            ops[op_key] = updated
            _save_ops(ops_file, ops)
            created = False
            idempotent_hit = True
        else:
            if transport is not None:
                resp = transport({
                    "mode": "create",
                    "operation_key": op_key,
                    "branch": branch,
                    "head_commit": head_commit,
                    "title": title,
                    "body": safe_body,
                    "push_args": ["--force-with-lease"],
                })
                pr_url = str(resp.get("pr_url") or "")
                pr_state = str(resp.get("pr_state") or "open")
            else:
                pr_url = f"https://remote.local/pr/{op_key}"
                pr_state = "open"
            updated = {
                "operation_key": op_key,
                "task_id": task_id,
                "branch": branch,
                "pr_url": pr_url,
                "pr_state": pr_state,
                "head_commit": head_commit,
                "targets": list(targets or []),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            ops[op_key] = updated
            _save_ops(ops_file, ops)
            created = True
            idempotent_hit = False

    if event_writer is not None:
        event_writer.append(
            ZfEvent(
                type="ship.pr.synced",
                origin="kernel",
                actor="ship-pr",
                task_id=task_id or None,
                payload={
                    "task_id": task_id,
                    "operation_key": op_key,
                    "branch": branch,
                    "pr_url": updated["pr_url"],
                    "pr_state": updated["pr_state"],
                    "head_commit": head_commit,
                    "idempotent_hit": idempotent_hit,
                    "targets": updated["targets"],
                },
            )
        )
    return PrSyncResult(
        ok=True,
        operation_key=op_key,
        branch=branch,
        pr_url=updated["pr_url"],
        pr_state=updated["pr_state"],
        head_commit=head_commit,
        created=created,
        idempotent_hit=idempotent_hit,
        targets=updated["targets"],
    )


def merge_remote_pr(
    state_dir: Path,
    *,
    operation_key: str,
    expected_head_sha: str,
    live_head_sha: str,
    target_branch: str,
    task_id: str = "",
    merge_queue_required: bool = False,
    stacked_layers: list[dict[str, Any]] | None = None,
    human_takeover: bool = False,
    human_touchpoints: int = 0,
    revert_of: str = "",
    merge_transport: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    event_writer: EventWriter | None = None,
) -> dict[str, Any]:
    """Merge or enqueue a remote PR with strict ``--match-head-commit`` and Merge Queue adaptation."""
    exp = str(expected_head_sha or "").strip().lower()
    live = str(live_head_sha or "").strip().lower()
    if not exp or exp != live:
        raise HeadCommitDriftError(
            f"--match-head-commit blocked merge: expected {exp[:12]} != live {live[:12]}"
        )

    # Atomic fail-closed Stacked PR gate
    if stacked_layers:
        for idx, layer in enumerate(stacked_layers):
            if not layer.get("checks_passed") or str(layer.get("head_sha") or "").lower() != str(layer.get("expected_head_sha") or "").lower():
                raise HeadCommitDriftError(
                    f"stacked PR layer[{idx}] ({layer.get('pr_url') or idx}) failed gate; aborting entire stack"
                )

    ops_file = _ops_path(state_dir)
    ops = _load_ops(ops_file)
    record = ops.get(operation_key) or {"pr_url": f"https://remote.local/pr/{operation_key}"}
    merge_strategy = "enqueuePullRequest" if merge_queue_required else "gh_pr_merge"

    if merge_transport is not None:
        resp = merge_transport({
            "operation_key": operation_key,
            "pr_url": record["pr_url"],
            "strategy": merge_strategy,
            "match_head_commit": exp,
            "target_branch": target_branch,
        })
        merge_commit = str(resp.get("merge_commit") or exp)
        merged_state = str(resp.get("status") or ("enqueued" if merge_queue_required else "merged"))
    else:
        merge_commit = exp
        merged_state = "enqueued" if merge_queue_required else "merged"

    with locked_path(ops_file):
        ops = _load_ops(ops_file)
        if operation_key in ops:
            ops[operation_key]["pr_state"] = merged_state
            ops[operation_key]["merge_commit"] = merge_commit
            _save_ops(ops_file, ops)

    if event_writer is not None and merged_state == "merged":
        event_writer.append(
            ZfEvent(
                type="ship.pr.merged",
                origin="kernel",
                actor="ship-pr",
                task_id=task_id or None,
                payload={
                    "task_id": task_id,
                    "operation_key": operation_key,
                    "pr_url": record["pr_url"],
                    "merge_commit": merge_commit,
                    "target_branch": target_branch,
                    "human_takeover": human_takeover,
                    "human_touchpoints": human_touchpoints,
                    "revert_of": revert_of,
                },
            )
        )

    return {
        "ok": True,
        "operation_key": operation_key,
        "pr_url": record["pr_url"],
        "strategy": merge_strategy,
        "status": merged_state,
        "merge_commit": merge_commit,
        "match_head_commit": exp,
    }


__all__ = [
    "BranchPolicyViolation",
    "DEFAULT_ALLOWED_BRANCH_PATTERNS",
    "HeadCommitDriftError",
    "PROTECTED_TRUNK_PATTERNS",
    "PrSyncResult",
    "merge_remote_pr",
    "sync_remote_pr",
    "validate_agent_branch_policy",
]
