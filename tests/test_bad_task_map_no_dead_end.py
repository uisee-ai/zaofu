"""坏 task_map 不死端:按拓扑发上游 stage failure_event(prod-e2e 实弹)。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime.orchestrator_fanout import FanoutCoordinationMixin
from zf.runtime.plan_admission import (
    emit_plan_admission_cancel,
    emit_upstream_failure_for_bad_task_map,
)


def _fanout_runtime_source() -> str:
    return "\n".join(
        Path(path).read_text(encoding="utf-8")
        for path in (
            "src/zf/runtime/orchestrator_fanout.py",
            "src/zf/runtime/fanout_briefing_runtime.py",
        )
    )


class _Probe(FanoutCoordinationMixin):
    def __init__(self, tmp_path: Path, stages):
        state_dir = tmp_path / ".zf"
        state_dir.mkdir(exist_ok=True)
        self.event_log = EventLog(state_dir / "events.jsonl")
        self.event_writer = EventWriter(self.event_log)
        self.config = SimpleNamespace(workflow=SimpleNamespace(stages=stages))


def _plan_stage(success: str, failure: str, *, flow_kind: str = ""):
    return SimpleNamespace(
        id="prd-plan",
        flow_kind=flow_kind,
        success_event="",
        failure_event="",
        aggregate=SimpleNamespace(success_event=success, failure_event=failure),
    )


def _failure_stage(stage_id: str, failure: str):
    return SimpleNamespace(
        id=stage_id,
        success_event="",
        failure_event="",
        aggregate=SimpleNamespace(success_event="", failure_event=failure),
    )


def test_bad_task_map_emits_upstream_failure(tmp_path: Path) -> None:
    probe = _Probe(tmp_path, [_plan_stage("task_map.ready", "prd.plan.failed")])
    trigger = ZfEvent(type="task_map.ready", payload={"task_map_ref": "docs/p.md"})
    emit_upstream_failure_for_bad_task_map(
        probe,
        trigger_event=trigger, trace_id="t1", pdd_id="default",
        reason="invalid JSON: docs/p.md",
    )
    events = probe.event_log.read_all()
    assert [e.type for e in events] == ["prd.plan.failed"]
    payload = events[0].payload
    assert payload["trigger_event_id"] == trigger.id
    assert "invalid JSON" in payload["reason"]
    assert payload["findings"][0]["severity"] == "high"

    # 幂等:同 trigger 不重发
    emit_upstream_failure_for_bad_task_map(
        probe,
        trigger_event=trigger, trace_id="t1", pdd_id="default", reason="again",
    )
    assert len(probe.event_log.read_all()) == 1


def test_gap_admission_keeps_the_kernel_run_separate_from_the_trace(tmp_path: Path) -> None:
    probe = _Probe(tmp_path, [_failure_stage("discovery", "flow.discovery.failed")])
    for origin in ("kernel", "worker"):
        ready = ZfEvent(type="task_map.ready", origin=origin, payload={
            "workflow_run_id": "original", "gap_event_type": "flow.gap_plan.ready",
            "resume_scope": "gap_tasks_only",
        })
        emit_plan_admission_cancel(
            probe, trigger_event=ready, stage_id="impl", trace_id="recovery",
            pdd_id="P", feature_id="P", task_map_ref="map", reason="missing input",
        )
        failure, cancel = probe.event_log.read_all()[-2:]
        for event in (failure, cancel):
            assert event.correlation_id == "recovery"
            assert event.payload.get("workflow_run_id") == ("original" if origin == "kernel" else None)
            assert "stage_replan_generation" not in event.payload


def test_plan_admission_failure_emits_canonical_failure_before_raw_cancel(
    tmp_path: Path,
) -> None:
    probe = _Probe(tmp_path, [_plan_stage("task_map.ready", "prd.plan.failed")])
    trigger = ZfEvent(
        type="task_map.ready",
        payload={
            "task_map_ref": "docs/p.md",
            "plan_artifact_package_id": "planpkg-current",
            "plan_artifact_package_ref": "artifacts/plan-packages/current.json",
            "plan_artifact_package_digest": "package-digest",
        },
    )

    emit_plan_admission_cancel(
        probe,
        trigger_event=trigger,
        stage_id="impl",
        trace_id="trace-1",
        pdd_id="P-1",
        feature_id="P-1",
        task_map_ref="docs/p.md",
        reason="missing root owner",
    )

    failure, cancelled = probe.event_log.read_all()
    assert [failure.type, cancelled.type] == ["prd.plan.failed", "fanout.cancelled"]
    assert failure.payload["failure_scope"] == "plan_admission"
    assert cancelled.payload["failure_scope"] == "plan_admission"
    assert (
        failure.payload["plan_admission_incident_id"]
        == cancelled.payload["plan_admission_incident_id"]
    )
    for key in (
        "plan_artifact_package_id",
        "plan_artifact_package_ref",
        "plan_artifact_package_digest",
    ):
        assert failure.payload[key] == trigger.payload[key]
        assert cancelled.payload[key] == trigger.payload[key]
    assert cancelled.payload["canonical_failure_event_id"] == failure.id


def test_plan_admission_failure_routes_to_trigger_flow_when_events_overlap(
    tmp_path: Path,
) -> None:
    issue = _plan_stage(
        "task_map.ready",
        "issue.triage.failed",
        flow_kind="issue",
    )
    issue.id = "issue-plan"
    prd = _plan_stage(
        "task_map.ready",
        "prd.plan.failed",
        flow_kind="prd",
    )
    probe = _Probe(tmp_path, [issue, prd])
    trigger = ZfEvent(
        type="task_map.ready",
        payload={
            "task_map_ref": "docs/prd-task-map.json",
            "flow_kind": "prd",
        },
    )

    emit_upstream_failure_for_bad_task_map(
        probe,
        trigger_event=trigger,
        trace_id="run-prd",
        pdd_id="PRD-1",
        reason="owner instance is outside the selected Flow",
    )

    failure = probe.event_log.read_all()[0]
    assert failure.type == "prd.plan.failed"
    assert failure.payload["stage_id"] == "prd-plan"


def test_gap_task_admission_failure_routes_back_to_discovery(
    tmp_path: Path,
) -> None:
    probe = _Probe(tmp_path, [
        _plan_stage("task_map.ready", "prd.plan.failed"),
        _failure_stage("prd-post-verify-discovery", "flow.discovery.failed"),
    ])
    trigger = ZfEvent(
        type="task_map.ready",
        payload={
            "task_map_ref": "artifacts/gaps/task_map.json",
            "resume_scope": "gap_tasks_only",
            "gap_event_type": "flow.gap_plan.ready",
            "gap_plan_ref": "artifacts/gaps/plan.json",
        },
    )

    emit_plan_admission_cancel(
        probe,
        trigger_event=trigger,
        stage_id="impl",
        trace_id="trace-gap",
        pdd_id="PRD-GAP",
        feature_id="PRD-GAP",
        task_map_ref="artifacts/gaps/task_map.json",
        reason="overlapping allowed paths 'app/src/render/scene.ts'",
    )

    failure, cancelled = probe.event_log.read_all()
    assert failure.type == "flow.discovery.failed"
    assert failure.payload["stage_id"] == "prd-post-verify-discovery"
    assert failure.payload["gap_event_type"] == "flow.gap_plan.ready"
    assert failure.payload["resume_scope"] == "gap_tasks_only"
    assert cancelled.payload["gap_plan_ref"] == "artifacts/gaps/plan.json"


def test_no_upstream_stage_no_emit(tmp_path: Path) -> None:
    probe = _Probe(tmp_path, [_plan_stage("other.event", "other.failed")])
    emit_upstream_failure_for_bad_task_map(
        probe,
        trigger_event=ZfEvent(type="task_map.ready", payload={}),
        trace_id="t1", pdd_id="default", reason="x",
    )
    assert probe.event_log.read_all() == []


def test_unroutable_plan_admission_escalates_instead_of_dead_ending(
    tmp_path: Path,
) -> None:
    probe = _Probe(tmp_path, [_plan_stage("other.event", "other.failed")])
    trigger = ZfEvent(
        type="task_map.ready",
        payload={"task_map_ref": ".zf/artifacts/issue/task_map.json"},
    )

    emit_plan_admission_cancel(
        probe,
        trigger_event=trigger,
        stage_id="issue-lanes-impl",
        trace_id="issue-run",
        pdd_id="ISSUE-1",
        feature_id="ISSUE-1",
        task_map_ref=".zf/artifacts/issue/task_map.json",
        reason=(
            "plan artifact package admission failed: "
            "issue_spec cannot resolve ref 'HEAD'"
        ),
    )

    cancelled, escalated = probe.event_log.read_all()
    assert [cancelled.type, escalated.type] == [
        "fanout.cancelled",
        "human.escalate",
    ]
    assert escalated.payload["failure_class"] == (
        "plan_artifact_package_rejected"
    )
    assert escalated.payload["failure_scope"] == "plan_admission"
    assert escalated.payload["plan_admission_incident_id"] == (
        cancelled.payload["plan_admission_incident_id"]
    )


def test_plan_briefing_contract_lines_exist() -> None:
    """briefing 合同与 admission 合同对齐的守卫:task_map.ready 家族的
    plan briefing 指南必须出现 JSON task map 强制条款(源码级断言,
    防止模板回退到只讲 markdown 的旧文案)。"""
    source = _fanout_runtime_source()
    assert "workdir-relative path" in source and "task_map.json" in source
    assert "EXACT absolute path" not in source
    assert "task_map_ref_prefill" in source  # 预填走变量,不再是硬编码空串


def test_affinity_tag_falls_back_to_task_id() -> None:
    """affinity_tag 缺失 → 回退 task_id(prod-e2e:合同没教的字段不许整盘取消)。"""
    from types import SimpleNamespace

    from zf.runtime.writer_fanout_data import WriterFanoutDataMixin

    class _P(WriterFanoutDataMixin):
        def _fanout_affinity_key(self, stage):
            return "affinity_tag"

    stage = SimpleNamespace(assignment=SimpleNamespace(lane_profile="", stage_slot="impl"))
    item = _P()._writer_affinity_task_item(stage, {"task_id": "CONV-CLI-001"})
    assert item["affinity_tag"] == "CONV-CLI-001"
    # 显式 tag 仍优先
    item2 = _P()._writer_affinity_task_item(
        stage, {"task_id": "T2", "affinity_tag": "lane-x"},
    )
    assert item2["affinity_tag"] == "lane-x"


def test_fanout_briefing_carries_active_waivers(tmp_path) -> None:
    """r6-F4:fanout child briefing 必须携带活跃 waiver(F6 只盖了
    injection 路径,verify 审角色看不见豁免令 → waive 对 fanout 无效)。"""
    source = _fanout_runtime_source()
    assert "Active Operator Waivers" in source
    assert "load_active_waivers" in source


def test_evidence_paths_merged_into_contract_scope() -> None:
    """r6-F3:required_runtime_evidence 自动并入 scope(合同自洽)。"""
    from zf.runtime.product_delivery import _merge_evidence_paths_into_scope

    merged = _merge_evidence_paths_into_scope(
        ["src/scene/**"],
        {"required_runtime_evidence": [
            "docs/validation/screenshots/P2-medium-scene.png",
            "docs/validation/perf/canvas-nonblack.json",
        ]},
    )
    assert "docs/validation/screenshots/P2-medium-scene.png" in merged
    assert merged[0] == "src/scene/**"
    # 零声明零扩权
    assert _merge_evidence_paths_into_scope(["src/**"], {}) == ["src/**"]
    # 无 scope 的任务不引入约束
    assert _merge_evidence_paths_into_scope([], {"required_runtime_evidence": ["x"]}) == []
