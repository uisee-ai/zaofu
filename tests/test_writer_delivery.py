"""Exercise the worker-local command boundary without workflow state."""
import hashlib
import subprocess

import pytest

from zf.cli.writer_delivery import _revision, _run
from zf.runtime.verification_commands import command_digest
from zf.runtime.writer_delivery_plan import delivery_plan, local_argv


@pytest.mark.parametrize("command", [
    "sh run.sh", "node a.mjs && true", "node a.mjs > output", "node $FILE",
    "python3 run.py\nfalse", "python3 run.py API_TOKEN=not-for-storage",
])
def test_unsupported_commands_never_start(command):
    with pytest.raises(ValueError):
        local_argv(command)


def test_local_check_captures_redacted_output_and_filters_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("ZF_RESULT_SUBMIT_TOKEN", "never-forward")
    (tmp_path / "run.py").write_text(
        "import os\nassert 'ZF_RESULT_SUBMIT_TOKEN' not in os.environ\n"
        "print('API_TOKEN=private-value')\nraise SystemExit(9)\n"
    )
    result = _run(tmp_path, "python3 run.py", 10)
    assert result["exit_code"] == 9
    assert result["output_sha256"] == hashlib.sha256(b"API_TOKEN=private-value\n").hexdigest()
    assert "private-value" not in result["output"]


def test_local_check_stops_on_excessive_output_or_time(tmp_path):
    script = tmp_path / "probe.py"
    script.write_text("print('x' * 65536)")
    with pytest.raises(ValueError, match="64 KiB"):
        _run(tmp_path, "python3 probe.py", 10)
    script.write_text("import time\ntime.sleep(30)")
    with pytest.raises(ValueError, match="timed out"):
        _run(tmp_path, "python3 probe.py", 1)


def test_revision_checks_branch_and_protected_glob(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q", "-b", "assigned")
    git("config", "user.name", "Local test")
    git("config", "user.email", "tests@example.invalid")
    git("commit", "-qm", "chore: base", "--allow-empty")
    base = git("rev-parse", "HEAD")
    (tmp_path / "one.txt").write_text("ok")
    git("add", "--", "one.txt")
    git("commit", "-qm", "feat: add fixture", "--", "one.txt")
    contract = {"allowed_paths": ["one.txt"]}
    assert _revision(tmp_path, base, "assigned", contract) == (git("rev-parse", "HEAD"), ["one.txt"])
    with pytest.raises(ValueError, match="branch"):
        _revision(tmp_path, base, "other", contract)
    with pytest.raises(ValueError, match="scope"):
        _revision(tmp_path, base, "assigned", dict(contract, protected_paths=["*.txt"]))


@pytest.mark.parametrize("change", [
    dict(command_digest="stale"), dict(tier="candidate"), dict(deterministic=False),
    dict(timeout_seconds=0), dict(timeout_seconds=901),
])
def test_special_or_unpinned_checks_use_manual_path(change):
    spec = dict(command_id="c", command="pytest", command_digest=command_digest("pytest"),
                tier="task_non_smoke", deterministic=True, timeout_seconds=10)
    check = dict(command_receipts=[dict(command_id="c")], acceptance_results=[
        dict(acceptance_id="ac", status="passed", command_receipt_ids=["receipt-c"])])
    assert delivery_plan(dict(verification_commands=[spec]), check) == ([spec], ["ac"])
    with pytest.raises(ValueError):
        delivery_plan(dict(verification_commands=[{**spec, **change}]), check)
