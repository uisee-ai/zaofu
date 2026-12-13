"""Batch 8 (P2) tests: zero-token readonly host tools, context-slice injection, skill mirrors, and wait/tmux polish."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
import yaml

from zf.cli.main import main as zf_main
from zf.core.config.loader import load_config
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.task.store import TaskStore
from zf.core.workflow.run_program import (
    COMPILER,
    INTERFACE,
    READ_OPERATIONS,
    READONLY_HOST_TOOL_RESULT_SCHEMA,
    compile_run_program,
)
from zf.core.workflow.run_program_frontier import project_frontier
from zf.core.workflow.run_program_graph import stage_graph
from zf.core.workflow.run_program_schema import RunProgramError, digest
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.run_contract import write_run_contract_snapshot
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.tmux import TmuxSession
from zf.runtime.workflow_context_slice import (
    WorkflowContextSliceError,
    persist_workflow_context_slice,
    prepare_workflow_context_slice,
)
from zf.runtime.workflow_program_frontier import reconcile
from zf.runtime.workflow_program_readonly_tools import (
    execute_readonly_host_tool,
    fulfil_readonly_tool,
)
from zf.runtime.workflow_run_wait import wait_for_workflow_run


ROOT = Path(__file__).resolve().parents[1]


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)


def _git_commit_all(repo: Path, message: str) -> str:
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", message], check=True)
    return subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()


def _write_issue_zf_yaml(root: Path) -> None:
    (root / "zf.yaml").write_text(
        "apiVersion: zaofu.dev/v1\n"
        "kind: IssueFlow\n"
        "metadata:\n"
        "  name: p2-test\n"
        "spec:\n"
        "  lanes: 1\n"
        "  backend: mock\n"
        "  issueRef: docs/intake/issue.md\n"
        "---\n"
        "apiVersion: zaofu.dev/v1\n"
        "kind: ZfConfig\n"
        "metadata:\n"
        "  name: p2-test\n"
        "spec:\n"
        "  version: '1.0'\n"
        "  project:\n"
        "    name: p2-test\n"
        "    state_dir: .zf\n"
        "  session:\n"
        "    tmux_session: zf-p2-test\n"
        "    tmux_socket_mode: private\n"
        "  workflow:\n"
        "    kind_routes:\n"
        "      issue: {pattern_id: issue-lanes-impl}\n",
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# P2.1: Zero-token deterministic read-only host.* tools + denied vs failed
# ---------------------------------------------------------------------------


def test_host_glob_ok_truncation_and_security_denials(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n")
    (tmp_path / "src" / "b.py").write_text("x = 2\n")
    (tmp_path / "src" / "c.py").write_text("x = 3\n")
    (tmp_path / ".env").write_text("SECRET=abc\n")
    (tmp_path / ".zf").mkdir()
    (tmp_path / ".zf" / "events.jsonl").write_text("")

    res = execute_readonly_host_tool("host.glob", tmp_path, {"pattern": "src/*.py", "max_results": 2})
    assert res["status"] == "ok"
    assert res["denied"] is False and res["failed"] is False
    assert res["items"] == ["src/a.py", "src/b.py"]
    assert res["count"] == 2
    assert res["truncated"] is True

    # Traversal, absolute path, sensitive dir, and policy denial all produce denied=True, failed=False
    for bad_pattern in ("../etc/*", "/etc/passwd", ".env", ".zf/*"):
        denied = execute_readonly_host_tool("host.glob", tmp_path, {"pattern": bad_pattern})
        assert denied["status"] == "denied", bad_pattern
        assert denied["denied"] is True and denied["failed"] is False
        assert denied["items"] == []

    policy_denied = execute_readonly_host_tool(
        "host.glob",
        tmp_path,
        {"pattern": "src/*.py"},
        policy={"denied_prefixes": ["src/"]},
    )
    assert policy_denied["status"] == "denied" and policy_denied["denied"] is True


def test_host_git_diff_files_distinguishes_ok_denied_and_failed(tmp_path: Path):
    _init_git_repo(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "src" / "app.py").write_text("v = 1\n")
    (tmp_path / "docs" / "readme.md").write_text("v1\n")
    base = _git_commit_all(tmp_path, "initial")

    (tmp_path / "src" / "app.py").write_text("v = 2\n")
    (tmp_path / "docs" / "readme.md").write_text("v2\n")
    _git_commit_all(tmp_path, "update both")

    ok = execute_readonly_host_tool(
        "host.git_diff_files",
        tmp_path,
        {"base_ref": base, "path_prefix": "src/"},
    )
    assert ok["status"] == "ok" and ok["denied"] is False and ok["failed"] is False
    assert ok["items"] == ["src/app.py"]

    # Flag injection / traversal -> denied (NOT failed)
    for bad_ref in ("--stat", "HEAD..main", "HEAD@{0}", "bad ref"):
        denied = execute_readonly_host_tool("host.git_diff_files", tmp_path, {"base_ref": bad_ref})
        assert denied["status"] == "denied", bad_ref
        assert denied["denied"] is True and denied["failed"] is False

    # Unknown git revision -> failed (NOT denied)
    failed = execute_readonly_host_tool(
        "host.git_diff_files",
        tmp_path,
        {"base_ref": "nonexistent_ref_xyz"},
    )
    assert failed["status"] == "failed"
    assert failed["failed"] is True and failed["denied"] is False


def test_host_read_check_redacts_matches_denies_secrets_and_fails_missing(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "cfg.py").write_text(
        "def load():\n"
        "    api_key = 'sk-proj-1234567890abcdefghijklmnop'\n"
        "    return api_key\n",
        encoding="utf-8",
    )
    (tmp_path / ".env").write_text("TOKEN=secret\n", encoding="utf-8")
    outside = tmp_path.parent / f"outside-{tmp_path.name}.txt"
    outside.write_text("outside secret\n", encoding="utf-8")
    symlink_path = tmp_path / "src" / "escape.txt"
    symlink_path.symlink_to(outside)

    try:
        matched = execute_readonly_host_tool(
            "host.read_check",
            tmp_path,
            {"path": "src/cfg.py", "contains": "api_key ="},
        )
        assert matched["status"] == "ok" and matched["count"] == 1
        assert "sk-proj-1234567890" not in matched["items"][0]

        for secret_path in (".env", "../secret.txt", "src/escape.txt"):
            denied = execute_readonly_host_tool("host.read_check", tmp_path, {"path": secret_path})
            assert denied["status"] == "denied", secret_path
            assert denied["denied"] is True and denied["failed"] is False

        missing = execute_readonly_host_tool("host.read_check", tmp_path, {"path": "src/does_not_exist.py"})
        assert missing["status"] == "failed"
        assert missing["failed"] is True and missing["denied"] is False
    finally:
        outside.unlink(missing_ok=True)


def _branching_readonly_program_fixture(
    tmp_path: Path,
    *,
    base_ref: str,
    readonly_policy: dict | None = None,
    use_missing_file: bool = False,
    allow_failure: bool = False,
):
    """Build a minimal admitted workflow runtime exercising compiled readonly host tools + branching."""
    if use_missing_file:
        source = (
            "async def main(run, request):\n"
            '    run.phase("Check")\n'
            '    chk = await run.tool("host.read_check", step="check_file", '
            'inputs={"path": request["target_path"], "allow_failure": request["allow_failure"]})\n'
            '    if chk["denied"]:\n'
            '        report = await run.agent("agent.read", step="fallback", task="Fallback scan", '
            'inputs=[chk], schema={"type": "object", "properties": {"note": {"type": "string"}}})\n'
            "    else:\n"
            '        report = await run.agent("agent.read", step="normal", task="Inspect check", '
            'inputs=[chk], schema={"type": "object", "properties": {"note": {"type": "string"}}})\n'
            '    verdict = await run.agent("agent.verify", step="verify", task="Verify", '
            'inputs=[report], schema={"type": "object", "properties": {"ok": {"type": "boolean"}}})\n'
            '    return {"report": report, "verdict": verdict}\n'
        )
        req_schema = {
            "type": "object",
            "properties": {
                "target_path": {"type": "string"},
                "allow_failure": {"type": "boolean"},
            },
        }
        req_inputs = {"target_path": "src/missing.py", "allow_failure": allow_failure}
    else:
        source = (
            "async def main(run, request):\n"
            '    run.phase("Scan")\n'
            '    diff = await run.tool("host.git_diff_files", step="scan_diff", '
            'inputs={"base_ref": request["base_ref"]})\n'
            '    if diff["denied"]:\n'
            '        run.phase("Fallback")\n'
            '        report = await run.agent("agent.read", step="fallback", task="Fallback when git diff denied", '
            'inputs=[diff], schema={"type": "object", "properties": {"note": {"type": "string"}}})\n'
            "    else:\n"
            '        run.phase("Analyze")\n'
            '        report = await run.agent("agent.read", step="normal", task="Analyze changed files", '
            'inputs=[diff], schema={"type": "object", "properties": {"note": {"type": "string"}}})\n'
            '    final = await run.agent("agent.synthesize", step="summarize", task="Summarize", '
            'inputs=[report], schema={"type": "object", "properties": {"note": {"type": "string"}}})\n'
            '    verdict = await run.agent("agent.verify", step="verify", task="Verify", '
            'inputs=[final], schema={"type": "object", "properties": {"ok": {"type": "boolean"}}})\n'
            '    return {"report": final, "verdict": verdict}\n'
        )
        req_schema = {"type": "object", "properties": {"base_ref": {"type": "string"}}}
        req_inputs = {"base_ref": base_ref}

    contract = {
        "request": req_schema,
        "outputs": {},
        "max_members": 4,
        "max_operations": 8,
    }
    ir = compile_run_program(source, contract)
    assert any(
        schema == READONLY_HOST_TOOL_RESULT_SCHEMA
        for schema in ir["contract"]["outputs"].values()
    )

    roles = (
        {"fallback": "reader-a", "normal": "reader-a", "verify": "reader-b"}
        if use_missing_file
        else {"fallback": "reader-a", "normal": "reader-a", "summarize": "reader-a", "verify": "reader-b"}
    )
    if use_missing_file:
        # unconditional producer required for artifact_delivery
        source = source.replace(
            '    verdict = await run.agent("agent.verify", step="verify", task="Verify", inputs=[report]',
            '    final = await run.agent("agent.synthesize", step="summarize", task="Summarize", '
            'inputs=[report], schema={"type": "object", "properties": {"note": {"type": "string"}}})\n'
            '    verdict = await run.agent("agent.verify", step="verify", task="Verify", inputs=[final]',
        ).replace('return {"report": report, "verdict": verdict}', 'return {"report": final, "verdict": verdict}')
        ir = compile_run_program(source, contract)
        roles = {"fallback": "reader-a", "normal": "reader-a", "summarize": "reader-a", "verify": "reader-b"}

    ops = {k: v for k, v in READ_OPERATIONS.items() if k != "host.probe"}
    policy = {
        "interface": INTERFACE,
        "compiler": COMPILER,
        "operations": ops,
        "host_verification": {},
        "reader_roles": ["reader-a", "reader-b"],
        "policy_digest": "p2-test",
    }
    if readonly_policy is not None:
        policy["readonly_host_tools"] = readonly_policy
    frozen = {
        "schema_version": "workflow-run-program.v1",
        "draft": {"source": source, "contract": contract, "inputs": req_inputs, "roles": roles},
        "ir": ir,
        "policy": policy,
        "capability_digest": digest(policy),
        "required_artifacts": ["report"],
    }
    graph, _steps = stage_graph(frozen)
    contract_digest = digest(graph)
    proposal_digest = "prop-" + contract_digest[:16]
    run_id = "run-p2-host-test"

    state_dir = tmp_path / ".zf"
    state_dir.mkdir(exist_ok=True)
    event_log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(event_log)
    run_contract_doc = {
        "schema_version": "run-contract.v1",
        "project": {"root": str(tmp_path.resolve())},
        "workflow": {
            "proposal_digest": proposal_digest,
            "generic_workflow_contract_digest": contract_digest,
            "generic_workflow_contract": graph,
        },
    }
    run_contract_ref = write_run_contract_snapshot(state_dir, run_contract_doc)
    run_contract_digest = run_contract_ref["contract_digest"]
    base_payload = {
        "workflow_run_id": run_id,
        "task_id": "TASK-P2",
        "flow_kind": "workflow",
        "workflow_generation": proposal_digest,
        "generic_workflow_contract_digest": contract_digest,
        "run_contract_ref": run_contract_ref["ref"],
        "run_contract_digest": run_contract_digest,
    }
    writer.append(ZfEvent(
        id="evt-invoke-1",
        type="workflow.invoke.requested",
        origin="kernel",
        actor="operator:cli",
        correlation_id=run_id,
        payload=base_payload,
    ))
    writer.append(ZfEvent(
        id="evt-admit-1",
        type="run.admission.admitted",
        origin="kernel",
        actor="orchestrator",
        correlation_id=run_id,
        causation_id="evt-invoke-1",
        payload={
            "workflow_run_id": run_id,
            "task_id": "TASK-P2",
            "run_contract_digest": run_contract_digest,
            "source_event_id": "evt-invoke-1",
        },
    ))

    dispatched: list[dict] = []

    class _FakeRuntime:
        def __init__(self):
            self.state_dir = state_dir
            self.project_root = tmp_path
            self.event_log = event_log
            self.event_writer = writer
            self.config = SimpleNamespace(
                project=SimpleNamespace(state_dir=".zf"),
                runtime=SimpleNamespace(run_continuation=SimpleNamespace(enabled=False)),
            )

        def _maybe_start_reader_fanout(self, event):
            dispatched.append(dict(event.payload))
            return True

    metadata = {
        "generic_workflow_contract_digest": contract_digest,
        "program_control": graph["program_control"],
    }
    return _FakeRuntime(), metadata, dispatched


def test_reconcile_branches_gracefully_on_denied_readonly_host_tool(tmp_path: Path):
    _init_git_repo(tmp_path)
    (tmp_path / "a.txt").write_text("hello\n")
    _git_commit_all(tmp_path, "init")

    runtime, metadata, dispatched = _branching_readonly_program_fixture(
        tmp_path,
        base_ref="HEAD",
        readonly_policy={"denied_tools": ["host.git_diff_files"]},
    )
    actions = reconcile(runtime, metadata)
    assert len(actions) == 1
    assert dispatched[0]["program_logical_step"] == "fallback"
    assert dispatched[0]["program_phase"] == "Fallback"

    events = runtime.event_log.read_all()
    assert not [e for e in events if e.type == "workflow.program.blocked"]
    branch_events = [e for e in events if e.type == "workflow.program.branch.selected"]
    assert branch_events and branch_events[0].payload["selected"] == "then"
    host_completed = [
        e for e in events
        if e.type == "runtime.action.attempt.completed" and e.actor == "workflow-host"
    ]
    assert len(host_completed) == 1
    receipt = hydrate_sidecar_ref(runtime.state_dir, host_completed[0].payload["receipt_ref"]).payload
    assert receipt["execution"]["zero_token"] is True
    assert receipt["execution"]["outcome"] == "denied"
    assert receipt["result"]["denied"] is True and receipt["result"]["failed"] is False


def test_reconcile_executes_git_diff_ok_and_blocks_on_real_tool_failure(tmp_path: Path):
    repo_ok = tmp_path / "repo_ok"
    repo_ok.mkdir()
    _init_git_repo(repo_ok)
    (repo_ok / "src").mkdir()
    (repo_ok / "src" / "x.py").write_text("a = 1\n")
    base = _git_commit_all(repo_ok, "c1")
    (repo_ok / "src" / "x.py").write_text("a = 2\n")
    _git_commit_all(repo_ok, "c2")

    runtime_ok, metadata_ok, dispatched_ok = _branching_readonly_program_fixture(repo_ok, base_ref=base)
    actions_ok = reconcile(runtime_ok, metadata_ok)
    assert len(actions_ok) == 1
    assert dispatched_ok[0]["program_logical_step"] == "normal"
    assert dispatched_ok[0]["program_phase"] == "Analyze"

    # Real failure (missing file without allow_failure=True) must block (NOT branch as denied)
    repo_fail = tmp_path / "repo_fail"
    repo_fail.mkdir()
    runtime_fail, metadata_fail, dispatched_fail = _branching_readonly_program_fixture(
        repo_fail,
        base_ref="HEAD",
        use_missing_file=True,
        allow_failure=False,
    )
    reconcile(runtime_fail, metadata_fail)
    assert dispatched_fail == []
    blocked = [e for e in runtime_fail.event_log.read_all() if e.type == "workflow.program.blocked"]
    assert len(blocked) == 1
    assert "host.read_check failed" in blocked[0].payload["reason"]

    # Explicit allow_failure=True returns failed=True without blocking so workflow can inspect it
    repo_opt = tmp_path / "repo_opt"
    repo_opt.mkdir()
    runtime_opt, metadata_opt, dispatched_opt = _branching_readonly_program_fixture(
        repo_opt,
        base_ref="HEAD",
        use_missing_file=True,
        allow_failure=True,
    )
    reconcile(runtime_opt, metadata_opt)
    assert len(dispatched_opt) == 1
    assert dispatched_opt[0]["program_logical_step"] == "normal"


# ---------------------------------------------------------------------------
# P2.2: Pre-run context-slice injection (--context-file & --context-from-events)
# ---------------------------------------------------------------------------


def test_context_file_preview_propose_redaction_and_secret_rejection(tmp_path: Path, monkeypatch, capsys):
    _write_issue_zf_yaml(tmp_path)
    log_file = tmp_path / "failure.log"
    log_file.write_text(
        "AssertionError: average_amount([]) raised ZeroDivisionError\n"
        "OPENAI_API_KEY=sk-proj-1234567890abcdefghijklmnop\n",
        encoding="utf-8",
    )
    (tmp_path / ".env").write_text("SECRET=123\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    # Preview is read-only (no .zf sidecar written) and includes context_slice summary
    rc = zf_main(["workflow", "run", "Fix empty rows", "--context-file", "failure.log", "--format", "json"])
    assert rc == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["ok"] is True
    assert preview["context_slice"]["sources"] == ["file:failure.log"]
    assert "ref" not in preview["context_slice"]
    assert not (tmp_path / ".zf" / "workflow" / "context-slices").exists()

    # Propose persists immutable redacted sidecar and binds into parameters + TaskContract
    rc = zf_main(["workflow", "run", "Fix empty rows", "--context-file", "failure.log", "--propose", "--format", "json"])
    assert rc == 0
    proposed = json.loads(capsys.readouterr().out)
    assert proposed["ok"] is True
    ctx_meta = proposed["context_slice"]
    assert ctx_meta["ref"].startswith("artifacts/workflow/context-slices/")
    sidecar = hydrate_sidecar_ref(tmp_path / ".zf", {"ref": ctx_meta["ref"], "sha256": ctx_meta["sha256"]}).payload
    assert sidecar["schema_version"] == "workflow-context-slice.v1"
    assert "sk-proj-1234567890" not in json.dumps(sidecar)
    assert "ZeroDivisionError" in sidecar["file_slice"]["text"]

    task = TaskStore(tmp_path / ".zf" / "kanban.json").get(proposed["task_id"])
    assert task is not None and task.contract is not None
    assert ctx_meta["ref"] in task.contract.handoff_artifacts
    assert "ZeroDivisionError" in task.contract.source_excerpt
    assert "sk-proj-1234567890" not in task.contract.source_excerpt

    # Sensitive file (.env) is rejected fail-closed
    rc_bad = zf_main(["workflow", "run", "Fix empty rows", "--context-file", ".env", "--format", "json"])
    assert rc_bad == 2
    assert "sensitive" in capsys.readouterr().err.lower()


def test_context_from_events_extracts_failure_slice_and_combines_with_file(tmp_path: Path, monkeypatch, capsys):
    _write_issue_zf_yaml(tmp_path)
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    writer.append(ZfEvent(
        type="integration.failed",
        actor="zf-cli",
        correlation_id="workflow-prev-001",
        task_id="WORKFLOW-PREV-001-DELIVER-001",
        payload={
            "workflow_run_id": "workflow-prev-001",
            "primary_failure_reason": "git reset --hard main failed: unknown revision main",
            "evidence_refs": ["artifacts/diff-001.patch"],
            "exit_code": 128,
        },
    ))
    writer.append(ZfEvent(
        type="human.escalate",
        actor="orchestrator",
        correlation_id="workflow-prev-001",
        task_id="WORKFLOW-PREV-001-DELIVER-001",
        payload={"reason": "blocked on missing base branch main"},
    ))
    notes = tmp_path / "notes.json"
    notes.write_text(json.dumps({"hint": "rename dev to main", "token": "ghp_1234567890abcdef1234567890abcdef1234"}))
    monkeypatch.chdir(tmp_path)

    rc = zf_main([
        "workflow", "run", "Retry prior issue run",
        "--context-from-events", "workflow-prev-001",
        "--context-file", "notes.json",
        "--propose", "--format", "json",
    ])
    assert rc == 0
    proposed = json.loads(capsys.readouterr().out)
    ctx_meta = proposed["context_slice"]
    assert ctx_meta["sources"] == ["file:notes.json", "events:workflow-prev-001"]
    assert ctx_meta["matched_event_count"] == 2
    assert any("unknown revision main" in r for r in ctx_meta["failure_reasons"])

    sidecar = hydrate_sidecar_ref(state_dir, {"ref": ctx_meta["ref"], "sha256": ctx_meta["sha256"]}).payload
    assert sidecar["events_slice"]["evidence_refs"] == ["artifacts/diff-001.patch"]
    assert "ghp_1234567890" not in json.dumps(sidecar)

    # Unknown run_id fails closed
    rc_missing = zf_main(["workflow", "run", "Retry", "--context-from-events", "workflow-does-not-exist"])
    assert rc_missing == 2
    assert "no events matching" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Stage 1 Live Polish Fixes + P2.3 Skill Mirror Check
# ---------------------------------------------------------------------------


def test_wait_for_workflow_run_returns_early_on_matching_human_escalate(tmp_path: Path):
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    writer = EventWriter(EventLog(state_dir / "events.jsonl"))
    # Unrelated escalation for another run must be ignored
    writer.append(ZfEvent(
        type="human.escalate",
        actor="orchestrator",
        task_id="WORKFLOW-OTHER999-DELIVER-001",
        payload={"reason": "unrelated failure for workflow-other999"},
    ))
    # Matching escalation via task_id prefix (even without correlation_id)
    writer.append(ZfEvent(
        type="human.escalate",
        actor="orchestrator",
        task_id="WORKFLOW-TARGET1234-DELIVER-001",
        payload={"reason": "fix-lane-0 blocked on missing workdir"},
    ))
    res = wait_for_workflow_run(
        state_dir=state_dir,
        workflow_run_id="workflow-target1234",
        timeout_seconds=5.0,
    )
    assert res["status"] == "blocked"
    assert res["timed_out"] is False
    assert res["terminal_event_type"] == "human.escalate"
    assert "missing workdir" in res["reason"]
    assert res["elapsed_seconds"] < 2.0


def test_tmux_has_session_captures_stderr(monkeypatch):
    seen: list[dict] = []
    session = TmuxSession("zf-test", dry_run=False)

    def _fake_run(cmd, *, check=True, capture=False, **kwargs):
        seen.append({"cmd": cmd, "check": check, "capture": capture})
        return SimpleNamespace(returncode=1, stdout="", stderr="error connecting to sock")

    monkeypatch.setattr(session, "_run", _fake_run)
    assert session.has_session() is False
    assert seen and seen[0]["capture"] is True and seen[0]["check"] is False


def test_straight_line_pin_program_step_executes_readonly_host_glob(tmp_path: Path):
    from zf.runtime.workflow_program_dispatch import pin_program_step

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "alpha.py").write_text("x = 1\n")
    source = (
        "async def main(run, request):\n"
        '    files = await run.tool("host.glob", step="find_py", inputs={"pattern": request["pattern"]})\n'
        '    report = await run.agent("agent.read", step="inspect", task="Inspect matched files", '
        'inputs=[files], schema={"type": "object", "properties": {"summary": {"type": "string"}}})\n'
        '    verdict = await run.agent("agent.verify", step="verify", task="Verify", '
        'inputs=[report], schema={"type": "object", "properties": {"ok": {"type": "boolean"}}})\n'
        '    return {"report": report, "verdict": verdict}\n'
    )
    contract = {
        "request": {"type": "object", "properties": {"pattern": {"type": "string"}}},
        "outputs": {},
        "max_members": 4,
        "max_operations": 6,
    }
    ir = compile_run_program(source, contract)
    ops = {k: v for k, v in READ_OPERATIONS.items() if k != "host.probe"}
    policy = {
        "interface": INTERFACE,
        "compiler": COMPILER,
        "operations": ops,
        "host_verification": {},
        "reader_roles": ["reader-a", "reader-b"],
        "policy_digest": "p2-straight",
    }
    frozen = {
        "schema_version": "workflow-run-program.v1",
        "draft": {
            "source": source,
            "contract": contract,
            "inputs": {"pattern": "src/*.py"},
            "roles": {"inspect": "reader-a", "verify": "reader-b"},
        },
        "ir": ir,
        "policy": policy,
        "capability_digest": digest(policy),
        "required_artifacts": ["report"],
    }
    graph, steps = stage_graph(frozen)
    assert "program_control" not in graph
    assert steps["inspect"]["host_calls"][0]["capability"] == "host.glob"

    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    event_log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(event_log)
    contract_digest = digest(graph)
    proposal_digest = "prop-" + contract_digest[:16]
    run_id = "run-p2-straight"
    generic_contract = {**graph, "program_steps": steps, "generic_workflow_contract_digest": contract_digest}
    rc_ref = write_run_contract_snapshot(state_dir, {
        "schema_version": "run-contract.v1",
        "project": {"root": str(tmp_path.resolve())},
        "workflow": {
            "proposal_digest": proposal_digest,
            "generic_workflow_contract_digest": contract_digest,
            "generic_workflow_contract": generic_contract,
        },
    })
    writer.append(ZfEvent(
        id="evt-admit-straight",
        type="run.admission.admitted",
        origin="kernel",
        actor="orchestrator",
        correlation_id=run_id,
        payload={
            "workflow_run_id": run_id,
            "task_id": "TASK-STRAIGHT",
            "run_contract_digest": rc_ref["contract_digest"],
        },
    ))
    runtime = SimpleNamespace(
        state_dir=state_dir,
        project_root=tmp_path,
        event_log=event_log,
        event_writer=writer,
        config=SimpleNamespace(
            project=SimpleNamespace(state_dir=".zf"),
            runtime=SimpleNamespace(run_continuation=SimpleNamespace(enabled=False)),
            workflow=SimpleNamespace(
                generic_workflows=[generic_contract],
                flow_metadata_by_kind={"workflow": generic_contract},
            ),
        ),
    )
    payload = {
        "flow_kind": "workflow",
        "workflow_run_id": run_id,
        "workflow_generation": proposal_digest,
        "generic_workflow_contract_digest": contract_digest,
        "run_contract_ref": rc_ref["ref"],
        "run_contract_digest": rc_ref["contract_digest"],
        "workflow_input_ports": [],
    }
    pin_program_step(runtime, payload, run_id=run_id, stage_id="inspect", operation_id="op-1", attempt_id="att-1")
    pinned = hydrate_sidecar_ref(state_dir, payload["program_step_ref"]).payload
    assert pinned["inputs"][0]["status"] == "ok"
    assert pinned["inputs"][0]["items"] == ["src/alpha.py"]
    assert any(a["kind"] == "program_host_receipt" for a in pinned["evidence"])


def test_zf_dynamic_workflow_skill_indexed_and_mirrored():
    canonical = ROOT / "skills" / "zf-dynamic-workflow" / "SKILL.md"
    claude_copy = ROOT / ".claude" / "skills" / "zf-dynamic-workflow" / "SKILL.md"
    codex_copy = ROOT / ".codex" / "skills" / "zf-dynamic-workflow" / "SKILL.md"
    index_text = (ROOT / "skills" / "INDEX.md").read_text(encoding="utf-8")

    assert canonical.is_file()
    assert claude_copy.read_bytes() == canonical.read_bytes()
    assert codex_copy.read_bytes() == canonical.read_bytes()
    assert "- `zf-dynamic-workflow` — " in index_text
