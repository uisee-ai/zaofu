"""The restricted worker transport must not export arbitrary host commands."""
import os
from pathlib import Path
import sys

import pytest


@pytest.mark.parametrize("argv", [
    ["result", "deliver", "--command", "touch /tmp/test"],
    ["result", "submit", "--operation", "op", "--result-file", "/etc/hosts"],
    ["result", "submit", "--operation", "op", "--stdin", "--state-dir", "/tmp/other"],
    ["artifact", "read", "--attempt", "../../elsewhere", "--required"],
    ["artifact", "read", "--attempt", "ok", "--state-dir=/tmp/other"],
    ["artifact", "manifest", "create"],
    ["emit", "task.done"],
    ["result", "submit", "--operation", "op", "--scratch", "--stdin"],
    ["result", "submit", "--operation", "op", "--scratch", "--result-file", "/tmp/file"],
    ["result", "validate", "--operation", "op", "--scratch", "--scratch"],
    ["result", "validate", "--operation", "op", "--scratch", "--state-dir", "/tmp/other"],
])
def test_restricted_actions_refuse_ambient_authority(tmp_path, argv):
    from zf.runtime.restricted_worker_cli import _validated
    with pytest.raises(ValueError):
        _validated(argv, tmp_path)


def test_bound_worker_pipe_rotates_and_authenticates(tmp_path, monkeypatch):
    from zf.runtime.restricted_worker_cli import start_worker_pipe, request

    state = tmp_path / "state"
    state.mkdir()
    tokens = {}
    for purpose in ["RESULT_SUBMIT", "ARTIFACT_READ"]:
        token = state / purpose
        token.write_text("fake-" + purpose)
        key = f"ZF_{purpose}_TOKEN_FILE"
        tokens[key] = str(token)
        monkeypatch.setenv(key, str(token))

    calls = []

    def run(argv, **kw):
        calls.append((argv, kw))
        from subprocess import CompletedProcess
        return CompletedProcess(argv, 0, "result", "")

    monkeypatch.setattr("zf.runtime.restricted_worker_cli.subprocess.run", run)
    pipe = start_worker_pipe(tmp_path, state, {"ZF_ROLE_INSTANCE": "dev", **tokens})
    read = ["artifact", "read", "--attempt", "at-1", "--required"]
    assert request(pipe, read, "") == [0, "result", ""]
    assert calls[-1][0][:4] == [sys.executable, "-I", "-m", "zf.cli.main"]
    assert calls[-1][1]["cwd"] == tmp_path
    assert not calls[-1][1].get("shell")
    op = ["result", "validate", "--operation", "op", "--stdin", "--submit"]
    assert request(pipe, op, "{}")[0] == 0
    assert calls[-1][1]["input"] == "{}"
    for action in ("validate", "submit"):
        scratch = ["result", action, "--operation", "op", "--scratch"]
        assert request(pipe, scratch, "")[0] == 0
        assert calls[-1][0][4:] == [*scratch, "--state-dir", str(state)]
        assert calls[-1][1]["input"] == ""
    monkeypatch.setenv("ZF_ARTIFACT_READ_TOKEN_FILE", tokens["ZF_RESULT_SUBMIT_TOKEN_FILE"])
    assert request(pipe, read, "")[0] != 0
    assert len(calls) == 4
    Path(tokens["ZF_RESULT_SUBMIT_TOKEN_FILE"]).write_text("new")
    import time
    for _ in range(60):
        if not pipe.exists():
            break
        time.sleep(.05)
    assert not pipe.exists()


