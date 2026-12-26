"""Reader stage 级失败的机械 replan(prod-e2e 2026-07-05 定案)。

问题形状(prd/issue 两流实弹):plan/triage 类 reader stage 的
failure_event(prd.plan.failed / issue.triage.failed)发射后,
rework_routing 的映射需要任务载体,而这类失败发生在任务被接纳之前——
映射空转,流程死端,只能 operator 手工重发 trigger。

机械闭环:failure_event → 重发该 stage 的 trigger 事件(原载荷 +
rework_of / rework_attempt / rework_feedback=findings),reader fanout
照常重开,briefing 管线自带 findings 下发(F2 修复面)。决策成为事件,
可审计可回放;cap 之外升级 human。
"""

from __future__ import annotations

from typing import Any
from pathlib import Path

from types import SimpleNamespace

from zf.core.events.model import ZfEvent
from zf.runtime.candidate_freeze_recovery_identity import superseding_reader_freeze
from zf.runtime.reader_task_recovery_scope import ReaderTaskRecoveryScopes
from zf.runtime.reader_replan_index import ReaderReplanIndex
from zf.runtime.plan_artifact_package import (
    plan_artifact_package_binding,
    reduce_plan_artifact_packages,
)
from zf.runtime.plan_source_binding import bind_admitted_plan_source_refs

# stage 级 replan 上限:超过即该升级 human,不许无限重合成
# (r5 教训:机械重试无界 = 烧钱活锁)。
STAGE_REPLAN_CAP = 2

_CANDIDATE_REPLAN_SOURCE_EVENTS = frozenset({
    "candidate.conflict",
    "candidate.quality.failed",
    "integration.failed",
})
_CANDIDATE_TERMINAL_EVENTS = frozenset({
    *_CANDIDATE_REPLAN_SOURCE_EVENTS,
    "candidate.ready",
})
_RUN_FLOW_MARKER_EVENTS = frozenset({
    "flow.roles.activation.recovered",
    "task_map.ready",
})
_GAP_PLAN_READY_EVENTS = frozenset({
    "gap_plan.ready",
    "flow.gap_plan.ready",
    "goal.gap_plan.ready",
})
_CANONICAL_INPUT_KEYS = (
    "task_contract_digest",
    "contract_snapshot_digest",
    "requirement_spec_digest",
    "source_digest",
    "prd_digest",
    "spec_digest",
    "workflow_input_manifest_digest",
    "source_workflow_input_manifest_digest",
    "effective_config_digest",
    "run_contract_digest",
    "task_map_digest",
    "plan_artifact_package_digest",
    "source_revision",
    "prd_revision",
    "workflow_input_manifest_ref",
    "source_ref",
    "prd_ref",
    "target_ref",
)
_SEMANTIC_FAILURE_CLASSES = frozenset({
    "semantic_rejection",
    "product_rejection",
    "candidate_product_quality_failed",
})
_NON_SEMANTIC_FAILURE_CLASSES = frozenset({
    "dependency_blocked",
    "environment_failure",
    "harness_failure",
    "integration_failure",
    "reader_execution_failure",
    "reader_abstained",
    "transport_delivery",
    "verifier_execution_failure",
})
_PLAN_PACKAGE_IDENTITY_KEYS = (
    "plan_artifact_package_id",
    "plan_artifact_package_ref",
    "plan_artifact_package_digest",
)
_CURRENT_PLAN_IDENTITY_GROUPS = (
    ("task_map_ref", "task_map_digest"),
    _PLAN_PACKAGE_IDENTITY_KEYS,
)
_CURRENT_PLAN_IDENTITY_KEYS = frozenset(
    key for group in _CURRENT_PLAN_IDENTITY_GROUPS for key in group
)
_GOAL_CLAIM_SET_IDENTITY_KEYS = (
    "goal_claim_set_ref",
    "goal_claim_set_digest",
)


