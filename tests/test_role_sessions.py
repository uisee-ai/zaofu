"""Tests for per-role session_id registry."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from zf.core.state.role_sessions import RoleSessionRegistry


def test_get_or_create_returns_uuid(tmp_path: Path):
    reg = RoleSessionRegistry(tmp_path / "role_sessions.yaml", project_root=str(tmp_path))
    sid = reg.get_or_create("dev")
    assert isinstance(sid, uuid.UUID)


def test_same_role_same_project_returns_same_id(tmp_path: Path):
    reg = RoleSessionRegistry(tmp_path / "role_sessions.yaml", project_root="/x/y")
    a = reg.get_or_create("dev")
    b = reg.get_or_create("dev")
    assert a == b


def test_different_roles_get_different_ids(tmp_path: Path):
    reg = RoleSessionRegistry(tmp_path / "role_sessions.yaml", project_root="/x/y")
    dev = reg.get_or_create("dev")
    review = reg.get_or_create("review")
    assert dev != review


def test_different_projects_get_different_ids(tmp_path: Path):
    reg_a = RoleSessionRegistry(tmp_path / "a.yaml", project_root="/proj/a")
    reg_b = RoleSessionRegistry(tmp_path / "b.yaml", project_root="/proj/b")
    assert reg_a.get_or_create("dev") != reg_b.get_or_create("dev")


def test_id_is_deterministic_across_registry_instances(tmp_path: Path):
    """A fresh registry pointing at the same project_root produces the same
    UUID for the same role name — no need to read the file at all."""
    path = tmp_path / "role_sessions.yaml"
    a = RoleSessionRegistry(path, project_root="/proj/x").get_or_create("dev")
    # delete the file — the UUID must still come back the same
    if path.exists():
        path.unlink()
    b = RoleSessionRegistry(path, project_root="/proj/x").get_or_create("dev")
    assert a == b


def test_persists_to_disk(tmp_path: Path):
    path = tmp_path / "role_sessions.yaml"
    reg = RoleSessionRegistry(path, project_root="/proj/x")
    reg.get_or_create("dev")
    reg.get_or_create("review")
    assert path.exists()
    text = path.read_text()
    assert "dev" in text
    assert "review" in text


def test_load_from_existing_file(tmp_path: Path):
    """A registry instance should load existing entries from disk."""
    path = tmp_path / "role_sessions.yaml"
    reg1 = RoleSessionRegistry(path, project_root="/proj/x")
    sid_dev = reg1.get_or_create("dev")
    reg2 = RoleSessionRegistry(path, project_root="/proj/x")
    assert reg2.get_or_create("dev") == sid_dev


def test_uses_uuid5_namespace_dns(tmp_path: Path):
    """The deterministic UUID is uuid5(NAMESPACE_DNS, project_root + ':' + role)."""
    reg = RoleSessionRegistry(tmp_path / "x.yaml", project_root="/proj/x")
    expected = uuid.uuid5(uuid.NAMESPACE_DNS, "/proj/x:dev")
    assert reg.get_or_create("dev") == expected


@pytest.mark.parametrize("reason", ["graceful_stop", "run_completed"])
def test_only_a_new_placement_can_restore_a_gracefully_stopped_stage(tmp_path, reason):
    from zf.runtime.session_archival import archive_terminal_run_sessions

    registry = RoleSessionRegistry(tmp_path / "role_sessions.yaml", project_root=str(tmp_path))
    args = dict(workflow_run_id="run", task_id="task", stage="impl", rework_affinity_id="map:impl",
                role_instance="worker", role_config_digest="hash", workspace_generation=1, backend="codex")
    original = registry.bind_task_stage_session(**args, placement_epoch=1)
    assert archive_terminal_run_sessions(tmp_path, tmp_path, reason=reason) == 1
    with pytest.raises(ValueError, match="archived"):
        registry.bind_task_stage_session(**args, placement_epoch=1)
    if reason == "run_completed":
        with pytest.raises(ValueError, match="archived"):
            registry.bind_task_stage_session(**args, placement_epoch=2)
        return
    with pytest.raises(ValueError, match="digest changed"):
        registry.bind_task_stage_session(**{**args, "role_config_digest": "other"}, placement_epoch=2)
    restored = registry.bind_task_stage_session(**args, placement_epoch=2)
    assert restored["status"] == "active" and restored["session_id"] == original["session_id"]
    assert restored["placement_history"][0]["archived_reason"] == "graceful_stop"
    assert "archived_reason" not in restored
    registry.seal_task_stage_session(**{k: args[k] for k in ("workflow_run_id", "task_id", "stage", "rework_affinity_id")})
    registry.archive_task_stage_session(**{k: args[k] for k in ("workflow_run_id", "task_id", "stage", "rework_affinity_id")})
    with pytest.raises(ValueError, match="archived"):
        registry.bind_task_stage_session(**args, placement_epoch=3)


def test_repeated_locked_reads_reparse_only_changed_yaml(tmp_path, monkeypatch):
    from zf.core.state import role_sessions

    reg = RoleSessionRegistry(tmp_path / "roles.yaml", str(tmp_path))
    original = role_sessions.yaml.load
    reads = []

    def load(text, **kwargs):
        reads.append(text)
        return original(text, **kwargs)

    monkeypatch.setattr(role_sessions.yaml, "load", load)
    reg.path.write_text("roles: {dev: first}\ninstance_meta: {dev: {list: [1]}}\n")
    reg._load()
    reg._meta["dev"]["list"].append(2)
    reg._load()
    assert reg._meta["dev"]["list"] == [1]
    other = RoleSessionRegistry(reg.path, str(tmp_path))
    assert other._meta["dev"]["list"] == [1]
    assert len(reads) == 1
    reg.path.write_text("roles: {dev: other}\ninstance_meta: {dev: {list: [1]}}\n")
    reg._load()
    assert reg._entries["dev"] == "other" and len(reads) == 2
    reg.path.unlink()
    reg._load()
    assert not reg._entries
