"""Versioned PRD v5 -> approved config baseline -> real runtime dispatch."""
from pathlib import Path
import hashlib
import json
from types import SimpleNamespace
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

import pytest
import yaml
from fastapi.testclient import TestClient

from zf.core.config.loader import load_config
from zf.core.events import EventLog, EventWriter
from zf.core.state.session import SessionStore
from zf.runtime import workflow_runtime_start
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_preview_review import WorkflowPreviewReview
from zf.runtime.workflow_proposal import load_workflow_proposal
from zf.runtime.workflow_requests import load_workflow_request
from zf.web.server import create_app

pytestmark = [pytest.mark.host, pytest.mark.mock_e2e]
ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("version,template,kind,first_writer,approved", [
    ("5.1.0", "zf-prd-v5.yaml", "prd", "", False),
    ("5.2.0", "zf-prd-v5.2.yaml", "prd", "", False),
    ("5.2.0", "zf-prd-v5.2.yaml", "prd", "", True),
    ("5.2.0", "zf-issue-v5.2.yaml", "issue", "fix-lane-0", False),
    ("5.2.0", "zf-prd-light-v5.2.yaml", "prd", "dev-lane-0", False),
])
def test_v5_approved_config_starts_from_clean_delivery_baseline(
    monkeypatch, workflow_runtime_launcher, version, template, kind, first_writer, approved,
):
    if not shutil.which("tmux"):
        pytest.skip("tmux required for actual runtime startup")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    root = Path(tempfile.mkdtemp(prefix=f"zf-v5-start-{stamp}-"))
    state = root / ".test-state"
    try:
        source = ROOT / template
        documents = list(yaml.safe_load_all(source.read_text()))
        flow, controller = documents
        assert flow["kind"] == f"{kind.capitalize()}Flow"
        if first_writer:
            assert flow["spec"]["topology"] == "light"
        else:
            assert flow["metadata"]["name"] == (
                "zaofu-prd/v5-2-production" if version == "5.2.0" else "zaofu-prd/v5-production"
            )
        if approved:
            flow["spec"].update(prdReadiness="approved", planMode="task_map_only",
                                skipScan=True, changeSurface="library",
                                planReview={"mode": "none", "reason": "Approved README PRD, AC-1"})
        # The Codex executable is a local mock; preserve v5 on-demand and blocking policies.
        flow["spec"].update({f"{kind}Ref": "requirement.md", "targetRoot": str(root)})
        spec = controller["spec"]
        spec["profile_sources"] = [str(ROOT / path) for path in spec["profile_sources"]]
        source = spec["skill_sources"][0]
        assert source["path"] == "yoke"
        source["path"] = str(ROOT / source["path"])
        spec["project"] = {"name": "v5-start-test", "state_dir": ".test-state"}
        spec["session"] = {"tmux_session": f"zf-v5-{root.name[-8:]}"}
        spec["runtime"]["run_manager"] = {"backend": "codex", "resident_agent": {"enabled": False}}
        spec["runtime"]["autoresearch_resident"] = {"enabled": False}
        spec["runtime"]["workdirs"] = {"enabled": False}
        config_path = root / "zf.yaml"
        config_path.write_text(yaml.safe_dump_all(documents, sort_keys=False))
        config = load_config(config_path)
        assert config.version == version
        if first_writer:
            assert not config.workflow.plan_approval_enabled
            assert [s.id for s in config.workflow.stages] == [
                f"{kind}-lanes-{stage}" for stage in ("impl", "verify", "final")
            ]
        else:
            assert config.workflow.flow_metadata["task_pipeline"]["mode"] == "blocking"
        assert {role.backend for role in config.roles} <= {"codex", "claude-code"}
        objective = "实现已确认的 CSV 导出"
        requirement = "实现 CSV 导出；验证表头和空列表输出；python -m unittest -q。\n"
        if first_writer:
            objective = "修复空列表导出缺少表头的问题" if kind == "issue" else "支持单文件 CSV 导出"
            requirement = f"# {objective}\nAC-1: 导出空列表也应包含 name 表头。通过 python -m unittest -q 验证。\n"
        if version == "5.2.0" and not first_writer:
            objective = "保持 README 可读并验证缺失文件错误；p95_budget_ms=1000"
            requirement = (
                "# README 本地读取\nAC-1: README.md remains readable and missing files fail explicitly.\n"
                "执行 cat README.md 必须逐字返回内容。缺失时应非零退出并给出错误。\n"
                "使用 Python unittest 复核，范围仅 README.md 和 tests/test_readme.py。\n"
                "独立验收从本地进程读取 README，至少采样 3 次；p95_budget_ms=1000。\n"
            )
        (root / "requirement.md").write_text(requirement)
        (root / ".gitignore").write_text(".test-state/\nartifacts/\ndocs/intake/\n")
        (root / "tmux").mkdir()
        state.mkdir()
        SessionStore(state / "session.yaml").create(project_root=str(root))
        git = lambda *args: subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()
        git("init", "-q", "-b", "dev")
        git("add", "--", "zf.yaml", "requirement.md", ".gitignore")
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "test: isolated v5 baseline")
        binary_dir = root / "bin"
        binary_dir.mkdir()
        binary = binary_dir / "codex"
        binary.write_text("#!/usr/bin/env python3\nimport sys\nfrom pathlib import Path\n"
                          f"Path({str(root / 'mock-provider-called')!r}).write_text('mock codex invoked')\n"
                          "if sys.argv[1:] == ['login', 'status']:\n print('Logged in using mock test credentials')\n"
                          "elif sys.argv[1:] == ['auth', 'status']:\n print('{\"loggedIn\":true}')\n"
                          "elif '--version' in sys.argv:\n print('codex-cli 0.0.0-test')\n"
                          "else:\n print('Mock Codex ready ›', flush=True)\n for line in sys.stdin: print('›', flush=True)\n")
        binary.chmod(0o755)
        claude = binary_dir / "claude"
        claude.write_bytes(binary.read_bytes())
        claude.chmod(0o755)
        monkeypatch.setenv("PATH", str(binary_dir) + os.pathsep + os.environ["PATH"])
        monkeypatch.chdir(root)
        for key in ("ZF_PROJECT_ROOT", "ZF_STATE_DIR", "ZF_TMUX_SESSION", "ZF_CLI_CMD"):
            monkeypatch.delenv(key, raising=False)
        monkeypatch.setenv("TMUX_TMPDIR", str(root / "tmux"))
        monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "isolated-test-token")
        monkeypatch.setattr(workflow_runtime_start, "ensure_project_runtime", workflow_runtime_launcher.real)
        with TestClient(create_app(state, config=config, project_root=root)) as client:
            def action(name, payload):
                response = client.post(f"/api/actions/{name}", json=payload, headers={"X-ZF-Web-Token": "isolated-test-token", "X-Idempotency-Key": f"v5-start:{name}"})
                result = response.json()
                assert response.status_code < 300 and result.get("ok"), result
                return result
            prepared = action("workflow-request", {
                "kind": kind, "objective": objective, "from": "requirement.md",
                "target_root": str(root), "backend": "codex", "allow_missing_env": True,
            })
            assert prepared["status"] == "proposal_ready", prepared
            request = load_workflow_request(state, prepared["request_id"])
            review = WorkflowPreviewReview(state, root, EventWriter(EventLog(state / "events.jsonl")))
            draft = review.discuss({
                "request_id": request["request_id"], "revision": request["revision"],
                "proposal_digest": request["proposal_digest"], "field": "config.0.roleDefaults.model",
                "mode": "revise", "message": "Use the test model for this approved workflow",
            }, agent=SimpleNamespace(run_turn=lambda **kwargs: SimpleNamespace(
                ok=True, incomplete=False, reply=json.dumps({"answer": "Use test model", "replacement": "v5-test-model"}),
            )))
            revised = review.apply(draft["draft_ref"])
            assert revised["ok"] and not revised["blockers"], revised
            prepared.update({key: revised[key] for key in ("request_id", "proposal_ref", "proposal_digest")})
            proposal = load_workflow_proposal(state, prepared["proposal_ref"])
            assert proposal["change_mode"] == "config_change", proposal
            snapshot = hydrate_sidecar_ref(state, proposal["effective_config_ref"]).payload
            assert snapshot["config"]["version"] == version
            if first_writer:
                assert snapshot["config"]["workflow"]["_flow_metadata"]["topology"] == "light"
            else:
                assert snapshot["config"]["workflow"]["_flow_metadata"]["task_pipeline"]["mode"] == "blocking"
                assert snapshot["config"]["workflow"]["execution_profiles"]["bounded-direct-v1"]["limits"]["timeout_seconds"] == 0
                assert snapshot["config"]["workflow"]["run_limits"]["timeout_seconds"] == 0
            binding = {key: prepared[key] for key in ("request_id", "proposal_ref", "proposal_digest")}
            applied = action("workflow-config-apply", {
                **binding, "proposal_id": proposal["proposal_id"], "validation_result_ref": proposal["validation_result_ref"],
                "approval_ref": "operator:v5-start-test", "establish_delivery_baseline": True,
            })
            assert applied["delivery_baseline_ref"]
            assert git("status", "--porcelain", "--untracked-files=no") == ""
            submitted = action("workflow-submit", {**binding, "intake_ref": prepared["intake_ref"], "kind": kind, "allow_missing_env": True})
            assert submitted["runtime_start"]["status"] in {"running", "starting"}
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                events = EventLog(state / "events.jsonl").read_all()
                if any(e.type == "task.attempt.sent" for e in events):
                    break
                time.sleep(0.2)
            assert any(e.type == "workflow.invoke.accepted" for e in events)
            assert any(e.type == "task.attempt.sent" for e in events), [e.type for e in events[-30:]]
            assert sum(e.type == "workflow.invoke.requested" for e in events) == 1
            assert (root / "mock-provider-called").exists()
            if first_writer:
                from zf.runtime.workflow_operation import reduce_workflow_operations

                assert sum(e.type == "task_map.ready" for e in events) == 1
                operations = reduce_workflow_operations(events)
                sent = [operations[e.payload["operation_id"]] for e in events if e.type == "task.attempt.sent"]
                assert [op["role_instance"] for op in sent] == [first_writer]
                task = hydrate_sidecar_ref(state, sent[0]["request_ref"]).payload["request"]
                assert task["stage_id"] == f"{kind}-lanes-impl"
            elif version == "5.2.0":
                _submit_and_check_oa_plan(root, state, approved)
            assert hashlib.sha256(config_path.read_bytes()).hexdigest() == proposal["target_config"]["sha256"]
    finally:
        if state.exists():
            EventWriter(EventLog(state / "events.jsonl")).emit("simulation.done", actor="test", payload={"source": "prd-v5-config-start"})
            subprocess.run([sys.executable, "-m", "zf.cli.main", "stop", "--fast", "--include-run-manager"], cwd=root,
                           env=os.environ.copy(), capture_output=True, timeout=30)
            assert not workflow_runtime_start._runtime_owner(state), f"runtime cleanup failed: {root}"
        shutil.rmtree(root)


