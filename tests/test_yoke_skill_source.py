"""Source compatibility, portable installs and exact bundle selection."""

from __future__ import annotations

from pathlib import Path

import pytest

from zf.cli.project import init_flow_project
from zf.cli.project_controller import PROJECT_CONTROLLERS
from zf.core.config.loader import load_config
from zf.core.skills import provenance
from zf.core.skills.publication import read_publication
from zf.runtime.channel_skill_context import load_channel_skill_guidance
from zf.runtime.channel_skill_materialization import _materialize_channel_skill_refs
from zf.web.main_bot_skills import skill_catalog

ROOT = Path(__file__).resolve().parents[1]


def test_repository_has_one_physical_skill_catalog():
    publication = read_publication(ROOT)
    assert publication
    legacy = ROOT / "skills"
    assert not legacy.exists() and not legacy.is_symlink()
    packages = {p.parent.name for p in (ROOT / "yoke").glob("*/SKILL.md") if p.is_file()}
    assert packages == set(publication) | provenance.COMPANION_METHODS
    assert not any(p.is_symlink() for p in (ROOT / "yoke").rglob("*"))
    for backend in ("codex", "claude-code"):
        catalog = skill_catalog(ROOT, backend)
        assert {item["id"] for item in catalog} == set(publication)
        assert all(item["source"].startswith("yoke/") for item in catalog)


@pytest.mark.parametrize("controller,kind", PROJECT_CONTROLLERS.items())
def test_installed_project_is_portable_and_resolves_only_bound_methods(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, controller: str, kind: str,
):
    root = tmp_path / "installed"
    result = init_flow_project(
        kind=kind, controller_id=controller, project_root=root, name="portable",
        state_dir=".trial", create_root=True, workspace_register=False,
    )
    assert not (root / "skills").exists()
    # After installation, simulate a runner without the source checkout.
    monkeypatch.setattr(provenance, "_zaofu_repo_root", lambda: tmp_path / "absent")
    config = load_config(root / "zf.yaml")
    assert [(s.name, s.path) for s in config.skill_sources] == [("zaofu-skills", "yoke")]
    entries = [
        entry for role in config.roles
        for entry in provenance.build_skill_lock_entries(
            config=config, role=role, project_root=root, state_dir=root / config.project.state_dir,
        )
    ]
    assert entries and all(e.status == "resolved" and not e.collision_candidates for e in entries)
    assert all(e.source == f"yoke/{e.name}/SKILL.md" for e in entries)
    installed = {p.parent.name for p in (root / "yoke").glob("*/SKILL.md")}
    assert installed == {e.name for e in entries}
    assert sorted(result["materialized_assets"]["skills"]) == sorted(f"yoke/{n}" for n in installed)
    for name in installed:
        original = ROOT / "yoke" / name
        for path in original.rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                assert (root / path.relative_to(ROOT)).read_bytes() == path.read_bytes()


def test_unconfigured_project_cannot_inherit_first_party_methods(tmp_path: Path):
    kwargs = dict(project_root=tmp_path, state_dir=tmp_path / "state")
    assert provenance.resolve_skill_source(name="zf-cr", **kwargs) is None
    assert provenance.resolve_skill_source(name="tdd-evidence", **kwargs) == ROOT / "yoke/tdd-evidence/SKILL.md"


@pytest.mark.parametrize("legacy_override", [False, True])
def test_channel_logical_refs_and_web_use_the_same_project_source(tmp_path: Path, legacy_override: bool):
    state = tmp_path / "state"
    for folder in (["yoke", "skills"] if legacy_override else ["yoke"]):
        path = tmp_path / folder / "sample/SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(f"---\nname: sample\ndescription: local\n---\n{folder}\n")
    logical = "skills/sample/SKILL.md"
    missing, refs = _materialize_channel_skill_refs([logical], project_root=tmp_path, state_dir=state, config=None)
    assert not missing and refs[0]["logical_ref"] == logical
    assert refs[0]["resolved_path"] == str(path)
    guidance = load_channel_skill_guidance(refs, project_root=tmp_path, state_dir=state)
    assert guidance[0]["content"] == path.read_text()
    assert provenance.resolve_skill_source(project_root=tmp_path, state_dir=state, name="sample") == path
    assert [r["source"] for r in skill_catalog(tmp_path, "codex")] == [path.relative_to(tmp_path).as_posix()]


