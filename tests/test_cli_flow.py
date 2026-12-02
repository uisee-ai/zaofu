"""zf flow draft/preflight tests."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path

import yaml

from zf.core.config.loader import load_config
from zf.core.events import ZfEvent
from zf.core.events.log import EventLog
from zf.core.task.schema import Task, TaskContract
from zf.core.task.store import TaskStore
from zf.cli.flow import (
    _git_delivery_baseline_diagnostics,
    _project_setup_readiness_diagnostics,
    apply_flow_submit,
    build_flow_intake,
    build_flow_submit_preview,
)
from zf.cli.main import main
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.run_contract import build_run_contract, load_run_contract, write_run_contract


class _FlowTestTransport:
    def send_task(self, *args, **kwargs):  # noqa: ANN002, ANN003
        return None

    def is_alive(self, role_name):  # noqa: ANN001
        return True

    def capture_log(self, role_name, lines=200):  # noqa: ANN001
        return ""

    def poll_events(self):
        return []


def test_flow_draft_issue_outputs_short_issue_flow(tmp_path):
    output = tmp_path / "issue-flow.yaml"

    rc = main([
        "flow",
        "draft",
        "--kind",
        "issue",
        "--from",
        "backlogs/bug.md",
        "--backend",
        "codex",
        "--lanes",
        "2",
        "--project-name",
        "issue-demo",
        "--output",
        str(output),
    ])

    assert rc == 0
    docs = list(yaml.safe_load_all(output.read_text(encoding="utf-8")))
    assert docs[0]["kind"] == "IssueFlow"
    assert docs[0]["spec"]["issueRef"] == "backlogs/bug.md"
    assert "roleSkillBundles" not in docs[0]["spec"]
    profile = next(doc for doc in docs if doc["kind"] == "ConfigProfile")
    bundles = profile["spec"]["flow_defaults"]["issue"]["roleSkillBundles"]
    assert bundles["issue-triage"] == ["zf-yoke-planner-role-context"]
    assert bundles["fix"] == ["zf-yoke-dev-worker-role-context"]
    config_doc = next(doc for doc in docs if doc["kind"] == "ZfConfig")
    assert config_doc["spec"]["project"]["name"] == "issue-demo"
    assert config_doc["spec"]["uses"] == ["flow-draft-runtime/v1"]
    assert config_doc["spec"]["orchestrator"]["backend"] == "codex"
    assert config_doc["spec"]["roles"] == [{
        "name": "orchestrator",
        "instance_id": "orchestrator",
        "role_kind": "reader",
        "backend": "codex",
        "permission_mode": "bypass",
        "transport": "tmux",
        "stuck_threshold_seconds": 900,
        "spawn_ready_timeout_seconds": 240,
        "triggers": [
            "dispatch.silent_stall",
            "orchestrator.rework.triage.requested",
        ],
        "publishes": ["orchestrator.rework.triage.recorded"],
        "skills": [
            "zf-yoke-orchestrator-role-context",
            "zf-harness-state-sync",
        ],
    }]
    config = load_config(output)
    assert config.workflow.orchestration.mode == "exception_advisor"


def test_flow_draft_issue_defaults_to_single_lane(tmp_path):
    output = tmp_path / "issue-flow.yaml"

    rc = main([
        "flow", "draft",
        "--kind", "issue",
        "--from", "backlogs/bug.md",
        "--backend", "mock",
        "--output", str(output),
    ])

    assert rc == 0
    docs = list(yaml.safe_load_all(output.read_text(encoding="utf-8")))
    assert docs[0]["spec"]["lanes"] == 1
    config = load_config(output)
    assert config.workflow.pipelines[0].lane_count == 1


def test_flow_draft_prd_embeds_executable_claude_runtime_profile(tmp_path):
    output = tmp_path / "prd-flow.yaml"

    rc = main([
        "flow",
        "draft",
        "--kind",
        "prd",
        "--from",
        "docs/prd/textstat.md",
        "--target",
        "app",
        "--backend",
        "claude-code",
        "--lanes",
        "2",
        "--project-name",
        "prd-demo",
        "--output",
        str(output),
    ])

    assert rc == 0
    docs = list(yaml.safe_load_all(output.read_text(encoding="utf-8")))
    profile = next(doc for doc in docs if doc["kind"] == "ConfigProfile")
    assert profile["metadata"]["name"] == "flow-draft-runtime/v1"
    assert profile["spec"]["runtime"]["workdirs"] == {
        "enabled": True,
        "mode": "worktree",
    }
    assert profile["spec"]["runtime"]["run_manager"]["backend"] == "claude-code"
    assert profile["spec"]["runtime"]["autoresearch_resident"] == {
        "enabled": True,
        "interval_seconds": 10,
        "max_actions_per_tick": 1,
    }
    bundles = profile["spec"]["flow_defaults"]["prd"]["roleSkillBundles"]
    assert "zf-yoke-planner-role-context" in bundles["planner"]
    assert bundles["impl"] == ["zf-yoke-dev-worker-role-context"]
    assert "roleSkillBundles" not in docs[0]["spec"]

    config = load_config(output)
    assert config.runtime.workdirs.enabled is True
    assert config.runtime.workdirs.mode == "worktree"
    assert config.runtime.run_manager.backend == "claude-code"
    assert config.runtime.run_manager.resident_agent.enabled is True
    assert config.runtime.autoresearch_resident.enabled is True
    assert config.runtime.feishu_inbound.enabled is False
    assert config.runtime.feishu_inbound.mode == "bridge"
    assert config.runtime.feishu_inbound.require_routing is True
    assert config.workflow.rework_routing["static_gate.failed"] == "dev-lane-0"
    orchestrator = next(role for role in config.roles if role.name == "orchestrator")
    assert orchestrator.backend == "claude-code"
    assert orchestrator.triggers == [
        "dispatch.silent_stall",
        "orchestrator.rework.triage.requested",
        "orchestrator.semantic.checkpoint.requested",
    ]
    assert orchestrator.publishes == ["orchestrator.rework.triage.recorded"]
    planner = next(role for role in config.roles if role.name == "planner")
    dev = next(role for role in config.roles if role.name == "dev-lane-0")
    assert "zf-yoke-planner-role-context" in planner.skills
    assert dev.skills == ["zf-yoke-dev-worker-role-context"]


def test_flow_draft_canonicalizes_claude_product_alias(tmp_path):
    output = tmp_path / "prd-flow.yaml"

    rc = main([
        "flow",
        "draft",
        "--kind",
        "prd",
        "--from",
        "docs/prd/textstat.md",
        "--target",
        "app",
        "--backend",
        "claude",
        "--project-name",
        "prd-demo",
        "--output",
        str(output),
    ])

    assert rc == 0
    docs = list(yaml.safe_load_all(output.read_text(encoding="utf-8")))
    assert docs[0]["spec"]["backend"] == "claude-code"
    profile = next(doc for doc in docs if doc["kind"] == "ConfigProfile")
    assert profile["spec"]["runtime"]["run_manager"]["backend"] == "claude-code"
    config = load_config(output)
    assert {role.backend for role in config.roles} == {"claude-code"}


def test_flow_draft_refactor_outputs_goal_loop_defaults(capsys):
    rc = main([
        "flow",
        "draft",
        "--kind",
        "refactor",
        "--from",
        "docs/plans/refactor.md",
        "--source-root",
        "../old",
        "--target",
        "./new",
        "--backend",
        "claude-code",
        "--lanes",
        "5",
    ])

    assert rc == 0
    output = capsys.readouterr().out
    docs = list(yaml.safe_load_all(output))
    assert docs[0]["kind"] == "RefactorFlow"
    assert docs[0]["spec"]["flowProfile"] == "refactor-flow/v3"
    assert docs[0]["spec"]["parityScope"] == ["core", "cli", "api", "web", "runtime"]
    assert docs[0]["spec"]["verifyRescan"] == "module_parity"
    assert docs[0]["spec"]["environmentPolicy"] == "real_env_required"
    assert "roleSkillBundles" not in docs[0]["spec"]
    profile = next(doc for doc in docs if doc["kind"] == "ConfigProfile")
    bundles = profile["spec"]["flow_defaults"]["refactor"]["roleSkillBundles"]
    assert "zf-verify-rescan-replan" not in bundles["verify"]
    assert "zf-goal-closure-replan-contract" in bundles["refactor-verify-bridge"]
    assert bundles["refactor-plan-synth"][0] == "zf-yoke-planner-role-context"
    assert "zf-browser-e2e-contract" in bundles["refactor-plan-synth"]
    assert "skill_sources" not in profile["spec"]


def test_flow_draft_force_rewrite_preserves_resolved_external_skill_source(tmp_path):
    output = tmp_path / "zf.yaml"
    repo_skills = Path(__file__).resolve().parents[1] / "skills"
    output.write_text(f"""\
apiVersion: zaofu.dev/v1
kind: ZfConfig
metadata: {{name: existing}}
spec:
  version: "1.0"
  project: {{name: existing, state_dir: .zf}}
  skill_sources:
    - name: zaofu-skills
      path: {repo_skills}
      mode: readonly
