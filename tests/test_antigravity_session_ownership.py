"""A directory observation cannot transfer a conversation to another worker."""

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
