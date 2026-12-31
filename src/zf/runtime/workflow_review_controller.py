"""Bind a registered controller revision to its immutable Preview review."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from zf.core.events.log import EventLog
from zf.core.events.writer import EventWriter
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


STATIC_CHECKS = ".quality_gates.static.required_checks"


def light_check_review_field(index: int, doc: dict, proposal: dict, base_path: Path) -> dict:
    """Only the exact removal of new, out-of-scope controller checks is editable."""
    from zf.core.config.loader import load_config
    from zf.runtime.verification_commands import command_digest

    blocked = {b["command_digest"] for b in proposal.get("blockers", [])
               if b.get("kind") == "light_verification_scope" and b.get("command_digest")}
    params = proposal.get("run_parameters") or {}
    if not blocked or not params.get("controller_id"):
        return {}
    static = doc["spec"].get("quality_gates", {}).get("static", {})
    checks = static.get("required_checks") or []
    if not checks or checks != params.get("verification_commands"):
        return {}
    original = load_config(base_path).quality_gates.get("static")
    protected = {command_digest(c) for c in original.required_checks} if original and original.enabled else set()
    kept = [c for c in checks if command_digest(c) not in blocked]
    if not kept or kept == checks or not protected.issubset({command_digest(c) for c in kept}):
        return {}
    return {f"config.{index}{STATIC_CHECKS}": {
        "value": checks, "editable": True, "replacement": kept,
        "reason": "仅可移除本次预览新增且超出任务范围的验证命令，保留其余检查。",
    }}


def bound_reviewed_controller_candidate(
    state_dir: Path, request: Mapping[str, Any], base_path: Path, candidate_path: Path,
    synthesis_result_ref: Mapping[str, Any] | None, review_ref: Mapping[str, Any],
) -> Path:
    """Admit only the exact bounded patch of the prior, digest-bound candidate.

    This creates a proposal, not a config approval. Config Apply still requires
    approval of the new proposal and candidate digests before writing zf.yaml.
    """
    from zf.runtime.workflow_preview_review import SCHEMA, WorkflowPreviewReview
    from zf.runtime.workflow_proposal import WorkflowProposalError
    from zf.runtime.workflow_registered_controller import CONTROLLER_PARAMETERS

    def reject() -> None:
        raise WorkflowProposalError("registered controller review binding is invalid")

    draft = hydrate_sidecar_ref(state_dir, review_ref).payload
    if not isinstance(draft, dict) or draft.get("schema_version") != SCHEMA:
        reject()
    binding = draft.get("binding") or {}
    if (binding.get("request_id") != request.get("request_id")
            or binding.get("revision") != int(request.get("revision") or 0) - 1):
        reject()
    writer = EventWriter(EventLog(state_dir / "events.jsonl"))
    if not any(
        event.type == "workflow.request.updated"
        and event.payload.get("request_id") == request["request_id"]
        and event.payload.get("previous_revision") == binding["revision"]
        and event.payload.get("source_event_id") == draft.get("source_event_id")
        for event in writer.event_log.read_all()
    ):
        reject()
    if not draft.get("base_request") or not draft.get("base_proposal_ref"):
        reject()
    review = WorkflowPreviewReview(state_dir, base_path.parent, writer)
    ctx = review.context(binding, _request=draft["base_request"],
                         _proposal_ref=draft["base_proposal_ref"])
    if ctx["config_digest"] != draft.get("config_digest"):
        reject()
    # Keep the controller binding exact, including the one possible reviewed
    # removal of new out-of-scope checks. Revalidate the immutable patch first.
    def parameters(descriptor: Mapping[str, Any]) -> dict:
        result = hydrate_sidecar_ref(state_dir, descriptor).payload
        spec = hydrate_sidecar_ref(state_dir, result["short_flow_spec_ref"]).payload
        return spec.get("parameters") or {}

    before = parameters(ctx["proposal"]["synthesis_result_ref"])
    after = parameters(synthesis_result_ref or {})
    changes = draft.get("changes") or []
    review._validate_changes(ctx, changes)
    for change in changes:
        if change["field"].endswith(STATIC_CHECKS):
            before = {**before, "verification_commands": change["after"]}
    if (not before.get("controller_id")
            or any(before.get(key) != after.get(key) for key in CONTROLLER_PARAMETERS)):
        reject()
    expected = review._candidate_config(
        ctx, changes if changes[0]["field"].startswith("config.") else [],
    )
    try:
        if candidate_path.read_bytes() != expected.read_bytes():
            raise WorkflowProposalError("config candidate does not match the reviewed registered controller")
    finally:
        expected.unlink(missing_ok=True)
    return candidate_path
