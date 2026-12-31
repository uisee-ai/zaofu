"""Small caller adapters for plan artifact package admission."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from zf.core.events.model import ZfEvent
from zf.core.workflow.flow_metadata import flow_metadata_for
from zf.runtime.plan_admission import emit_plan_admission_cancel
from zf.runtime.plan_artifact_package import (
    admit_plan_artifact_package_for_payload,
)


_TASK_MAP_GENERATION_IDENTITY_KEYS = (
    "task_map_generation",
    "task_map_digest",
    "plan_revision",
    "plan_artifact_package_id",
    "plan_artifact_package_ref",
    "plan_artifact_package_digest",
    "goal_claim_set_ref",
    "goal_claim_set_digest",
    "artifact_package_status",
)


def _synthesized_plan_payload(
    trigger_payload: dict[str, Any],
    artifact_payload: dict[str, Any],
    *,
    stage_id: str,
) -> dict[str, Any]:
    payload = {**trigger_payload, **artifact_payload, "stage_id": stage_id}
    return plan_output_payload(trigger_payload, payload)


def _inline_replan_report(state_dir: Path, manifest: dict, fanout_id: str, trigger: dict,
                          payload: dict) -> dict | None:
    """Distinguish the sole admitted writer of inline Plan content from its input refs."""
    from zf.runtime.call_result_runtime import hydrate_admitted_control_result

    children = manifest.get("children") or []
    if (manifest.get("topology") != "fanout_reader" or manifest.get("fanout_id") != fanout_id
            or not trigger.get("rework_of") or not trigger.get("task_map_ref")
            or trigger["task_map_ref"] != payload.get("task_map_ref")
            or not trigger.get("workflow_run_id") or not trigger.get("task_map_generation")
            or not isinstance(children, list) or len(children) != 1 or not isinstance(children[0], dict)):
        return None
    child = children[0]
    descriptor = child.get("admitted_call_result_ref")
    if child.get("status") != "completed" or not isinstance(descriptor, dict) or not descriptor.get("ref"):
        return None
    report = hydrate_admitted_control_result(state_dir, descriptor)
    ports = report.get("plan_ports")
    if (not child.get("child_id") or report.get("fanout_id") != fanout_id
            or report.get("child_id") != child["child_id"]
            or report.get("workflow_run_id") != trigger["workflow_run_id"]
            or report.get("stage_id") != manifest.get("stage_id")
            or report.get("task_map_generation") != trigger["task_map_generation"]
            or report.get("execution_status") != "completed" or report.get("status") != "passed"
            or not isinstance(ports, list) or not all(isinstance(p, dict) for p in ports)
            or ports != payload.get("plan_ports")
            or any(source.get(k) for source in (child, report)
                   for k in ("task_map_ref", "task_map_digest", "task_map_sha256"))):
        return None
    maps = [p for p in ports if p.get("logical_name") == "task_map"]
    if (len(maps) != 1 or not isinstance(maps[0].get("body"), dict) or not maps[0]["body"]
            or maps[0].get("ref") or maps[0].get("sha256")):
        return None
    return report


def plan_output_payload(
    trigger_payload: dict[str, Any],
    artifact_payload: dict[str, Any],
    *,
    state_dir: Any = None,
    project_root: Any = None,
    fanout_id: str = "",
    manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Separate a new Plan output from the package used as its input and materialize inline ports."""
    payload = dict(artifact_payload)
    if state_dir is not None and project_root is not None and fanout_id:
        import json as _json
        from zf.runtime.task_map_mechanical_gate import materialize_inline_plan_outputs

        child_report = _inline_replan_report(state_dir, manifest or {}, fanout_id, trigger_payload, payload)
        if child_report:
            # These are inherited input locations. Only the signed output may
            # replace them, and only in this fanout's own artifact directory.
            payload.pop("task_map_ref")
            if (payload.get("source_index_ref") == trigger_payload.get("source_index_ref")
                    and not any(child_report.get(k) for k in ("source_index_ref", "source_index_digest"))
                    and any(p.get("logical_name") == "source_index" and p.get("body")
                            for p in child_report["plan_ports"])):
                payload.pop("source_index_ref", None)
                payload.pop("source_index_digest", None)
            if child_report.get("plan_md") and not child_report.get("plan_artifact_ref"):
                if payload.get("plan_artifact_ref") == trigger_payload.get("plan_artifact_ref"):
                    payload.pop("plan_artifact_ref", None)
                payload["plan_md"] = child_report["plan_md"]
        expected = (manifest or {}).get("expected_children") or []
        if child_report is None and len(expected) == 1 and isinstance(expected[0], dict):
            only_cid = str(expected[0].get("child_id") or "")
            if only_cid:
                rep_path = Path(state_dir) / "fanouts" / fanout_id / "children" / only_cid / "report.json"
                if rep_path.is_file():
                    try:
                        child_report = _json.loads(rep_path.read_text(encoding="utf-8"))
                    except Exception:
                        child_report = None
        payload = materialize_inline_plan_outputs(
            state_dir=Path(state_dir),
            project_root=Path(project_root),
            fanout_id=fanout_id,
            artifact_payload=payload,
            report=child_report,
        )
    input_ref = str(trigger_payload.get("task_map_ref") or "").strip()
    output_ref = str(payload.get("task_map_ref") or "").strip()
    if output_ref and output_ref != input_ref:
        for key in _TASK_MAP_GENERATION_IDENTITY_KEYS:
            payload.pop(key, None)
        # An owner-requested rewrite can publish to the same working file as
        # the first Plan. The file name alone would reuse the rejected generation.
        # Pin the new attempt, so replay still enforces immutable package content.
        if (manifest and manifest.get("topology") == "fanout_reader"
                and fanout_id and manifest.get("fanout_id") == fanout_id
                and manifest.get("trace_id") and manifest.get("trigger_event_id")
                and trigger_payload.get("rework_source") == "plan.rejected"
                and trigger_payload.get("rework_of") and trigger_payload.get("task_map_generation")):
            from zf.runtime.call_result_envelope import canonical_json_sha256

            payload["task_map_generation"] = canonical_json_sha256({
                "workflow_run_id": manifest["trace_id"], "fanout_id": fanout_id,
                "trigger_event_id": manifest["trigger_event_id"], "rework_of": trigger_payload["rework_of"],
                "previous_generation": trigger_payload["task_map_generation"],
            })
    return payload


