"""G4/U21:briefing goal 块与地面真值/自检条款(灰度)。"""
from __future__ import annotations

from types import SimpleNamespace

from zf.core.events.model import ZfEvent
from zf.runtime.goal_briefing import goal_briefing_section


def _cfg(enabled=True):
    return SimpleNamespace(goal=SimpleNamespace(enabled=enabled))


def _events():
    return [ZfEvent(type="run.goal.started", actor="zf-cli",
                    payload={"objective": "deliver avbs runtime", "run_id": "r1"})]


def test_section_rendered_with_objective_and_clauses() -> None:
    lines = goal_briefing_section(_events(), config=_cfg())
    text = "\n".join(lines)
    assert "## Run Goal (persistent)" in text
    assert "deliver avbs runtime" in text
    assert "以 workdir 当前状态与外部实物为权威" in text
    assert "按 briefing 的 stage scope" in text
    assert "全量自检" not in text


def test_role_specific_goal_clauses_do_not_cross_stage_boundaries() -> None:
    for author, expected in (("orchestrator", "OA 规划职责"), ("planner", "Planner/Synth 职责")):
        plan = "\n".join(goal_briefing_section(
            _events(), config=_cfg(), role=author, stage="prd-plan", output_profile="workflow-read",
        ))
        assert expected in plan and "不实施产品代码" in plan

    judge = "\n".join(goal_briefing_section(
        _events(), config=_cfg(), role="judge-1", stage="thin-judge",
        output_profile="thin-judge-goal-closure",
    ))
    assert "不运行测试" in judge
    assert "不 commit" in judge
    assert "必要的邻接回归" not in judge
    assert "仅以已准入结果" in judge
    assert "以 workdir 当前状态" not in judge

    verify = "\n".join(goal_briefing_section(
        _events(), config=_cfg(), role="verify-1", stage="candidate-verify",
        output_profile="candidate-verify",
    ))
    assert "先复用" in verify
    assert "独立风险 probe" in verify

    impl = "\n".join(goal_briefing_section(
        _events(), config=_cfg(), role="dev-1", stage="impl",
        output_profile="implementation",
    ))
    assert "必要的邻接回归" in impl
    assert "不要自行扩大为全量回归" in impl


def test_disabled_or_no_goal_renders_nothing() -> None:
    assert goal_briefing_section(_events(), config=_cfg(enabled=False)) == []
    assert goal_briefing_section([], config=_cfg()) == []
    assert goal_briefing_section(_events(), config=SimpleNamespace()) == []


def _concurrent_goals():
    return [*_events(), ZfEvent(type="run.goal.started", actor="zf-cli",
                                payload={"objective": "write a different manual", "run_id": "r2"})]


def test_ambiguous_and_unrelated_runs_never_inherit_the_latest_goal():
    assert goal_briefing_section(_concurrent_goals(), config=_cfg()) == []
    assert goal_briefing_section(_concurrent_goals(), config=_cfg(), run_id="research") == []


def test_fanout_briefing_uses_dispatch_workflow_before_trace_or_attempt(tmp_path):
    from zf.core.config.schema import FanoutAggregateConfig, RoleConfig
    from zf.runtime.fanout import FanoutContext
    from tests.test_reader_fanout_runtime import _state

    _, log, _, orch = _state(tmp_path)
    orch.config.goal.enabled = True
    for goal in _concurrent_goals():
        log.append(goal)
    context = FanoutContext(fanout_id="fanout-review", stage_id="review", topology="fanout_reader",
                            trace_id="r2", trigger_event_id="evt-review", target_ref="dev")
    for payload, expected in [({"workflow_run_id": "r1"}, "deliver avbs runtime"),
                              ({}, "write a different manual"), ({"workflow_run_id": "research"}, "")]:
        path = orch._write_fanout_briefing(
            role=RoleConfig(name="reader", backend="mock", role_kind="reader"),
            context=context, child_id="reader", run_id="attempt",
            aggregate=FanoutAggregateConfig(mode="wait_for_all", success_event="review.passed",
                                            failure_event="review.failed"),
            child_payload=payload,
        )
        text = path.read_text()
        assert ("deliver avbs runtime" in text) == (expected == "deliver avbs runtime")
        assert ("write a different manual" in text) == (expected == "write a different manual")


def test_continuation_preserves_bound_goal_after_another_request(tmp_path):
    from zf.runtime.lane_micro_loop import _write_continuation_briefing

    path = _write_continuation_briefing(
        state_dir=tmp_path, lane="dev", task_id="T", config=_cfg(), events=_concurrent_goals(),
        event=ZfEvent(type="verify.failed", payload={"findings": ["fix the export"]}),
        rework_identity={"workflow_run_id": "r1"},
    )
    text = path.read_text()
    assert "deliver avbs runtime" in text
    assert "write a different manual" not in text