@pytest.mark.skipif(os.getenv("ZF_TEST_CODEX_SANDBOX") != "1", reason="installed Codex sandbox")
def test_real_codex_sandbox_keeps_state_readonly_and_records_ledger(request):
    import hashlib
    import json
    import tempfile
    import subprocess
    from tests.test_result_submit import _running_operation, _semantic
    from zf.runtime.artifact_read_capability import bind_attempt_artifact_read_capability, provision_role_artifact_read_credential
    from zf.runtime.artifact_read_ledger import build_attempt_source_manifest, write_attempt_source_manifest
    from zf.runtime.restricted_worker_cli import PIPE_ENV, start_worker_pipe
    from zf.runtime.result_submit import provision_role_submit_credential

    # Codex permits writes in the system temporary directory, so the
    # negative control needs a project outside that directory.
    private = tempfile.TemporaryDirectory(dir=Path.home())
    request.addfinalizer(private.cleanup)
    tmp_path = Path(private.name)
    runtime, op, _, _ = _running_operation(tmp_path)
    state = runtime.state_dir
    cwd = tmp_path / "checkout"
    cwd.mkdir()
    artifact = state / "artifacts/facts.json"
    artifact.write_text('{"facts":["threshold-41"]}')
    manifest = build_attempt_source_manifest(
        workflow_run_id="run-1", task_id="T1", attempt_id="read-1", dispatch_id="read-1",
        sources=[dict(source_id="context", artifact_id="facts", ref="artifacts/facts.json",
                      sha256=hashlib.sha256(artifact.read_bytes()).hexdigest(), allowed_paths=["$.facts"])],
    )
    write_attempt_source_manifest(state, manifest)
    from zf.core.events import EventWriter, ZfEvent

    EventWriter(runtime.event_log).append(ZfEvent(type="task.dispatched", task_id="T1", payload={
        "workflow_run_id": "run-1", "active_attempt_id": "read-1", "dispatch_id": "read-1",
        "role_instance": "dev-1", "required_reads": [],
    }))
    identity = dict(
        ZF_ROLE_INSTANCE="dev-1", ZF_ROLE_NAME="dev", ZF_ROLE_BACKEND="codex",
        ZF_RESULT_SUBMIT_TOKEN_FILE=str(provision_role_submit_credential(state, "dev-1", rotate=False)),
        ZF_ARTIFACT_READ_TOKEN_FILE=str(provision_role_artifact_read_credential(
            state, "dev-1", role_name="dev", provider="codex")),
    )
    bind_attempt_artifact_read_capability(state, operation_id="", attempt_id="read-1",
                                          role_instance="dev-1", manifest=manifest)
    pipe = start_worker_pipe(runtime.project_root, state, identity)
    env = dict(os.environ, **identity, **{PIPE_ENV: str(pipe)})
    prefix = ["codex", "sandbox", "--permission-profile", ":workspace", "--include-managed-config", "-C", str(cwd), "--"]

    def run(*args, body=""):
        return subprocess.run([*prefix, *args], cwd=cwd, env=env, input=body, capture_output=True,
                              text=True, timeout=30)

    assert run("touch", str(state / "forbidden")).returncode != 0
    result = run("zf", "artifact", "read", "--attempt", "read-1", "--source", "context",
                 "--artifact", "facts", "--json-path", "$.facts", "--state-dir", str(state))
    assert result.returncode == 0 and "threshold-41" in result.stdout, result.stderr
    assert (state / "artifacts/attempts/read-1/read-ledger.active.jsonl").exists()
    result = run("zf", "artifact", "recover", "--attempt", "read-1", "--state-dir", str(state))
    assert result.returncode == 0 and "read-1" in result.stdout, result.stderr
    scratch = state / op.result_scratch_ref
    scratch.parent.mkdir(parents=True, exist_ok=True)
    scratch.write_text(json.dumps(_semantic()))
    result = run("zf", "result", "validate", "--operation", op.operation_id, "--scratch",
                 "--state-dir", str(state))
    assert result.returncode == 0, result.stderr
    assert run("zf", "result", "submit", "--operation", op.operation_id, "--result-file",
               str(scratch), "--state-dir", str(state)).returncode != 0
    result = run("zf", "result", "submit", "--operation", op.operation_id, "--stdin",
                 "--state-dir", str(state), body=json.dumps(_semantic()))
    assert result.returncode == 0, result.stderr
    assert not (state / "forbidden").exists()


@pytest.mark.parametrize("mode", ["handoff-accept", "handoff-evidence"])
def test_restricted_handoff_scopes_arguments_to_current_operation(tmp_path, mode):
    from zf.runtime.restricted_worker_cli import _key, _validated

    args = ["artifact", mode, "--operation", "op", "--digest", "d" * 64]
    assert _validated(args, tmp_path) == [*args, "--state-dir", str(tmp_path)]
    assert _key(args) == "ZF_RESULT_SUBMIT_TOKEN_FILE"
    with pytest.raises(ValueError):
        _validated([*args, "--file", "unexpected"], tmp_path)
    if mode == "handoff-accept":
        with pytest.raises(ValueError):
            _validated(args[:4], tmp_path)


def test_restricted_worker_liveness_requires_own_live_attempt(tmp_path):
    import json
    from tests.test_worker_heartbeat_binding import _prepare, _payload
    from zf.runtime.restricted_worker_cli import _validated

    row = _prepare(tmp_path)
    heartbeat = ["emit", "worker.heartbeat", "--task", row["task_id"], "--actor", "dev-lane-1",
                 "--payload", json.dumps(_payload())]
    with pytest.raises(ValueError):
        _validated(heartbeat, tmp_path, role="unrelated")
    with pytest.raises(ValueError):
        _validated(heartbeat[:-1] + [json.dumps({**_payload(), "verdict": "passed"})], tmp_path, role="dev-lane-1")
    result = _validated(heartbeat, tmp_path, role="dev-lane-1")
    assert json.loads(result[result.index("--payload") + 1])["attempt_id"] == row["attempt_id"]
    help_request = ["recover", "assistance", "request", "--actor", "dev-lane-1", "--operation-id", "operation-1",
                    "--lease-id", "lease", "--attempt-id", "attempt", "--question", "Can I retry?", "--evidence-ref", "r"]
    assert _validated(help_request, tmp_path, role="dev-lane-1")[:3] == help_request[:3]
    with pytest.raises(ValueError):
        _validated(help_request, tmp_path, role="unrelated")
    with pytest.raises(ValueError):
        _validated(["recover", "assistance", "read", "--request-id", "x"], tmp_path, role="dev-lane-1")