def _bind_current_plan_package_identity(
    payload: dict[str, Any],
    *,
    events: list[ZfEvent],
    workflow_run_id: str,
    state_dir: Path | None = None,
    rejected_plan_sources: set[str] | None = None,
) -> None:
    """Keep stage replans on the canonical admitted package for the run."""

    if not workflow_run_id:
        return
    decision_ref = payload.get("orchestrator_decision_ref")
    if decision_ref:
        from zf.runtime.replan_resynth import _bind_current_plan_package

        for event in reversed(events):
            if (event.type == "orchestrator.replan_requested" and event.origin == "kernel"
                    and _event_run_id(event) == workflow_run_id
                    and event.payload.get("classification") == "oa_semantic_return_to_plan"
                    and event.payload.get("orchestrator_decision_ref") == decision_ref):
                _bind_current_plan_package(
                    payload, plan=SimpleNamespace(**event.payload), events=events,
                )
                return
    projection = reduce_plan_artifact_packages(
        events,
        workflow_run_id=workflow_run_id,
    )
    current = projection.get("current")
    if not isinstance(current, dict) or not current:
        # A cancelled admission leaves repair input, never execution authority.
        # Keep the map ref/digest so the replacement must cover the original claims.
        for row in projection["rejected"]:
            if (row.get("reason") == "aborted_plan_admission"
                    and row.get("source_event_id") in (rejected_plan_sources or ())
                    and row.get("package_id") and all(
                        payload.get(key) == row.get(key.removeprefix("plan_artifact_"))
                        for key in _PLAN_PACKAGE_IDENTITY_KEYS
                    )):
                for key in (*_PLAN_PACKAGE_IDENTITY_KEYS, *_GOAL_CLAIM_SET_IDENTITY_KEYS,
                            "task_map_generation", "plan_revision", "artifact_package_status"):
                    payload.pop(key, None)
                break
        return
    for key in _GOAL_CLAIM_SET_IDENTITY_KEYS:
        payload.pop(key, None)
    payload.update(plan_artifact_package_binding(events, current))
    bind_admitted_plan_source_refs(payload, current, events, state_dir=state_dir)


def _payload_target_ref(payload: dict[str, Any]) -> str:
    for key in ("target_ref", "issue_ref", "prd_ref"):
        value = str(payload.get(key) or "").strip()
        if value:
            return value
    source_refs = payload.get("source_refs")
    if isinstance(source_refs, dict):
        for key in ("target_ref", "issue_ref", "prd_ref"):
            value = str(source_refs.get(key) or "").strip()
            if value:
                return value
    return ""


def rework_source_from_payload(payload: dict[str, Any]) -> str:
    source = str(payload.get("rework_source") or "").strip()
    if source:
        return source
    summary = payload.get("rework_summary")
    if isinstance(summary, dict):
        return str(summary.get("source_event_type") or "").strip()
    return ""


def _event_run_id(event: ZfEvent) -> str:
    payload = event.payload if isinstance(event.payload, dict) else {}
    return str(
        payload.get("workflow_run_id")
        or payload.get("run_id")
        or payload.get("trace_id")
        or event.correlation_id
        or ""
    ).strip()


def _same_run(event: ZfEvent, run_id: str) -> bool:
    """Keep stage retry accounting inside one canonical workflow Run."""

    return not run_id or _event_run_id(event) == run_id


def _stage_flow_kind(stage: Any, trigger_type: str) -> str:
    stage_id = str(getattr(stage, "id", "") or "").strip().lower()
    trigger = str(trigger_type or "").strip().lower()
    for kind in ("issue", "prd", "refactor"):
        if stage_id.startswith(f"{kind}-"):
            return kind
        if trigger.startswith(f"{kind}."):
            return kind
    if trigger.startswith("zaofu.refactor."):
        return "refactor"
    return ""


