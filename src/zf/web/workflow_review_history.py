"""Minimal comparison data derived from verified snapshots in one request's history."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from zf.core.events import ZfEvent
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_proposal import load_workflow_proposal


def _review_fields(state_dir: Path, proposal: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for key in ("effective_config_ref", "config_diff_ref"):
        document = hydrate_sidecar_ref(state_dir, proposal[key]).payload
        if (not isinstance(document, dict) or document.get("request_id") != proposal["request_id"]
                or (key == "effective_config_ref" and document.get("request_revision") != proposal["request_revision"])):
            raise ValueError("Snapshot is not bound to this workflow revision")
        if key == "effective_config_ref":
            roles = document["config"]["roles"]
            fields["permissions"] = sorted(
                f"{role['name']}: {role.get('permission_mode', 'bypass')}"
                + (f" ({', '.join(sorted(role['allowed_tools']))})" if role.get("allowed_tools") else "")
                for role in roles if isinstance(role, dict) and role.get("name")
            )
        else:
            if (document.get("base_config_sha256") != proposal["base_config"]["sha256"]
                    or document.get("target_config_sha256") != proposal["target_config"]["sha256"]):
                raise ValueError("Inconsistent config comparison")
            fields["config_diff"] = str(document.get("unified_diff") or "")
    return fields


def proposal_history(
    state_dir: Path, events: list[ZfEvent], request: dict[str, Any], current: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Only compare the immediate predecessor, pinned by the originating project and thread."""
    if (not current or current.get("request_revision") != request.get("revision")
            or current.get("request_id") != request.get("request_id")
            or current.get("requirement_spec_digest") != request.get("requirement_spec_digest")
            or (request.get("proposal_digest") and current.get("proposal_digest") != request["proposal_digest"])):
        return current, None
    try:
        view = {**current, **_review_fields(state_dir, current)}
        revision = int(request["revision"]) - 1
        if revision < 1:
            return view, None
        for event in reversed(events):
            row = event.payload
            if (event.type != "workflow.request.proposed" or event.origin != "kernel"
                    or row.get("request_id") != request["request_id"] or row.get("revision") != revision):
                continue
            if (row.get("project_id") != request.get("project_id")
                    or (row.get("origin_binding") or {}) != (request.get("origin_binding") or {})):
                return view, None
            prior = load_workflow_proposal(state_dir, row["proposal_ref"])
            if (prior["request_id"] != request["request_id"] or prior["request_revision"] != revision
                    or prior["proposal_digest"] != row["proposal_digest"]
                    or prior["requirement_spec_digest"] != row["requirement_spec_digest"]):
                return view, None
            return view, {
                **{k: prior.get(k) for k in (
                    "request_revision", "stage_graph", "risk_class", "completion_profile", "change_mode",
                )},
                **_review_fields(state_dir, prior),
            }
        return view, None
    except (ValueError, KeyError, TypeError, OSError):
        return current, None
