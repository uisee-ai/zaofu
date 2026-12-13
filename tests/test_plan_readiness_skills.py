"""Verify the actual role dependency/materialization boundary, not prose scoring."""
import json
from pathlib import Path

import pytest

from zf.core.config.schema import ProjectConfig, RoleConfig, ZfConfig
from zf.core.skills import materialize_role_skills, read_skill_metadata


@pytest.mark.parametrize("role_skill,method,source", [
    ("zf-channel-discussion-synthesizer", "zf-requirement-reconciliation", "skills"),
    ("zf-channel-discussion-synthesizer", "zf-browser-e2e-contract", "skills"),
])
def test_active_roles_receive_current_review_and_evidence_methods(tmp_path, role_skill, method, source):
    root = Path(__file__).resolve().parents[1]
    state = tmp_path / "runtime"
    state.mkdir()
    role = RoleConfig(name="reader", backend="codex", skills=[role_skill])
    config = ZfConfig(project=ProjectConfig(name="readiness"), roles=[role])
    result = materialize_role_skills(config=config, project_root=root, state_dir=state, role=role)
    assert result is not None
    manifest = json.loads((state / "workdirs/reader/runtime/skills-manifest.json").read_text())
    entry = next(row for row in manifest["skills"] if row["name"] == method)
    assert entry["dependency_of"]
    actual = state / "workdirs/reader/codex-home/skills" / method / "SKILL.md"
    assert actual.read_bytes() == (root / source / method / "SKILL.md").read_bytes()
    metadata = read_skill_metadata(actual, expected_name=method)
    assert metadata.name == method
    if method == "zf-requirement-reconciliation":
        companion = actual.parent.parent / "zf-document-reading/SKILL.md"
        assert companion.read_bytes() == (root / "skills/zf-document-reading/SKILL.md").read_bytes()
        assert "zf-document-reading" in metadata.dependencies
        assert any(row["name"] == "zf-document-reading" and row["dependency_of"] for row in manifest["skills"])


@pytest.mark.parametrize("backend", ["codex", "claude-code"])
@pytest.mark.parametrize("name", [
    "zf-yoke-planner-role-context", "zf-channel-discussion-synthesizer", "zf-requirement-reconciliation",
])
def test_phase_methods_ship_only_to_assigned_roles(tmp_path, backend, name):
    from zf.core.skills.publication import DEVELOPER_MIRRORS, read_publication

    root = Path(__file__).resolve().parents[1]
    assert read_publication(root)[name] == "role_or_on_demand"
    for directory in DEVELOPER_MIRRORS.values():
        assert not (root / directory / name).exists()
    role = RoleConfig(name="reader", backend=backend, skills=[name])
    config = ZfConfig(project=ProjectConfig(name="readiness"), roles=[role])
    result = materialize_role_skills(config=config, project_root=root, state_dir=tmp_path, role=role)
    bundle = result.materialized_paths_under(root)[name]
    canonical = root / "skills" / name
    assert (bundle / "SKILL.md").read_bytes() == (canonical / "SKILL.md").read_bytes()
    if name == "zf-yoke-planner-role-context":
        for ref in ("execution-consistency.md", "human-review.md", "epic-refinement.md", "epic-plan-example.json",
                    "spec-design-readiness.md", "spec-revision-review.md", "delivery-validation.md",
                    "final-package-review.md", "review-ports.md", "task-map-schema.md"):
            assert (bundle / "references" / ref).read_bytes() == (canonical / "references" / ref).read_bytes()


def test_epic_draft_preserves_future_goal_in_task_reads_and_rejects_dispatch_schema():
    from zf.runtime.artifact_read_ledger import _select_json_path
    from zf.runtime.artifact_read_requirements import build_canonical_required_reads
    from zf.runtime.task_scoped_plan_inputs import task_input_paths

    root = Path(__file__).resolve().parents[1]
    body = json.loads((root / "skills/zf-yoke-planner-role-context/references/epic-plan-example.json").read_text())
    paths = task_input_paths(body, task_id="vehicle-read")
    selected = [_select_json_path(body, path) for path in paths]
    assert selected[0] == body["shared"]
    assert selected[1]["body"]["acceptance_ids"] == ["AC-LIST", "AC-ERROR"]
    assert "AC-NOTIFY" in selected[0]["unfulfilled_acceptance_ids"]
    assert len(selected[0]["open_questions"]) == 2
    for profile in ("implementation", "task-verify"):
        reads = build_canonical_required_reads({"sources": [{
            "source_id": "plan-port-execution_spec", "artifact_id": "execution_spec",
            "sha256": "a" * 64, "kind": "task_scoped_plan_input", "allowed_paths": paths,
        }]}, output_profile_id=profile)
        assert [r["json_path"] for r in reads] == ["$.shared", "$.tasks[0]"]
        assert all(not r["allow_truncated"] for r in reads)
    assert task_input_paths(body, task_id="", candidate=True) == ["$"]
    with pytest.raises(ValueError, match="no partition"):
        task_input_paths(body, task_id="vehicle-notify")
    # Reading a planning example must not turn its partial scope into an executable map.
    from zf.runtime.task_map import validate_task_map_payload

    validation = validate_task_map_payload(body)
    assert not validation.passed
    assert "unsupported schema_version 'task-scoped-plan-input.v1'" in validation.errors


def test_human_review_example_reaches_existing_task_scoped_reader():
    from zf.runtime.task_scoped_plan_inputs import task_input_paths

    root = Path(__file__).resolve().parents[1]
    method = (root / "skills/zf-yoke-planner-role-context/references/human-review.md").read_text()
    body = json.loads(method.split("```json\n", 1)[1].split("```", 1)[0])
    task_id = body["tasks"][0]["task_id"]
    assert task_input_paths(body, task_id=task_id) == ["$.shared", "$.tasks[0]"]
    assert task_input_paths(body, task_id=task_id, candidate=True) == ["$"]
    assert body["tasks"][0]["body"]["human_review"]["scenarios"][0]["acceptance_ids"]


@pytest.mark.parametrize("name", ["zf-requirement-reconciliation", "zf-yoke-planner-role-context", "zf-workflow-start-planner", "zf-harness-self-improve", "zf-harness-evidence-collection", "zf-harness-verification-checklist"])
def test_operator_methods_keep_references_in_provider_materialization(tmp_path, name):
    root = Path(__file__).resolve().parents[1]
    source = root / "skills" / name
    role = RoleConfig(name="operator", backend="codex", skills=[name])
    state = tmp_path / "runtime"
    state.mkdir()
    config = ZfConfig(project=ProjectConfig(name="methods"), roles=[role])
    materialize_role_skills(config=config, project_root=root, state_dir=state, role=role)
    actual = state / "workdirs/operator/codex-home/skills" / name
    for path in source.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(source)
        assert (actual / relative).read_bytes() == path.read_bytes()
        for provider in (".claude", ".codex"):
            mirror = root / provider / "skills" / name
            if name in {"zf-workflow-start-planner", "zf-harness-self-improve"}:
                assert (mirror / relative).read_bytes() == path.read_bytes()
            else:
                assert not mirror.exists()
