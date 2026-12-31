"""Reader admission must distinguish workspace contention from failed setup."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import select
import subprocess
import sys

import pytest

from tests.test_reader_target_pinning import _state, _trigger
from zf.runtime.environment_usage import EnvironmentInUse, EnvironmentResourceBusy
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.reader_wait_recovery import pending_reader_wait_diagnoses
from zf.runtime.required_environment import RequiredEnvironmentError
from zf.runtime.workdirs import WorkdirManager
from zf.runtime.worktree_env import ProjectSetupResult


def _child_events(log, suffix):
    return [e for e in log.read_all() if e.type == f"fanout.child.{suffix}"]


def test_reader_native_holder_releases_and_delivers_once(tmp_path: Path):
    head, state, log, transport, runtime = _state(tmp_path, workdirs=True)
    role = runtime.config.roles[0]
    manager = WorkdirManager(state_dir=state, project_root=tmp_path, config=runtime.config)
    assert manager.pin_reader_target(role, head) == head
    workspace = Path(manager.plan(role).project_path)
    proc = subprocess.Popen(
        [sys.executable, "-c", "print('ready', flush=True); input()"],
        cwd=workspace,
        env={**os.environ, "TEST_KEY": "private-holder-data"},
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        assert select.select([proc.stdout], [], [], 5)[0]
        assert proc.stdout.readline().strip() == "ready"
        _trigger(runtime, log, target_ref=head)
        runtime.run_once(events=[])
        wait, = _child_events(log, "dispatch_deferred")
        assert wait.payload["reason"] == "reader_environment_busy"
        assert wait.payload["resource_paths"] == [str(workspace)]
        assert wait.payload["holder_pids"] == [proc.pid]
        assert wait.payload["holder_reasons"] == ["open_resource"]
        assert wait.payload["target_ref"] == head
        assert "private-holder-data" not in json.dumps(wait.payload)
        assert not _child_events(log, "failed") and not transport.sent
    finally:
        proc.communicate("\n", timeout=5)
    runtime.run_once(events=[])
    runtime.run_once(events=[])
    dispatched, = _child_events(log, "dispatched")
    assert dispatched.payload["run_id"] == wait.payload["run_id"]
    assert len(transport.sent) == 1


@pytest.mark.parametrize("release", [False, True])
def test_busy_after_reprobe_keeps_first_deadline_and_current_holder(tmp_path, monkeypatch, release):
    head, state, log, transport, runtime = _state(tmp_path, workdirs=True)
    pid = 123
    resource = str(tmp_path / "shared-deps")

    def busy(*args, **kwargs):
        error = EnvironmentResourceBusy if release else EnvironmentInUse
        raise error("must-not-copy-the-exception", diagnostics={
            "resource_paths": [resource], "holder_pids": [pid],
            "holder_reasons": ["open_resource"], "lock_path": "/work/.lock",
            "command": "sensitive-command",
        })

    monkeypatch.setattr(WorkdirManager, "pin_reader_target", busy)
    monkeypatch.setattr("zf.runtime.reader_target_dispatch._release_idle_owner", lambda *a, **k: release)
    _trigger(runtime, log, target_ref=head)
    first, = _child_events(log, "dispatch_deferred")
    restarted = Orchestrator(state, runtime.config, transport, project_root=tmp_path)
    monkeypatch.setattr(restarted, "_now", lambda: datetime.fromisoformat(first.ts).timestamp() + 3601)
    pid = 456
    restarted.run_once(events=[])
    restarted.run_once(events=[])
    failure, = _child_events(log, "failed")
    assert failure.payload["first_wait_event_id"] == first.id
    assert first.payload["holder_pids"] == [123]
    diagnosis, = pending_reader_wait_diagnoses(log.read_all())
    for payload in (failure.payload, diagnosis):
        assert payload["failure_class"] == "reader_environment_wait_exhausted"
        assert payload["resource_paths"] == [resource]
        assert payload["holder_pids"] == [456]
        assert payload["lock_path"] == "/work/.lock"
    assert not transport.sent
    assert "must-not-copy" not in json.dumps(failure.payload)
    assert "sensitive-command" not in json.dumps([first.payload, failure.payload, diagnosis])


@pytest.mark.parametrize("after_release", [False, True])
@pytest.mark.parametrize("failure_class", ["environment_install_failed", "environment_not_ready", "reader_pin_timeout"])
def test_pin_failure_does_not_wait_or_release_an_unrelated_worker(
    tmp_path, monkeypatch, failure_class, after_release,
):
    head, _, log, transport, runtime = _state(tmp_path, workdirs=True)
    probes = []
    releases = []
    receipt = str(tmp_path / "uv-bootstrap.json")

    def pin(*args, **kwargs):
        probes.append(True)
        if after_release and len(probes) == 1:
            raise EnvironmentInUse("prior holder")
        if failure_class == "reader_pin_timeout":
            raise TimeoutError("installer timed out with secret-output")
        raise RequiredEnvironmentError(
            "private-setup-details", failure_class=failure_class,
            resource_path=".venv", receipt_ref=receipt,
        )

    def release(*args, **kwargs):
        releases.append(True)
        return True

    monkeypatch.setattr(WorkdirManager, "pin_reader_target", pin)
    monkeypatch.setattr("zf.runtime.reader_target_dispatch._release_idle_owner", release)
    _trigger(runtime, log, target_ref=head)
    runtime.run_once(events=[])
    failure, = _child_events(log, "failed")
    assert failure.payload["failure_class"] == failure_class
    assert len(probes) == 1 + int(after_release)
    assert len(releases) == int(after_release)
    if failure_class != "reader_pin_timeout":
        assert failure.payload["resource_path"] == ".venv"
        assert failure.payload["receipt_ref"] == receipt
    assert not _child_events(log, "dispatch_deferred")
    assert not _child_events(log, "workdir_mismatch")
    assert not transport.sent
    assert "private-setup-details" not in json.dumps(failure.payload)
    assert "secret-output" not in json.dumps(failure.payload)


@pytest.mark.parametrize("strategy", ["role", "commit_snapshot"])
@pytest.mark.parametrize("outcome", ["busy", "failed", "missing"])
def test_project_setup_preserves_failure_kind_in_both_reader_strategies(
    tmp_path, monkeypatch, strategy, outcome,
):
    head, _, log, transport, runtime = _state(tmp_path, workdirs=True)
    runtime.config.runtime.workdirs.reader_strategy = strategy
    if outcome == "missing":
        runtime.config.runtime.workdirs.required_paths = ["absent-dependency"]
    else:
        runtime.config.project.setup_script = "exit 3"
        module = "reader_snapshots" if strategy == "commit_snapshot" else "workdirs"
        result = ProjectSetupResult(
            ran=outcome == "failed", ok=False, approval_required=False, enospc=False,
            waiting_for_resources=outcome == "busy", timed_out=False, cancelled=False,
            exit_code=3, detail="sensitive-install-output",
            diagnostics={"resource_paths": [str(tmp_path / "deps")], "holder_pids": [789]},
        )
        monkeypatch.setattr(f"zf.runtime.{module}.run_project_setup", lambda *a, **k: result)
    _trigger(runtime, log, target_ref=head)
    assert not transport.sent
    if outcome == "busy":
        wait, = _child_events(log, "dispatch_deferred")
        assert wait.payload["holder_pids"] == [789]
        assert not _child_events(log, "failed")
    else:
        failure, = _child_events(log, "failed")
        assert failure.payload["failure_class"] == (
            "environment_not_ready" if outcome == "missing" else "environment_install_failed"
        )
        assert not _child_events(log, "dispatch_deferred")
    assert "sensitive-install-output" not in json.dumps([event.payload for event in log.read_all()])


@pytest.mark.parametrize("failure_class,details", [
    ("environment_install_failed", {"resource_path": ".venv", "receipt_ref": "bootstrap.json"}),
    ("environment_not_ready", {"resource_path": "required-dependency"}),
    ("reader_pin_timeout", {}),
    ("reader_environment_wait_exhausted", {"resource_paths": ["/deps"], "holder_pids": [456]}),
])
def test_prepared_operation_keeps_public_failure_evidence_once(tmp_path, failure_class, details):
    from tests.test_reader_wait_operation_closure import _waiting

    _, log, runtime, failure = _waiting(tmp_path)
    failure.payload.update(failure_class=failure_class, **details, output="sensitive-output")
    log.append(failure)
    runtime._recover_unrecorded_reader_fanout_results()
    runtime._recover_unrecorded_reader_fanout_results()
    terminal, = [e for e in log.read_all() if e.type == "workflow.operation.failed"]
    assert terminal.causation_id == failure.id
    assert terminal.payload["failure_class"] == failure_class
    assert details.items() <= terminal.payload.items()
    assert "sensitive-output" not in json.dumps(terminal.payload)
    assert not runtime.transport.sent


@pytest.mark.parametrize("strategy", ["role", "commit_snapshot"])
def test_failed_bootstrap_receipt_reaches_dispatch_without_output(tmp_path, monkeypatch, strategy):
    from tests.test_reader_target_pinning import _git
    from zf.runtime.setup_execution import ProcessCommandResult

    _, _, log, transport, runtime = _state(tmp_path, workdirs=True)
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="1.0"\n')
    _git(tmp_path, "add", "pyproject.toml")
    _git(tmp_path, "commit", "-qm", "test: declare dependencies")
    config = runtime.config.runtime.workdirs
    config.reader_strategy = strategy
    config.provision_paths = [".venv"]
    config.required_paths = [".venv"]
    monkeypatch.setattr(
        "zf.runtime.worktree_env.run_process_group_command",
        lambda *a, **k: ProcessCommandResult(False, 23, "private-installer-output"),
    )

    _trigger(runtime, log, target_ref=_git(tmp_path, "rev-parse", "HEAD"))
    failed, = _child_events(log, "failed")
    assert failed.payload["failure_class"] == "environment_install_failed"
    assert failed.payload["resource_path"] == ".venv"
    receipt = Path(failed.payload["receipt_ref"])
    assert receipt.is_relative_to(tmp_path)
    assert json.loads(receipt.read_text())["exit_code"] == 23
    assert "private-installer-output" not in json.dumps([event.payload for event in log.read_all()])
    assert not transport.sent and not _child_events(log, "dispatch_deferred")
