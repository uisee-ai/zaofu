"""Exercise the real Codex guard for baseline-only PRD planning."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_hook_recv_codex import _invoke
from zf.core.config.loader import load_config
from zf.core.events.log import EventLog
from zf.core.events.writer import EventWriter
from zf.runtime.call_result_runtime import mark_call_operation_started, prepare_call_operation
from zf.runtime.result_submit import provision_role_submit_credential


@pytest.mark.parametrize("isolated", [False, True])
def test_pinned_plan_paths_follow_the_assigned_reader_root(tmp_path: Path, monkeypatch, isolated):
    monkeypatch.chdir(tmp_path)
    cfg = Path(__file__).resolve().parents[1] / "zf-prd-v5.yaml"
    for directory in ("controllers", "skills", "yoke"):
        (tmp_path / directory).symlink_to(cfg.parent / directory, target_is_directory=True)
    (tmp_path / "zf.yaml").write_text(cfg.read_text().replace(
        "reader_checkout_mode: auto", "reader_checkout_mode: isolated" if isolated else "reader_checkout_mode: auto",
    ))
    config = load_config(tmp_path / "zf.yaml")
    state = tmp_path / config.project.state_dir
    state.mkdir()
    actor = "planner"
    base = state / "workdirs" / actor
    transcript = base / "codex-home/sessions/2026/07/29/rollout.jsonl"
    log = EventLog(state / "events.jsonl")
    rt = SimpleNamespace(project_root=tmp_path, state_dir=state, event_log=log,
                         event_writer=EventWriter(log), config=config)
    provision_role_submit_credential(state, actor)

    def add(path, cwd=tmp_path):
        return _invoke(state, "codex.hook.pre_tool_use", "codex", {
            "session_id": "session-baseline", "transcript_path": str(transcript),
            "cwd": str(cwd), "tool_name": "apply_patch", "tool_input": {
                "command": f"*** Begin Patch\n*** Add File: {path}\n+{{}}\n*** End Patch"
            },
        }, monkeypatch)

    path = "artifacts/plan/task_map.json"
    assert add(path) == 2
    op = prepare_call_operation(
        rt, payload={"workflow_run_id": "run-plan", "role_instance": actor,
                     "fanout_id": "f-plan", "stage_id": "prd-plan", "child_id": actor,
                     "run_id": "attempt-plan", "canonical_success_event": "prd.plan.child.completed",
                     "canonical_failure_event": "prd.plan.child.failed"},
        operation_type="fanout_reader_child", operation_key=actor, stage_id="prd-plan",
        task_id="", dispatch_id="attempt-plan",
        workdir_write_scopes=["docs/plans/**", "artifacts/plan/**"],
    )
    mark_call_operation_started(rt, op, task_id="", dispatch_id="attempt-plan")
    assert add(path) == (2 if isolated else 0)
    assert add(tmp_path / "docs/plans/plan.md") == (2 if isolated else 0)
    assert add("README.md") == 2
    assert add(path, tmp_path.parent) == 2
    assert add("docs/plans/../../app.py") == 2
    (tmp_path / "artifacts").symlink_to(tmp_path.parent, target_is_directory=True)
    assert add(path) == 2