""", encoding="utf-8")

    rc = main([
        "flow", "draft",
        "--kind", "prd",
        "--from", "prompt.md",
        "--target", "app",
        "--backend", "claude-code",
        "--project-name", "existing",
        "--output", str(output),
    ])

    assert rc == 0
    docs = list(yaml.safe_load_all(output.read_text(encoding="utf-8")))
    config = next(doc for doc in docs if doc["kind"] == "ZfConfig")
    sources = config["spec"]["skill_sources"]
    assert len(sources) == 1
    assert sources[0]["name"] == "zaofu-skills"
    assert sources[0]["mode"] == "readonly"
    assert (tmp_path / sources[0]["path"]).resolve() == repo_skills.resolve()


def test_flow_intake_writes_manifest_and_json(tmp_path, capsys):
    source = tmp_path / "bug.md"
    source.write_text("修复登录按钮点击后没有响应的问题。\n", encoding="utf-8")
    intake = tmp_path / "docs" / "intake" / "bug.md"

    rc = main([
        "flow",
        "intake",
        "--kind",
        "issue",
        "--from",
        str(source),
        "--request-id",
        "wfint-test",
        "--output",
        str(intake),
        "--json",
    ])

    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    assert result["schema_version"] == "workflow.intake.result.v1"
    assert result["request_id"] == "wfint-test"
    assert result["missing_required_fields"] == []
    manifest = tmp_path / "artifacts" / "workflow" / "wfint-test" / "workflow-input-manifest.json"
    intake_json = tmp_path / "artifacts" / "intake" / "wfint-test.json"
    assert intake.exists()
    assert manifest.exists()
    assert intake_json.exists()
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["schema_version"] == "workflow.input_manifest.v1"
    assert data["kind"] == "issue"
    assert data["requested_lanes"] == 1
    assert data["intake_ref"] == str(intake)
    assert data["intake_json_ref"] == str(intake_json)
    assert data["intake_markdown_ref"] == str(intake)
    assert (tmp_path / "artifacts" / "workflow" / "wfint-test" / "skill-adapter-plan.json").exists()
    skill_plan_path = (
        tmp_path / "artifacts" / "workflow" / "wfint-test"
        / "skill-adapter-plan.json"
    )
    for key in (
        "source_inventory_ref",
        "capability_matrix_ref",
        "acceptance_matrix_ref",
        "test_matrix_ref",
        "task_map_ref",
        "real_e2e_matrix_ref",
    ):
        assert key in data
        assert Path(data[key]).exists()
        matrix = json.loads(Path(data[key]).read_text(encoding="utf-8"))
        enrichment = matrix["metadata"]["enrichment_contract"]
        assert enrichment["schema_version"] == "delivery-matrix-enrichment-contract.v1"
        assert enrichment["owner"] == "project-adapter-skill"
        assert "scan" in enrichment["adapter_skill_phases"]
        assert enrichment["command_policy"]["mode"] == "declared_only"
        adapter_skills = matrix["metadata"]["adapter_skills"]
        assert adapter_skills
        assert all(set(item) == {"name", "sha256"} for item in adapter_skills)
        assert matrix["metadata"]["adapter_skill_plan_ref"] == str(skill_plan_path)
        assert matrix["metadata"]["adapter_skill_plan_digest"] == hashlib.sha256(
            skill_plan_path.read_bytes()
        ).hexdigest()


def test_flow_intake_defaults_backend_from_project_config(tmp_path, capsys):
    (tmp_path / "zf.yaml").write_text(
        """\
version: "1.0"
project:
  name: backend-demo
roles:
  - name: dev
    backend: claude-code
""",
        encoding="utf-8",
    )
    source = tmp_path / "bug.md"
    source.write_text("修复列表命令。\n", encoding="utf-8")
    intake = tmp_path / "docs" / "intake" / "bug.md"

    rc = main([
        "flow",
        "intake",
        "--kind",
        "issue",
        "--from",
        str(source),
        "--request-id",
        "wfint-backend",
        "--output",
        str(intake),
        "--json",
    ])

    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    manifest = json.loads(Path(result["workflow_input_manifest_ref"]).read_text(encoding="utf-8"))
    intake_payload = json.loads(Path(result["intake_json_ref"]).read_text(encoding="utf-8"))
    assert manifest["requested_backend"] == "claude-code"
    assert intake_payload["requested_backend"] == "claude-code"


def test_flow_intake_json_output_writes_canonical_json_and_display_md(tmp_path, capsys):
    source = tmp_path / "prd.md"
    source.write_text("Build a tiny CLI.\n", encoding="utf-8")
    intake = tmp_path / "artifacts" / "intake" / "tiny.json"

    rc = main([
        "flow", "intake",
        "--kind", "prd",
        "--from", str(source),
        "--request-id", "wfint-json-output",
        "--output", str(intake),
        "--target-root", "app",
        "--json",
    ])

    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    assert json.loads(intake.read_text(encoding="utf-8"))["schema_version"] == "workflow.intake.v1"
    display = intake.with_suffix(".md")
    assert display.exists()
    assert display.read_text(encoding="utf-8").startswith("# Workflow Intake:")
    manifest = json.loads(Path(result["workflow_input_manifest_ref"]).read_text(encoding="utf-8"))
    assert manifest["intake_ref"] == str(intake)
    assert manifest["intake_json_ref"] == str(intake)
    assert manifest["intake_markdown_ref"] == str(display)


def test_flow_intake_prd_extracts_cli_surface_and_commands(tmp_path, capsys):
    source = tmp_path / "tiny-notes.md"
    source.write_text(
        """# Tiny Notes PRD

Build a dependency-free Node.js CLI under app/.

## Acceptance

- `npm test` passes from app/.
- `node src/index.js add "buy milk"` prints `Added: buy milk`.
- `node src/index.js list` prints `No notes yet.`.
- `node src/index.js help` mentions `add <text>` and `list`.
""",
        encoding="utf-8",
    )
    intake = tmp_path / "docs" / "intake" / "tiny-notes.md"

    rc = main([
        "flow", "intake",
        "--kind", "prd",
        "--from", str(source),
        "--request-id", "wfint-prd-cli",
        "--output", str(intake),
        "--objective", "Build Tiny Notes CLI",
        "--target-root", "app",
        "--json",
    ])

    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    manifest = json.loads(Path(result["workflow_input_manifest_ref"]).read_text(encoding="utf-8"))
    capabilities = json.loads(Path(manifest["capability_matrix_ref"]).read_text(encoding="utf-8"))
    acceptance = json.loads(Path(manifest["acceptance_matrix_ref"]).read_text(encoding="utf-8"))
    tests = json.loads(Path(manifest["test_matrix_ref"]).read_text(encoding="utf-8"))
    e2e = json.loads(Path(manifest["real_e2e_matrix_ref"]).read_text(encoding="utf-8"))

    assert {row["surface"] for row in capabilities["capabilities"]} == {"product", "cli"}
    assert "web" not in {row["surface"] for row in capabilities["capabilities"]}
    criteria = [row["criteria"] for row in acceptance["acceptance"]]
    assert len(criteria) == 4
    assert any("npm test" in item for item in criteria)
    assert any("add \"buy milk\"" in item for item in criteria)
    assert any("node src/index.js list" in item for item in criteria)
    assert any("node src/index.js help" in item for item in criteria)
    cli_tests = [
        row for row in tests["commands"]
        if row["capability_id"] == "prd-cli"
    ]
    assert cli_tests and "npm test" in cli_tests[0]["command"]
    assert "tests" not in tests
    assert e2e["rows"]
    assert e2e["rows"][0]["surface"] == "cli"
    assert e2e["rows"][0]["command_source"] == "source_prd"
    assert "npm test" in e2e["rows"][0]["command"]
    assert "node src/index.js list" in e2e["rows"][0]["command"]


def test_flow_intake_does_not_execute_cli_usage_placeholders(
    tmp_path,
    capsys,
    monkeypatch,
):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "release-status.md"
    source.write_text(
        """# Release Status

## Requirements

- Provide `python -m app.release_status SERVICE CHECK=BOOL...`.

## Usage

- `python -m app.release_status SERVICE CHECK=BOOL...`

## Acceptance

