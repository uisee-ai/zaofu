"""Skill suggestions report checkout files, never provider loading assertions."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from zf.core.skills.publication import read_publication
from zf.web.chat_checkout import checkout_catalog, resolve_checkout, select_branch
from zf.web.main_bot_skills import skill_catalog
from zf.web.server import create_app
from tests.test_chat_checkout import repo  # noqa: F401


def write_skill(root: Path, path: str, name: str, description: str) -> Path:
    folder = root / path / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\nPrivate body")
    return folder


def declare(root: Path, mirrors: list[str], methods: list[str]) -> None:
    (root / "skills").mkdir(exist_ok=True)
    (root / "skills/publication.json").write_text(json.dumps({
        "schema_version": "zf-skill-publication.v1",
        "developer_mirrors": mirrors,
        "role_or_on_demand": methods,
    }))


def test_checkout_and_provider_control_discovery(repo, monkeypatch):
    root, state = repo
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(root.parent / "workspace-home"))
    primary = checkout_catalog(root)["default_id"]
    branch = select_branch(root, state, source=primary, branch="feature/topic", create=False)
    other = resolve_checkout(root, branch)
    write_skill(root, "skills", "root-only", "Primary checkout")
    write_skill(other, "skills", "review", "Linked checkout")
    write_skill(other, ".codex/skills", "review", "Linked checkout")
    write_skill(other, ".claude/skills", "review", "Linked checkout")
    write_skill(other, ".agents/skills", "agent-local", "Provider only")
    declare(other, ["review"], [])
    with TestClient(create_app(state, project_root=root)) as client:
        api = "/api/projects/default/main-bot/skills-commands"
        assert client.get(api, params={"checkout_id": "gone"}).status_code == 409
        assert [s["name"] for s in client.get(api).json()["skills"]] == ["$root-only"]
        data = client.get(api, params={"checkout_id": branch, "provider": "codex-headless"}).json()
        assert "/plan" in {c["name"] for c in data["commands"]}
        assert "Private body" not in str(data) and str(other) not in str(data)
        rows = {s["id"]: s for s in data["skills"]}
        assert set(rows) == {"review", "agent-local"}
        assert rows["agent-local"]["provider_source"] == ".agents/skills/agent-local/SKILL.md"
        assert rows["review"]["description"] == "Linked checkout"
        assert rows["review"]["mirror_status"] == "matched"
        assert not rows["review"]["provider_source"]  # .codex mirror alone is not a native project entry
        data = client.get(api, params={"checkout_id": branch, "provider": "claude-headless"}).json()
        assert [s["id"] for s in data["skills"]] == ["review"]
        assert data["skills"][0]["provider_source"] == ".claude/skills/review/SKILL.md"
        assert data["skills"][0]["source"] == "skills/review/SKILL.md"
        assert "loaded" not in data["skills"][0]
        declare(other, ["review"], ["review"])
        data = client.get(api, params={"checkout_id": branch, "provider": "claude-headless"}).json()
        assert data["skill_error"] and data["skills"] == []
        assert "/plan" in {c["name"] for c in data["commands"]}


def test_skill_distribution_is_not_a_load_receipt(tmp_path):
    declare(tmp_path, ["absent", "copy", "orphan"], ["browser"])
    for name in ("absent", "copy", "browser"):
        write_skill(tmp_path, "skills", name, "Review")
    write_skill(tmp_path, ".claude/skills", "orphan", "Detached")
    copy = write_skill(tmp_path, ".claude/skills", "copy", "Review")
    (copy / "reference.md").write_text("Extra file")
    rows = {s["id"]: s for s in skill_catalog(tmp_path, "claude-headless")}
    assert rows["copy"]["mirror_status"] == "drifted"
    assert rows["absent"]["mirror_status"] == "missing_mirror"
    assert rows["orphan"]["mirror_status"] == "missing_source"
    assert rows["browser"]["publication"] == "role_or_on_demand"
    assert rows["browser"]["mirror_status"] == "not_applicable"
    assert not rows["browser"]["provider_source"]


def test_skill_sources_never_escape_a_checkout(tmp_path):
    root = tmp_path / "project"
    outside = write_skill(tmp_path, "private", "secret", "External description")
    inside = write_skill(root, "skills", "sample", "Local")
    (root / "skills" / "external").symlink_to(outside, target_is_directory=True)
    destination = root / ".agents/skills"
    destination.mkdir(parents=True)
    (destination / "sample").symlink_to(inside, target_is_directory=True)
    (destination / "secret").symlink_to(outside, target_is_directory=True)
    rows = skill_catalog(root, "codex-headless")
    assert [s["id"] for s in rows] == ["sample"]
    assert rows[0]["provider_source"] == ".agents/skills/sample/SKILL.md"
    assert "External" not in str(rows)
    declare(root, ["sample"], ["sample"])
    with pytest.raises(ValueError):
        read_publication(root)
