from dataclasses import replace

import pytest

from zf.core.state.role_sessions import RoleSessionRegistry
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.task_doc import compute_task_capsule_revisions
from zf.runtime.task_pipeline_runtime import TaskPipelineWaiting, _effective_pipeline_role
from zf.runtime.writer_fanout_admission import writer_task_items
from tests.test_role_lifecycle_runtime import _runtime


def test_same_task_separates_methods_and_replays_frozen_stage(tmp_path):
    runtime, base, _ = _runtime(tmp_path)
    role = replace(base, skills=["role"])
    task = Task(id="T1", skills_required=["common"], stage_skills_required={"impl": ["diagnose"]})
    common = runtime.project_root / "skills/common/SKILL.md"
    common.parent.mkdir(parents=True)
    common.write_text("---\nname: common\ndescription: common\n---\n")
    method = runtime.project_root / "skills/diagnose/SKILL.md"
    method.parent.mkdir(parents=True)
    method.write_text("---\nname: diagnose\ndescription: diagnose\n---\n")
    store = TaskStore(runtime.state_dir / "kanban.json")
    store.add(task)
    task = store.get(task.id)

    def route(stage, generation="v1"):
        return _effective_pipeline_role(runtime, role, workflow_run_id="r", task_map_generation=generation,
                                        policy={}, stage=stage, task=task)

    assert route("impl").skills == ["role", "common", "diagnose"]
    assert route("impl").skill_loading == {"common": "required", "diagnose": "required"}
    assert route("verify").skills == ["role", "common"]
    assert route("verify").skill_loading == {"common": "required"}
    registry = RoleSessionRegistry(runtime.state_dir / "role_sessions.yaml", project_root=runtime.project_root)
    registry.bind_task_stage_session(workflow_run_id="r", task_id=task.id, stage="impl",
                                    rework_affinity_id="v1:impl", role_instance=role.instance_id,
                                    role_config_digest="profile", stage_skills_required=["diagnose"],
                                    workspace_generation=1, placement_epoch=1)
    previous = compute_task_capsule_revisions(task)["contract_revision"]
    task.stage_skills_required = {"impl": ["unknown"]}
    assert compute_task_capsule_revisions(task)["contract_revision"] != previous
    assert route("impl").skills == ["role", "common", "diagnose"]
    assert route("impl").skill_loading == {}  # Previously bound policies must not be upgraded.
    with pytest.raises(TaskPipelineWaiting, match="unknown"):
        route("impl", "v2")
    method.unlink()
    with pytest.raises(TaskPipelineWaiting, match="diagnose"):
        route("impl")


@pytest.mark.parametrize("bad", [{"plan": ["one"]}, None, {"verify": "one"},
                                 {"impl": ["../one"]}, {"impl": ["one", "one"]}])
def test_admission_rejects_invalid_stage_skills(bad):
    with pytest.raises(RuntimeError):
        writer_task_items({"tasks": [{"task_id": "T", "allowed_paths": ["src/**"],
                                    "stage_skills_required": bad}]})


def test_older_records_read_and_default_to_no_stage_method(tmp_path):
    store = TaskStore(tmp_path / "kanban.json")
    store.path.write_text('[{"id": "T", "skills_required": ["legacy"]}]')
    assert store.get("T").stage_skills_required == {}
    assert store.get("T").skills_required == ["legacy"]