- `python -m unittest discover -s tests -v` passes.
""",
        encoding="utf-8",
    )

    rc = main([
        "flow", "intake",
        "--kind", "prd",
        "--from", str(source),
        "--request-id", "wfint-cli-placeholder",
        "--output", str(tmp_path / "docs" / "intake.md"),
        "--target-root", "app",
        "--json",
    ])

    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    manifest = json.loads(
        Path(result["workflow_input_manifest_ref"]).read_text(encoding="utf-8")
    )
    tests = json.loads(
        Path(manifest["test_matrix_ref"]).read_text(encoding="utf-8")
    )
    commands = [
        row["command"] for row in tests["commands"]
        if row.get("command")
    ]
    assert commands == ["python -m unittest discover -s tests -v"]


def test_flow_intake_delivery_matrix_draft_passes_contract_gate(tmp_path, capsys):
    intake = tmp_path / "docs" / "intake" / "refactor.md"

    rc = main([
        "flow",
        "intake",
        "--kind",
        "refactor",
        "--objective",
        "重构目标项目并保持 CLI 与 Web parity。",
        "--target",
        "target",
        "--parity-scope",
        "cli,web",
        "--request-id",
        "wfint-matrix",
        "--output",
        str(intake),
        "--json",
    ])

    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    manifest = json.loads(Path(result["workflow_input_manifest_ref"]).read_text(encoding="utf-8"))
    from zf.runtime.delivery_contract_gate import evaluate_delivery_contract

    gate = evaluate_delivery_contract(tmp_path, {
        "capability_matrix_paths": [manifest["capability_matrix_ref"]],
        "acceptance_matrix_paths": [manifest["acceptance_matrix_ref"]],
        "test_matrix_paths": [manifest["test_matrix_ref"]],
        "task_map_paths": [manifest["task_map_ref"]],
    })

    assert gate.passed is True
    real_e2e = json.loads(Path(manifest["real_e2e_matrix_ref"]).read_text(encoding="utf-8"))
    assert {row["surface"] for row in real_e2e["rows"]} == {"cli", "web"}
    assert all(row["command_required"] is True for row in real_e2e["rows"])
    assert {row["command_source"] for row in real_e2e["rows"]} == {"project-adapter-skill"}


def test_flow_intake_refactor_records_adapter_skill_plan(tmp_path, capsys):
    skill = tmp_path / "skills" / "cangjie-hermes-parity-gate" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text(
        "---\n"
            "name: cangjie-hermes-parity-gate\n"
            "description: Cangjie parity gate\n"
            "stages: [verify]\n"
            "tags: [project-adapter, parity]\n"
            "---\n"
        "\n"
        "Verify Cangjie against Hermes.\n",
        encoding="utf-8",
    )
    source = tmp_path / "prompt.md"
    source.write_text("重构 Hermes 为 Cangjie，保持 provider/webui parity。\n", encoding="utf-8")
    intake = tmp_path / "docs" / "intake" / "refactor.md"

    rc = main([
        "flow",
        "intake",
        "--kind",
        "refactor",
        "--from",
        str(source),
        "--source-root",
        str(tmp_path / "hermes"),
        "--target",
        str(tmp_path / "cangjie"),
        "--project-name",
        "cangjie",
        "--strictness",
        "full-parity",
        "--parity-scope",
        "provider,webui",
        "--request-id",
        "wfint-refactor",
        "--output",
        str(intake),
        "--json",
    ])

    assert rc == 0
    capsys.readouterr()
    plan = json.loads(
        (tmp_path / "artifacts" / "workflow" / "wfint-refactor" / "skill-adapter-plan.json")
        .read_text(encoding="utf-8")
    )
    assert plan["schema_version"] == "skill.adapter.plan.v2"
    # 2026-07-08 controller 同步:zf-dynamic-artifact-gate 入驻 canonical 后
    # recommended 全解析——旧断言钉的是幽灵缺失导致的 WARN,现应 PASS。
    assert plan["status"] == "PASS"
    assert plan["missing_required_skills"] == []
    assert plan["missing_recommended_skills"] == []
    assert "cangjie-hermes-parity-gate" in {
        item["name"] for item in plan["discovered_project_skills"]
    }
    assert "cangjie-hermes-parity-gate" in plan["roleSkillBundles"]["verify"]


def test_flow_classify_updates_manifest_and_writes_intent(tmp_path, capsys):
    source = tmp_path / "prd.md"
    source.write_text("构建一个 todo 产品，包含新增和完成任务。\n", encoding="utf-8")
    intake = tmp_path / "docs" / "intake" / "todo.md"

    assert main([
        "flow", "intake",
        "--kind", "auto",
        "--from", str(source),
        "--target", "app",
        "--request-id", "wfint-prd",
        "--output", str(intake),
    ]) == 0
    capsys.readouterr()

    rc = main([
        "flow",
        "classify",
        "--intake",
        str(intake),
        "--json",
    ])

    assert rc == 0
    intent = json.loads(capsys.readouterr().out)
    assert intent["schema_version"] == "workflow.intent.v1"
    assert intent["kind"] == "auto"
    assert intent["next_action"] == "clarify"
    intent_path = tmp_path / "artifacts" / "workflow" / "wfint-prd" / "workflow-intent.json"
    manifest_path = tmp_path / "artifacts" / "workflow" / "wfint-prd" / "workflow-input-manifest.json"
    assert intent_path.exists()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["intent_ref"] == str(intent_path)
    assert main(["flow", "classify", "--intake", str(intake), "--kind", "prd", "--json"]) == 0
    selected = json.loads(capsys.readouterr().out)
    assert selected["kind"] == "prd" and selected["next_action"] == "draft"


def test_flow_preflight_json_reports_config_inspection(tmp_path, capsys):
    path = tmp_path / "zf.yaml"
    path.write_text("""\
apiVersion: zaofu.dev/v1
kind: IssueFlow
metadata: {name: issue-demo}
spec:
  lanes: 1
  backend: mock
  issueRef: backlogs/bug.md
---
apiVersion: zaofu.dev/v1
kind: ZfConfig
metadata: {name: demo}
spec:
  version: "1.0"
  project: {name: demo}
""")

    rc = main([
        "flow",
        "preflight",
        "--config",
        str(path),
        "--kind",
        "issue",
        "--json",
    ])

    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert report["schema_version"] == "flow-start-readiness.v1"
    assert report["flow_kind"] == "issue"
    assert report["summary"]["roles"] == 3


def test_flow_preflight_with_intake_reports_manifest(tmp_path, capsys):
    source = tmp_path / "bug.md"
    source.write_text("fix checkout regression\n", encoding="utf-8")
    intake = tmp_path / "docs" / "intake" / "bug.md"
    assert main([
        "flow", "intake",
        "--kind", "issue",
        "--from", str(source),
        "--request-id", "wfint-check",
        "--output", str(intake),
    ]) == 0
    capsys.readouterr()
    path = tmp_path / "zf.yaml"
    path.write_text("""\
apiVersion: zaofu.dev/v1
kind: IssueFlow
metadata: {name: issue-demo}
spec:
  lanes: 1
  backend: mock
  issueRef: docs/intake/bug.md
---
apiVersion: zaofu.dev/v1
kind: ZfConfig
metadata: {name: demo}
spec:
  version: "1.0"
  project: {name: demo}
