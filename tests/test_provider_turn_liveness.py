from pathlib import Path

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime.provider_turn_liveness import active_codex_turn


def test_loop_stop_closes_prior_codex_turn_generation(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    writer.append(ZfEvent(
        type="codex.hook.user_prompt_submit",
        actor="dev",
        payload={"session_id": "session-old", "turn_id": "turn-old"},
    ))

    assert active_codex_turn(log, state_dir, "dev") is not None

    writer.append(ZfEvent(type="loop.stopped", actor="zf-cli"))

    assert active_codex_turn(log, state_dir, "dev") is None

    writer.append(ZfEvent(
        type="codex.hook.user_prompt_submit",
        actor="dev",
        payload={"session_id": "session-new", "turn_id": "turn-new"},
    ))

    active = active_codex_turn(log, state_dir, "dev")
    assert active is not None
    assert active["turn_id"] == "turn-new"


def test_worker_respawn_closes_prior_codex_turn_generation(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    writer.append(ZfEvent(
        type="codex.hook.user_prompt_submit",
        actor="dev",
        payload={"session_id": "session-old", "turn_id": "turn-old"},
    ))

    writer.append(ZfEvent(
        type="worker.respawned",
        actor="dev",
        payload={"instance_id": "dev", "reason": "manual_restart"},
    ))

    assert active_codex_turn(log, state_dir, "dev") is None

    writer.append(ZfEvent(
        type="codex.hook.user_prompt_submit",
        actor="dev",
        payload={"session_id": "session-new", "turn_id": "turn-new"},
    ))

    active = active_codex_turn(log, state_dir, "dev")
    assert active is not None
    assert active["turn_id"] == "turn-new"


def test_worker_launch_closes_prior_codex_turn_generation(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    writer.append(ZfEvent(
        type="codex.hook.user_prompt_submit",
        actor="dev",
        payload={"session_id": "session-resumed", "turn_id": "turn-old"},
    ))

    writer.append(ZfEvent(
        type="worker.launch_artifact.written",
        actor="zf-cli",
        payload={
            "instance_id": "dev",
            "backend": "codex",
            "launch_attempt": 2,
            "is_resume": True,
        },
    ))

    assert active_codex_turn(log, state_dir, "dev") is None

    writer.append(ZfEvent(
        type="codex.hook.user_prompt_submit",
        actor="dev",
        payload={"session_id": "session-resumed", "turn_id": "turn-new"},
    ))

    active = active_codex_turn(log, state_dir, "dev")
    assert active is not None
    assert active["turn_id"] == "turn-new"


def test_on_demand_dormant_closes_prior_codex_turn_generation(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    writer.append(ZfEvent(
        type="codex.hook.user_prompt_submit",
        actor="reader",
        payload={"session_id": "session-old", "turn_id": "turn-old"},
    ))

    writer.append(ZfEvent(
        type="role.lifecycle.dormant",
        actor="orchestrator",
        payload={
            "instance_id": "reader",
            "from": "active",
            "to": "dormant",
            "preserve_session": True,
        },
    ))

    assert active_codex_turn(log, state_dir, "reader") is None

    writer.append(ZfEvent(
        type="codex.hook.user_prompt_submit",
        actor="reader",
        payload={"session_id": "session-old", "turn_id": "turn-new"},
    ))

    active = active_codex_turn(log, state_dir, "reader")
    assert active is not None
    assert active["turn_id"] == "turn-new"


def test_archived_task_stage_suspension_closes_only_prior_turns() -> None:
    from zf.runtime.provider_turn_liveness import active_codex_turn_from_events

    old = ZfEvent(type="codex.hook.user_prompt_submit", actor="verify-1",
                  payload={"session_id": "old", "turn_id": "old"})
    suspended = ZfEvent(
        type="role.lifecycle.suspended", actor="orchestrator", origin="kernel",
        payload={"instance_id": "verify-1", "reason": "task_stage_session_archived",
                 "preserve_session": False},
    )
    assert active_codex_turn_from_events([old, suspended], "verify-1") is None
    new = ZfEvent(type="codex.hook.user_prompt_submit", actor="verify-1",
                  payload={"session_id": "new", "turn_id": "new"})
    assert active_codex_turn_from_events([old, suspended, new], "verify-1")["turn_id"] == "new"


def test_unrelated_or_preserved_suspension_does_not_close_turn() -> None:
    from zf.runtime.provider_turn_liveness import active_codex_turn_from_events

    old = ZfEvent(type="codex.hook.user_prompt_submit", actor="verify-1",
                  payload={"session_id": "old", "turn_id": "old"})
    for origin, instance, reason, preserve in [
        ("agent", "verify-1", "task_stage_session_archived", False),
        ("kernel", "verify-2", "task_stage_session_archived", False),
        ("kernel", "verify-1", "idle", False),
        ("kernel", "verify-1", "task_stage_session_archived", True),
        ("kernel", "verify-1", "task_stage_session_archived", None),
    ]:
        suspended = ZfEvent(
            type="role.lifecycle.suspended", actor="orchestrator", origin=origin,
            payload={"instance_id": instance, "reason": reason, "preserve_session": preserve},
        )
        assert active_codex_turn_from_events([old, suspended], "verify-1")["turn_id"] == "old"


def test_reader_context_rotation_clears_stale_task_stage_binding_key(tmp_path) -> None:
    from tests.test_role_lifecycle_runtime import _runtime, _seed_reader_fanout_context

    runtime, role, transport = _runtime(tmp_path)
    _seed_reader_fanout_context(runtime, role, transport, task_id="TASK-1", trace_id="run-1")
    registry = runtime._role_lifecycle_registry()
    registry.update_instance_meta(
        role.instance_id, active_task_stage_binding_key="run-1::TASK-1::verify::g1",
    )

    ready, rotation = runtime._prepare_reader_fanout_context(
        role=role,
        task_id="PRD-WORKFLOW-1",
        trace_id="run-1",
        state="idle",
        provider_session_replaced=False,
        dispatch_id="dispatch-milestone",
    )
    assert ready is True
    assert rotation["reason"] == "reader_root_context_changed"
    meta = runtime._role_lifecycle_registry().instance_meta().get(role.instance_id, {})
    assert meta.get("active_task_stage_binding_key") == ""


def test_release_archived_task_stage_slot_preserves_live_reassigned_fanout_worker(tmp_path) -> None:
    from types import SimpleNamespace
    from zf.core.state.role_sessions import RoleSessionRegistry
    from zf.runtime.task_pipeline_terminal import _release_archived_task_stage_slot

    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True)
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    registry = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root=str(tmp_path))
    registry.bind_codex_session("verify-1", "11111111-1111-1111-1111-111111111111", observed_from="test")
    registry.update_instance_meta(
        "verify-1", active_task_stage_binding_key="run-1::TASK-1::verify::g1",
    )
    terminated: list[str] = []
    lifecycle_events: list[str] = []

    class _Transport:
        def is_alive(self, _instance: str) -> bool:
            return True

        def terminate(self, instance: str) -> None:
            terminated.append(instance)

    runtime = SimpleNamespace(
        state_dir=state_dir,
        project_root=tmp_path,
        event_writer=writer,
        transport=_Transport(),
        _find_role_by_instance=lambda inst: SimpleNamespace(instance_id=inst),
        _active_fanout_child_for_instance=lambda inst: {"fanout_id": "fanout-milestone", "role_instance": inst},
        _active_task_for_instance=lambda _inst: None,
        _set_worker_state=lambda *_a, **_kw: lifecycle_events.append("state"),
        _emit_role_lifecycle_event=lambda name, *_a, **_kw: lifecycle_events.append(name),
    )

    assert _release_archived_task_stage_slot(
        runtime,
        registry=registry,
        role_instance="verify-1",
        binding_key="run-1::TASK-1::verify::g1",
        task_id="TASK-1",
    ) is True
    assert terminated == []
    assert lifecycle_events == []
    reloaded = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root=str(tmp_path))
    assert str(reloaded.get("verify-1")) == "11111111-1111-1111-1111-111111111111"
    assert reloaded.instance_meta().get("verify-1", {}).get("active_task_stage_binding_key") == ""