def test_mixed_draft_vendors_dependencies_and_rewrites_every_source(tmp_path: Path):
    from zf.core.profile.apply import materialize_config_skills

    project = tmp_path / "project"
    project.mkdir()
    config = project / "zf.yaml"
    config.write_text("""apiVersion: zaofu.dev/v1
kind: ZfConfig
metadata: {name: mixed}
spec:
  version: '1.0'
  project: {name: mixed}
  skill_sources:
    - {name: canonical, path: ../yoke}
    - {name: team, path: ../custom}
  roles:
    - {name: dev, backend: mock, skills: [review]}
""")
    for rel, name, deps in (("yoke", "review", "[evidence]"), ("custom", "evidence", "[]")):
        source = tmp_path / rel / name / "SKILL.md"
        source.parent.mkdir(parents=True)
        source.write_text(f"---\nname: {name}\ndescription: test\ndependencies: {deps}\n---\n")
    result = materialize_config_skills(config, project)
    assert set(result["skills"]) == {"yoke/review", "yoke/evidence"}
    assert [s.path for s in load_config(config).skill_sources] == ["yoke", "yoke"]
    (project / "yoke/evidence/SKILL.md").unlink()
    with pytest.raises(FileNotFoundError, match="evidence"):
        materialize_config_skills(config, project)


def test_pinned_catalog_reads_and_exports_both_git_layouts(tmp_path: Path):
    import json
    import runpy
    import shutil
    import subprocess

    repo = tmp_path / "snapshot"
    (repo / "scripts").mkdir(parents=True)
    script = repo / "scripts/developer_skill_trials.py"
    shutil.copyfile(ROOT / "scripts" / script.name, script)
    trials = runpy.run_path(str(script))

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

    git("init", "-q")
    manifest = {"developer_mirrors": ["review"], "explicit_only": [], "role_or_on_demand": []}
    for folder in ("skills", "yoke"):
        path = repo / folder
        (path / "review").mkdir(parents=True)
        (path / "publication.json").write_text(json.dumps(manifest))
        (path / "review/SKILL.md").write_text(folder)
        git("add", "--", f"{folder}/publication.json", f"{folder}/review/SKILL.md")
        if folder == "yoke":
            for item in ("review", "publication.json"):
                link = repo / "skills" / item
                shutil.rmtree(link) if link.is_dir() else link.unlink()
                link.symlink_to(Path("../yoke") / item)
                git("add", "--", f"skills/{item}")
        ref = git("write-tree")
        assert trials["git"]("show", f"{ref}:skills/review/SKILL.md") == folder.encode()
        assert json.loads(trials["git"]("show", f"{ref}:skills/publication.json")) == manifest
        exported = tmp_path / folder
        exported.mkdir()
        trials["extract"](ref, exported, ["skills", "yoke"])
        assert (exported / "skills/review/SKILL.md").read_text() == folder
        assert not any(p.is_symlink() for p in exported.rglob("*"))
    for name in ("review", "publication.json"):
        (repo / "skills" / name).unlink()
    git("add", "-u", "--", "skills/review", "skills/publication.json")
    current = tmp_path / "current"
    current.mkdir()
    trials["extract"](git("write-tree"), current, ["skills", "yoke"])
    assert (current / "yoke/review/SKILL.md").read_text() == "yoke"
    assert not (current / "skills").exists()
    (repo / "yoke/review/bad").symlink_to("outside")
    git("add", "--", "yoke/review/bad")
    with pytest.raises(ValueError, match="linked code"):
        trials["extract"](git("write-tree"), tmp_path, ["skills"])