def admit_task_map_trigger_package(
    runtime: Any,
    event: ZfEvent,
    stages: list[Any],
) -> ZfEvent | None:
    if event.type != "task_map.ready":
        return event
    payload = event.payload if isinstance(event.payload, dict) else {}
    try:
        metadata = flow_metadata_for(runtime.config, payload=payload)
        identity = _admit(
            runtime,
            event=event,
            payload=payload,
            metadata=metadata,
            producer_stage_id=str(payload.get("stage_id") or stages[0].id),
            goal_id=str(
                payload.get("goal_id")
                or payload.get("pdd_id")
                or payload.get("feature_id")
                or ""
            ),
        )
    except Exception as exc:
        emit_plan_admission_cancel(
            runtime,
            trigger_event=event,
            stage_id=stages[0].id,
            trace_id=str(event.correlation_id or event.id),
            pdd_id=runtime._fanout_pdd_id(event),
            feature_id=runtime._fanout_pdd_id(event),
            task_map_ref=str(payload.get("task_map_ref") or ""),
            reason=f"plan artifact package admission failed: {exc}",
        )
        return None
    return replace(event, payload={**payload, **identity}) if identity.get(
        "plan_artifact_package_ref"
    ) else event


def admit_synthesized_plan_package(
    runtime: Any,
    *,
    event: ZfEvent,
    manifest: dict[str, Any],
    stage_id: str,
    trace_id: str,
    success_event: str,
    final_status: str,
    recommendation: str,
    artifact_payload: dict[str, Any],
) -> tuple[str, str, dict[str, Any]]:
    from zf.runtime.pre_impl_revision_settlement import RevisionSettlementDeferred, revision_settlement_writer

    if final_status != "completed" or success_event not in {
        "task_map.ready",
        "zaofu.refactor.plan.ready",
        "refactor.plan.ready",
    }:
        return final_status, recommendation, artifact_payload
    event_payload = event.payload if isinstance(event.payload, dict) else {}
    contract_digest = str(
        event_payload.get("plan_synth_contract_digest") or ""
    ).strip()
    reviewed_digest = str(
        event_payload.get("reviewed_plan_candidate_digest") or ""
    ).strip()
    if contract_digest and reviewed_digest != contract_digest:
        failure = runtime._contract_failure_payload(
            artifact_payload,
            "Plan Critic verdict is not bound to the exact Plan candidate digest",
        )
        failure.update({
            "failure_class": "plan_candidate_review_identity",
            "attempt_domain": "protocol_repair",
            "semantic_rework_cost": 0,
            "plan_synth_contract_digest": contract_digest,
            "reviewed_plan_candidate_digest": reviewed_digest,
        })
        return "failed", "reject", failure
    # Keep the reviewed producer's explicit completeness claim across aggregation.
    # Missing claims remain missing; neither Markdown nor an older input promotes them.
    profile = event_payload.get("plan_content_profile")
    plan_ref = str(artifact_payload.get("plan_artifact_ref") or "")
    if profile in (None, "", "derived_plan") and contract_digest and plan_ref:
        from zf.runtime.plan_content_profile import reviewed_author_profile

        profile = reviewed_author_profile(
            runtime.state_dir, event_payload, plan_ref=plan_ref,
        ) or profile
    if profile:
        artifact_payload = {**artifact_payload, "plan_content_profile": profile}
    trigger_payload = (
        manifest.get("trigger_payload")
        if isinstance(manifest.get("trigger_payload"), dict)
        else {}
    )
    payload = _synthesized_plan_payload(
        trigger_payload,
        artifact_payload,
        stage_id=stage_id,
    )
    workflow_run_id = str(
        payload.get("workflow_run_id")
        or manifest.get("workflow_run_id")
        or trace_id
    ).strip()
    try:
        from zf.runtime.plan_local_review_output import validate_local_review_output
        from zf.runtime.plan_output_lineage import reviewed_plan_generation

        scoped = validate_local_review_output(runtime, event=event, payload=payload)
        if contract_digest or scoped:
            # Supplemental ports can change while the Task Map ref stays the
            # same. Keep old generations immutable; this reviewed candidate
            # gets its own deterministic identity, including on replay.
            generation = reviewed_plan_generation(event)
            for key in _TASK_MAP_GENERATION_IDENTITY_KEYS:
                payload.pop(key, None)
            payload.update(task_map_generation=generation, plan_revision=generation)
        metadata = flow_metadata_for(runtime.config, payload=payload)
        identity = _admit(
            runtime,
            event_writer=revision_settlement_writer(runtime, manifest, event),
            event=event,
            payload=payload,
            metadata=metadata,
            producer_stage_id=stage_id,
            goal_id=str(
                payload.get("goal_id")
                or manifest.get("pdd_id")
                or manifest.get("feature_id")
                or ""
            ),
            workflow_run_id=workflow_run_id,
        )
        return final_status, recommendation, {**artifact_payload, **identity}
    except RevisionSettlementDeferred:
        raise
    except Exception as exc:
        failure = runtime._contract_failure_payload(
            artifact_payload,
            f"plan artifact package admission failed: {exc}",
        )
        failure.update({
            "failure_class": "plan_artifact_package_protocol",
            "attempt_domain": "protocol_repair",
            "semantic_rework_cost": 0,
        })
        return (
            "failed",
            "reject",
            failure,
        )