def test_restricted_recovery_is_read_scoped_and_cannot_choose_a_host_file(tmp_path):
    from zf.runtime.restricted_worker_cli import _key, _validated

    args = ["artifact", "recover", "--attempt", "attempt-1", "--delivery-cursor", "c1"]
    assert _key(args) == "ZF_ARTIFACT_READ_TOKEN_FILE"
    assert _validated(args, tmp_path) == [*args, "--state-dir", str(tmp_path)]
    with pytest.raises(ValueError):
        _validated([*args, "--file", "/etc/passwd"], tmp_path)


@pytest.mark.parametrize("stale", ["missing", "no_reader"])
def test_control_plane_reconnect_keeps_existing_grants_only(tmp_path, monkeypatch, stale):
    from types import SimpleNamespace
    from zf.runtime.restricted_worker_reconnect import restore_worker_pipe
    from zf.runtime.restricted_worker_cli import request
    from zf.runtime.artifact_read_capability import provision_role_artifact_read_credential as issue_read
    from zf.runtime.result_submit import provision_role_submit_credential as issue_submit

    state = tmp_path / "state"
    pipe = state / "processes" / "worker-cli-old" / "request"
    pipe.parent.mkdir(parents=True)
    if stale == "no_reader":
        os.mkfifo(pipe)
    monkeypatch.setenv("ZF_STATE_DIR", str(state))
    monkeypatch.setenv("ZF_ARTIFACT_READ_TOKEN_FILE", str(issue_read(state, "dev")))
    monkeypatch.setenv("ZF_RESULT_SUBMIT_TOKEN_FILE", str(issue_submit(state, "dev", rotate=True)))
    role = SimpleNamespace(name="dev", instance_id="dev", backend="codex",
                           provider_session=SimpleNamespace(sandbox="workspace-write"))
    transport = SimpleNamespace(is_alive=lambda _: True)
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr("zf.runtime.restricted_worker_cli.subprocess.run", run)
    assert restore_worker_pipe(tmp_path, state, role, transport)
    assert request(pipe, ["artifact", "read", "--attempt", "a", "--required"], "")[0] == 0
    assert request(pipe, ["result", "submit", "--operation", "op", "--stdin"], "{}")[0] == 0
    assert request(pipe, ["result", "submit", "--operation", "op", "--result-file", "/x"], "")[0] == 1
    issue_read(state, "dev")
    with pytest.raises(FileNotFoundError):
        request(pipe, ["result", "submit", "--operation", "op", "--stdin"], "{}")
    assert len(calls) == 2


@pytest.mark.skipif(sys.platform != "linux", reason="Linux restricted worker IPC")
def test_runtime_persists_only_current_cli_restart_pipe(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from zf.core.config.schema import ProjectConfig, RoleConfig, ProviderSessionConfig, ZfConfig
    from zf.core.events import ZfEvent
    from zf.runtime.orchestrator import Orchestrator
    from zf.runtime.restricted_worker_cli import request
    from zf.runtime.artifact_read_capability import provision_role_artifact_read_credential as issue_read
    from zf.runtime.result_submit import provision_role_submit_credential as issue_submit

    state = tmp_path / "state"
    pipe = state / "processes" / "worker-cli-gone" / "request"
    pipe.parent.mkdir(parents=True)
    monkeypatch.setenv("ZF_STATE_DIR", str(state))
    monkeypatch.setenv("ZF_ARTIFACT_READ_TOKEN_FILE", str(issue_read(state, "critic")))
    monkeypatch.setenv("ZF_RESULT_SUBMIT_TOKEN_FILE", str(issue_submit(state, "critic", rotate=True)))
    runtime = Orchestrator.__new__(Orchestrator)
    runtime.state_dir, runtime.project_root = state, tmp_path
    runtime._promoted_causations = set()
    runtime.config = ZfConfig(project=ProjectConfig(name="test"), roles=[
        RoleConfig(name="critic", instance_id="critic", backend="codex", role_kind="reader",
                   provider_session=ProviderSessionConfig(sandbox="workspace-write"))])
    runtime.transport = SimpleNamespace(is_alive=lambda role: role == "critic")
    monkeypatch.setattr("zf.runtime.restricted_worker_cli.subprocess.run",
                        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="ok", stderr=""))

    def restart(origin="kernel", generation=1, instance="critic"):
        runtime._apply_housekeeping(ZfEvent(type="worker.restarted", origin=origin, actor="zf-cli",
            payload={"role": "critic", "role_instance": instance, "recovery_action": "respawn",
                     "artifact_read_generation": generation}))

    restart(origin="worker")
    restart(generation=2)
    restart(instance="other")
    assert not list(pipe.parent.parent.glob("worker-reconnect-*"))
    restart()
    command = ["result", "validate", "--operation", "test-op", "--scratch"]
    assert request(pipe, command, "") == [0, "ok", ""]
    issue_read(state, "critic")
    restart()
    assert len(list(pipe.parent.parent.glob("worker-reconnect-*"))) == 1