""")

    rc = main([
        "flow",
        "preflight",
        "--config",
        str(path),
        "--kind",
        "issue",
        "--intake",
        str(intake),
        "--json",
    ])

    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert report["intake"]["status"] == "PASS"
    assert report["intake"]["request_id"] == "wfint-check"


def test_flow_preflight_respects_skill_adapter_strictness(tmp_path, capsys):
    source = tmp_path / "prompt.md"
    source.write_text("重构 Hermes 为 Cangjie。\n", encoding="utf-8")
    intake = tmp_path / "docs" / "intake" / "refactor.md"
    assert main([
        "flow", "intake",
        "--kind", "refactor",
        "--from", str(source),
        "--source-root", str(tmp_path / "hermes"),
        "--target", str(tmp_path / "cangjie"),
        "--project-name", "cangjie",
        "--strictness", "full-parity",
        "--request-id", "wfint-strict",
        "--output", str(intake),
    ]) == 0
    capsys.readouterr()
    config = tmp_path / "zf.yaml"
    assert main([
        "flow",
        "draft",
        "--kind",
        "refactor",
        "--from",
        str(source),
        "--source-root",
        str(tmp_path / "hermes"),
        "--target",
        str(tmp_path / "cangjie"),
        "--project-name",
        "cangjie",
        "--backend",
        "mock",
        "--output",
        str(config),
    ]) == 0
    capsys.readouterr()

    rc = main([
        "flow",
        "preflight",
        "--config",
        str(config),
        "--kind",
        "refactor",
        "--intake",
        str(intake),
        "--allow-missing-env",
        "--json",
    ])

    assert rc == 1
    report = json.loads(capsys.readouterr().out)
    assert report["skill_adapter"]["status"] == "STOP"
    assert any(
        item["kind"] == "project_adapter_skill_missing"
        for item in report["blockers"]
    )


def test_flow_preflight_blocks_missing_delivery_contract(tmp_path, capsys):
    source = tmp_path / "prompt.md"
    source.write_text("重构 source 到 target,保持完整 parity。\n", encoding="utf-8")
    source_root = tmp_path / "source"
    target_root = tmp_path / "target"
    source_root.mkdir()
    target_root.mkdir()
    _git(source_root, "init")
    _git(target_root, "init")
    skill = tmp_path / "skills" / "generic-project-adapter" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text(
        "---\nname: generic-project-adapter\ndescription: generic adapter\n---\n",
        encoding="utf-8",
    )
    intake = target_root / "docs" / "intake" / "refactor.md"
    assert main([
        "flow",
        "intake",
        "--kind",
        "refactor",
        "--from",
        str(source),
        "--source-root",
        str(source_root),
        "--target",
        str(target_root),
        "--project-name",
        "target",
        "--strictness",
        "full-parity",
        "--request-id",
        "wfint-delivery",
        "--output",
        str(intake),
    ]) == 0
    capsys.readouterr()
    config = _draft_refactor_config(tmp_path, source_root, target_root)
    capsys.readouterr()

    initial = _preflight_report(config, capsys, "--intake", str(intake))
    assert initial["delivery_contract"]["status"] == "PASS"
    manifest_path = (
        target_root
        / "artifacts"
        / "workflow"
        / "wfint-delivery"
        / "workflow-input-manifest.json"
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    Path(manifest["source_inventory_ref"]).unlink()

    report = _preflight_report(config, capsys, "--intake", str(intake))

    assert report["delivery_contract"]["status"] == "STOP"
    assert any(
        item["kind"] == "delivery_contract_artifact_missing"
        and item["artifact_name"] == "source_inventory"
        for item in report["blockers"]
    )


def test_flow_start_dry_run_writes_safe_unique_proposal(tmp_path, capsys):
    output = tmp_path / "issue-start.yaml"

    rc = main([
        "flow",
        "start",
        "--dry-run",
        "--kind",
        "issue",
        "--from",
        "backlogs/bug.md",
        "--backend",
        "mock",
        "--project-name",
        "issue-start-demo",
        "--output",
        str(output),
        "--json",
    ])

    assert rc == 0
    proposal = json.loads(capsys.readouterr().out)
    assert proposal["schema_version"] == "flow-start-proposal.v1"
    assert proposal["kind"] == "issue"
    assert proposal["project"]["name"] == "issue-start-demo"
    assert proposal["project"]["state_dir"] == ".zf-issue-start-demo"
    assert proposal["lanes"] == 1
    assert proposal["summary"]["roles"] == 4
    assert proposal["policies"]["quality_floor"] == "issue-regression"
    assert output.exists()


def test_flow_submit_dry_run_writes_preview_without_applying(tmp_path, capsys):
    source = tmp_path / "bug.md"
    source.write_text("fix checkout regression\n", encoding="utf-8")
    intake = tmp_path / "docs" / "intake" / "bug.md"
    assert main([
        "flow", "intake",
        "--kind", "issue",
        "--from", str(source),
        "--request-id", "wfint-submit",
        "--output", str(intake),
    ]) == 0
    capsys.readouterr()
    config = tmp_path / "zf.yaml"
    config.write_text("""\
apiVersion: zaofu.dev/v1
kind: IssueFlow
metadata: {name: issue-demo}
spec:
  lanes: 1
  backend: mock
  issueRef: docs/intake/bug.md
---
apiVersion: zaofu.dev/v1
kind: ZfConfig
metadata: {name: demo}
spec:
  version: "1.0"
  project: {name: demo}
""")

    rc = main([
        "flow",
        "submit",
        "--dry-run",
        "--config",
        str(config),
        "--intake",
        str(intake),
        "--json",
    ])

    assert rc == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["schema_version"] == "workflow.submit.preview.v1"
    assert preview["dry_run"] is True
    assert preview["event_type"] == "workflow.submit.requested"
    assert preview["payload"]["workflow_prompt_ref"].endswith("artifacts/intake/wfint-submit.json")
    artifact_refs = preview["payload"]["artifact_refs"]
    assert any(ref.endswith("workflow-input-manifest.json") for ref in artifact_refs)
    assert any(ref.endswith("acceptance-matrix.json") for ref in artifact_refs)
    assert any(ref.endswith("test-matrix.json") for ref in artifact_refs)
    assert any(ref.endswith("task-map.json") for ref in artifact_refs)
    assert preview["payload"]["acceptance_matrix_ref"].endswith("acceptance-matrix.json")
    assert preview["payload"]["source_refs"]["acceptance_matrix_ref"].endswith("acceptance-matrix.json")
    preview_path = tmp_path / ".zf" / "artifacts" / "workflow" / "wfint-submit" / "workflow-submit-preview.json"
    preflight_path = tmp_path / ".zf" / "artifacts" / "workflow" / "wfint-submit" / "workflow-preflight.json"
    assert preview_path.exists()
    assert preflight_path.exists()


def test_flow_submit_keeps_runtime_projection_out_of_tracked_workflow_artifacts(
    tmp_path,
    capsys,
):
    """Submit reruns must not mutate delivery-tree artifacts and block ship."""
    source = tmp_path / "request.md"
    source.write_text("add a small feature\n", encoding="utf-8")
    intake = tmp_path / "docs" / "intake" / "request.md"
    assert main([
        "flow", "intake", "--kind", "issue", "--from", str(source),
        "--request-id", "runtime-projection", "--output", str(intake),
    ]) == 0
    capsys.readouterr()
    config = tmp_path / "zf.yaml"
    config.write_text(
        "\n".join([
            "apiVersion: zaofu.dev/v1",
            "kind: IssueFlow",
            "metadata: {name: issue-demo}",
            "spec:",
            "  lanes: 1",
            "  backend: mock",
            "  issueRef: docs/intake/request.md",
            "---",
            "apiVersion: zaofu.dev/v1",
            "kind: ZfConfig",
            "metadata: {name: demo}",
            "spec:",
            '  version: "1.0"',
            "  project: {name: demo, state_dir: .zf-runtime}",
            "",
        ]),
        encoding="utf-8",
    )
    source_projection = (
        tmp_path / "artifacts" / "workflow" / "runtime-projection" / "workflow-preflight.json"
    )
    source_projection.write_text('{"source": "must stay unchanged"}\n', encoding="utf-8")

    preview = build_flow_submit_preview(
        config_path=config,
        intake_path=intake,
        allow_missing_env=True,
    )

    assert source_projection.read_text(encoding="utf-8") == '{"source": "must stay unchanged"}\n'
    assert preview["preflight_ref"].endswith(
        ".zf-runtime/artifacts/workflow/runtime-projection/workflow-preflight.json"
    )
    assert preview["submit_preview_ref"].endswith(
        ".zf-runtime/artifacts/workflow/runtime-projection/workflow-submit-preview.json"
    )


def test_flow_submit_blocks_unresolvable_external_reader_source(tmp_path):
    project_root = tmp_path / "project"
    project_root.mkdir()
    external = tmp_path / "external-prd.md"
    external.write_text("build a product\n", encoding="utf-8")
    intake = project_root / "docs" / "intake" / "request.md"
    assert main([
        "flow", "intake", "--kind", "prd", "--from", str(external),
        "--request-id", "external-source", "--output", str(intake),
    ]) == 0
    config = project_root / "zf.yaml"
    config.write_text(
        "\n".join([
            "apiVersion: zaofu.dev/v1",
            "kind: PrdFlow",
            "metadata: {name: prd-demo}",
            "spec:",
            "  lanes: 1",
            "  backend: mock",
            "  prdRef: docs/prd/request.md",
            "---",
            "apiVersion: zaofu.dev/v1",
            "kind: ZfConfig",
            "metadata: {name: demo}",
            "spec:",
            '  version: "1.0"',
            "  project: {name: demo, state_dir: .zf}",
            "",
        ]),
        encoding="utf-8",
    )

    preview = build_flow_submit_preview(
        config_path=config,
        intake_path=intake,
        allow_missing_env=True,
    )

    assert preview["status"] == "STOP"
    assert any(
        item.get("kind") == "workflow_source_ref_unresolvable"
        for item in preview["blockers"]
    )


def test_flow_submit_apply_emits_submit_and_invoke_events(tmp_path, capsys):
    source = tmp_path / "bug.md"
    source.write_text("fix checkout regression\n", encoding="utf-8")
    intake = tmp_path / "docs" / "intake" / "bug.md"
    assert main([
        "flow", "intake",
        "--kind", "issue",
        "--from", str(source),
        "--request-id", "wfint-apply",
        "--output", str(intake),
    ]) == 0
    capsys.readouterr()
    config = tmp_path / "zf.yaml"
    config.write_text("""\
apiVersion: zaofu.dev/v1
kind: IssueFlow
metadata: {name: issue-demo}
spec:
  lanes: 1
  backend: mock
  issueRef: docs/intake/bug.md
---
apiVersion: zaofu.dev/v1
kind: ZfConfig
metadata: {name: demo}
spec:
  version: "1.0"
  project: {name: demo, state_dir: .zf-apply}