def admit_product_delivery_package(
    runtime: Any,
    *,
    event: ZfEvent,
    task: Any,
    source_refs: dict[str, Any],
    task_map_ref: str,
    source_index_ref: str,
) -> str:
    payload = {
        **(event.payload if isinstance(event.payload, dict) else {}),
        **source_refs,
        "task_map_ref": task_map_ref,
        "source_index_ref": source_index_ref,
        "stage_id": "product-delivery",
    }
    try:
        metadata = flow_metadata_for(runtime.config, payload=payload)
        identity = _admit(
            runtime,
            event=event,
            payload=payload,
            metadata=metadata,
            producer_stage_id=str(
                payload.get("producer_stage_id") or "product-delivery"
            ),
            goal_id=str(
                payload.get("goal_id")
                or payload.get("pdd_id")
                or payload.get("feature_id")
                or task.id
            ),
        )
    except Exception as exc:
        return str(exc)
    source_refs.update({
        key: value for key, value in identity.items() if value not in ("", None)
    })
    return ""


def _admit(
    runtime: Any,
    *,
    event: ZfEvent,
    payload: dict[str, Any],
    metadata: dict[str, Any],
    producer_stage_id: str,
    goal_id: str,
    event_writer=None,
    workflow_run_id: str = "",
) -> dict[str, Any]:
    run_id = str(
        workflow_run_id
        or payload.get("workflow_run_id")
        or payload.get("trace_id")
        or event.correlation_id
        or ""
    )
    return admit_plan_artifact_package_for_payload(
        state_dir=runtime.state_dir,
        project_root=runtime.project_root,
        event_writer=event_writer or runtime.event_writer,
        events=runtime.event_log.read_all(),
        payload=payload,
        workflow_run_id=run_id,
        flow_kind=str(metadata.get("flow_kind") or ""),
        producer_stage_id=producer_stage_id,
        goal_id=goal_id,
        metadata=metadata,
        source_event_id=event.id,
        correlation_id=str(event.correlation_id or run_id),
    )


__all__ = [
    "admit_product_delivery_package",
    "admit_synthesized_plan_package",
    "admit_task_map_trigger_package",
]