def _submit_and_check_oa_plan(root, state, approved):
    """Script the planning model only. Exercise real request, reads and submission."""
    from tests.e2e.prd_ui.worker import submit_planning_operation
    from zf.runtime.result_submit import SemanticResultSubmitService
    from zf.runtime.workflow_operation import reduce_workflow_operations

    log = EventLog(state / "events.jsonl")
    service = SemanticResultSubmitService(state_dir=state, event_log=log, event_writer=EventWriter(log))
    submitted = {}
    plan = None
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        events = log.read_all()
        if any(e.type == "task.pipeline.generation.admitted" for e in events):
            break
        operations = reduce_workflow_operations(events)
        for event in events:
            if event.type != "task.attempt.sent":
                continue
            operation = event.payload["operation_id"]
            if operation in submitted:
                continue
            op = operations[operation]
            role = op["role_instance"]
            request = hydrate_sidecar_ref(state, op["request_ref"]).payload["request"]
            assert role == "orchestrator" and request["stage_id"] == "prd-plan"
            assert "requirement" in {read["source_id"] for read in request["required_reads"]}
            briefing = next((state / "briefings").glob(f"{role}-*prd-plan*.md")).read_text()
            assert "OA 规划职责" in briefing
            assert ("Read the bound PRD and inspect" in briefing) is (not approved)
            assert "task-plan-input-selection.v1" in briefing and "stage_skills_required" in briefing
            for stale in ("planner", "plan-critic", "product-scan", "tech-scan",
                          "completed prd scan", "bound scan findings", "let critic request rework"):
                assert stale not in briefing.lower()
            receipt, plan = submit_planning_operation(root, state, service, operation, op, request)
            submitted[operation] = (role, receipt.canonical_event_id)
            assert receipt.canonical_event_type == "prd.plan.child.completed"
            print("v5.2", request.get("stage_id"), role, receipt.canonical_event_type, operation, flush=True)
        time.sleep(0.2)
    assert {event_id for _, event_id in submitted.values()} <= {e.id for e in events}
    authors = [role for role, _ in submitted.values()]
    assert authors == ["orchestrator"]
    assert not any(e.type.startswith(("prd.scan.", "fanout.synth.")) for e in events)
    assert plan is not None
    spec, = [port["body"] for port in plan["plan_ports"] if port["logical_name"] == "product_acceptance_spec"]
    assert spec["independent_checks"]["p95_budget_ms"] == 1000
    assert sum(e.type == "task_map.admitted" for e in events) == 1
    assert any(e.type == "task.pipeline.generation.admitted" for e in events), [
        e.type for e in events[-15:]
    ]
    task_map = json.loads((state / plan["task_map_ref"]).read_text())
    task, = task_map["tasks"]
    criterion, = task["acceptance_criteria"]
    assert criterion["id"] == "AC-1"
    assert criterion["statement"] in (root / "requirement.md").read_text()
    assert set(task["allowed_paths"]) == {"README.md", "tests/test_readme.py"}
    command = task["validation"]["commands"][0]
    assert command["acceptance_ids"] == ["AC-1"] and command["owner"] == "task_verify"
    assert command["id"] in criterion["verification_command_ids"]
    selection = task["evidence_contract"]["plan_input_selection"]
    assert selection["implementation"] == selection["task-verify"] == ["task_execution_input"]
    print("task.pipeline.generation.admitted", "task-map",
          hashlib.sha256((state / plan["task_map_ref"]).read_bytes()).hexdigest())
