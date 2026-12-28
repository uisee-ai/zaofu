"""A directory observation cannot transfer a conversation to another worker."""

import json
from pathlib import Path

import pytest

from tests.test_session_gap_fixes_and_reader_checkout import _create_agy_db
from tests.test_spawn_coordinator import _RecordingTransport
from zf.core.config.schema import RoleConfig
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime import antigravity_session_observer as agy
from zf.runtime.spawn_coordinator import SpawnCoordinator


@pytest.fixture
def launch(tmp_path: Path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    db = tmp_path / "provider" / "summaries.db"
    monkeypatch.setattr(agy, "ANTIGRAVITY_SUMMARIES_DB", db)
    monkeypatch.setattr(agy, "ANTIGRAVITY_CLI_HOME", db.parent)
    registry = RoleSessionRegistry(state / "role_sessions.yaml", str(tmp_path))
    transport = _RecordingTransport()
    coordinator = SpawnCoordinator(state_dir=state, registry=registry, transport=transport, project_root=str(tmp_path))
    role = RoleConfig(name="orchestrator", instance_id="orchestrator", backend="antigravity",
                      role_kind="reader", permission_mode="bypass")
    return coordinator, role, registry, transport, db


def _peer(registry):
    registry.mark_backend("run-manager", "antigravity")
    registry.mark_spawned("run-manager")


@pytest.mark.parametrize("case", ["same", "moved", "shared", "deleted", "missing_index"])
def test_respawn_checks_observed_conversation_against_launch_workspace(launch, tmp_path, case):
    coordinator, role, registry, transport, db = launch
    cwd = tmp_path
    if case == "moved":
        cwd = tmp_path / "candidate"
        cwd.mkdir()
    if case == "shared":
        _peer(registry)
    if case != "missing_index":
        rows = [("observed", [tmp_path.as_uri()], "2026-12-27T02:27:53Z")]
        _create_agy_db(db, [] if case == "deleted" else rows)
    registry.mark_backend(role.instance_id, role.backend)
    registry.mark_spawned(role.instance_id)
    assert registry.bind_provider_session(role.instance_id, "observed", backend=role.backend,
                                          observed_from="observer", session_path=db.parent)
    coordinator.spawn(role, cwd=cwd)
    _, argv, actual_cwd = transport.spawn_calls[0]
    assert actual_cwd == cwd
    if case == "same":
        assert argv[argv.index("--resume") + 1] == "observed"
    else:
        assert "--resume" not in argv
        assert registry.get_native_session_id(role.instance_id) is None


def test_shared_root_observation_skips_unidentified_peer_but_allows_isolated_candidate(launch, tmp_path):
    _, role, registry, _, db = launch
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    _peer(registry)
    _create_agy_db(db, [("peer", [tmp_path.as_uri()], "2026-12-27T02:27:54Z"),
                        ("ours", [candidate.as_uri()], "2026-12-27T02:27:53Z")])
    assert registry.observe_antigravity_session(role.instance_id, cwd=tmp_path, max_wait_seconds=0) is None
    assert registry.get_native_session_id(role.instance_id) is None
    observed = registry.observe_antigravity_session(role.instance_id, cwd=candidate, max_wait_seconds=0)
    assert observed and observed[0] == "ours"


def test_shared_root_warns_without_starting_an_observer(launch, tmp_path):
    _, role, registry, _, _ = launch
    _peer(registry)
    warnings, inflight = [], set()
    agy.schedule_antigravity_observation(
        registry=registry, instance_id=role.instance_id, target_cwd=tmp_path,
        inflight=inflight, since_ts=0, on_warning=lambda code, msg: warnings.append(code),
    )
    assert warnings == ["antigravity_observe_ambiguous"]
    assert not inflight


def test_observer_excludes_another_roles_known_conversation(launch, tmp_path):
    _, role, registry, _, db = launch
    _peer(registry)
    assert registry.bind_provider_session("run-manager", "resident", backend="antigravity")
    _create_agy_db(db, [("resident", [tmp_path.as_uri()], "2026-12-27T02:27:54Z"),
                        ("reader", [tmp_path.as_uri()], "2026-12-27T02:27:53Z")])
    observed = registry.observe_antigravity_session(role.instance_id, cwd=tmp_path, max_wait_seconds=0)
    assert observed and observed[0] == "reader"
    assert registry.get_native_session_id("run-manager") == "resident"


def _suspend_peer(registry, when="2024-01-01T00:00:00Z"):
    _peer(registry)
    registry.update_instance_meta("run-manager", lifecycle_state="suspended", lifecycle_suspended_at=when)


def _transcript(db, sid, registry, role, ts, briefing=None):
    path = db.parent / "brain" / sid / ".system_generated/logs/transcript.jsonl"
    path.parent.mkdir(parents=True)
    instructions = registry.path.parent / "instructions" / f"{role}.md"
    prefix = f"Read the fanout child briefing at {briefing}. " if briefing else ""
    path.write_text(json.dumps({"type": "USER_INPUT", "created_at": ts,
                                "content": f"{prefix}Read {instructions} for constraints."}) + "\n"
                    + json.dumps({"type": "PLANNER_RESPONSE", "input_tokens": 17,
                                  "output_tokens": 3, "step_index": 1}) + "\n")


@pytest.mark.parametrize("cached", ["rotated", "observed"])
@pytest.mark.parametrize("suffix", ["", "-retry-1"])
def test_fresh_fanout_dispatch_replaces_stale_handle_and_proves_ownership(launch, tmp_path, monkeypatch, cached, suffix):
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from zf.runtime.orchestrator import Orchestrator
    from zf.runtime.transport import DispatchContext

    coordinator, role, registry, transport, db = launch
    instance = role.instance_id
    registry.mark_backend(instance, role.backend)
    registry.mark_spawned(instance)
    if cached == "rotated":
        previous = str(registry.rotate(instance))
    else:
        previous = "prior"
        assert registry.bind_provider_session(instance, previous, backend=role.backend, observed_from="observer")
    registry.update_instance_meta(instance, task_stage_binding_archived_at="2099-01-01T00:00:00Z")
    _peer(registry)
    coordinator.spawn(role, cwd=tmp_path)
    assert "--resume" not in transport.spawn_calls[0][1]
    assert registry.get_native_session_id(instance) is None
    assert previous in registry.instance_meta()[instance]["retired_session_ids"]
    now = datetime.now(timezone.utc).isoformat()
    fanout = "fanout-prd-lanes-verify-evt-12345678-child" + suffix
    path = coordinator.state_dir / "briefings" / f"{instance}-{fanout}.md"
    _create_agy_db(db, [(sid, [tmp_path.as_uri()], now) for sid in ("ours", "peer", "retry", previous)])
    _transcript(db, "ours", registry, instance, now, path)
    _transcript(db, previous, registry, instance, now, path)
    _transcript(db, "peer", registry, "run-manager", now, path)
    other = path.with_name(path.name.replace("-retry-1.md", ".md")) if suffix else path.with_suffix(".md.old")
    _transcript(db, "retry", registry, instance, now, other)
    monkeypatch.setattr(agy.threading.Thread, "start", lambda thread: thread.run())
    runtime = SimpleNamespace(
        _transport_dispatch_enabled=lambda: True, _find_role_by_instance=lambda name: role,
        _assert_run_dispatch_allowed=lambda *args: None, _budget_exceeded=lambda role: False,
        _ensure_role_active=lambda *args, **kwargs: None, _deliver_transport_task=lambda *args: None,
        _get_spawn_coordinator=lambda: coordinator,
    )
    Orchestrator._send_transport_task(runtime, instance, path, f"Read the fanout child briefing at {path}.",
                                      DispatchContext(dispatch_id=f"run-{fanout}-different"))
    assert registry.get_native_session_id(instance) is None
    Orchestrator._send_transport_task(runtime, instance, path, f"Read the fanout child briefing at {path}.",
                                      DispatchContext(dispatch_id=f"run-{fanout}"))
    assert registry.get_native_session_id(instance) == "ours"
    assert registry.get_native_session_id("run-manager") is None


@pytest.mark.parametrize("case", ["missing", "wrong_role", "wrong_dispatch", "duplicate", "old", "no_launch", "reset"])
def test_parallel_observer_requires_unique_initial_dispatch(launch, tmp_path, monkeypatch, case):
    coordinator, role, registry, _, db = launch
    _peer(registry)
    now = "2026-12-27T02:27:53Z"
    path = coordinator.state_dir / "briefings" / f"{role.instance_id}-fanout-stage-evt-123-child.md"
    _create_agy_db(db, [(sid, [tmp_path.as_uri()], now) for sid in ("one", "two")])
    if case == "duplicate":
        _transcript(db, "two", registry, role.instance_id, now, path)
    if case == "reset":
        other = RoleSessionRegistry(registry.path, registry.project_root)
        query = agy.query_newest_antigravity_conversation

        def reset_before_bind(**kwargs):
            sid = query(**kwargs)
            other.clear(role.instance_id)
            return sid

        monkeypatch.setattr(agy, "query_newest_antigravity_conversation", reset_before_bind)
    if case != "missing":
        _transcript(db, "one", registry, "run-manager" if case == "wrong_role" else role.instance_id,
                    "2026-12-27T02:27:51Z" if case == "old" else now,
                    path.with_suffix(".md.old") if case == "wrong_dispatch" else path)
    assert registry.observe_antigravity_session(
        role.instance_id, cwd=tmp_path, since_ts=0 if case == "no_launch" else agy.parse_iso_epoch(now),
        max_wait_seconds=0, briefing_path=path,
    ) is None
    assert registry.get_native_session_id(role.instance_id) is None


@pytest.mark.parametrize("case", ["owned", "foreign", "wrong_path", "missing_briefing"])
def test_cached_reader_can_resume_alongside_fresh_siblings_only_with_original_proof(launch, tmp_path, case):
    coordinator, role, registry, transport, db = launch
    instance = role.instance_id
    _peer(registry)
    registry.mark_backend(instance, role.backend)
    registry.mark_spawned(instance)
    ts = "2024-01-01T00:00:00Z"
    _create_agy_db(db, [("resident", [tmp_path.as_uri()], ts)])
    assert registry.bind_provider_session(instance, "resident", backend=role.backend, observed_from="observer")
    owner = "run-manager" if case == "wrong_path" else instance
    path = coordinator.state_dir / "briefings" / f"{owner}-fanout-prd-evt-123-child.md"
    if case != "missing_briefing":
        path.parent.mkdir()
        path.touch()
    _transcript(db, "resident", registry, "run-manager" if case == "foreign" else instance, ts, path)
    coordinator.spawn(role, cwd=tmp_path)
    argv = transport.spawn_calls[0][1]
    if case == "owned":
        assert "--resume" in argv and argv[argv.index("--resume") + 1] == "resident"
        assert registry.get_native_session_id(instance) == "resident"
    else:
        assert "--resume" not in argv
        assert registry.get_native_session_id(instance) is None


def test_rotation_placeholder_never_resumes_even_with_cached_path(launch, tmp_path):
    coordinator, role, registry, transport, _ = launch
    registry.mark_backend(role.instance_id, role.backend)
    registry.mark_spawned(role.instance_id)
    registry.rotate(role.instance_id)
    registry.update_instance_meta(role.instance_id, session_path=str(tmp_path))
    coordinator.spawn(role, cwd=tmp_path)
    assert "--resume" not in transport.spawn_calls[0][1]
    assert registry.get_native_session_id(role.instance_id) is None


def test_first_dispatch_can_meter_a_new_worker_after_peer_suspension(launch, tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from threading import Event

    from zf.core.cost.tracker import CostTracker
    from zf.runtime.antigravity_session_reader import AntigravitySessionReader
    from zf.runtime.housekeeping import apply_agent_usage_event
    from zf.runtime.provider_usage_reconciliation import build_disk_usage_event

    coordinator, role, registry, _, db = launch
    _suspend_peer(registry)
    coordinator.spawn(role, cwd=tmp_path)
    now = datetime.now(timezone.utc).isoformat()
    _create_agy_db(db, [("old", [tmp_path.as_uri()], "2023-12-27T02:27:49Z"),
                        ("ours", [tmp_path.as_uri()], now)])
    _transcript(db, "ours", registry, role.instance_id, now)
    finished = Event()
    original = agy.observe_antigravity_session

    def observe(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        finally:
            finished.set()

    monkeypatch.setattr(agy, "observe_antigravity_session", observe)
    coordinator.notify_first_dispatch(role)
    assert finished.wait(2)
    assert registry.get_native_session_id(role.instance_id) == "ours"
    assert registry.get_native_session_id("run-manager") is None
    reader = AntigravitySessionReader(cli_home=db.parent)
    path = reader.session_path(str(tmp_path), "ours", cached_path=registry.get_path(role.instance_id))
    report = reader.read_latest_usage(path)
    assert report.provider_session_id == "ours"
    assert report.effective_input_tokens == 17 and report.source_request_id == "agy:ours:step:1"
    tracker = CostTracker(tmp_path / "cost.jsonl")
    for _ in range(2):
        receipt = build_disk_usage_event(role=role, usage=report, config=None)
        assert receipt.actor == role.instance_id and receipt.payload["provider_session_id"] == "ours"
        apply_agent_usage_event(tracker, receipt)
    assert len(tracker.usage_records()) == 1


def test_handoff_waits_for_transcript_then_ignores_retired_conversations(launch, tmp_path, monkeypatch):
    _, role, registry, _, db = launch
    _suspend_peer(registry)
    registry.update_instance_meta("run-manager", retired_session_ids=["retired"])
    now = "2026-12-27T02:27:53Z"
    _create_agy_db(db, [("ours", [tmp_path.as_uri()], now), ("retired", [tmp_path.as_uri()], now)])
    sleeps = []

    def publish(_):
        sleeps.append(True)
        _transcript(db, "ours", registry, role.instance_id, now)

    monkeypatch.setattr(agy.time, "sleep", publish)
    observed = registry.observe_antigravity_session(
        role.instance_id, cwd=tmp_path, since_ts=agy.parse_iso_epoch("2026-12-27T02:27:52Z"),
        max_wait_seconds=2,
    )
    assert observed and observed[0] == "ours"
    assert len(sleeps) == 1


@pytest.mark.parametrize("role_id,created", [(None, ""), ("run-manager", "2026-12-27T02:27:53Z"),
                                              ("orchestrator", "2026-12-25T02:27:53Z")])
def test_handoff_needs_fresh_dispatch_evidence(launch, tmp_path, role_id, created):
    _, role, registry, _, db = launch
    _suspend_peer(registry)
    _create_agy_db(db, [("possible", [tmp_path.as_uri()], "2026-12-27T02:27:53Z")])
    if role_id:
        _transcript(db, "possible", registry, role_id, created)
    assert registry.observe_antigravity_session(
        role.instance_id, cwd=tmp_path, since_ts=agy.parse_iso_epoch("2026-12-27T02:27:52Z"),
        max_wait_seconds=0,
    ) is None


@pytest.mark.parametrize("suspension", ["", "bad", "2026-12-27T02:27:54Z"])
def test_incomplete_or_overlapping_suspension_is_still_ambiguous(launch, tmp_path, suspension):
    _, role, registry, _, db = launch
    _suspend_peer(registry, suspension)
    _create_agy_db(db, [("uncertain", [tmp_path.as_uri()], "2026-12-27T02:27:53Z")])
    assert registry.observe_antigravity_session(
        role.instance_id, cwd=tmp_path, since_ts=agy.parse_iso_epoch("2026-12-27T02:27:52Z"),
        max_wait_seconds=0,
    ) is None


@pytest.mark.parametrize("times", [
    ["2026-12-27T02:27:54Z", "2026-12-27T02:27:53Z"], ["invalid"], ["2026-12-27T02:27:51.9Z"],
])
def test_workspace_alone_does_not_select_a_conversation(launch, tmp_path, times):
    _, role, registry, _, db = launch
    _create_agy_db(db, [(str(i), [tmp_path.as_uri()], ts) for i, ts in enumerate(times)])
    assert registry.observe_antigravity_session(
        role.instance_id, cwd=tmp_path, since_ts=agy.parse_iso_epoch("2026-12-27T02:27:52Z"),
        max_wait_seconds=0,
    ) is None
    assert registry.get_native_session_id(role.instance_id) is None


def test_peer_reactivation_in_another_registry_during_index_read(launch, tmp_path, monkeypatch):
    _, role, registry, _, db = launch
    _suspend_peer(registry)
    other = RoleSessionRegistry(registry.path, registry.project_root)
    _create_agy_db(db, [("uncertain", [tmp_path.as_uri()], "2026-12-27T02:27:53Z")])
    _transcript(db, "uncertain", registry, role.instance_id, "2026-12-27T02:27:53Z")
    query = agy.query_newest_antigravity_conversation

    def racing_read(**kwargs):
        other.update_instance_meta("run-manager", lifecycle_state="active")
        return query(**kwargs)

    monkeypatch.setattr(agy, "query_newest_antigravity_conversation", racing_read)
    assert registry.observe_antigravity_session(
        role.instance_id, cwd=tmp_path, since_ts=agy.parse_iso_epoch("2026-12-27T02:27:52Z"),
        max_wait_seconds=0,
    ) is None
    assert registry.get_native_session_id(role.instance_id) is None
