"""External control-plane restart actuator for verified source repair."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import signal
import re
import subprocess
import time
from pathlib import Path

from zf.runtime.cli_command import zf_cli_cmd


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", required=True)
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--delay-seconds", type=float, default=1.0)
    parser.add_argument("--authorized-merge-event")
    parser.add_argument("--require-signed-ledger", action="store_true")
    parser.add_argument("--rollback-on-boot-failure", action="store_true")
    parser.add_argument("--source-root", default="")
    parser.add_argument("--base-commit", default="")
    parser.add_argument("--applied-commit", default="")
    parser.add_argument("--source-tree-sha256", default="")
    parser.add_argument("--boot-probe-timeout", type=float, default=20.0)
    args = parser.parse_args(argv)

    project_root = Path(args.project_root).resolve()
    state_dir = Path(args.state_dir).resolve()
    time.sleep(max(float(args.delay_seconds), 0.1))
    if args.authorized_merge_event:
        from zf.runtime.recovery_authorization import authorize_restart_effect
        if not authorize_restart_effect(project_root, state_dir, args.authorized_merge_event, os.getpid(),
                                       require_signed_ledger=args.require_signed_ledger):
            return 1
    watcher_pid = _recorded_watcher_pid(state_dir)
    unit = os.environ.get("ZF_HOST_SUPERVISOR_UNIT", "")
    if unit:
        # Keep the installed service as the sole controller owner. Killing only
        # its recorded MainPID lets Restart=on-failure perform the guarded boot.
        # A manual exec here would escape the service and lose host supervision.
        if not re.fullmatch(r"zf-[a-zA-Z0-9_-]{1,100}\.service", unit) or watcher_pid <= 1:
            return 1
        result = _systemctl(["systemctl", "--user", "show", unit, "-p", "MainPID", "--value"])
        if result.returncode or result.stdout.strip() != str(watcher_pid):
            return 1
        return _systemctl(["systemctl", "--user", "kill", "--kill-whom=main",
                           "--signal=SIGKILL", unit]).returncode
    if watcher_pid > 0 and watcher_pid != os.getpid():
        _terminate_watcher(watcher_pid)
    os.chdir(project_root)
    command = [
        *shlex.split(zf_cli_cmd()),
        "start",
        "--control-plane-only",
    ]
    if args.rollback_on_boot_failure and args.applied_commit and args.base_commit:
        return _spawn_and_probe_with_rollback(
            command=command,
            project_root=project_root,
            state_dir=state_dir,
            source_root=Path(args.source_root).resolve() if args.source_root else project_root,
            base_commit=args.base_commit,
            applied_commit=args.applied_commit,
            source_tree_sha256=args.source_tree_sha256,
            boot_probe_timeout=args.boot_probe_timeout,
        )
    os.execvp(command[0], command)
    return 1


def _spawn_and_probe_with_rollback(
    *,
    command: list[str],
    project_root: Path,
    state_dir: Path,
    source_root: Path,
    base_commit: str,
    applied_commit: str,
    source_tree_sha256: str,
    boot_probe_timeout: float,
) -> int:
    from zf.core.events.log import EventLog
    from zf.core.events.writer import EventWriter
    from zf.runtime.source_repair_recovery import probe_and_rollback_failed_boot

    process = subprocess.Popen(command, cwd=str(project_root))
    receipt = {
        "source_root": str(source_root.resolve()),
        "base_commit": base_commit,
        "applied_commit": applied_commit,
        "source_tree_sha256": source_tree_sha256,
    }
    writer = EventWriter(EventLog(state_dir / "events.jsonl"), default_origin="kernel")
    outcome = probe_and_rollback_failed_boot(
        source_root,
        state_dir,
        receipt,
        writer=writer,
        boot_timeout_seconds=boot_probe_timeout,
        process=process,
    )
    if outcome["status"] == "boot_verified":
        return 0
    if process.poll() is None:
        _terminate_watcher(process.pid)
    if outcome["status"] == "rolled_back":
        os.execvp(command[0], command)
    return 1


def _systemctl(argv):
    return subprocess.run(argv, capture_output=True, text=True, check=False, timeout=30)


def _recorded_watcher_pid(state_dir: Path) -> int:
    path = state_dir / "processes" / "watcher.pid.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 0
    try:
        pid = int(payload.get("owner_pid") or payload.get("pid") or 0)
    except (TypeError, ValueError):
        return 0
    if pid <= 0 or not _looks_like_watcher(pid):
        return 0
    return pid


def _looks_like_watcher(pid: int) -> bool:
    try:
        command = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ")
    except OSError:
        return False
    return b"zf" in command and b"start" in command


def _terminate_watcher(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.time() + 15.0
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    if _looks_like_watcher(pid):
        os.kill(pid, signal.SIGKILL)


if __name__ == "__main__":
    raise SystemExit(main())
