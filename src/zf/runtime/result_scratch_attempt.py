"""Keep mutable result drafts local to one delivery attempt."""

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from zf.core.state.atomic_io import atomic_write_text
from zf.core.state.locks import locked_path
from zf.runtime.call_result_envelope import write_immutable_json_sidecar


def prepare_attempt_scratch(
    *, state_dir: Path, scratch: Path, operation_id: str, attempt_id: str,
    template: Mapping[str, Any],
) -> None:
    marker = scratch.with_name(scratch.name + ".attempt.json")
    identity = {"operation_id": operation_id, "attempt_id": attempt_id}
    with locked_path(scratch):
        previous = scratch.read_text(encoding="utf-8") if scratch.exists() else None
        try:
            bound = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            bound = {}
        if previous is not None and bound != identity:
            # Older releases had no marker. An Impl self-check can still prove
            # that this is a replay of the same attempt, without relabeling it.
            try:
                body = json.loads(previous)
                check = body.get("self_check") or {}
                same_legacy_attempt = not bound and check.get("attempt_id") == attempt_id
            except (ValueError, AttributeError):
                same_legacy_attempt = False
            if not same_legacy_attempt:
                write_immutable_json_sidecar(
                    state_dir,
                    {"operation_id": operation_id, "previous_binding": bound,
                     "superseding_attempt_id": attempt_id, "draft_text": previous},
                    root="retired-result-drafts", kind="retired_result_draft",
                    schema_version="retired-result-draft.v1", created_by="result-scratch-preparation",
                )
                previous = None
        if previous is None:
            atomic_write_text(scratch, json.dumps(dict(template), ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        atomic_write_text(marker, json.dumps(identity, sort_keys=True) + "\n")


def dispatch_binding(operation_id: str, attempt_id: str) -> str:
    """Identify an immutable dispatch without embedding the operation ID in a command.

    The selector grants no authority. Normal capability, lease and admission
    checks still apply to the selected operation.
    """
    return hashlib.sha256(json.dumps([operation_id, attempt_id]).encode()).hexdigest()[:16]


def resolve_dispatch_binding(events, role: str, selector: str) -> str:
    """Resolve only the submitting worker's exact running dispatch, never the latest one."""
    from zf.runtime.workflow_operation import reduce_workflow_operations

    matches = [
        row["operation_id"] for row in reduce_workflow_operations(events).values()
        if row.get("role_instance") == role and row.get("status") == "running"
        and row.get("active_attempt_id") and row.get("operation_id")
        and dispatch_binding(row["operation_id"], row["active_attempt_id"]) == selector
    ]
    if len(matches) != 1:
        raise ValueError("No unique active dispatch binding. Use the current dispatch's submission command.")
    return matches[0]