""")
    task_store = TaskStore(tmp_path / ".zf-apply" / "kanban.json")
    original_task = task_store.add(Task(
        id="TASK-WF",
        title="Fix checkout regression",
        assigned_to="judge-issue",
        contract=TaskContract(
            behavior="Fix the checkout regression.",
            verification="uv run pytest -q",
            scope=["src/**", "tests/**"],
        ),
    ))
    EventLog(tmp_path / ".zf-apply" / "events.jsonl").append(ZfEvent(
        type="task.contract.update",
        actor="zf-cli",
        task_id=original_task.id,
        payload={
            "contract": asdict(original_task.contract),
            "source": "task.create-from-contract",
        },
    ))

    rc = main([
        "flow",
        "submit",
        "--apply",
        "--config",
        str(config),
        "--intake",
        str(intake),
        "--task-id",
        "TASK-WF",
        "--pattern-id",
        "issue-triage",
        "--json",
    ])

    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    assert result["schema_version"] == "workflow.submit.apply.v1"
    assert result["status"] == "accepted"
    assert result["workflow_invoke_status"] == "pending_consumer"
    assert result["runtime_start"]["status"] == "running"
    assert "runtime is ready" in result["next_action"]
    events = EventLog(tmp_path / ".zf-apply" / "events.jsonl").read_all()
    types = [event.type for event in events]
    assert "workflow.submit.requested" in types
    assert "workflow.submit.accepted" in types
    assert "workflow.invoke.requested" in types
    assert "task.contract.update" in types
    invoke = next(event for event in events if event.type == "workflow.invoke.requested")
    assert invoke.payload["workflow_input_manifest_ref"].endswith("workflow-input-manifest.json")
    assert invoke.payload["workflow_prompt_ref"].endswith("artifacts/intake/wfint-apply.json")
    task = task_store.get("TASK-WF")
    assert task is not None
    assert task.contract.evidence_contract["execution_owner"] == "workflow"
    assert task.assigned_to is None

    orchestrator = Orchestrator(
        tmp_path / ".zf-apply",
        load_config(config),
        _FlowTestTransport(),
        project_root=tmp_path,
    )
    orchestrator.run_once()

    events = EventLog(tmp_path / ".zf-apply" / "events.jsonl").read_all()
    assert not any(
        event.type == "task.dispatched" and event.task_id == "TASK-WF"
        for event in events
    )


def test_flow_submit_binds_bootstrap_run_contract_to_first_request(tmp_path, capsys):
    source = tmp_path / "feature.md"
    source.write_text("deliver a runnable feature\n", encoding="utf-8")
    intake = tmp_path / "docs" / "intake" / "feature.md"
    assert main([
        "flow", "intake", "--kind", "issue", "--from", str(source),
        "--strictness", "strict", "--request-id", "wfint-contract-bind",
        "--output", str(intake),
    ]) == 0
    capsys.readouterr()
    config_path = tmp_path / "zf.yaml"
    config_path.write_text("""\
apiVersion: zaofu.dev/v1
kind: IssueFlow
metadata: {name: issue-demo}
spec:
  lanes: 1
  backend: mock
  issueRef: docs/intake/feature.md
---
apiVersion: zaofu.dev/v1
kind: ZfConfig
metadata: {name: demo}
spec:
  version: "1.0"
  project: {name: demo, state_dir: .zf-contract-bind}
""", encoding="utf-8")
    config = load_config(config_path)
    state_dir = tmp_path / ".zf-contract-bind"
    write_run_contract(
        state_dir,
        build_run_contract(
            config,
            config_path=config_path,
            project_root=tmp_path,
            state_dir=state_dir,
        ),
    )

    result = apply_flow_submit(
        config_path=config_path,
        intake_path=intake,
        requested_by="test",
        allow_missing_env=True,
    )

    assert result["status"] == "accepted"
    pinned = load_run_contract(state_dir)
    assert pinned is not None
    assert pinned["refs"]["workflow_input_manifest"]
    events = EventLog(state_dir / "events.jsonl").read_all()
    bindings = [event for event in events if event.type == "config.run_contract.request_bound"]
    assert len(bindings) == 1
    assert bindings[0].payload["initial_binding"] is True


def test_flow_intake_feat_aliases_to_prd(tmp_path, capsys):
    source = tmp_path / "feat.md"
    source.write_text("新增导出按钮\n", encoding="utf-8")
    intake = tmp_path / "docs" / "intake" / "feat.md"

    rc = main([
        "flow", "intake", "--kind", "feat", "--from", str(source),
        "--request-id", "wfint-feat", "--output", str(intake), "--json",
        "--objective", "新增导出按钮", "--target-root", "app",
    ])

    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    assert result["request_kind"] == "feat"
    assert result["effective_kind"] == "prd"
    manifest = json.loads(
        (tmp_path / "artifacts" / "workflow" / "wfint-feat" / "workflow-input-manifest.json")
        .read_text(encoding="utf-8")
    )
    assert manifest["request_kind"] == "feat"
    assert manifest["kind"] == "prd"


def test_flow_submit_routes_multiple_kinds_in_one_canonical_config(tmp_path, capsys):
    config = _write_multi_kind_route_config(tmp_path, with_routes=True)
    cases = [
        ("issue", "wfint-issue", "issue-triage"),
        ("prd", "wfint-prd", "prd-scan"),
        ("refactor", "wfint-refactor", "refactor-scan"),
        ("feat", "wfint-feat-route", "prd-scan"),
    ]

    for kind, request_id, expected_pattern in cases:
        intake = tmp_path / "docs" / "intake" / f"{request_id}.md"
        args = [
            "flow", "intake", "--kind", kind, "--from", str(tmp_path / f"{kind}.md"),
            "--request-id", request_id, "--output", str(intake),
            "--objective", f"{kind} objective", "--target-root", "app",
        ]
        if kind == "refactor":
            args.extend(["--source-root", "src"])
        assert main(args) == 0
        capsys.readouterr()

        rc = main([
            "flow", "submit", "--dry-run", "--config", str(config),
            "--intake", str(intake), "--kind", kind, "--task-id", f"TASK-{request_id}",
            "--allow-missing-env", "--json",
        ])

        assert rc == 1
        result = json.loads(capsys.readouterr().out)
        assert result["payload"]["pattern_id"] == expected_pattern
        assert result["payload"]["request_id"] == request_id
        assert result["payload"]["run_id"] == request_id
        assert result["payload"]["kind"] == ("prd" if kind == "feat" else kind)
        assert not any(
            item["kind"] == "workflow_route_unresolved"
            for item in result["blockers"]
        )


def test_flow_submit_multi_stage_without_route_fails_closed(tmp_path, capsys):
    source = tmp_path / "bug.md"
    source.write_text("修复登录错误\n", encoding="utf-8")
    intake = tmp_path / "docs" / "intake" / "bug.md"
    assert main([
        "flow", "intake", "--kind", "issue", "--from", str(source),
        "--request-id", "wfint-no-route", "--output", str(intake),
    ]) == 0
    capsys.readouterr()
    config = _write_multi_kind_route_config(tmp_path, with_routes=False)

    rc = main([
        "flow", "submit", "--dry-run", "--config", str(config),
        "--intake", str(intake), "--kind", "issue", "--json",
    ])

    assert rc == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "STOP"
    assert result["payload"]["pattern_id"] == ""
    assert any(item["kind"] == "workflow_route_unresolved" for item in result["blockers"])


def _write_multi_kind_route_config(tmp_path: Path, *, with_routes: bool) -> Path:
    route_block = """\
  kind_routes:
    issue:
      pattern_id: issue-triage
    prd:
      pattern_id: prd-scan
    refactor:
      pattern_id: refactor-scan
    feat:
      alias: prd
"""
    config = tmp_path / ("zf-routes.yaml" if with_routes else "zf-no-routes.yaml")
    config.write_text(f"""\
version: "1.0"
project:
  name: multikind
  state_dir: .zf-multikind
roles:
  - name: issue-reader
    backend: mock
    role_kind: reader
  - name: prd-reader
    backend: mock
    role_kind: reader
  - name: refactor-reader
    backend: mock
    role_kind: reader
workflow:
{route_block if with_routes else ""}
  stages:
    - id: issue-triage
      trigger: issue.requested
      topology: fanout_reader
      roles: [issue-reader]
    - id: prd-scan
      trigger: prd.requested
      topology: fanout_reader
      roles: [prd-reader]
    - id: refactor-scan
      trigger: refactor.requested
      topology: fanout_reader
      roles: [refactor-reader]
""", encoding="utf-8")
    return config


def test_flow_submit_apply_light_topology_emits_correlated_entry(tmp_path, capsys):
    """Light submit uses the shared admission edge before publishing entry."""
    source = tmp_path / "prd.md"
    source.write_text("deliver mdtoc CLI\n", encoding="utf-8")
    intake = tmp_path / "docs" / "intake" / "prd.md"
    assert main([
        "flow", "intake", "--kind", "prd", "--from", str(source),
        "--request-id", "wfint-light", "--output", str(intake),
        "--objective", "deliver mdtoc CLI",
        "--source-root", "docs", "--target-root", "app",
    ]) == 0
    capsys.readouterr()
    config = tmp_path / "zf.yaml"
    config.write_text("""\
apiVersion: zaofu.dev/v1
kind: PrdFlow
metadata: {name: prd-light-demo}
spec:
  topology: light
  lanes: 1
  backend: mock
  prdRef: docs/intake/prd.md
  targetRoot: app
  roleSkillBundles:
    impl: []
    verify: []
    judge-prd: []
