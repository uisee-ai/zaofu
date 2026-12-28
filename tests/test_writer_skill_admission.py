"""Planner and Writer must agree on skills before any worker is dispatched."""

import json
from types import SimpleNamespace

import pytest

from tests.test_plan_candidate_preflight import _PlanSynthHarness, _source_index, _task_map
from zf.core.config.schema import SkillSourceConfig
from zf.core.events import ZfEvent
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.plan_candidate_preflight import evaluate_plan_candidate_preflight, plan_candidate_writer_policy
from zf.runtime.writer_fanout_admission import WriterTaskMapPolicyError


def _harness(tmp_path, task_map, *, strict=True):
    runtime = _PlanSynthHarness(tmp_path, [{"child_id": "planner", "report": {
        "task_map": task_map, "source_index": _source_index(), "plan_md": "# Plan",
    }}])
    runtime.config.runtime.skills.strict = strict
    runtime.config.skill_sources = [SkillSourceConfig(name="custom", path="tools/methods")]
    (runtime.state_dir / "map.json").write_text(json.dumps(task_map))
    return runtime


def _read(runtime, **selection):
    event = ZfEvent(type="task_map.ready", payload={"task_map_ref": "map.json", **selection})
    return Orchestrator._load_writer_task_map(runtime, SimpleNamespace(task_map=""), event, "FEATURE")


def _plan(runtime, **selection):
    policy = json.loads(json.dumps(plan_candidate_writer_policy(runtime.config)))
    return evaluate_plan_candidate_preflight(
        state_dir=runtime.state_dir, project_root=runtime.project_root, reports=runtime.reports,
        manifest={"trigger_payload": {"flow_kind": "issue", "issue_ref": "docs/issue.md", **selection}}, metadata={"flow_kind": "issue"},
        writer_policy=policy,
    )


@pytest.mark.parametrize("field", ["skills_required", "stage_skills_required"])
def test_preflight_and_writer_share_strict_skill_sources(tmp_path, field):
    task_map = _task_map()
    skills = ["test-missing-method"]
    task_map["tasks"][0][field] = skills if field == "skills_required" else {"verify": skills}
    runtime = _harness(tmp_path, task_map)
    with pytest.raises(WriterTaskMapPolicyError, match=f"TASK-1.*{field}.*test-missing-method"):
        _read(runtime)
    assert not (runtime.state_dir / "kanban.json").exists()
    result = _plan(runtime)
    assert any(err["code"] == "writer_task_skill_missing" and field in err["message"]
               and "test-missing-method" in err["message"] for err in result["errors"])
    method = tmp_path / "tools/methods/test-missing-method/SKILL.md"
    method.parent.mkdir(parents=True)
    method.write_text("---\nname: test-missing-method\ndescription: Local.\n---\n# Local\n")
    assert _read(runtime)[0][field] == task_map["tasks"][0][field]
    assert _plan(runtime)["status"] == "passed"


def test_strict_missing_skill_stops_before_plan_critic(tmp_path):
    task_map = _task_map()
    task_map["tasks"][0]["stage_skills_required"] = {"acceptance_review": ["absent-review-method"]}
    runtime = _harness(tmp_path, task_map)
    runtime._dispatch_fanout_synth("fanout-plan", {
        "fanout_id": "fanout-plan", "trace_id": "run", "stage_id": "issue-triage",
        "trigger_event_id": "evt-input", "trigger_payload": {"flow_kind": "issue", "issue_ref": "docs/issue.md"},
        "aggregate_config": {"success_event": "task_map.ready", "synth_role": "plan-critic"},
        "children": [],
    }, "wait_for_all", "plan-critic")
    assert not runtime.critic_dispatch_attempted
    assert runtime.finalized.payload["failure_class"] == "plan_candidate_preflight"
    assert any(finding["code"] == "writer_task_skill_missing"
               for finding in runtime.finalized.payload["report"]["findings"])


def test_submit_uses_pinned_skill_policy_even_if_live_config_changes(tmp_path):
    from zf.runtime.plan_candidate_submit_validation import validate_plan_candidate_semantic

    task_map = _task_map()
    task_map["tasks"][0]["stage_skills_required"] = {"verify": ["pinned-method"]}
    runtime = _harness(tmp_path, task_map)
    validation = {
        "manifest": {"trigger_payload": {"flow_kind": "issue", "issue_ref": "docs/issue.md"}},
        "metadata": {"flow_kind": "issue"},
        "writer_policy": json.loads(json.dumps(plan_candidate_writer_policy(runtime.config))),
    }
    runtime.config.runtime.skills.strict = False
    runtime.config.skill_sources.clear()

    def submit():
        return validate_plan_candidate_semantic(
            state_dir=runtime.state_dir, project_root=tmp_path, profile_id="workflow-read",
            request={"plan_candidate_validation": validation}, semantic=runtime.reports[0]["report"],
        )

    assert any(e["code"] == "writer_task_skill_missing" for e in submit()["errors"])
    method = tmp_path / "tools/methods/pinned-method/SKILL.md"
    method.parent.mkdir(parents=True)
    method.write_text("---\nname: pinned-method\ndescription: Local.\n---\n# Local\n")
    assert submit()["status"] == "passed"


def test_optional_skill_preflight_warns_and_explicit_selection_ignores_history(tmp_path):
    from tests.test_task_pipeline_mixed_bases import pair

    task_map = pair("a" * 40, "a" * 40)
    task_map.pop("target_commit")
    for task in task_map["tasks"]:
        task.pop("base_commit")
        task.pop("source_refs")
        task.pop("supersedes_task_ids", None)
    task_map["tasks"][0]["stage_skills_required"] = {"impl": ["absent-historical-method"]}
    runtime = _harness(tmp_path, task_map, strict=False)
    selection = {"task_ids": ["TASK-1"]}
    assert _read(runtime, **selection)[0]["task_id"] == "TASK-1"
    assert any("absent-historical-method" in w["message"] for w in _plan(runtime, **selection)["warnings"])
    runtime.config.runtime.skills.strict = True
    selection = {"task_ids": ["NEXT"], "resume_scope": "gap_tasks_only"}
    assert [task["task_id"] for task in _read(runtime, **selection)] == ["NEXT"]
    assert all("absent-historical-method" not in e["message"] for e in _plan(runtime, **selection)["errors"])