def _canonical_input_identity(payload: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    return tuple(
        (key, str(payload.get(key) or "").strip())
        for key in _CANONICAL_INPUT_KEYS
        if payload.get(key) not in (None, "", [], {})
    )


def _semantic_failure(payload: dict[str, Any]) -> bool:
    failure_class = str(
        payload.get("failure_class")
        or payload.get("failure_classification")
        or ""
    ).strip()
    if failure_class in _NON_SEMANTIC_FAILURE_CLASSES:
        return False
    if failure_class in _SEMANTIC_FAILURE_CLASSES:
        return True
    return str(payload.get("recommendation") or "").strip().lower() in {
        "reject",
        "rejected",
        "needs_rework",
    }


def _requires_changed_scan_input(
    stage: Any,
    failure_event_type: str,
) -> bool:
    stage_id = str(getattr(stage, "id", "") or "").strip().lower()
    event_type = str(failure_event_type or "").strip().lower()
    return "scan" in stage_id or event_type.endswith(".scan.failed")


def _same_replan_scope(
    event: ZfEvent, failure_event: ZfEvent, task_scopes: ReaderTaskRecoveryScopes,
) -> bool:
    if task_scopes.get(event) != task_scopes.get(failure_event):
        return False
    failure_run_id = _event_run_id(failure_event)
    if failure_run_id and _event_run_id(event) != failure_run_id:
        return False
    failure_payload = (
        failure_event.payload if isinstance(failure_event.payload, dict) else {}
    )
    event_payload = event.payload if isinstance(event.payload, dict) else {}
    failure_generation = str(
        failure_payload.get("stage_replan_generation") or ""
    ).strip()
    event_generation = str(
        event_payload.get("stage_replan_generation") or ""
    ).strip()
    if (failure_generation or event_generation) and (
        failure_generation != event_generation
    ):
        return False
    failure_pdd = str(
        failure_payload.get("pdd_id") or failure_payload.get("feature_id") or ""
    ).strip()
    event_pdd = str(
        event_payload.get("pdd_id") or event_payload.get("feature_id") or ""
    ).strip()
    return not (failure_pdd and event_pdd and failure_pdd != event_pdd)


def _canonical_run_flow_kind(
    events: list[ZfEvent],
    failure_event: ZfEvent,
) -> str:
    run_id = _event_run_id(failure_event)
    if not run_id:
        return ""
    flow_kind = ""
    for event in events:
        if event.id == failure_event.id:
            break
        if event.type not in _RUN_FLOW_MARKER_EVENTS:
            continue
        if _event_run_id(event) != run_id:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        candidate = str(payload.get("flow_kind") or "").strip().lower()
        if candidate:
            flow_kind = candidate
    return flow_kind


def superseding_candidate_ready(
    events: list[ZfEvent],
    *,
    rework_source: str,
    correlation_id: str = "",
    pdd_id: str = "",
) -> ZfEvent | None:
    """Return a candidate success when it is the latest matching terminal fact."""
    if rework_source not in _CANDIDATE_REPLAN_SOURCE_EVENTS:
        return None
    if not correlation_id and not pdd_id:
        return None
    latest: ZfEvent | None = None
    for event in events:
        if event.type not in _CANDIDATE_TERMINAL_EVENTS:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        event_trace = str(
            event.correlation_id
            or payload.get("trace_id")
            or payload.get("workflow_run_id")
            or ""
        ).strip()
        if correlation_id and event_trace != correlation_id:
            continue
        event_pdd = str(
            payload.get("pdd_id") or payload.get("feature_id") or ""
        ).strip()
        if pdd_id and event_pdd != pdd_id:
            continue
        latest = event
    if latest is not None and latest.type == "candidate.ready":
        return latest
    return None


def reader_stage_failure_candidates(config: Any) -> dict[str, list[Any]]:
    """Return every reader stage that may publish each failure event."""

    out: dict[str, list[Any]] = {}
    for stage in getattr(getattr(config, "workflow", None), "stages", []) or []:
        if str(getattr(stage, "topology", "") or "") != "fanout_reader":
            continue
        assignment = getattr(stage, "assignment", None)
        if assignment is None:
            assignment = getattr(getattr(stage, "fanout", None), "assignment", None)
        if str(getattr(assignment, "strategy", "") or "") == "affinity_stage_slots":
            # Lane Verify already owns a bounded same-lane back-edge. Generic
            # reader replan would race that back-edge and can start Verify
            # before the replacement Impl result exists.
            continue
        aggregate = getattr(stage, "aggregate", None)
        failure = str(
            getattr(stage, "failure_event", "")
            or getattr(aggregate, "failure_event", "")
            or ""
        )
        if failure:
            out.setdefault(failure, []).append(stage)
    return out


def reader_stage_failure_events(config: Any) -> dict[str, Any]:
    """Return the event membership map kept for legacy callers.

    Selection must use :func:`reader_stage_for_failure`; a multi-kind config
    may intentionally reuse one canonical event across flow-scoped stages.
    """

    return {
        event_type: stages[0]
        for event_type, stages in reader_stage_failure_candidates(config).items()
        if stages
    }


def reader_stage_for_failure(
    config: Any,
    events: list[ZfEvent],
    failure_event: ZfEvent,
) -> tuple[Any | None, str]:
    """Resolve one stage by durable stage/run identity, never first-wins."""

    candidates = reader_stage_failure_candidates(config).get(
        failure_event.type,
        [],
    )
    if not candidates:
        return None, "no_reader_stage_for_failure"

    payload = (
        failure_event.payload if isinstance(failure_event.payload, dict) else {}
    )
    stage_id = str(payload.get("stage_id") or "").strip()
    if stage_id:
        matching_stage_ids = [
            stage
            for stage in candidates
            if str(getattr(stage, "id", "") or "").strip() == stage_id
        ]
        if len(matching_stage_ids) == 1:
            return matching_stage_ids[0], "stage_id"
        return None, "failure_stage_id_mismatch"

    canonical_flow_kind = str(payload.get("flow_kind") or "").strip().lower()
    if not canonical_flow_kind:
        canonical_flow_kind = _canonical_run_flow_kind(events, failure_event)
    if canonical_flow_kind:
        matching_flow_kinds = [
            stage
            for stage in candidates
            if (
                str(getattr(stage, "flow_kind", "") or "").strip().lower()
                or _stage_flow_kind(
                    stage,
                    str(getattr(stage, "trigger", "") or ""),
                )
            )
            == canonical_flow_kind
        ]
        if len(matching_flow_kinds) == 1:
            return matching_flow_kinds[0], "flow_kind"
        if not matching_flow_kinds:
            return None, "cross_flow_failure"
        return None, "ambiguous_reader_stage_for_failure"

    if len(candidates) == 1:
        return candidates[0], "single_candidate"
    return None, "ambiguous_reader_stage_for_failure"


def reader_stage_lineage_payload(
    events: list[ZfEvent],
    *,
    stage_id: str,
    correlation_id: str = "",
    fanout_id: str = "",
    event_index: ReaderReplanIndex | None = None,
) -> dict[str, Any]:
    """Recover the durable parent payload across pattern-bridged replans."""

    index = event_index or ReaderReplanIndex(events)
    index.require_snapshot(events)
    by_id = index.by_id
    lineage: dict[str, Any] = {}
    for _, event in index.rows("fanout.started"):
        payload = event.payload if isinstance(event.payload, dict) else {}
        if fanout_id and str(payload.get("fanout_id") or "") != fanout_id:
            continue
        if str(payload.get("stage_id") or "") != stage_id:
            continue
        trace_id = str(
            event.correlation_id
            or payload.get("trace_id")
            or ""
        )
        if correlation_id and trace_id != correlation_id:
            continue
        trigger = by_id.get(str(payload.get("trigger_event_id") or ""))
        trigger_payload = (
            trigger.payload
            if trigger is not None and isinstance(trigger.payload, dict)
            else {}
        )
        if fanout_id:
            lineage = dict(trigger_payload)
            # A task bridge can supply its group through the event envelope alone.
            # The reader start records the resolved identity before the retry loses that envelope.
            if (
                trigger is not None and trigger.type == "task.fanout.requested"
                and trigger.origin == event.origin == "kernel" and event.causation_id == trigger.id
                and trigger.task_id and event.task_id == trigger.task_id == lineage.get("task_id")
                and lineage.get("workflow_run_id") == payload.get("workflow_run_id")
                and lineage.get("workflow_run_id")
                and not (lineage.get("pdd_id") or lineage.get("feature_id"))
                and payload.get("pdd_id") == payload.get("feature_id") == trigger.task_id
            ):
                lineage.update(pdd_id=trigger.task_id, feature_id=trigger.task_id)
        else:
            for key, value in trigger_payload.items():
                if value not in (None, "", [], {}):
                    lineage[key] = value
    return lineage


def plan_reader_stage_replan(
    config: Any,
    events: list[ZfEvent],
    failure_event: ZfEvent,
    *,
    state_dir: Path | None = None,
    authorized_generation: str = "",
    generation_source_event_id: str = "",
    authorization_event_id: str = "",
    authorization_ref: str = "",
    event_index: ReaderReplanIndex | None = None,
) -> tuple[ZfEvent | None, str]:
    """返回 (待 append 的 replan 事件, 说明)。None = 不 replan(附原因)。

    - 幂等:同一 failure 事件只 replan 一次(causation_id 判重);
    - cap:同类 failure 达 STAGE_REPLAN_CAP 次后不再 replan(说明含
      "cap_exhausted",调用方据此升级 human)。
    """
    if event_index is not None:
        event_index.require_snapshot(events)
    stage, selection = reader_stage_for_failure(config, events, failure_event)
    if stage is None:
        return None, selection
    from zf.runtime.reader_failure_supersession import reader_failure_was_replaced

    index = event_index or ReaderReplanIndex(events)
    from zf.runtime.stage_replan_generation import exhausted_failure_escalation

    if not authorized_generation and exhausted_failure_escalation(index, failure_event):
        return None, "failure_already_escalated_to_owner"
    if reader_failure_was_replaced(events, failure_event, event_index=index):
        return None, "superseded_by_admitted_task_replacement"
    trigger_type = str(getattr(stage, "trigger", "") or "")
    if not trigger_type:
        return None, "stage_has_no_trigger"
    task_scopes = index.task_scopes
    failure_run_id = _event_run_id(failure_event)
    stage_flow_kind = _stage_flow_kind(stage, trigger_type)
    canonical_flow_kind = _canonical_run_flow_kind(events, failure_event)
    if (
        stage_flow_kind
        and canonical_flow_kind
        and stage_flow_kind != canonical_flow_kind
    ):
        return None, "cross_flow_failure"
    from zf.runtime.reader_replan_ownership import (
        active_candidate_replan_owns_failure,
        admitted_candidate_plan_recovery_owns_failure,
        admitted_reader_retrigger_owns_failure,
    )

    if admitted_reader_retrigger_owns_failure(stage, failure_event, index):
        return None, "owned_by_admitted_reader_retrigger"
    if admitted_candidate_plan_recovery_owns_failure(stage, failure_event):
        return None, "owned_by_candidate_plan_recovery"

    if not authorized_generation and trigger_type == "candidate.ready":
        from zf.runtime.candidate_aggregate_review import candidate_review_binding

        if candidate_review_binding(state_dir, config, events, failure_event) is not None:
            return None, "owned_by_candidate_semantic_review"

    if (
        getattr(stage, "attempt_domain", "") != "plan"
        and active_candidate_replan_owns_failure(config, events, failure_event, event_index=index)
    ):
        return None, "owned_by_active_candidate_replan"
    failure_payload = (
        failure_event.payload if isinstance(failure_event.payload, dict) else {}
    )
    failure_fanout_id = str(failure_payload.get("fanout_id") or "")
    from zf.runtime.failure_kind import FAILURE_KIND_INFRA
    from zf.runtime.plan_reader_preregistration import plan_failure_kind

    if authorized_generation:
        from zf.runtime.diagnosis_critic_handoff import is_handoff_failure

        if is_handoff_failure(failure_event):
            return None, "diagnosis_critic_handoff_only"
    if not authorized_generation and plan_failure_kind(events, failure_event) == FAILURE_KIND_INFRA:
        return None, "infrastructure_failure"
    rejected_id = str(
        failure_payload.get("trigger_event_id") or failure_event.causation_id or ""
    ).strip()
    rejected_plan = index.by_id.get(rejected_id)
    discovery_input = None
    if failure_payload.get("failure_scope") == "plan_admission" and not failure_fanout_id:
        from zf.runtime.plan_admission_rework_lineage import task_discovery_admission_input
        try:
            discovery_input = task_discovery_admission_input(index, failure_event, rejected_plan)
        except (ValueError, TypeError, KeyError) as exc:
            return None, f"unverified_discovery_admission: {exc}"
        if discovery_input:
            failure_run_id = index.run_id(failure_event)
    if rejected_plan is not None and (
        rejected_plan.type != "task_map.ready" or not _same_run(rejected_plan, failure_run_id)
    ):
        rejected_plan = None
    origin_payload: dict[str, Any] = {}
    retry_entry_types = {trigger_type}
    prior_trigger: ZfEvent | None = None
    if failure_payload.get("failure_scope") == "plan_admission" and not failure_fanout_id:
        # Operator amendments may have no reader fanout. Their rejected ready
        # event, not another Plan's stage history, owns recovery and authority.
        if rejected_plan is None:
            return None, "reader_origin_missing"
        from dataclasses import replace
        from zf.runtime.plan_admission_rework_lineage import writer_failure_generation

        try:
            generation_lineage = writer_failure_generation(state_dir, index, events, failure_event, rejected_plan)
        except (KeyError, ValueError, OSError, TypeError) as exc:
            return None, f"unverified_writer_admission_generation: {exc}"
        if generation_lineage:
            # The old writer receipt is immutable. Retry accounting uses its proved ready/approval scope.
            failure_payload = {**failure_payload, **generation_lineage}
            failure_event = replace(failure_event, payload=failure_payload)
        origin_payload = discovery_input or dict(rejected_plan.payload)
        from zf.runtime.plan_team_handoff import admission_replan_entry

        trigger_type, retry_entry_types = admission_replan_entry(
            config, stage, events, rejected_plan, failure_event, state_dir, origin_payload)
    else:
        for _, event in index.rows(trigger_type):
            if (
                _same_run(event, failure_run_id)
                and isinstance(event.payload, dict)
                and _same_replan_scope(event, failure_event, task_scopes)
            ):
                prior_trigger = event
                origin_payload = dict(event.payload)
        lineage = reader_stage_lineage_payload(
            events,
            stage_id=str(getattr(stage, "id", "") or ""),
            correlation_id=str(failure_event.correlation_id or ""),
            fanout_id=failure_fanout_id,
            event_index=index,
        )
        if failure_fanout_id:
            if not lineage:
                return None, "reader_origin_missing"
            # A Run may contain many candidates for the same reader stage. Its
            # latest request is not the causal input of this failed operation.
            origin_payload = lineage
            if failure_payload.get("stage_replan_generation"):
                from zf.runtime.unissued_plan_critic_recovery import rejected_handoff_lineage
                try:
                    origin_payload.update(rejected_handoff_lineage(state_dir, index, events, failure_event))
                except (KeyError, ValueError, OSError, TypeError) as exc:
                    return None, f"unverified_recovered_review: {exc}"
        else:
            origin_payload = {**lineage, **origin_payload}
    if trigger_type == "candidate.ready":
        failure_candidate = index.by_id.get(str(failure_payload.get("candidate_event_id") or ""))
        binding = origin_payload
        if (not failure_fanout_id and failure_candidate and failure_candidate.type == trigger_type
                and _same_run(failure_candidate, failure_run_id)):
            binding = failure_candidate.payload
        if superseding_reader_freeze(
            (event for _, event in reversed(index.rows("candidate.ready"))),
            failure_run_id, binding.get("freeze_id", ""), binding.get("candidate_head_commit", ""),
        ):
            return None, "superseded_by_current_candidate_freeze"
    if (
        _requires_changed_scan_input(stage, failure_event.type)
        and _semantic_failure(failure_payload)
    ):
        origin_identity = _canonical_input_identity(origin_payload)
        current_identity = _canonical_input_identity({
            **origin_payload,
            **{
                key: value
                for key, value in failure_payload.items()
                if value not in (None, "", [], {})
            },
        })
        if origin_identity and current_identity == origin_identity:
            return None, "input_unchanged"
    superseding_success = superseding_candidate_ready(
        events,
        rework_source=rework_source_from_payload(origin_payload),
        correlation_id=str(failure_event.correlation_id or ""),
        pdd_id=str(
            origin_payload.get("pdd_id")
            or origin_payload.get("feature_id")
            or failure_payload.get("pdd_id")
            or failure_payload.get("feature_id")
            or ""
        ),
    )
    if superseding_success is not None:
        return None, "superseded_by_candidate_ready"
    from zf.runtime.orchestrator_gap_admission import rejected_gap_admission
    from zf.runtime.plan_admission_reader_closeout import admitted_discovery_gap

    # Earlier discovery bridges dropped the owner's replan generation.
    if admitted_discovery_gap(events, failure_event) is not None:
        return None, "handled_by_gap_plan"
    gap_repairs: list[dict[str, Any]] = []
    failure_index = index.positions.get(failure_event.id, -1)
    for position, event in index.ordered(_GAP_PLAN_READY_EVENTS):
        if failure_index < 0 or position <= failure_index:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        if (
            str(event.causation_id or "") == failure_event.id
            or str(payload.get("source_event_id") or "") == failure_event.id
        ) and _same_replan_scope(event, failure_event, task_scopes):
            repair = rejected_gap_admission(events, event)
            if repair is None:
                return None, "handled_by_gap_plan"
            gap_repairs.append(repair)
    # E4(prd-goal e2e finding-8):cap 曾数全量历史,后续 admission
    # 成功也不清零 → 每周期回声 escalate。只计"最近一次 stage 成功
    # 之后"的失败——成功即翻篇。
    success_event = str(
        getattr(getattr(stage, "aggregate", None), "success_event", "") or ""
    )
    last_success_index = -1
    if success_event:
        for position, event in index.rows(success_event):
            if (
                event.type == success_event
                and _same_run(event, failure_run_id)
                and _same_replan_scope(event, failure_event, task_scopes)
            ):
                last_success_index = position
    prior_failures = 0
    for position, event in index.rows(failure_event.type):
        if position <= last_success_index:
            continue
        if (
            event.type != failure_event.type
            or not _same_run(event, failure_run_id)
        ):
            continue
        if not _same_replan_scope(event, failure_event, task_scopes):
            continue
        if event.id == failure_event.id:
            continue
        if plan_failure_kind(events, event) == FAILURE_KIND_INFRA:
            continue
        prior_failures += 1
    # A reader child can emit its configured success_event before downstream
    # writer admission rejects the same Plan candidate.  Preserve the durable
    # rework lineage carried by the latest trigger so that this intermediate
    # success cannot reset attempt 2 back to attempt 1.
    try:
        lineage_attempt = int(origin_payload.get("rework_attempt") or 0)
    except (TypeError, ValueError):
        lineage_attempt = 0
    prior_failures = max(prior_failures, lineage_attempt)
    # ZF-E2E-PRDCTL-P2-7-2:trigger 资格判定——早于最近一次 stage 成功的
    # 失败事件是陈旧的,不得复活 replan(深水轮 12:34 复活 46 分钟前的
    # 旧失败实证;cap 计数窗已按成功翻篇,但 trigger 侧此前不设防)。
    if 0 <= failure_index <= last_success_index:
        return None, "stale_failure"
        # 本失败已 replan 过?(replay/echo 安全)
    if authorized_generation:
        for _, event in index.ordered(retry_entry_types):
            payload = event.payload if isinstance(event.payload, dict) else {}
            if (
                _same_run(event, failure_run_id)
                and str(payload.get("stage_replan_generation") or "")
                == authorized_generation
            ):
                return None, "generation_already_started"
        prior_failures = 0
    else:
        for _, event in index.ordered(retry_entry_types):
            if (
                _same_run(event, failure_run_id)
                and str(event.causation_id or "") == failure_event.id
            ):
                return None, "already_replanned"
        if prior_failures >= STAGE_REPLAN_CAP:
            return None, "cap_exhausted"
    target_ref = _payload_target_ref(failure_payload) or _payload_target_ref(
        origin_payload
    )
    if not target_ref and not failure_fanout_id:
        for event in reversed(events):
            if (
                not _same_run(event, failure_run_id)
                or not isinstance(event.payload, dict)
            ):
                continue
            if not _same_replan_scope(event, failure_event, task_scopes):
                continue
            target_ref = _payload_target_ref(event.payload)
            if target_ref:
                break
    findings = [
        dict(item)
        for item in failure_payload.get("findings", []) or []
        if isinstance(item, dict)
    ]
    if failure_event.type == "flow.discovery.failed":
        from zf.runtime.module_gap_task_declarations import discovery_gap_feedback

        if discovery_input and failure_payload.get("reason"):
            findings.insert(0, {"severity": "high", "category": "gap_admission",
                                "path": f"event:{failure_event.id}",
                                "message": str(failure_payload["reason"])})
        messages = discovery_gap_feedback(failure_payload.get("gap_task_contract_errors"))
        findings[:0] = [
            {"severity": "high", "category": "gap_task_contract", "message": message}
            for message in messages
            if not any(item.get("message") == message for item in findings)
        ]
    # A new replan must name this rejection's adjudications, not an older
    # generation's inherited assessment. Failed packets never authorize approval.
    origin_payload.pop("plan_review_disposition_ref", None)
    if failure_payload.get("plan_review_disposition_ref"):
        origin_payload["plan_review_disposition_ref"] = failure_payload["plan_review_disposition_ref"]
    diagnostics_ref = str(failure_payload.get("diagnostics_ref") or "").strip()
    diagnostic_reason = str(failure_payload.get("reason") or "").strip()
    if diagnostics_ref and diagnostic_reason and not any(
        str(item.get("message") or "") == diagnostic_reason
        for item in findings
    ):
        findings.append({
            "severity": "high",
            "category": str(
                "plan_compile_gate"
                if failure_payload.get("plan_compile_gate") == "failed"
                else "artifact_gate"
            ),
            "path": diagnostics_ref,
            "message": diagnostic_reason,
        })
    if not findings:
        findings = [{
            "severity": "high",
            "message": str(
                failure_payload.get("reason")
                or failure_payload.get("summary")
                or failure_event.type
            ),
        }]
    if gap_repairs:
        origin_payload["gap_admission_repair"] = gap_repairs[-1]
        prior_summary = origin_payload.get("rework_summary")
        origin_payload["rework_summary"] = {
            **(prior_summary if isinstance(prior_summary, dict) else {}),
            "gap_admission_repairs": gap_repairs,
        }
        findings.extend({
            "severity": "high", "category": "gap_admission",
            "path": repair["gap_event_ref"],
            "message": (
                f"{repair['reason']} ({repair['rejection_event_ref']}). "
                "Read the original gap proposal at the cited event; preserve its "
                "semantic diagnosis and repair only the rejected admission shape."
            ),
        } for repair in gap_repairs)

    if (
        failure_payload.get("failure_class") == "reader_execution_failure"
        or (failure_payload.get("failure_scope") == "plan_admission" and rejected_plan is not None)
    ):
        # Old trigger refs describe an earlier candidate. Reuse only the
        # failed candidate's supplied bindings, if recovery established them.
        origin_payload["previous_plan_candidate_refs"] = []
    for key in (
        *_CANONICAL_INPUT_KEYS,
        "target_ref",
        "source_refs",
        "workflow_prompt_ref",
        "workflow_input_manifest_ref",
        "task_map_ref",
        "task_map_digest",
        "diagnostics_ref",
        "plan_compile_gate",
        "artifact_gate",
        *_PLAN_PACKAGE_IDENTITY_KEYS,
        "plan_admission_incident_id",
        "canonical_failure_event_id",
        "artifact_refs",
        "evidence_refs",
        "previous_plan_candidate_refs",
        "owner_confirmation_ref",
        "owner_confirmation",
        "owner_decision_items",
        "owner_decision_resolution",
    ):
        if key in _CURRENT_PLAN_IDENTITY_KEYS:
            continue
        value = failure_payload.get(key)
        if value not in (None, "", [], {}) and (
            key in _CANONICAL_INPUT_KEYS
            or key in {"previous_plan_candidate_refs", "plan_admission_incident_id"}
            or not origin_payload.get(key)
        ):
            origin_payload[key] = value
    source_event_ids = {
        str(failure_payload.get("trigger_event_id") or "").strip(),
        str(failure_event.causation_id or "").strip(),
    }
    source_event_ids.discard("")
    source_identity_payload: dict[str, Any] = {}
    for source_event in reversed(events):
        if source_event.id not in source_event_ids:
            continue
        source_identity_payload = (
            source_event.payload
            if isinstance(source_event.payload, dict)
            else {}
        )
        break
    for identity_group in _CURRENT_PLAN_IDENTITY_GROUPS:
        for current_payload in (source_identity_payload, failure_payload):
            current_identity = {
                key: current_payload.get(key) for key in identity_group
            }
            if all(value not in (None, "") for value in current_identity.values()):
                origin_payload.update(current_identity)
        for key in identity_group:
            if origin_payload.get(key):
                continue
            value = failure_payload.get(key) or source_identity_payload.get(key)
            if value not in (None, ""):
                origin_payload[key] = value
    if (authorized_generation and authorization_event_id and authorization_ref
            and origin_payload.get("replan_classification")
            and origin_payload["replan_classification"] != "oa_semantic_return_to_plan"):
        # An explicitly authorized new non-OA request does not reuse the
        # previous request's decision. Ordinary and OA retries retain it.
        from zf.runtime.replan_resynth import retain_prior_replan_context

        retain_prior_replan_context(origin_payload)
    _bind_current_plan_package_identity(
        origin_payload,
        events=events,
        workflow_run_id=failure_run_id,
        state_dir=state_dir,
        rejected_plan_sources=source_event_ids if failure_payload.get("failure_scope") == "plan_admission" else None,
    )
    if target_ref:
        origin_payload.setdefault("target_ref", target_ref)
        if trigger_type.startswith("issue."):
            origin_payload.setdefault("issue_ref", target_ref)
        elif trigger_type.startswith("prd."):
            origin_payload.setdefault("prd_ref", target_ref)
    origin_payload.update({
        "rework_of": str(
            failure_payload.get("trigger_event_id") or failure_event.id
        ),
        "rework_attempt": prior_failures + 1,
        "rework_feedback": findings,
        "reason": (
            f"stage replan {prior_failures + 1}/{STAGE_REPLAN_CAP} after "
            f"{failure_event.type}"
        ),
    })
    if (not authorized_generation and not origin_payload.get("stage_replan_generation")
            and failure_payload.get("failure_scope") == "plan_admission" and rejected_plan is not None
            and rejected_plan.payload.get("resume_scope") == "candidate_diagnosis_only"):
        # Causation links this retry to the admission failure. The read-only
        # diagnosis must still reference the original frozen Candidate failure.
        from zf.runtime.plan_admission_rework_lineage import diagnosis_admission_retry

        try:
            origin_payload.update(diagnosis_admission_retry(index, failure_event, rejected_plan, failure_run_id))
        except (KeyError, ValueError, TypeError) as exc:
            return None, f"unverified_diagnosis_admission: {exc}"
    if authorized_generation:
        origin_payload.update({
            "stage_replan_generation": authorized_generation,
            "stage_replan_generation_source_event_id": (
                generation_source_event_id
            ),
            "operator_authorized": True,
            "operator_authorization_ref": authorization_ref,
        })
    attempt_domain = str(
        getattr(stage, "attempt_domain", "") or ""
    ).strip()
    if attempt_domain:
        origin_payload["attempt_domain"] = attempt_domain
    # A standalone CLI writer has no default origin. Retain the authority
    # of the exact frozen receipt named by this kernel-verified failure.
    bound_candidate_retry = (
        trigger_type == "candidate.ready" and failure_run_id
        and prior_trigger is not None and prior_trigger.origin == failure_event.origin == "kernel"
        and prior_trigger.id == failure_payload.get("candidate_event_id")
        and prior_trigger.payload.get("schema_version") == "candidate-freeze-receipt.v1"
        and all(prior_trigger.payload.get(key) and prior_trigger.payload[key] == origin_payload.get(key)
                for key in ("freeze_id", "candidate_ref", "candidate_head_commit",
                            "plan_artifact_package_digest", "task_map_generation"))
    )
    return ZfEvent(
        origin="kernel" if bound_candidate_retry else "",
        type=trigger_type,
        actor="zf-cli",
        payload=origin_payload,
        causation_id=(
            authorization_event_id
            if authorized_generation and authorization_event_id
            else failure_event.id
        ),
        correlation_id=failure_event.correlation_id or None,
    ), f"replan {getattr(stage, 'id', '')}"


__all__ = [
    "STAGE_REPLAN_CAP",
    "plan_reader_stage_replan",
    "reader_stage_failure_candidates",
    "reader_stage_lineage_payload",
    "reader_stage_for_failure",
    "rework_source_from_payload",
    "reader_stage_failure_events",
    "superseding_candidate_ready",
]