---
apiVersion: zaofu.dev/v1
kind: ZfConfig
metadata: {name: demo}
spec:
  version: "1.0"
  project: {name: demo, state_dir: .zf-light-apply}
""")

    rc = main([
        "flow", "submit", "--apply", "--config", str(config),
        "--intake", str(intake), "--task-id", "TASK-LIGHT",
        "--pattern-id", "prd-lanes-impl", "--json",
    ])
    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "accepted"
    assert result["workflow_invoke_status"] == "pending_consumer"
    state_dir = tmp_path / ".zf-light-apply"
    events = EventLog(state_dir / "events.jsonl").read_all()
    types = [event.type for event in events]
    assert "workflow.submit.accepted" in types
    assert "prd.requested" not in types
    assert "workflow.invoke.requested" in types
    invoked = next(
        event for event in events
        if event.type == "workflow.invoke.requested"
    )
    assert invoked.payload["light_entry_trigger"] == "prd.requested"
    runtime = Orchestrator(
        state_dir,
        load_config(config),
        _FlowTestTransport(),
        project_root=tmp_path,
    )
    runtime._on_workflow_invoke_requested(invoked)
    events = EventLog(state_dir / "events.jsonl").read_all()
    entry = next(event for event in events if event.type == "prd.requested")
    assert entry.correlation_id == "wfint-light"
    assert entry.payload["workflow_run_id"] == "wfint-light"
    assert entry.payload["workflow_input_manifest_ref"]
    assert entry.payload["source_refs"]["source_ref"] == str(source)

    assert main([
        "flow", "submit", "--apply", "--config", str(config),
        "--intake", str(intake), "--task-id", "TASK-LIGHT",
        "--pattern-id", "prd-lanes-impl", "--json",
    ]) == 0
    replay = json.loads(capsys.readouterr().out)
    assert replay["idempotent_replay"] is True
    assert replay["workflow_invoke_status"] == "already_requested"
    assert replay["workflow_entry_event_id"] == entry.id
    replay_events = EventLog(state_dir / "events.jsonl").read_all()
    assert sum(event.type == "prd.requested" for event in replay_events) == 1


def test_flow_submit_apply_issue_light_uses_issue_entry_trigger(tmp_path, capsys):
    source = tmp_path / "bug.md"
    source.write_text("登录按钮请求返回 500，需要回归测试。\n", encoding="utf-8")
    intake = tmp_path / "docs" / "intake" / "bug.md"
    assert main([
        "flow", "intake", "--kind", "issue", "--from", str(source),
        "--request-id", "wfint-issue-light", "--output", str(intake),
        "--objective", "修复登录按钮 500",
        "--target-root", "app",
    ]) == 0
    capsys.readouterr()
    config = tmp_path / "zf.yaml"
    config.write_text("""\
apiVersion: zaofu.dev/v1
kind: IssueFlow
metadata: {name: issue-light-demo}
spec:
  topology: light
  lanes: 1
  backend: mock
  issueRef: docs/intake/bug.md
  targetRoot: app
  roleSkillBundles:
    impl: []
    verify: []
    judge-issue: []
---
apiVersion: zaofu.dev/v1
kind: ZfConfig
metadata: {name: demo}
spec:
  version: "1.0"
  project: {name: demo, state_dir: .zf-issue-light-apply}
""")

    rc = main([
        "flow", "submit", "--apply", "--config", str(config),
        "--intake", str(intake), "--kind", "issue",
        "--task-id", "TASK-ISSUE-LIGHT",
        "--pattern-id", "issue-lanes-impl", "--json",
    ])
    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "accepted"
    assert result["workflow_invoke_status"] == "pending_consumer"
    state_dir = tmp_path / ".zf-issue-light-apply"
    events = EventLog(state_dir / "events.jsonl").read_all()
    types = [event.type for event in events]
    assert "workflow.submit.accepted" in types
    assert "issue.requested" not in types
    assert "prd.requested" not in types
    assert "workflow.invoke.requested" in types
    invoked = next(
        event for event in events
        if event.type == "workflow.invoke.requested"
    )
    assert invoked.payload["light_entry_trigger"] == "issue.requested"
    runtime = Orchestrator(
        state_dir,
        load_config(config),
        _FlowTestTransport(),
        project_root=tmp_path,
    )
    runtime._on_workflow_invoke_requested(invoked)
    entry = next(
        event
        for event in EventLog(state_dir / "events.jsonl").read_all()
        if event.type == "issue.requested"
    )
    assert entry.correlation_id == "wfint-issue-light"
    assert entry.payload["requirement_spec_ref"]
    assert entry.payload["objective_ref"] == entry.payload["requirement_spec_ref"]
    assert "issue_ref" not in entry.payload
    assert entry.payload["source_refs"]["source_ref"] == str(source)


def test_project_init_creates_flow_project(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / ".zaofu-workspace"))
    root = tmp_path / "issue-project"

    rc = main([
        "project",
        "init",
        "--kind",
        "issue",
        "--name",
        "issue-project",
        "--root",
        str(root),
        "--from",
        "docs/intake/bug.md",
        "--backend",
        "mock",
        "--create",
        "--force",
        "--no-workspace-register",
        "--json",
    ])

    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is True
    assert result["kind"] == "issue"
    assert (root / "zf.yaml").exists()
    assert (root / ".zf-issue-project" / "session.yaml").exists()
    docs = list(yaml.safe_load_all((root / "zf.yaml").read_text(encoding="utf-8")))
    assert docs[0]["kind"] == "IssueFlow"
    assert docs[0]["spec"]["lanes"] == 1
    config = load_config(root / "zf.yaml")
    assert config.workflow.pipelines[0].lane_count == 1
    assert config.session.tmux_session == "zf-issue-project"
    assert [role.name for role in config.roles].count("orchestrator") == 1
    assert config.workflow.candidate_quality_source == "task_contract_required"
    assert {source.path for source in config.skill_sources} == {"skills"}
    assert result["materialized_assets"]["rewrote_skill_sources"] is True
    assert result["materialized_assets"]["skills"]
    assert (root / result["materialized_assets"]["skills"][0]).is_dir()
    assert str(Path(__file__).resolve().parents[1]) not in (
        root / "zf.yaml"
    ).read_text(encoding="utf-8")
    relocated = tmp_path / "relocated-issue-project"
    shutil.copytree(root, relocated)
    shutil.rmtree(root)
    relocated_config = load_config(relocated / "zf.yaml")
    assert {source.path for source in relocated_config.skill_sources} == {"skills"}
    assert any((relocated / "skills").glob("*/SKILL.md"))


def test_project_init_defaults_to_multi_kind_without_ignition(
    tmp_path,
    capsys,
    monkeypatch,
):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / ".zaofu-workspace"))
    root = tmp_path / "multi-project"

    rc = main([
        "project", "init",
        "--name", "multi-project",
        "--root", str(root),
        "--create",
        "--backend", "mock",
        "--skip-instruction-docs",
        "--no-workspace-register",
    ])

    assert rc == 0, capsys.readouterr().err
    docs = list(yaml.safe_load_all((root / "zf.yaml").read_text(encoding="utf-8")))
    assert [doc["kind"] for doc in docs[:3]] == [
        "IssueFlow", "PrdFlow", "RefactorFlow",
    ]
    profile = next(doc for doc in docs if doc["kind"] == "ConfigProfile")
    assert set(profile["spec"]["flow_defaults"]) == {"issue", "prd", "refactor"}

    config = load_config(root / "zf.yaml")
    assert set(config.workflow.kind_routes) >= {"issue", "prd", "feat", "refactor"}
    lane_counts = {
        pipeline.flow_kind: pipeline.lane_count
        for pipeline in config.workflow.pipelines
    }
    assert lane_counts == {"issue": 1, "prd": 2, "refactor": 5}
    assert set(config.workflow.flow_metadata_by_kind) == {"issue", "prd", "refactor"}
    assert [role.name for role in config.roles].count("orchestrator") == 1
    assert config.workflow.candidate_quality_source == "task_contract_required"
    assert {source.path for source in config.skill_sources} == {"skills"}
    assert any((root / "skills").glob("*/SKILL.md"))
    assert (root / "README.md").exists()
    assert (root / "src" / ".gitkeep").exists()
    assert (root / "tests" / ".gitkeep").exists()

    events = EventLog(root / ".zf-multi-project" / "events.jsonl").read_all()
    assert not any(event.type.startswith("workflow.submit") for event in events)
    assert not any(event.type == "workflow.invoke.requested" for event in events)


def test_project_init_vague_request_stays_clarifying(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / ".zaofu-workspace"))
    root = tmp_path / "clarify-project"

    rc = main([
        "project", "init",
        "--name", "clarify-project",
        "--root", str(root),
        "--create",
        "--backend", "mock",
        "--request-kind", "refactor",
        "--objective", "Modernize the legacy system",
        "--open-question", "Which source and target roots are authoritative?",
        "--skip-instruction-docs",
        "--no-workspace-register",
        "--json",
    ])

    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    assert result["request"]["request_status"] == "clarifying"
    events = EventLog(root / ".zf-clarify-project" / "events.jsonl").read_all()
    assert "workflow.intake.clarification.required" in [event.type for event in events]
    assert "workflow.invoke.requested" not in [event.type for event in events]


def test_project_init_apply_fails_closed_for_vague_request(
    tmp_path,
    capsys,
    monkeypatch,
):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / ".zaofu-workspace"))
    root = tmp_path / "blocked-project"

    rc = main([
        "project", "init",
        "--name", "blocked-project",
        "--root", str(root),
        "--create",
        "--backend", "mock",
        "--request-kind", "refactor",
        "--objective", "Modernize the legacy system",
        "--apply",
        "--allow-missing-env",
        "--skip-instruction-docs",
        "--no-workspace-register",
        "--json",
    ])

    assert rc == 1
    result = json.loads(capsys.readouterr().out)
    assert result["request"]["request_status"] == "clarifying"
    assert result["submit"]["status"] == "STOP"
    events = EventLog(root / ".zf-blocked-project" / "events.jsonl").read_all()
    assert "workflow.submit.rejected" in [event.type for event in events]
    assert "workflow.invoke.requested" not in [event.type for event in events]


def test_project_init_clear_request_only_ignites_with_apply(
    tmp_path,
    capsys,
    monkeypatch,
):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / ".zaofu-workspace"))
    root = tmp_path / "apply-project"

    rc = main([
        "project", "init",
        "--name", "apply-project",
        "--root", str(root),
        "--create",
        "--backend", "mock",
        "--request-kind", "issue",
        "--objective", "Fix session expiry and add a regression test",
        "--acceptance", "Focused regression test passes",
        "--apply",
        "--allow-missing-env",
        "--skip-instruction-docs",
        "--no-workspace-register",
        "--json",
    ])

    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    assert result["request"]["effective_kind"] == "issue"
    assert result["submit"]["status"] == "accepted"
    events = EventLog(root / ".zf-apply-project" / "events.jsonl").read_all()
    invokes = [event for event in events if event.type == "workflow.invoke.requested"]
    assert len(invokes) == 1
    assert invokes[0].payload["pattern_id"] == "issue-lanes-impl"


def test_multi_kind_project_submits_each_kind_without_route_crosstalk(
    tmp_path,
    capsys,
    monkeypatch,
):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / ".zaofu-workspace"))
    root = tmp_path / "multi-project"
    source_root = tmp_path / "legacy"
    source_root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=source_root, check=True)
    assert main([
        "project", "init",
        "--name", "multi-project",
        "--root", str(root),
        "--create",
        "--git-init",
        "--backend", "mock",
        "--skip-instruction-docs",
        "--no-workspace-register",
    ]) == 0
    capsys.readouterr()
    source_ref = root / "request.md"
    source_ref.write_text("Deliver the requested change with regression tests.\n")

    inputs = {
        "issue": {"objective": "Fix session expiry", "target_root": ""},
        "prd": {"objective": "Add a session status command", "target_root": str(root)},
        "refactor": {
            "objective": "Port session handling into the target project",
            "source_root": str(source_root),
            "target_root": str(root),
        },
    }
    results = []
    for kind, values in inputs.items():
        intake = build_flow_intake(
            kind=kind,
            source_ref=str(source_ref),
            objective=values["objective"],
            source_root=str(values.get("source_root") or ""),
            target_root=str(values.get("target_root") or ""),
            backend="mock",
            project_name="multi-project",
            acceptance=("Focused tests pass",),
            request_id=f"REQ-{kind.upper()}",
            output=root / "docs" / "intake" / f"{kind}.md",
        )
        results.append(apply_flow_submit(
            config_path=root / "zf.yaml",
            intake_path=Path(intake["intake_ref"]),
            flow_kind=kind,
            requested_by="test",
            allow_missing_env=True,
        ))

    assert [result["status"] for result in results] == [
        "accepted", "accepted", "accepted",
    ]
    invokes = [
        event for event in EventLog(root / ".zf-multi-project" / "events.jsonl").read_all()
        if event.type == "workflow.invoke.requested"
    ]
    assert [event.payload["flow_kind"] for event in invokes] == [
        "issue", "prd", "refactor",
    ]
    assert [event.payload["pattern_id"] for event in invokes] == [
        "issue-lanes-impl", "prd-scan", "refactor-flow-scan",
    ]


def test_project_init_prd_git_init_and_greenfield_seed(
    tmp_path,
    capsys,
    monkeypatch,
):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / ".zaofu-workspace"))
    root = tmp_path / "notes-prd"

    rc = main([
        "project",
        "init",
        "--kind",
        "prd",
        "--name",
        "notes-prd",
        "--root",
        str(root),
        "--from",
        "docs/prd/notes.md",
        "--target",
        "app",
        "--backend",
        "mock",
        "--create",
        "--git-init",
        "--force",
        "--no-workspace-register",
        "--json",
    ])

    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    assert result["kind"] == "prd"
    assert (root / ".git").exists()
    assert (root / "README.md").exists()
    assert (root / "src" / ".gitkeep").exists()
    assert (root / "tests" / ".gitkeep").exists()
    assert (root / "app" / ".gitkeep").exists()
    assert subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
        capture_output=True,
        text=True,
    ).returncode == 0
    assert ".zf-notes-prd" not in subprocess.run(
        ["git", "-C", str(root), "ls-files"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    config = load_config(root / "zf.yaml")
    assert config.session.tmux_session == "zf-notes-prd"


def _git(root, *args):
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        capture_output=True, text=True, timeout=30, check=True,
    )


def test_project_init_prd_git_init_owns_nested_parent_work_tree(
    tmp_path,
    capsys,
    monkeypatch,
):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / ".zaofu-workspace"))
    parent = tmp_path / "workspace"
    parent.mkdir()
    _git(parent, "init")
    root = parent / "nested-prd"

    rc = main([
        "project", "init",
        "--kind", "prd",
        "--name", "nested-prd",
        "--root", str(root),
        "--from", "prompt.md",
        "--target", "app",
        "--backend", "mock",
        "--create",
        "--git-init",
        "--force",
        "--no-workspace-register",
        "--json",
    ])

    assert rc == 0
    capsys.readouterr()
    assert (root / ".git").is_dir()
    assert subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip() == str(root)
    assert subprocess.run(
        ["git", "-C", str(root), "branch", "--show-current"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip() == "main"


def _draft_refactor_config(tmp_path, source, target):
    prompt = tmp_path / "refactor.md"
    prompt.write_text("rebuild target from source\n", encoding="utf-8")
    assert main([
        "flow", "draft",
        "--kind", "refactor",
        "--from", str(prompt),
        "--source-root", str(source),
        "--target", str(target),
        "--backend", "mock",
        "--project-name", "refactor-demo",
        "--output", str(target / "zf.yaml"),
    ]) == 0
    return target / "zf.yaml"


def _preflight_report(config, capsys, *extra):
    assert main([
        "flow", "preflight",
        "--config", str(config),
        "--allow-missing-env",
        "--json",
        *extra,
    ]) in (0, 1)
    return json.loads(capsys.readouterr().out)


def test_ship_candidate_preflight_requires_node_setup_and_clean_git(tmp_path):
    from types import SimpleNamespace

    target = tmp_path / "app"
    target.mkdir()
    (target / "package.json").write_text('{"scripts":{"build":"vite build"}}\n')
    _git(tmp_path, "init")
    (target / "tracked.js").write_text("base\n", encoding="utf-8")
    _git(tmp_path, "add", "app/tracked.js")
    _git(tmp_path, "commit", "-m", "seed")
    (target / "tracked.js").write_text("dirty\n", encoding="utf-8")
    config = SimpleNamespace(
        project=SimpleNamespace(setup_script=""),
        quality_gates={
            "static": SimpleNamespace(
                enabled=True,
                required_checks=["cd app && npm run build"],
            ),
        },
    )
    metadata = {"delivery_policy": "ship_candidate", "target_root": "app"}

    setup = _project_setup_readiness_diagnostics(
        config=config,
        project_root=tmp_path,
        metadata=metadata,
    )
    baseline = _git_delivery_baseline_diagnostics(
        project_root=tmp_path,
        metadata=metadata,
    )

    assert setup[0]["kind"] == "project_setup_missing"
    assert baseline[0]["kind"] == "git_delivery_baseline_dirty"

    config.project.setup_script = "npm ci"
    assert _project_setup_readiness_diagnostics(
        config=config,
        project_root=tmp_path,
        metadata=metadata,
    ) == []


def test_ship_candidate_baseline_ignores_tracked_changes_outside_target(tmp_path):
    target = tmp_path / "app"
    target.mkdir()
    workflow_dir = tmp_path / "artifacts" / "workflow" / "request-1"
    workflow_dir.mkdir(parents=True)
    manifest = workflow_dir / "workflow-input-manifest.json"
    manifest.write_text('{"revision": 1}\n', encoding="utf-8")
    _git(tmp_path, "init")
    _git(tmp_path, "add", "artifacts/workflow/request-1/workflow-input-manifest.json")
    _git(tmp_path, "commit", "-m", "seed")
    manifest.write_text('{"revision": 2}\n', encoding="utf-8")

    diagnostics = _git_delivery_baseline_diagnostics(
        project_root=tmp_path,
        metadata={"delivery_policy": "ship_candidate", "target_root": "app"},
    )

    assert diagnostics == []


def test_flow_preflight_refactor_target_git_and_overlap_guards(tmp_path, capsys):
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    _git(source, "init")
    config = _draft_refactor_config(tmp_path, source, target)
    capsys.readouterr()

    report = _preflight_report(config, capsys)
    kinds = {item["kind"] for item in report["blockers"]}
    assert "workflow_target_not_git" in kinds
    assert report["refactor_safety"]["status"] == "STOP"

    _git(target, "init")
    report = _preflight_report(config, capsys)
    kinds = {item["kind"] for item in report["blockers"]}
    assert "workflow_target_not_git" not in kinds
    assert "workflow_source_target_overlap" not in kinds

    nested_config = _draft_refactor_config(tmp_path, target / "old", target)
    capsys.readouterr()
    report = _preflight_report(nested_config, capsys)
    kinds = {item["kind"] for item in report["blockers"]}
    assert "workflow_source_target_overlap" in kinds or (
        "workflow_source_root_not_found" in kinds
    )


def test_flow_preflight_refactor_rejects_symlink_overlap(tmp_path, capsys):
    target = tmp_path / "target"
    nested_source = target / "legacy"
    target.mkdir()
    nested_source.mkdir()
    _git(target, "init")
    source_alias = tmp_path / "source-alias"
    source_alias.symlink_to(nested_source, target_is_directory=True)
    config = _draft_refactor_config(tmp_path, source_alias, target)
    capsys.readouterr()

    report = _preflight_report(config, capsys)

    assert any(
        item["kind"] == "workflow_source_target_overlap"
        for item in report["blockers"]
    )


def test_flow_preflight_refactor_rejects_explicit_intake_root_conflict(
    tmp_path,
    capsys,
):
    configured_source = tmp_path / "configured-source"
    requested_source = tmp_path / "requested-source"
    target = tmp_path / "target"
    for root in (configured_source, requested_source, target):
        root.mkdir()
        _git(root, "init")
    config = _draft_refactor_config(tmp_path, configured_source, target)
    intake = target / "docs" / "intake" / "refactor-conflict.md"
    assert main([
        "flow", "intake",
        "--kind", "refactor",
        "--from", str(tmp_path / "refactor.md"),
        "--source-root", str(requested_source),
        "--target", str(target),
        "--request-id", "wfint-root-conflict",
        "--output", str(intake),
    ]) == 0
    capsys.readouterr()

    report = _preflight_report(config, capsys, "--intake", str(intake))

    conflicts = [
        item for item in report["blockers"]
        if item["kind"] == "workflow_root_binding_conflict"
    ]
    assert [item["root_field"] for item in conflicts] == ["source_root"]


def test_flow_preflight_refactor_source_baseline_drift_stops(tmp_path, capsys):
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    _git(source, "init")
    (source / "a.txt").write_text("a\n", encoding="utf-8")
    _git(source, "add", "a.txt")
    _git(source, "commit", "-m", "seed")
    _git(target, "init")
    config = _draft_refactor_config(tmp_path, source, target)
    intake = target / "docs" / "intake" / "refactor.md"
    assert main([
        "flow", "intake",
        "--kind", "refactor",
        "--from", str(tmp_path / "refactor.md"),
        "--source-root", str(source),
        "--target", str(target),
        "--request-id", "wfint-drift",
        "--output", str(intake),
    ]) == 0
    capsys.readouterr()

    report = _preflight_report(config, capsys, "--intake", str(intake))
    safety = report["refactor_safety"]
    assert safety["status"] in {"PASS", "WARN"}
    assert Path(safety["source_baseline_ref"]).exists()

    (source / "b.txt").write_text("drift\n", encoding="utf-8")
    report = _preflight_report(config, capsys, "--intake", str(intake))
    kinds = {item["kind"] for item in report["blockers"]}
    assert "workflow_source_root_modified" in kinds


def test_flow_preflight_refactor_uses_intake_roots_when_yaml_is_thin(
    tmp_path,
    capsys,
):
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    _git(source, "init")
    (source / "a.txt").write_text("a\n", encoding="utf-8")
    _git(source, "add", "a.txt")
    _git(source, "commit", "-m", "seed")
    _git(target, "init")
    config = _draft_refactor_config(tmp_path, source, target)
    docs = list(yaml.safe_load_all(config.read_text(encoding="utf-8")))
    docs[0]["spec"].pop("sourceRoot", None)
    docs[0]["spec"].pop("targetRoot", None)
    config.write_text(
        yaml.safe_dump_all(docs, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    capsys.readouterr()
    intake = target / "docs" / "intake" / "refactor.md"
    assert main([
        "flow", "intake",
        "--kind", "refactor",
        "--from", str(tmp_path / "refactor.md"),
        "--source-root", str(source),
        "--target", str(target),
        "--request-id", "wfint-thin-roots",
        "--output", str(intake),
    ]) == 0
    capsys.readouterr()

    without_intake = _preflight_report(config, capsys)
    assert any(
        item["kind"] == "workflow_source_root_undeclared"
        for item in without_intake["blockers"]
    )

    report = _preflight_report(config, capsys, "--intake", str(intake))
    kinds = {item["kind"] for item in report["blockers"]}
    assert "workflow_source_root_undeclared" not in kinds
    assert report["effective_flow_metadata"]["source_root"] == str(source)
    assert report["effective_flow_metadata"]["target_root"] == str(target)
    assert report["refactor_safety"]["source_root"] == str(source)
    assert report["refactor_safety"]["target_root"] == str(target)
    root_binding = report["refactor_safety"]["root_binding"]
    assert root_binding["source_root"] == str(source.resolve())
    assert root_binding["target_root"] == str(target.resolve())
    assert len(root_binding["digest"]) == 64
    contract_binding = report["run_contract"]["preview"]["workflow"][
        "root_binding"
    ]
    assert contract_binding == root_binding


def test_flow_preflight_refactor_allows_project_git_target_subdir(
    tmp_path,
    capsys,
):
    project = tmp_path / "project"
    project.mkdir()
    _git(project, "init")
    (project / "docs" / "plans").mkdir(parents=True)
    (project / "docs" / "plans" / "refactor.md").write_text(
        "move legacy math into modern while preserving CLI behavior\n",
        encoding="utf-8",
    )
    (project / "legacy" / "src").mkdir(parents=True)
    (project / "legacy" / "src" / "math.js").write_text(
        "exports.add=(a,b)=>a+b\n",
        encoding="utf-8",
    )
    assert main([
        "flow", "draft",
        "--kind", "refactor",
        "--from", "docs/plans/refactor.md",
        "--source-root", "legacy",
        "--target", "modern",
        "--backend", "mock",
        "--project-name", "refactor-subdir",
        "--output", str(project / "zf.yaml"),
    ]) == 0
    capsys.readouterr()
    intake = project / "artifacts" / "intake" / "refactor.json"
    assert main([
        "flow", "intake",
        "--kind", "refactor",
        "--from", str(project / "docs" / "plans" / "refactor.md"),
        "--source-root", "legacy",
        "--target", "modern",
        "--request-id", "wfint-subdir-target",
        "--output", str(intake),
    ]) == 0
    capsys.readouterr()

    report = _preflight_report(
        project / "zf.yaml",
        capsys,
        "--kind", "refactor",
        "--intake", str(intake),
    )
    kinds = {item["kind"] for item in report["blockers"]}
    assert "workflow_target_not_git" not in kinds
    assert report["refactor_safety"]["target_root"] == str(project / "modern")
    assert report["refactor_safety"]["target_git_root"] == str(project)


def test_project_init_refactor_requires_source_and_git(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / ".zaofu-workspace"))
    source = tmp_path / "hermes"
    source.mkdir()
    _git(source, "init")
    root = tmp_path / "cangjie"

    base_args = [
        "project", "init",
        "--kind", "refactor",
        "--name", "cangjie",
        "--root", str(root),
        "--backend", "mock",
        "--create",
        "--no-workspace-register",
        "--json",
    ]

    assert main(base_args) == 1
    assert "source_root" in capsys.readouterr().err

    assert main([*base_args, "--source-root", str(source)]) == 1
    assert "git" in capsys.readouterr().err

    rc = main([*base_args, "--source-root", str(source), "--git-init"])
    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    assert result["kind"] == "refactor"
    assert (root / ".git").exists()
    docs = list(yaml.safe_load_all((root / "zf.yaml").read_text(encoding="utf-8")))
    assert docs[0]["kind"] == "RefactorFlow"
